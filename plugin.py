"""Mini World MCP server — data-driven tool registration.

Loads ``tool_defs.py``, ``handler_factory.py`` and ``request_manager.py``
as sibling modules via ``_load_sibling`` (no package context required).  Each
native ``ToolDef`` becomes an async handler with a real ``inspect``-able
signature so FastMCP can infer the JSON schema automatically; the remaining
advertised tools are registered as bridged handlers carrying the vendored
official catalog schemas.  Native handlers register first, so a bridged name
can never shadow one.

Loop ownership
--------------
MWRC calls plugin hooks from two different threads: startup runs them on the
host asyncio loop, hot reload runs them on the watchdog thread.  FastMCP owns
an HTTP server and wants an event loop of its own, so the plugin runs it on a
dedicated thread with a dedicated loop.  The host loop is captured explicitly
at enable time (running loop of the caller, else ``mwrc.api.host_loop()``)
and every interaction with the host is marshaled onto it by
``RequestManager`` — never by calling ``asyncio.get_running_loop()`` from the
MCP thread.

The plugin talks to the host only through ``mwrc.api``: no core module is
imported privately, so a core refactor cannot break it silently.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import ipaddress
import json
import socket
import threading
import time
from pathlib import Path
from typing import Any

import mwrc.api as api
from fastmcp import FastMCP
from fastmcp.server.auth import StaticTokenVerifier
from fastmcp.tools import FunctionTool, ToolResult
from loguru import logger
from mcp.types import ToolAnnotations


def _read_manifest_version() -> str:
    """Return the plugin version from ``manifest.json`` (the only source)."""
    manifest = Path(__file__).with_name("manifest.json")
    return str(json.loads(manifest.read_text(encoding="utf-8"))["version"])


PLUGIN_VERSION = _read_manifest_version()

INSTRUCTIONS = """Mini World UGC editor over the MWRC bridge. Every tool call is forwarded to the
game client; with no client connected each call fails with CLIENT_DISCONNECTED.

Results: a successful call returns {"success": true, "result": <payload>} in
structuredContent; the text block is a readable rendering of that payload (set
MINIWORLD_MCP_TEXT=json for the raw envelope, summary to always summarize). A failed
call returns {"success": false, "result": <text>, "error": {code, message,
outcome, retryable, upstream_code, upstream_message}}. Business rejections
(INVALID_PARAMS, NOT_FOUND, CONFIRM_REQUIRED, STALE_REF ...) are normal results;
only transport/execution failures (CLIENT_DISCONNECTED, TIMEOUT, UPSTREAM_ERROR,
INTERNAL_ERROR, RAW_LOADER_MISSING) set isError=true. outcome "unknown" means
the game may still have applied the call, so retrying a mutating tool can
duplicate work. INVALID_PARAMS means the call was refused before it reached the
game.

Start with status: detail="bridge" (uin, owid, session state, open prefab, libs),
detail="world" (player and world) or detail="ai" (AI session). Prefab and Skill
sessions start automatically on first use; init (target=prefab|ai) only forces a
re-login. Deleting an asset needs confirm=true on delete_asset; exec_lua
mode=global needs MINIWORLD_MCP_ALLOW_GLOBAL_EXEC=1 and confirm=true.

Configuration lives in config.json next to manifest.json; MINIWORLD_MCP_*
environment variables override it. Documentation: miniworld-mcp://knowledge/<name>,
index at miniworld-mcp://knowledge/index (legacy mwrc:// URIs remain served). It
covers the tool design, the compatibility map, the UGC quickstart, components,
events and triggers.
"""


# Bind/stop bounds.  The backoff is a real retry budget for a port another
# process (or a previous loop) has not released yet, not a timing assertion.
BIND_ATTEMPTS = 3
BIND_BACKOFF_S = 0.2
ENABLE_WAIT_S = 5.0
DISABLE_JOIN_S = 5.0
# Safety net: if uvicorn does not finish its graceful shutdown, stop the loop
# anyway so ``on_disable``'s join can never hang the host.
STOP_GRACE_S = 3.0

# ---------------------------------------------------------------------------
# Sibling-module loader (idempotent, cached)
# ---------------------------------------------------------------------------

_sibling_cache: dict[str, Any] = {}


def _load_sibling(name: str) -> Any:
    """Load a .py file from the same directory as this file.

    Cached: repeated calls return the same module object.
    """
    cached = _sibling_cache.get(name)
    if cached is not None:
        return cached
    module_path = Path(__file__).parent / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, module_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load sibling module '{name}' from {module_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    _sibling_cache[name] = module
    return module


# ---------------------------------------------------------------------------
# fgui_shot inline: the game client returns the PNG bytes in its response
# ---------------------------------------------------------------------------

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
PNG_IEND = b"IEND\xaeB`\x82"


async def _attach_inline(outcome: Any) -> Any:
    """Wrap the PNG bytes returned by Lua in an MCP image content block."""
    import base64
    import binascii
    import hashlib
    import json as _json

    from mcp.types import ImageContent, TextContent

    if not isinstance(outcome, dict) or outcome.get("success") is not True:
        return outcome
    result = outcome.get("result")
    if not isinstance(result, dict):
        return outcome

    def failed(reason: str) -> Any:
        cleaned = dict(result)
        for key in ("image", "image_base64", "image_mime", "image_chunks"):
            cleaned.pop(key, None)
        cleaned["inline_error"] = reason
        updated = dict(outcome)
        updated["result"] = cleaned
        return updated

    encoded = result.get("image_base64")
    mime = result.get("image_mime") or result.get("mime_type") or "image/png"
    image = result.get("image")
    if not encoded and isinstance(image, dict):
        encoded = image.get("data") or image.get("base64")
        mime = image.get("mime_type") or image.get("mimeType") or mime
    elif not encoded and isinstance(image, str):
        encoded = image
    if not isinstance(encoded, str) or not encoded:
        existing = result.get("inline_error")
        if isinstance(existing, str) and existing:
            return failed(existing)
        return failed("lua client did not return image data; update client.lua")
    try:
        payload = base64.b64decode(encoded.strip(), validate=True)
    except (ValueError, binascii.Error):
        return failed("lua returned invalid base64 image data")
    if not payload.startswith(PNG_MAGIC) or not payload.endswith(PNG_IEND):
        return failed("lua image is not a complete PNG")

    summary = dict(result)
    for key in ("image", "image_base64", "image_mime", "image_chunks"):
        summary.pop(key, None)
    summary["mime_type"] = str(mime)
    summary["bytes"] = len(payload)
    summary["pending"] = False
    summary["sha256"] = hashlib.sha256(payload).hexdigest()
    text = _json.dumps({"success": True, "result": summary}, ensure_ascii=False)
    return ToolResult(
        content=[
            TextContent(type="text", text=text),
            ImageContent(
                type="image",
                data=base64.b64encode(payload).decode("ascii"),
                mimeType=str(mime),
            ),
        ],
        structured_content={"success": True, "result": summary},
    )


def _with_inline(handler: Any, selector: str | None = None, only: str | None = None) -> Any:
    """Post-process ``inline`` for ``fgui_shot``.

    ``fgui_shot`` is only reachable through the ``fgui`` facade (the native def is
    folded), so the wrapper also has to know the selector that picks it.
    """
    import functools

    @functools.wraps(handler)
    async def wrapped(**kwargs: Any) -> Any:
        wants = kwargs.get(selector) == only if selector is not None else True
        inline = kwargs.get("inline") if wants else None
        outcome = await handler(**kwargs)
        if wants and inline is not False:
            outcome = await _attach_inline(outcome)
        return outcome

    declared = getattr(handler, "__mcp_parameters__", None)
    if declared is not None:
        wrapped.__mcp_parameters__ = declared
    return wrapped


def _register_tools(
    mcp: FastMCP,
    tool_defs: Any,
    make_handler: Any,
    rm: Any,
    unset: Any,
    script_source_type: Any,
) -> None:
    """Register every ToolDef with its four hints and bounded wall clock.

    FastMCP's own timeout is 10 s above the tool's transport deadline so the
    request manager always returns a structured ``TIMEOUT`` first; FastMCP's
    ``-32000`` is only the last-resort backstop for a wedged handler. The
    schema comes from the handler when it carries one, so the advertised
    parameters do not depend on how FastMCP renders ``Optional[T]``.
    """
    for td in tool_defs:
        handler = make_handler(td, rm, unset, script_source_type)
        if td.name == "fgui_shot":
            handler = _with_inline(handler)
        declared = getattr(handler, "__mcp_parameters__", None)
        if declared is None:
            mcp.tool(
                annotations=td.annotations(),
                timeout=td.timeout + 10,
            )(handler)
            continue
        mcp.add_tool(
            FunctionTool(
                fn=handler,
                name=td.name,
                description=td.description,
                parameters=declared,
                annotations=ToolAnnotations(**td.annotations()),
                timeout=td.timeout + 10,
            )
        )


KNOWLEDGE_SCHEME = "miniworld-mcp"
LEGACY_KNOWLEDGE_SCHEME = "mwrc"


def _register_docs(mcp: FastMCP, plugin_dir: Path) -> tuple[str, ...]:
    """Expose README and every knowledge/*.md file as MCP resources."""
    knowledge_dir = plugin_dir / "knowledge"
    docs: dict[str, Path] = {
        path.relative_to(knowledge_dir).with_suffix("").as_posix(): path
        for path in sorted(knowledge_dir.rglob("*.md"))
    }
    docs["readme"] = plugin_dir / "README.md"

    def reader(path: Path, name: str, prefix: str) -> Any:
        def read() -> str:
            return path.read_text(encoding="utf-8")

        safe = name.replace("/", "_").replace("-", "_")
        read.__name__ = f"doc_{prefix}{safe}"
        return read

    def make_index(scheme: str, prefix: str) -> Any:
        def index() -> str:
            rows = [f"- {scheme}://knowledge/{name}" for name in sorted(docs) if name != "readme"]
            return "# Mini World MCP documentation\n\n" + "\n".join(rows) + "\n"

        index.__name__ = f"knowledge_index_{prefix or 'current'}"
        return index

    for scheme, prefix in (
        (KNOWLEDGE_SCHEME, ""),
        (LEGACY_KNOWLEDGE_SCHEME, "legacy_"),
    ):
        legacy = bool(prefix)
        mcp.resource(
            f"{scheme}://knowledge/index",
            name=(
                "miniworld-mcp knowledge index"
                if not legacy
                else "miniworld-mcp knowledge index (legacy)"
            ),
            description="Every documentation resource exposed by this server",
            mime_type="text/markdown",
        )(make_index(scheme, prefix))
        for name, path in sorted(docs.items()):
            mcp.resource(
                f"{scheme}://knowledge/{name}",
                name=(f"miniworld-mcp {name}" if not legacy else f"miniworld-mcp {name} (legacy)"),
                description=f"Mini World MCP reference: {name}",
                mime_type="text/markdown",
            )(reader(path, name, prefix))
    return tuple(sorted(docs))


def _build_surface(td_mod: Any, hf_mod: Any) -> tuple[Any, tuple[Any, ...], set[str]]:
    """Return the facade module, its tools, and the underlying names they cover."""
    mt_mod = _load_sibling("merged_tools")
    facades, covered = mt_mod.build_facades(
        td_mod.TOOL_DEFS,
        td_mod.BRIDGED_TOOL_DEFS,
        hf_mod.native_schema,
        td_mod._UNSET,
        td_mod.ScriptSourceType,
    )
    return mt_mod, facades, covered


def _register_merged_tools(
    mcp: FastMCP,
    facades: tuple[Any, ...],
    make_handler: Any,
    rm: Any,
    finish: Any,
) -> None:
    """Register one FastMCP tool per facade, with the derived union schema."""
    for facade in facades:
        fn = make_handler(facade, rm, finish)
        if facade.name == "fgui":
            fn = _with_inline(fn, selector="action", only="shot")
        mcp.add_tool(
            FunctionTool(
                fn=fn,
                name=facade.name,
                description=facade.description,
                parameters=facade.parameters,
                annotations=ToolAnnotations(**facade.annotations()),
                timeout=facade.timeout + 10,
            )
        )


def _register_host_tools(mcp: FastMCP, rm: Any, finish: Any) -> int:
    """Register host-side tools (workspace_file, asset_io) that never proxy raw payloads."""
    ht_mod = _load_sibling("host_tools")
    for tool in ht_mod.HOST_TOOLS:
        mcp.add_tool(ht_mod.make_function_tool(tool, rm, finish))
    return len(ht_mod.HOST_TOOLS)


def _register_bridged_tools(
    mcp: FastMCP,
    bridged_defs: Any,
    make_tool: Any,
    rm: Any,
    native_names: set[str] | frozenset[str] = frozenset(),
) -> list[str]:
    """Register catalog tools with their exact schemas, never shadowing native.

    Returns the bridged names that a native handler already owns; those names
    keep the native handler and are recorded for the startup log.
    """
    shadowed: list[str] = []
    for td in bridged_defs:
        if td.name in native_names:
            shadowed.append(td.name)
            logger.warning(
                "{}: bridged tool {} shadowed by a native handler",
                "miniworld-mcp",
                td.name,
            )
            continue
        mcp.add_tool(make_tool(td, rm))
    return shadowed


# ---------------------------------------------------------------------------
# Host-loop capture and port helpers
# ---------------------------------------------------------------------------


def capture_host_loop() -> asyncio.AbstractEventLoop | None:
    """Return the MWRC host loop, or ``None`` when it cannot be identified.

    Called from ``on_enable`` *before* the MCP thread starts.  Never call
    ``asyncio.get_running_loop()`` from the MCP thread: it would return that
    thread's own loop and every marshal would silently target the wrong one.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop is not None and loop.is_running():
        return loop

    # Off the host loop (hot-reload thread): ask the facade for the loop the
    # host bound at startup.  Never infer it from this thread's running loop.
    try:
        bound = api.host_loop()
    except Exception:  # pragma: no cover - no live host context
        return None
    if bound is not None and bound.is_running():
        return bound
    return None


_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _is_loopback_host(host: str) -> bool:
    if host in _LOOPBACK_HOSTS:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _network_from_settings(settings: Any) -> tuple[str, int, list[str] | None]:
    host = settings.host
    allowed = list(settings.allowed_hosts)
    if not _is_loopback_host(host) and host not in {"0.0.0.0", "::"} and host not in allowed:
        allowed.append(host)
    return host, int(settings.port), allowed or None


def _network_from_env() -> tuple[str, int, list[str] | None]:
    return _network_from_settings(_load_sibling("settings").load_settings())


def _address_family(host: str) -> socket.AddressFamily:
    try:
        return socket.AF_INET6 if ipaddress.ip_address(host).version == 6 else socket.AF_INET
    except ValueError:
        return socket.AF_INET


def _port_is_free(host: str, port: int) -> bool:
    probe = socket.socket(_address_family(host), socket.SOCK_STREAM)
    probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        probe.bind((host, port))
    except OSError:
        return False
    finally:
        probe.close()
    return True


def _bind_listener(host: str, port: int) -> socket.socket | None:
    """Bind a listening socket, retrying briefly while the port is held.

    The socket is bound here rather than inside uvicorn so a port conflict is
    reported as ``bind_error`` instead of surfacing as a traceback from a
    background task.
    """
    last_error: OSError | None = None
    for attempt in range(1, BIND_ATTEMPTS + 1):
        listener = socket.socket(_address_family(host), socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind((host, port))
            listener.listen(128)
            listener.setblocking(False)
            return listener
        except OSError as exc:
            last_error = exc
            listener.close()
            logger.warning(
                f"miniworld-mcp: bind attempt {attempt}/{BIND_ATTEMPTS} "
                f"on {host}:{port} failed: {exc}"
            )
            if attempt < BIND_ATTEMPTS:
                time.sleep(BIND_BACKOFF_S)
    logger.error(
        f"miniworld-mcp: cannot bind {host}:{port} after {BIND_ATTEMPTS} attempts "
        f"({last_error}); the MCP endpoint is unavailable"
    )
    return None


# ---------------------------------------------------------------------------
# Plugin
# ---------------------------------------------------------------------------


def _make_auth(token: str) -> Any:
    if not token:
        return None
    return StaticTokenVerifier(tokens={token: {"client_id": "miniworld-mcp", "scopes": []}})


class MiniWorldMCPPlugin(api.BasePlugin):
    name = "miniworld-mcp"
    filename = __file__

    def __init__(self) -> None:
        # BasePlugin initialises the subscription list ``mwrc.api.subscribe``
        # appends to; skipping it makes every subscribe raise AttributeError.
        super().__init__()
        self._plugin_dir = Path(__file__).parent
        settings_mod = _load_sibling("settings")
        self._settings_error: str | None = None
        try:
            settings = settings_mod.load_settings(self._plugin_dir)
        except Exception as exc:
            self._settings_error = str(exc)
            settings = settings_mod.Settings(
                config_path=self._plugin_dir / settings_mod.CONFIG_NAME
            )
        self._settings = settings
        self._token = settings.token
        # Keep the catalog's $defs/$ref exactly as generated: FastMCP's
        # default dereference middleware would rewrite the advertised schema.
        # A configured token is the only way to authenticate a non-loopback
        # bind; without one the server refuses to start (see on_enable).
        self._mcp = FastMCP(
            "miniworld-mcp",
            version=PLUGIN_VERSION,
            instructions=INSTRUCTIONS,
            dereference_schemas=False,
            auth=_make_auth(self._token),
        )

        # MCP-owned loop/thread state.
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._server_task: asyncio.Task | None = None
        self._uvicorn: Any = None
        self._listener: socket.socket | None = None
        self._ready = threading.Event()
        self._host, self._port, self._allowed_hosts = _network_from_settings(settings)

        # Public state read by the host and by tests.
        self.host_loop: asyncio.AbstractEventLoop | None = None
        self.server_running: bool = False
        self.bind_error: str | None = None

        # Load sibling modules
        td_mod = _load_sibling("tool_defs")
        rm_mod = _load_sibling("request_manager")
        hf_mod = _load_sibling("handler_factory")

        self._mcp.add_middleware(hf_mod.ArgumentErrorMiddleware())
        self._mcp.add_middleware(hf_mod.ResultRenderingMiddleware())

        self._rm: rm_mod.RequestManager = rm_mod.RequestManager()  # type: ignore[attr-defined]

        # Merged facades own the advertised surface; underlying handlers stay
        # registered in Lua for dispatch but are no longer advertised.
        mt_mod, self.facades, self.covered_names = _build_surface(td_mod, hf_mod)
        self.folded_aliases = mt_mod.load_folded_aliases()
        self._mcp.add_middleware(hf_mod.FoldedAliasMiddleware(self.folded_aliases))
        _register_merged_tools(
            self._mcp,
            self.facades,
            mt_mod.make_handler,
            self._rm,
            hf_mod._finish,
        )
        self.host_tool_count = _register_host_tools(self._mcp, self._rm, hf_mod._finish)
        native_defs = tuple(td for td in td_mod.TOOL_DEFS if td.name not in self.covered_names)
        bridged_defs = tuple(
            td for td in td_mod.BRIDGED_TOOL_DEFS if td.name not in self.covered_names
        )
        _register_tools(
            self._mcp,
            native_defs,
            hf_mod.make_handler,
            self._rm,
            td_mod._UNSET,
            td_mod.ScriptSourceType,
        )
        native_names = {td.name for td in native_defs}
        self.shadowed_bridged = _register_bridged_tools(
            self._mcp,
            bridged_defs,
            hf_mod.make_bridged_tool,
            self._rm,
            native_names,
        )
        self.advertised_tool_count = (
            len(self.facades)
            + self.host_tool_count
            + len(native_defs)
            + len(bridged_defs)
            - len(self.shadowed_bridged)
        )
        self.documented_resources = _register_docs(self._mcp, self._plugin_dir)

        logger.info(
            f"{self.name}: registered {len(self.facades)} merged + "
            f"{self.host_tool_count} host + "
            f"{len(native_defs)} native + "
            f"{len(bridged_defs) - len(self.shadowed_bridged)} bridged "
            f"tools ({self.advertised_tool_count} advertised)",
        )

    # -- lifecycle -----------------------------------------------------------

    def on_enable(self) -> None:
        host_loop = capture_host_loop()
        if host_loop is not None:
            self.host_loop = host_loop
        else:
            logger.error(
                f"{self.name}: host event loop not found; game requests cannot be "
                "marshaled and will fail with INTERNAL_ERROR"
            )

        settings_mod = _load_sibling("settings")
        try:
            settings = settings_mod.load_settings(self._plugin_dir)
        except Exception as exc:
            self.bind_error = f"invalid configuration: {exc}"
            logger.error(f"{self.name}: {self.bind_error}")
            return
        self._settings = settings
        self._settings_error = None
        self._token = settings.token
        self._mcp.auth = _make_auth(self._token)
        self._host, self._port, self._allowed_hosts = _network_from_settings(settings)
        if not _is_loopback_host(self._host) and not self._token:
            self.bind_error = (
                f"refusing to bind {self._host}:{self._port} without MINIWORLD_MCP_TOKEN; "
                "set a token or bind 127.0.0.1"
            )
            logger.error(f"{self.name}: {self.bind_error}")
            return

        self._rm.init(host_loop=self.host_loop)

        if self._thread is not None and self._thread.is_alive():
            logger.info(f"{self.name}: MCP loop already running")
            return

        self.bind_error = None
        self.server_running = False
        self._ready.clear()
        self._thread = threading.Thread(
            target=self._thread_main,
            args=(self._host, self._port),
            name="miniworld-mcp-loop",
            daemon=True,
        )
        self._thread.start()

        if not self._ready.wait(ENABLE_WAIT_S):
            self.bind_error = f"MCP server did not report bound within {ENABLE_WAIT_S:.0f}s"
            logger.error(f"{self.name}: {self.bind_error}")
            self._request_stop()
            self._thread.join(DISABLE_JOIN_S)
            return

        if self.bind_error:
            logger.error(f"{self.name}: {self.bind_error}")
            return

        logger.info(f"{self.name} enabled — MCP server running on {self._host}:{self._port}")

    def on_disable(self) -> None:
        self._rm.shutdown()
        thread = self._thread
        if thread is not None:
            self._request_stop()
            thread.join(DISABLE_JOIN_S)
            if thread.is_alive():
                logger.error(
                    f"{self.name}: MCP loop thread did not stop within "
                    f"{DISABLE_JOIN_S:.0f}s; {self._host}:{self._port} may still be held"
                )
            self._thread = None
            self._server_task = None
            self._uvicorn = None
            self._wait_for_port_release()
        self.server_running = False
        logger.info(f"{self.name} disabled — MCP server stopped")

    # -- MCP-owned loop ------------------------------------------------------

    def _thread_main(self, host: str, port: int) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            listener = _bind_listener(host, port)
            if listener is None:
                self.bind_error = f"cannot bind {host}:{port} (port in use)"
                return
            self._listener = listener
            self._server_task = loop.create_task(self._serve(host, port, listener))
            self._server_task.add_done_callback(self._on_server_done)
            self.server_running = True
            self._ready.set()
            loop.run_forever()
        except Exception as exc:  # never let a traceback escape the hook
            self.bind_error = f"MCP server failed to start: {exc}"
            logger.error(f"{self.name}: {self.bind_error}")
        finally:
            self.server_running = False
            self._close_listener()
            self._drain_loop(loop)
            # Idempotent on success (already set); wakes a waiting on_enable
            # after a failed start, once the thread has finished its cleanup.
            self._ready.set()

    async def _serve(self, host: str, port: int, listener: socket.socket) -> None:
        """Run the FastMCP ASGI app on the MCP loop with our pre-bound socket."""
        import uvicorn

        app = self._mcp.http_app(
            host_origin_protection="auto",
            allowed_hosts=self._allowed_hosts,
            # Callers open one short-lived client per call (ws/wget style), so a
            # server-side MCP session buys nothing and costs a standing GET SSE
            # stream: closing that stream raised ClosedResourceError in the
            # writer, and a leftover session task made shutdown log
            # "Cancel 1 running task(s), timeout graceful shutdown exceeded".
            stateless_http=True,
        )
        config = uvicorn.Config(
            app,
            host=host,
            port=port,
            lifespan="on",
            log_config=None,
            log_level="warning",
            ws="websockets-sansio",
            timeout_graceful_shutdown=2,
        )
        server = uvicorn.Server(config)
        self._uvicorn = server
        await server.serve(sockets=[listener])

    def _on_server_done(self, task: asyncio.Task) -> None:
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            self.server_running = False
            self.bind_error = f"MCP server stopped unexpectedly: {exc}"
            logger.error(f"{self.name}: {self.bind_error}")
        loop = self._loop
        if loop is not None and loop.is_running():
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(loop.stop)

    def _request_stop(self) -> None:
        """Ask the MCP loop to shut the HTTP server down and then stop itself."""
        loop = self._loop
        if loop is None:
            return
        if not loop.is_running():
            return
        server = self._uvicorn
        task = self._server_task

        def _hard_stop() -> None:
            # Safety net so a wedged uvicorn cannot hold the join hostage.
            if task is not None and not task.done():
                task.cancel()
            loop.stop()

        def _stop() -> None:
            if server is not None:
                server.should_exit = True
            if task is not None and not task.done():
                loop.call_later(STOP_GRACE_S, _hard_stop)
            else:
                loop.stop()

        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(_stop)

    def _wait_for_port_release(self) -> bool:
        """Verify the endpoint was released, retrying the bind 3 times."""
        for attempt in range(1, BIND_ATTEMPTS + 1):
            if _port_is_free(self._host, self._port):
                return True
            if attempt < BIND_ATTEMPTS:
                time.sleep(BIND_BACKOFF_S)
        logger.error(
            f"{self.name}: {self._host}:{self._port} is still held after disable "
            "— the MCP endpoint will not be reachable until it is released"
        )
        return False

    def _close_listener(self) -> None:
        listener = self._listener
        self._listener = None
        if listener is not None:
            with contextlib.suppress(OSError):
                listener.close()

    @staticmethod
    def _drain_loop(loop: asyncio.AbstractEventLoop) -> None:
        try:
            pending = [task for task in asyncio.all_tasks(loop) if not task.done()]
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.run_until_complete(loop.shutdown_asyncgens())
        finally:
            loop.close()
