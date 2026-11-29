"""Transport bounds: per-tool timeouts, wire deadlines and disconnect handling.

Plan unit 6.  Nothing here sleeps: the slow-call assertions end on the
timeout itself, and the disconnect assertion is released by an
``asyncio.Event`` that flips the context's ``active_client``.  Every
await has a bounded ``wait_for`` guard so a regression fails instead of
hanging the suite.
"""

from __future__ import annotations

import asyncio
import importlib.util
import time
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import harness
import pytest

import request_manager
from handler_factory import make_handler

ROOT = harness.PLUGIN_ROOT
CLIENT_LUA = ROOT / "client.lua"
TOOL_DEFS_PATH = ROOT / "tool_defs.py"

# A regression guard, not a timing assertion: healthy local calls finish in
# milliseconds; this only proves the call did not wait out the 30 s timeout.
DEADLOCK_GUARD_S = 5.0


def _load_tool_defs() -> Any:
    spec = importlib.util.spec_from_file_location("tool_defs_transport", TOOL_DEFS_PATH)
    assert spec is not None and spec.loader is not None, f"missing {TOOL_DEFS_PATH}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def td_mod() -> Any:
    return _load_tool_defs()


def _tool(td_mod: Any, name: str) -> Any:
    return next(td for td in td_mod.TOOL_DEFS if td.name == name)


@pytest.fixture
def rm_with_context(app_context: Any) -> tuple[request_manager.RequestManager, Any]:
    """The real ``AppContext`` with a truthy ``active_client`` stand-in."""
    app_context.active_client = object()
    rm = request_manager.RequestManager()
    rm.init()
    return rm, app_context


def _reply_when_sent(rm: request_manager.RequestManager, payload: dict, result: Any) -> None:
    """Schedule the game's response for the next loop turn (no sleep)."""
    asyncio.get_running_loop().call_soon(
        rm._on_response,
        {"tag": payload["tag"], "success": True, "result": result},
    )


# -- timeout classes ---------------------------------------------------------


def test_save_and_accept_carry_their_honest_timeouts(td_mod: Any) -> None:
    assert _tool(td_mod, "save_prefab").timeout == 60
    assert _tool(td_mod, "accept_prefab").timeout == 120


def test_every_timeout_is_one_of_the_four_classes(td_mod: Any) -> None:
    classes = {10, 30, 60, 120}
    offenders = [(td.name, td.timeout) for td in td_mod.TOOL_DEFS if td.timeout not in classes]
    assert not offenders, f"timeouts outside 10/30/60/120: {offenders}"


# -- wire payload ------------------------------------------------------------


async def test_wire_payload_carries_absolute_deadline(
    monkeypatch: pytest.MonkeyPatch,
    rm_with_context: tuple[request_manager.RequestManager, Any],
) -> None:
    rm, _context = rm_with_context
    sent: list[dict] = []

    async def fake_send(event_type: str, payload: dict) -> None:
        sent.append(payload)
        _reply_when_sent(rm, payload, "pong")

    monkeypatch.setattr(request_manager, "send_remote_event", fake_send)
    before_ms = int(time.time() * 1000)

    result = await asyncio.wait_for(
        rm.send_event("ping", {}, timeout=10),
        DEADLOCK_GUARD_S,
    )

    assert result == {"success": True, "result": "pong"}
    payload = sent[0]
    assert payload["mcp_type"] == "ping"
    assert len(payload["tag"]) == 32
    offset = payload["deadline_ms"] - before_ms
    assert 9_000 <= offset <= 12_000, f"deadline offset {offset} ms is not 10 s from now"


# -- timeouts ----------------------------------------------------------------


async def test_slow_tool_returns_timeout_unknown_outcome(
    monkeypatch: pytest.MonkeyPatch,
    rm_with_context: tuple[request_manager.RequestManager, Any],
    td_mod: Any,
) -> None:
    rm, _context = rm_with_context
    sent: list[dict] = []

    async def never_answers(event_type: str, payload: dict) -> None:
        sent.append(payload)

    monkeypatch.setattr(request_manager, "send_remote_event", never_answers)
    td = replace(_tool(td_mod, "get_state"), timeout=0.2)
    handler = make_handler(td, rm, td_mod._UNSET, td_mod.ScriptSourceType)

    result = await asyncio.wait_for(handler(), DEADLOCK_GUARD_S)

    assert len(sent) == 1, "the request must reach the wire before timing out"
    # Failed calls now come back as ToolResult(is_error=True); the structured
    # content keeps the additive error envelope.
    structured = result.structured_content if hasattr(result, "structured_content") else result
    assert structured["success"] is False
    assert structured["error"]["code"] == "TIMEOUT"
    assert structured["error"]["outcome"] == "unknown"
    # get_state is read-only, so a retry cannot duplicate a write.
    assert structured["error"]["retryable"] is True


async def test_mutating_timeout_is_not_retryable(
    monkeypatch: pytest.MonkeyPatch,
    rm_with_context: tuple[request_manager.RequestManager, Any],
) -> None:
    rm, _context = rm_with_context

    async def never_answers(event_type: str, payload: dict) -> None:
        return None

    monkeypatch.setattr(request_manager, "send_remote_event", never_answers)

    result = await asyncio.wait_for(
        rm.send_event("save_prefab", {"uuid": "p1"}, timeout=0.2, mutating=True),
        DEADLOCK_GUARD_S,
    )

    assert result["error"]["code"] == "TIMEOUT"
    assert result["error"]["outcome"] == "unknown"
    assert result["error"]["retryable"] is False


# -- disconnect --------------------------------------------------------------


async def test_disconnect_mid_call_aborts_before_timeout(
    monkeypatch: pytest.MonkeyPatch,
    rm_with_context: tuple[request_manager.RequestManager, Any],
) -> None:
    rm, context = rm_with_context
    sent = asyncio.Event()
    disconnected = asyncio.Event()

    async def never_answers(event_type: str, payload: dict) -> None:
        sent.set()

    monkeypatch.setattr(request_manager, "send_remote_event", never_answers)

    task = asyncio.create_task(
        rm.send_event("set_property", {"value": 1}, timeout=30, mutating=True),
    )
    try:
        await asyncio.wait_for(sent.wait(), DEADLOCK_GUARD_S)
        # The event is the disconnect signal: no sleep, no 30 s wait.
        context.active_client = None
        disconnected.set()
        await asyncio.wait_for(disconnected.wait(), DEADLOCK_GUARD_S)

        result = await asyncio.wait_for(task, DEADLOCK_GUARD_S)
    finally:
        if not task.done():
            task.cancel()

    assert result["success"] is False
    assert result["error"]["code"] == "CLIENT_DISCONNECTED"
    assert result["error"]["outcome"] == "unknown"
    assert result["error"]["retryable"] is False


async def test_no_client_before_send_reports_not_started(
    rm_with_context: tuple[request_manager.RequestManager, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rm, context = rm_with_context
    context.active_client = None
    sent: list[dict] = []

    async def should_not_send(event_type: str, payload: dict) -> None:
        sent.append(payload)

    monkeypatch.setattr(request_manager, "send_remote_event", should_not_send)

    result = await asyncio.wait_for(
        rm.send_event("get_state", {}, timeout=10),
        DEADLOCK_GUARD_S,
    )

    assert sent == []
    assert result["error"]["code"] == "CLIENT_DISCONNECTED"
    assert result["error"]["outcome"] == "not_started"


# -- Lua pre-dispatch deadline ----------------------------------------------


@pytest.fixture
def client(lua_runtime: Any, fake_engine: Any) -> SimpleNamespace:
    """The real built bundle, executed the way MWRC loads it."""
    fake_engine.install(lua_runtime.globals())
    mw = lua_runtime.execute(CLIENT_LUA.read_text(encoding="utf-8"), name="client.lua")
    return SimpleNamespace(lua=lua_runtime, mw=mw)


def _probe(client: SimpleNamespace) -> list[Any]:
    calls: list[Any] = []

    def handler(args: Any) -> dict:
        calls.append(args)
        return {"success": True, "result": "ran"}

    client.mw.register("deadline_probe", handler)
    return calls


def _field(result: Any, key: str) -> Any:
    """Read a field from either a Lua table or a Python dict."""
    if isinstance(result, dict):
        return result[key]
    return getattr(result, key)


def _request(client: SimpleNamespace, deadline: Any) -> Any:
    data: dict[str, Any] = {
        "mcp_type": "deadline_probe",
        "data": client.lua.table_from({"value": 1}),
    }
    if deadline is not None:
        data["deadline_ms"] = deadline
    return client.lua.table_from(data)


def test_lua_refuses_an_expired_deadline_before_dispatch(client: SimpleNamespace) -> None:
    calls = _probe(client)
    expired_ms = int(time.time() * 1000) - 1_000

    result = client.mw.OnRequest(client.mw, _request(client, expired_ms))

    assert calls == [], "an expired request must never start work in the game"
    assert _field(result, "success") is False
    assert _field(result, "result").startswith("TIMEOUT")
    assert _field(_field(result, "error"), "code") == "TIMEOUT"
    assert _field(_field(result, "error"), "outcome") == "not_started"


@pytest.mark.parametrize(
    "deadline",
    [None, "not-a-number", float("nan"), int(time.time() * 1000) + 60_000],
    ids=["missing", "non-numeric", "nan", "future"],
)
def test_lua_ignores_absent_or_malformed_deadline(
    client: SimpleNamespace,
    deadline: Any,
) -> None:
    """Documented path: only a finite, numeric, past deadline aborts."""
    calls = _probe(client)

    request = _request(client, deadline)
    result = client.mw.OnRequest(client.mw, request)

    assert len(calls) == 1, f"deadline={deadline!r} must not block dispatch"
    assert _field(result, "success") is True


def test_expired_deadline_is_checked_before_tool_resolution(
    client: SimpleNamespace,
) -> None:
    """A late request must report TIMEOUT, not start resolving an unknown tool."""
    _probe(client)
    expired_ms = int(time.time() * 1000) - 1_000
    request = client.lua.table_from(
        {
            "mcp_type": "not_a_registered_tool",
            "data": client.lua.table_from({}),
            "deadline_ms": expired_ms,
        }
    )

    result = client.mw.OnRequest(client.mw, request)

    assert _field(result, "success") is False
    assert _field(result, "result").startswith("TIMEOUT")
    assert _field(_field(result, "error"), "code") == "TIMEOUT"
    assert _field(_field(result, "error"), "outcome") == "not_started"
