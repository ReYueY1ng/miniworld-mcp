"""Request manager — async event bus bridge between MCP server and game client.

Provides a ``RequestManager`` class that pairs each outbound event with a
unique tag and resolves the matching future when the game client replies.

Every request is bounded twice:

* the outbound payload carries an absolute ``deadline_ms`` (epoch
  milliseconds) so the Lua side can refuse to start work that is already
  late instead of executing it after the caller gave up;
* the wait itself polls ``mwrc.api.client_connected()`` in short slices, so a
  client that disconnects mid-call fails immediately with
  ``CLIENT_DISCONNECTED`` instead of waiting out the full timeout.

A timeout means the request may or may not have been executed by the game, so
the error reports ``outcome="unknown"``.  Mutating tools are never
automatically retryable.

Loop ownership
--------------
The MCP server runs on its own thread/loop while the websocket lives on the
MWRC host loop.  Every host-loop interaction is marshaled explicitly:

* outbound ``send_remote_event`` runs via
  ``asyncio.run_coroutine_threadsafe(..., host_loop)``;
* inbound responses arrive on the host loop and resolve the MCP-side future
  via ``future.get_loop().call_soon_threadsafe(future.set_result, ...)``;
* the game's own structured ``error`` object (code, outcome, retryable) is
  forwarded unchanged, so a retry hint survives the bridge instead of being
  re-derived from the result text.

The host loop is injected by the caller (``init(host_loop=...)``); the
request manager never guesses it from the MCP thread.  Everything else goes
through ``mwrc.api`` — this module imports no other core module.

Each request tag is also published to the calling task via
``current_request_tag()`` so the caller can correlate its own audit record
with the wire request without changing the response envelope.
"""

from __future__ import annotations

import asyncio
import contextvars
import threading
import time
import uuid
from typing import Any, Optional

from loguru import logger
from mwrc.api import (
    ClientNotConnectedError,
    client_connected,
    send_remote_event,
    subscribe,
    unsubscribe,
)

# How often a waiting call checks whether the game client is still connected.
# Short enough to fail fast on disconnect, long enough not to busy-wait.
DISCONNECT_POLL_INTERVAL = 0.25

# Tag of the request last sent from the current task.  A ContextVar keeps
# concurrent tool calls from reading each other's tag.
_request_tag: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "miniworld_request_tag",
    default=None,
)


def _resolve_future(future: asyncio.Future, result: dict) -> None:
    """Set a result unless the waiter already timed out or was cancelled."""
    if not future.done():
        future.set_result(result)


def _cancel_future(future: asyncio.Future) -> None:
    if not future.done():
        future.cancel()


def _error(
    code: str,
    message: str,
    *,
    outcome: str,
    retryable: bool,
) -> dict[str, Any]:
    """Build the additive structured error envelope.

    ``success``/``result`` stay for callers written before the error object;
    ``error`` carries the machine-readable fields.
    """
    return {
        "success": False,
        "result": message,
        "error": {
            "code": code,
            "message": message,
            "outcome": outcome,
            "retryable": retryable,
        },
    }


EMPTY_ARRAY_MARKER = "__mcp_empty_array"
EMPTY_ARRAY_KEYS = frozenset(
    {
        "children",
        "warnings",
        "events",
        "resources",
        "prefabs",
        "refers",
        "checks",
        "errors",
        "items",
        "libs",
        "screens",
        "trees",
        "variables",
        "references",
        "node_types",
        "aliasIds",
        "sources",
        "deleted_paths",
        "entries",
        "_debug_cache_keys",
        "matches",
        "issues",
        "infos",
    }
)


def _normalize_lua_arrays(value: Any) -> Any:
    """Turn Lua's empty-array markers and known list fields into JSON lists."""
    if isinstance(value, dict):
        if len(value) == 1 and value.get(EMPTY_ARRAY_MARKER) is True:
            return []
        normalized = {key: _normalize_lua_arrays(child) for key, child in value.items()}
        node_shape = any(key in normalized for key in ("children", "uuid", "node_uuid"))
        for key, child in list(normalized.items()):
            if (
                isinstance(child, dict)
                and not child
                and (key in EMPTY_ARRAY_KEYS or (key == "components" and node_shape))
            ):
                normalized[key] = []
        return normalized
    if isinstance(value, list):
        return [_normalize_lua_arrays(item) for item in value]
    return value


def strip_none(value: Any) -> Any:
    """Return a copy of ``value`` with every ``None`` removed.

    Unset optional tool parameters must never reach the game as JSON ``null``:
    the Lua side receives ``cjson.null`` for those, which is not ``nil`` and
    makes handlers treat an omitted argument as an explicit value.  Lists are
    rebuilt too so a ``None`` element cannot be encoded as ``null``.
    """
    if isinstance(value, dict):
        return {k: strip_none(v) for k, v in value.items() if v is not None}
    if isinstance(value, (list, tuple)):
        return [strip_none(v) for v in value if v is not None]
    return value


class RequestManager:
    """Manages request/response pairing over the MWRC event bus."""

    def __init__(self) -> None:
        self._pending: dict[str, asyncio.Future] = {}
        self._chunks: dict[str, dict[str, Any]] = {}
        self._subs: list[object] = []
        self._host_loop: Optional[asyncio.AbstractEventLoop] = None
        # ``_pending`` is written from the MCP loop (send_event) and from the
        # host loop (the response callback), so every mutation is guarded by
        # an explicit lock instead of relying on GIL atomicity.
        self._lock = threading.Lock()
        self._closing = threading.Event()

    # -- lifecycle -----------------------------------------------------------

    def init(
        self,
        host_loop: Optional[asyncio.AbstractEventLoop] = None,
    ) -> None:
        """Subscribe to ``miniworld_mcp_response`` and adopt the host loop."""
        self._unsubscribe()
        self._closing.clear()
        if host_loop is not None:
            self.set_host_loop(host_loop)
        self._subs = [
            subscribe("miniworld_mcp_response", self._on_response),
            subscribe("miniworld_mcp_image_chunk", self._on_image_chunk),
        ]
        logger.debug("RequestManager: subscribed to event bus")

    def _unsubscribe(self) -> None:
        subs, self._subs = self._subs, []
        for sub in subs:
            unsubscribe(sub)

    def set_host_loop(self, host_loop: asyncio.AbstractEventLoop) -> None:
        """Set the loop that owns the websocket (never inferred from ours)."""
        self._host_loop = host_loop

    def current_request_tag(self) -> Optional[str]:
        """Tag of the last request ``send_event`` sent from the calling task.

        ``None`` before the first request in this task, and after a request
        that failed before it could be tagged (for example, no client bound).
        """
        return _request_tag.get()

    def shutdown(self) -> None:
        """Unsubscribe and cancel every pending future.

        Safe from any thread: each future is cancelled on the loop that owns
        it, so a shutdown from the host thread can never touch an MCP-loop
        future directly.
        """
        self._closing.set()
        self._unsubscribe()
        with self._lock:
            pending = list(self._pending.values())
            self._pending.clear()
            self._chunks.clear()
        for fut in pending:
            if fut.done():
                continue
            loop = fut.get_loop()
            try:
                if loop.is_running():
                    loop.call_soon_threadsafe(_cancel_future, fut)
                else:
                    fut.cancel()
            except RuntimeError:  # loop already closed
                fut.cancel()
        logger.debug("RequestManager: shut down")

    # -- core ----------------------------------------------------------------

    async def send_event(
        self,
        event_type: str,
        data: Optional[dict] = None,
        timeout: float = 30.0,
        *,
        mutating: bool = True,
    ) -> dict:
        """Send an event to the game client and wait for the response.

        ``mutating`` marks calls whose retry could duplicate a write; those
        are reported as ``retryable=False`` when the outcome is unknown.
        """
        _request_tag.set(None)
        if self._closing.is_set():
            return _error(
                "CLIENT_DISCONNECTED",
                "RequestManager is shutting down",
                outcome="not_started",
                retryable=True,
            )
        if not client_connected():
            return _error(
                "CLIENT_DISCONNECTED",
                "No game client connected",
                outcome="not_started",
                retryable=True,
            )

        tag = uuid.uuid4().hex
        _request_tag.set(tag)
        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()
        with self._lock:
            self._pending[tag] = future

        deadline_ms = int(time.time() * 1000) + int(timeout * 1000)
        payload = strip_none(
            {
                "mcp_type": event_type,
                "data": data,
                "tag": tag,
                "deadline_ms": deadline_ms,
            },
        )

        try:
            await self._send_on_host_loop("miniworld_mcp_request", payload)
        except ClientNotConnectedError as exc:
            with self._lock:
                self._pending.pop(tag, None)
                self._chunks.pop(tag, None)
            future.cancel()
            logger.warning("RequestManager: client left before {} was sent", event_type)
            return _error(
                "CLIENT_DISCONNECTED",
                f"Client disconnected before {event_type} was sent: {exc}",
                outcome="not_started",
                retryable=True,
            )
        except Exception as exc:
            with self._lock:
                self._pending.pop(tag, None)
                self._chunks.pop(tag, None)
            future.cancel()
            logger.error("RequestManager: send failed for {}: {}", event_type, exc)
            return _error(
                "UPSTREAM_ERROR",
                f"Send failed: {exc}",
                outcome="not_started",
                retryable=False,
            )

        deadline = loop.time() + timeout
        try:
            while True:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    raise asyncio.TimeoutError
                try:
                    result = await asyncio.wait_for(
                        asyncio.shield(future),
                        min(DISCONNECT_POLL_INTERVAL, remaining),
                    )
                except asyncio.TimeoutError:
                    if not client_connected():
                        with self._lock:
                            self._pending.pop(tag, None)
                            self._chunks.pop(tag, None)
                        future.cancel()
                        logger.warning(
                            "RequestManager: client disconnected during {}",
                            event_type,
                        )
                        return _error(
                            "CLIENT_DISCONNECTED",
                            f"Game client disconnected while waiting for {event_type}",
                            outcome="unknown",
                            retryable=not mutating,
                        )
                    continue
                logger.debug("RequestManager: {} responded in time", event_type)
                return result
        except asyncio.CancelledError:
            with self._lock:
                self._pending.pop(tag, None)
                self._chunks.pop(tag, None)
            if not future.done():
                future.cancel()
            if not self._closing.is_set():
                raise
            # The plugin is going down: report it instead of surfacing a
            # cancellation to an MCP client that can still read the error.
            logger.warning("RequestManager: shut down during {}", event_type)
            return _error(
                "CLIENT_DISCONNECTED",
                f"RequestManager shut down while waiting for {event_type}",
                outcome="unknown",
                retryable=False,
            )
        except asyncio.TimeoutError:
            with self._lock:
                self._pending.pop(tag, None)
                self._chunks.pop(tag, None)
            future.cancel()
            message = (
                f"Request timed out after {timeout}s ({event_type}); the game may still complete it"
            )
            logger.warning("RequestManager: {} timed out after {}s", event_type, timeout)
            return _error(
                "TIMEOUT",
                message,
                outcome="unknown",
                retryable=not mutating,
            )

    # -- internal ------------------------------------------------------------

    async def _send_on_host_loop(self, event_type: str, payload: dict) -> None:
        """Send on the loop that owns the websocket, from the MCP loop."""
        host_loop = self._host_loop
        if host_loop is None or not host_loop.is_running():
            # Same-loop callers (unit tests).
            await send_remote_event(event_type, payload)
            return
        scheduled = asyncio.run_coroutine_threadsafe(
            send_remote_event(event_type, payload),
            host_loop,
        )
        await asyncio.wrap_future(scheduled)

    def _on_image_chunk(self, data: dict) -> None:
        tag = data.get("tag")
        index = data.get("index")
        total = data.get("total")
        chunk = data.get("data")
        if (
            not isinstance(tag, str)
            or not isinstance(index, int)
            or isinstance(index, bool)
            or not isinstance(total, int)
            or isinstance(total, bool)
            or not isinstance(chunk, str)
            or total < 1
            or index < 1
            or index > total
        ):
            return
        with self._lock:
            if tag not in self._pending:
                return
            state = self._chunks.get(tag)
            if not isinstance(state, dict) or state.get("total") != total:
                state = {"total": total, "parts": {}}
                self._chunks[tag] = state
            state["parts"][index] = chunk

    def _assemble_chunks(self, result: dict[str, Any], chunks: Any) -> dict[str, Any]:
        total = result.get("image_chunks")
        if not isinstance(total, int) or isinstance(total, bool) or total < 1:
            return result
        parts = chunks.get("parts") if isinstance(chunks, dict) else None
        if (
            not isinstance(chunks, dict)
            or chunks.get("total") != total
            or not isinstance(parts, dict)
            or len(parts) != total
            or any(index not in parts for index in range(1, total + 1))
        ):
            merged = dict(result)
            merged["inline_error"] = (
                "image transfer incomplete: missing chunks from the game client"
            )
            return merged
        merged = dict(result)
        merged["image_base64"] = "".join(str(parts[index]) for index in range(1, total + 1))
        merged.pop("image_chunks", None)
        return merged

    def _on_response(self, data: dict) -> None:
        """Resolve the matching MCP-side future on its own loop."""
        tag = data.get("tag")
        if tag is None:
            return
        with self._lock:
            future = self._pending.pop(tag, None)
            chunks = self._chunks.pop(tag, None)
        if future is None or future.done():
            return
        success = data.get("success", False)
        result = data.get("result")
        if isinstance(result, dict):
            result = self._assemble_chunks(result, chunks)
        result = _normalize_lua_arrays(result)
        payload = {"success": success, "result": result}
        error = data.get("error")
        if isinstance(error, dict):
            forwarded = dict(error)
            forwarded.setdefault("upstream_code", forwarded.get("code"))
            forwarded.setdefault("upstream_message", forwarded.get("message"))
            payload["error"] = forwarded
        loop = future.get_loop()
        try:
            if loop.is_closed():
                return
            loop.call_soon_threadsafe(_resolve_future, future, payload)
        except RuntimeError:  # loop closed between the check and the call
            return
