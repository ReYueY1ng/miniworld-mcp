"""Plugin lifecycle: an MCP-owned loop with explicit host-loop marshaling.

Plan unit 10.  The MCP server runs on its own thread and loop while the
websocket stays on the MWRC host loop.  These tests drive the real plugin
class against a real host loop and a fake websocket client:

* enable binds the endpoint and reports ``server_running``;
* a second instance reports ``bind_error`` while the first keeps serving;
* disable releases the port so the next instance rebinds (signaled through an
  ``asyncio.Event`` with a 5 s deadlock guard);
* a response published from a foreign thread resolves the MCP future;
* disabling during an in-flight call resolves it instead of hanging.

Nothing here sleeps to synchronize: the only waits are bounded
``asyncio.wait_for`` guards around real events.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import socket
import threading
from pathlib import Path
from typing import Any

import harness
import pytest

import request_manager

HOST = "127.0.0.1"
# Guards are deadlock detectors, not timing assertions.
CONNECT_GUARD_S = 5.0
ENABLE_GUARD_S = 10.0
DISABLE_GUARD_S = 10.0


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((HOST, 0))
        return probe.getsockname()[1]


@pytest.fixture
def port(monkeypatch: pytest.MonkeyPatch) -> int:
    chosen = _free_port()
    monkeypatch.setenv("MWRC_MCP_HOST", HOST)
    monkeypatch.setenv("MWRC_MCP_PORT", str(chosen))
    return chosen


async def _bind_host_loop(context: Any) -> asyncio.AbstractEventLoop:
    """Adopt this test's loop as the host loop, exactly as ``Gateway.start`` does."""
    loop = asyncio.get_running_loop()
    context.host_loop = loop
    context.bus.bind_loop(loop)
    return loop


@pytest.fixture
async def host_loop(app_context: Any) -> asyncio.AbstractEventLoop:
    """Expose this test's loop as the host loop (what MWRC does at startup)."""
    return await _bind_host_loop(app_context)


@pytest.fixture
def host_context(app_context: Any) -> Any:
    """The autouse context is the host context; the facade reads it globally."""
    return app_context


@pytest.fixture(scope="module")
def plugin_mod() -> Any:
    import plugin

    return plugin


@pytest.fixture
def manifest_dir(tmp_path: Path) -> Path:
    """An isolated copy of the manifest, disabled, so no test dirties the repo."""
    data = json.loads((harness.PLUGIN_ROOT / "manifest.json").read_text(encoding="utf-8"))
    data["enabled"] = False
    (tmp_path / "manifest.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return tmp_path


def _make_plugin(plugin_mod: Any, plugin_dir: Path) -> Any:
    plugin = plugin_mod.MiniWorldMCPPlugin()
    plugin._plugin_dir = plugin_dir
    return plugin


@pytest.fixture
def plugin(plugin_mod: Any, manifest_dir: Path, host_context: Any) -> Any:
    # host_context first: on_enable resolves the plugin's AppContext.
    del host_context
    return _make_plugin(plugin_mod, manifest_dir)


def _manifest_flag(folder: Path) -> bool:
    data = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    return bool(data["enabled"])


async def _enable(plugin: Any) -> None:
    """Run the hook off-loop, exactly like the hot-reload thread would."""
    await asyncio.wait_for(asyncio.to_thread(plugin.on_enable), ENABLE_GUARD_S)


async def _disable(plugin: Any) -> None:
    await asyncio.wait_for(asyncio.to_thread(plugin.on_disable), DISABLE_GUARD_S)


async def _assert_accepting(port: int) -> None:
    _reader, writer = await asyncio.wait_for(
        asyncio.open_connection(HOST, port),
        CONNECT_GUARD_S,
    )
    writer.close()
    await writer.wait_closed()


# -- lifecycle ---------------------------------------------------------------


async def test_enable_starts_and_reports_running(
    plugin: Any,
    port: int,
    host_loop: asyncio.AbstractEventLoop,
) -> None:
    await _enable(plugin)
    try:
        assert plugin.server_running is True
        assert plugin.bind_error is None
        assert plugin.host_loop is host_loop
        assert plugin._rm._host_loop is host_loop
        await _assert_accepting(port)
    finally:
        await _disable(plugin)

    assert plugin.server_running is False


async def test_second_instance_reports_bind_error_while_first_serves(
    plugin: Any,
    plugin_mod: Any,
    manifest_dir: Path,
    port: int,
) -> None:
    await _enable(plugin)
    second = _make_plugin(plugin_mod, manifest_dir)
    try:
        await _enable(second)
        assert second.server_running is False
        assert second.bind_error is not None
        assert str(port) in second.bind_error
        second._thread.join(CONNECT_GUARD_S)
        assert not second._thread.is_alive()

        # The first instance keeps serving.
        assert plugin.server_running is True
        await _assert_accepting(port)
    finally:
        await _disable(second)
        await _disable(plugin)


async def test_prebound_port_sets_bind_error_without_raising(
    plugin: Any,
    port: int,
) -> None:
    holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    holder.bind((HOST, port))
    holder.listen(1)
    try:
        # on_enable must return normally: a bind conflict is reported, not
        # raised as a traceback into the host.
        await _enable(plugin)
        assert plugin.server_running is False
        assert plugin.bind_error is not None
        assert str(port) in plugin.bind_error
        plugin._thread.join(CONNECT_GUARD_S)
        assert not plugin._thread.is_alive()
    finally:
        holder.close()
        await _disable(plugin)


async def test_disable_releases_port_and_new_instance_rebinds(
    plugin: Any,
    plugin_mod: Any,
    manifest_dir: Path,
    port: int,
) -> None:
    await _enable(plugin)
    await _disable(plugin)
    assert plugin.server_running is False

    second = _make_plugin(plugin_mod, manifest_dir)
    host_loop = asyncio.get_running_loop()
    rebound = asyncio.Event()
    outcome: dict[str, Any] = {}

    def worker() -> None:
        try:
            second.on_enable()
            with socket.create_connection((HOST, port), timeout=2):
                pass
            outcome["ok"] = True
        except BaseException as exc:  # surface, never swallow
            outcome["error"] = repr(exc)
        finally:
            host_loop.call_soon_threadsafe(rebound.set)

    threading.Thread(target=worker, name="lifecycle-rebind", daemon=True).start()
    try:
        # Deadlock guard: the rebind either happens or the test fails here.
        await asyncio.wait_for(rebound.wait(), CONNECT_GUARD_S)
        assert outcome.get("ok") is True, outcome
        assert second.server_running is True
        assert second.bind_error is None
    finally:
        await _disable(second)


async def test_repeated_enable_disable_cycles(plugin: Any, port: int) -> None:
    for cycle in range(3):
        await _enable(plugin)
        assert plugin.server_running is True, f"cycle {cycle}: not running"
        await _disable(plugin)
        assert plugin.server_running is False, f"cycle {cycle}: still running"
        assert plugin._wait_for_port_release() is True, f"cycle {cycle}: port held"


def test_port_release_probe_reports_a_held_port(plugin: Any, port: int) -> None:
    plugin._host, plugin._port = HOST, port
    holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    holder.bind((HOST, port))
    holder.listen(1)
    try:
        assert plugin._wait_for_port_release() is False
    finally:
        holder.close()
    assert plugin._wait_for_port_release() is True


# -- manifest ----------------------------------------------------------------


async def test_manifest_flag_follows_lifecycle(
    plugin: Any,
    manifest_dir: Path,
    port: int,
) -> None:
    assert _manifest_flag(manifest_dir) is False
    await _enable(plugin)
    assert _manifest_flag(manifest_dir) is True
    await _disable(plugin)
    assert _manifest_flag(manifest_dir) is False
    await _enable(plugin)
    assert _manifest_flag(manifest_dir) is True
    await _disable(plugin)


def test_repository_manifest_autoloads() -> None:
    data = json.loads((harness.PLUGIN_ROOT / "manifest.json").read_text(encoding="utf-8"))
    assert data["enabled"] is True


async def test_plugin_loads_through_the_core_plugin_manager(app_context: Any) -> None:
    """A real ``PluginManager`` load, which is what catches a missing ``super().__init__``.

    ``mwrc.api.subscribe`` appends to ``BasePlugin.subs``; a plugin that skips the
    base initialiser loads fine in unit tests and then dies here. The plugin mirrors
    its runtime state into the checkout's manifest.json, so the bytes are restored.
    """
    import asyncio

    # Internal-integration test: a real loader, which mwrc.api has no seam to build.
    from mwrc.pluginmgr import PluginManager

    manifest_path = harness.PLUGIN_ROOT / "manifest.json"
    original = manifest_path.read_bytes()
    app_context.host_loop = asyncio.get_running_loop()
    app_context.bus.bind_loop(app_context.host_loop)
    app_context.paths = dataclasses.replace(
        app_context.paths, plugin_dir=harness.PLUGIN_ROOT.parent
    )
    manager = PluginManager(app_context)
    app_context.plugins = manager
    try:
        assert manager.load("miniworld-mcp") is True
        plugin = manager.loaded["miniworld-mcp"]
        assert plugin.subs, "the response subscription must be registered"
        assert plugin.host_loop is app_context.host_loop  # type: ignore[attr-defined]
    finally:
        manager.unload("miniworld-mcp")
        manifest_path.write_bytes(original)


# -- cross-loop marshaling ---------------------------------------------------


class FakeGameClient:
    """A websocket stand-in that answers from a foreign thread."""

    def __init__(self, context: Any, reply: Any = "pong") -> None:
        self.context = context
        self.reply = reply
        self.messages: list[dict] = []
        self.send_thread: int | None = None
        self.received = threading.Event()
        self._reply_thread: threading.Thread | None = None

    async def send(self, raw: str) -> None:
        self.send_thread = threading.get_ident()
        # The host sends protocol envelopes; the request payload is ``data``.
        message = json.loads(raw)["data"]
        self.messages.append(message)
        self.received.set()
        if self.reply is None:
            return
        response = {"tag": message["tag"], "success": True, "result": self.reply}
        self._reply_thread = threading.Thread(
            target=self.context.bus.publish,
            args=("miniworld_mcp_response", response),
            name="fake-game-reply",
            daemon=True,
        )
        self._reply_thread.start()

    def join(self) -> None:
        if self._reply_thread is not None:
            self._reply_thread.join(CONNECT_GUARD_S)


async def test_response_from_host_thread_resolves_mcp_future(
    host_context: Any,
) -> None:
    host_loop = await _bind_host_loop(host_context)
    host_thread = threading.get_ident()
    client = FakeGameClient(host_context)
    host_context.active_client = client

    rm = request_manager.RequestManager()
    rm.init(host_loop=host_loop)

    mcp_loop = asyncio.new_event_loop()
    mcp_thread = threading.Thread(target=mcp_loop.run_forever, name="test-mcp-loop", daemon=True)
    mcp_thread.start()

    async def call() -> dict:
        return await rm.send_event("ping", {}, timeout=5)

    try:
        scheduled = asyncio.run_coroutine_threadsafe(call(), mcp_loop)
        result = await asyncio.wait_for(asyncio.wrap_future(scheduled), CONNECT_GUARD_S)
    finally:
        rm.shutdown()
        mcp_loop.call_soon_threadsafe(mcp_loop.stop)
        mcp_thread.join(CONNECT_GUARD_S)
        mcp_loop.close()
        client.join()

    assert result == {"success": True, "result": "pong"}
    assert client.messages and client.messages[0]["mcp_type"] == "ping"
    assert "deadline_ms" in client.messages[0]
    # The send ran on the host loop, not on the MCP loop that asked for it.
    assert client.send_thread == host_thread


async def test_disable_during_inflight_call_resolves_as_disconnected(
    plugin: Any,
    host_context: Any,
    port: int,
) -> None:
    client = FakeGameClient(host_context, reply=None)
    host_context.active_client = client
    await _enable(plugin)

    async def call() -> dict:
        return await plugin._rm.send_event("get_state", {}, timeout=30)

    scheduled = asyncio.run_coroutine_threadsafe(call(), plugin._loop)
    # Wait until the request is actually on the wire before disabling.
    await asyncio.wait_for(asyncio.to_thread(client.received.wait), CONNECT_GUARD_S)

    try:
        await _disable(plugin)
        result = await asyncio.wait_for(asyncio.wrap_future(scheduled), CONNECT_GUARD_S)
    finally:
        if not scheduled.done():
            scheduled.cancel()

    assert result["success"] is False
    assert result["error"]["code"] == "CLIENT_DISCONNECTED"
    assert result["error"]["outcome"] == "unknown"
    assert result["error"]["retryable"] is False


# -- cross-loop marshaling through the plugin ---------------------------------


async def test_plugin_sends_on_the_injected_host_loop(
    plugin: Any,
    host_context: Any,
    port: int,
    host_loop: asyncio.AbstractEventLoop,
) -> None:
    """The MCP thread must marshal each send onto the injected host loop.

    If ``plugin.py`` inferred the loop from the MCP thread instead, the send
    would run on that thread and the host loop would never perform it.
    """
    host_thread = threading.get_ident()
    client = FakeGameClient(host_context)
    host_context.active_client = client
    await _enable(plugin)
    mcp_thread = plugin._thread.ident
    try:
        scheduled = asyncio.run_coroutine_threadsafe(
            plugin._rm.send_event("get_state", {}, timeout=CONNECT_GUARD_S),
            plugin._loop,
        )
        result = await asyncio.wait_for(asyncio.wrap_future(scheduled), CONNECT_GUARD_S)
    finally:
        await _disable(plugin)
        client.join()

    assert plugin.host_loop is host_loop
    assert result == {"success": True, "result": "pong"}
    assert client.send_thread == host_thread
    assert client.send_thread != mcp_thread
