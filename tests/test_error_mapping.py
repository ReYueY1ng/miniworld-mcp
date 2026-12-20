"""Failure envelopes must carry a coded ``error`` without pretending the server crashed.

Business failures (``CONFIRM_REQUIRED``, ``NOT_FOUND``, ``INVALID_PARAMS`` ...)
are normal tool results with ``success=false``; transport failures (timeout,
disconnect, internal error) are ``ToolResult(is_error=True)``.  Every failure
carries the additive ``error`` object with the closed code set.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import harness
import pytest
from fastmcp import Client, FastMCP
from fastmcp.tools import ToolResult

import handler_factory
import request_manager
from handler_factory import build_error

ROOT = harness.PLUGIN_ROOT
CLIENT_LUA = ROOT / "client.lua"
TOOL_DEFS_PATH = ROOT / "tool_defs.py"
DEADLOCK_GUARD_S = 5.0


def _load_module(name: str, filename: str) -> Any:
    path = ROOT / filename
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None, f"missing {path}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def td_mod() -> Any:
    return _load_module("tool_defs_error_mapping", "tool_defs.py")


@pytest.fixture(scope="module")
def server_mod() -> Any:
    return _load_module("plugin_error_mapping", "plugin.py")


def _tool(td_mod: Any, name: str) -> Any:
    return next(td for td in td_mod.TOOL_DEFS if td.name == name)


class _FakeRM:
    def __init__(self, result: dict[str, Any] | None = None, exc: Exception | None = None) -> None:
        self.result = result if result is not None else {"success": True, "result": "ok"}
        self.exc = exc
        self.calls: list[dict[str, Any]] = []

    async def send_event(
        self,
        event: str,
        data: Any = None,
        timeout: float = 30.0,  # noqa: ASYNC109 - mirrors RequestManager.send_event
        **_: Any,
    ) -> Any:
        self.calls.append({"event": event, "data": data, "timeout": timeout})
        if self.exc is not None:
            raise self.exc
        return self.result


def _handler(td_mod: Any, td: Any, rm: Any) -> Any:
    return handler_factory.make_handler(td, rm, td_mod._UNSET, td_mod.ScriptSourceType)


async def test_failure_is_a_tool_result_with_text_and_structured_error(td_mod: Any) -> None:
    rm = _FakeRM(
        {
            "success": False,
            "result": "CONFIRM_REQUIRED: delete_prefab requires confirm=true",
        },
    )
    handler = _handler(td_mod, _tool(td_mod, "delete_prefab"), rm)

    result = await asyncio.wait_for(handler(uuid="p1", confirm=True), DEADLOCK_GUARD_S)

    assert isinstance(result, ToolResult)
    assert result.is_error is False
    structured = result.structured_content
    assert structured is not None
    assert structured["success"] is False
    assert structured["result"] == "CONFIRM_REQUIRED: delete_prefab requires confirm=true"
    error = structured["error"]
    assert set(error) == {
        "code",
        "message",
        "outcome",
        "retryable",
        "upstream_code",
        "upstream_message",
    }
    assert error["code"] == "CONFIRM_REQUIRED"
    assert error["upstream_code"] == "CONFIRM_REQUIRED"
    assert error["message"] == "delete_prefab requires confirm=true"
    # Text content keeps the game's message instead of becoming a bare "error".
    assert result.content[0].text.startswith("CONFIRM_REQUIRED: delete_prefab")


async def test_success_is_not_marked_as_an_error(td_mod: Any) -> None:
    rm = _FakeRM({"success": True, "result": {"pong": True}})
    handler = _handler(td_mod, _tool(td_mod, "ping"), rm)

    result = await asyncio.wait_for(handler(), DEADLOCK_GUARD_S)

    assert result == {"success": True, "result": {"pong": True}}


async def test_timeout_reaches_the_client_as_is_error_timeout(
    monkeypatch: pytest.MonkeyPatch,
    td_mod: Any,
    server_mod: Any,
    app_context: Any,
) -> None:
    """Acceptance: a failure yields ``isError=true`` with ``error.code=TIMEOUT``."""
    app_context.active_client = object()

    async def never_answers(event_type: str, payload: dict) -> None:
        return None

    monkeypatch.setattr(request_manager, "send_remote_event", never_answers)
    rm = request_manager.RequestManager()
    rm.init()

    td = replace(_tool(td_mod, "get_state"), timeout=0.05)
    mcp = FastMCP("error-mapping-timeout")
    server_mod._register_tools(
        mcp,
        [td],
        handler_factory.make_handler,
        rm,
        td_mod._UNSET,
        td_mod.ScriptSourceType,
    )

    async with Client(mcp) as client:
        call = await asyncio.wait_for(
            client.call_tool("get_state", {}, raise_on_error=False),
            DEADLOCK_GUARD_S,
        )

    assert call.is_error is True
    assert call.structured_content is not None
    error = call.structured_content["error"]
    assert error["code"] == "TIMEOUT"
    assert error["outcome"] == "unknown"
    # get_state is read-only, so a retry cannot duplicate a write.
    assert error["retryable"] is True


async def test_success_reaches_the_client_without_is_error(
    td_mod: Any,
    server_mod: Any,
    app_context: Any,
) -> None:
    app_context.active_client = object()

    rm = request_manager.RequestManager()
    rm.init()

    async def answers(event_type: str, payload: dict) -> None:
        asyncio.get_running_loop().call_soon(
            rm._on_response,
            {"tag": payload["tag"], "success": True, "result": {"pong": True}},
        )

    import request_manager as rm_module

    original = rm_module.send_remote_event
    rm_module.send_remote_event = answers
    try:
        td = _tool(td_mod, "ping")
        mcp = FastMCP("error-mapping-success")
        server_mod._register_tools(
            mcp,
            [td],
            handler_factory.make_handler,
            rm,
            td_mod._UNSET,
            td_mod.ScriptSourceType,
        )
        async with Client(mcp) as client:
            call = await asyncio.wait_for(client.call_tool("ping", {}), DEADLOCK_GUARD_S)
    finally:
        rm_module.send_remote_event = original

    assert call.is_error is False
    assert call.data["success"] is True
    assert call.data["result"]["pong"] is True


def test_error_contract_matches_the_python_constants() -> None:
    data = json.loads(
        (Path(harness.PLUGIN_ROOT) / "contract" / "error_codes.json").read_text(encoding="utf-8")
    )
    assert frozenset(data["codes"]) == handler_factory.ERROR_CODES
    assert data["default"] == handler_factory.DEFAULT_ERROR_CODE
    assert frozenset(data["transport"]) == handler_factory.TRANSPORT_ERROR_CODES
    assert handler_factory.DEFAULT_ERROR_CODE in handler_factory.ERROR_CODES
    assert handler_factory.TRANSPORT_ERROR_CODES <= handler_factory.ERROR_CODES
    assert {
        "INVALID_PARAMS",
        "UNKNOWN_TOOL",
        "TOOL_UNAVAILABLE",
        "SESSION_UNAVAILABLE",
        "CLIENT_DISCONNECTED",
        "TIMEOUT",
        "CONFIRM_REQUIRED",
        "NOT_FOUND",
        "STALE_REF",
        "NOT_SUPPORTED",
        "XPCALL_FAILED",
        "REVISION_MISMATCH",
        "VALIDATION_FAILED",
        "EXEC_FAILED",
        "UPSTREAM_ERROR",
        "INTERNAL_ERROR",
        "RAW_LOADER_MISSING",
    } == handler_factory.ERROR_CODES


@pytest.mark.parametrize(
    ("result", "code", "upstream_code"),
    [
        ("unknown tool: nope", "UNKNOWN_TOOL", None),
        ("CONFIRM_REQUIRED: confirm first", "CONFIRM_REQUIRED", "CONFIRM_REQUIRED"),
        ("NOT_FOUND: prefab is gone", "NOT_FOUND", "NOT_FOUND"),
        ("INVALID_PARAMS: owid is required", "INVALID_PARAMS", "INVALID_PARAMS"),
        ("TOOL_UNAVAILABLE: module missing", "TOOL_UNAVAILABLE", "TOOL_UNAVAILABLE"),
        ("SOMETHING_NEW: upstream exploded", "UPSTREAM_ERROR", "SOMETHING_NEW"),
        ("plain failure without a code", "EXEC_FAILED", None),
    ],
)
def test_untrusted_upstream_messages_map_into_the_closed_set(
    result: str,
    code: str,
    upstream_code: str | None,
) -> None:
    error = build_error({"success": False, "result": result})

    assert error["code"] in handler_factory.ERROR_CODES
    assert error["code"] == code
    assert error["upstream_code"] == upstream_code
    assert error["outcome"] == "failed"
    assert error["retryable"] is False


def test_fgui_business_codes_stay_business_results() -> None:
    for code in ("STALE_REF", "NOT_SUPPORTED", "XPCALL_FAILED"):
        envelope = {
            "success": False,
            "result": f"{code}: example",
            "error": {
                "code": code,
                "message": "example",
                "outcome": "failed",
                "retryable": False,
            },
        }
        error = build_error(envelope)
        assert error["code"] == code
        result, _ = handler_factory._failure_result(envelope)
        assert result.is_error is False
        assert result.structured_content is not None
        assert result.structured_content["error"]["code"] == code


def test_transport_error_keeps_outcome_and_gains_upstream_fields() -> None:
    error = build_error(
        {
            "success": False,
            "result": "Request timed out",
            "error": {
                "code": "TIMEOUT",
                "message": "Request timed out",
                "outcome": "unknown",
                "retryable": False,
            },
        },
    )

    assert error["code"] == "TIMEOUT"
    assert error["outcome"] == "unknown"
    assert error["retryable"] is False
    assert error["upstream_code"] is None
    assert error["upstream_message"] is None


# -- Lua-produced codes ------------------------------------------------------


@pytest.fixture
def lua_bundle(lua_runtime: Any, fake_engine: Any) -> Any:
    fake_engine.install(lua_runtime.globals())
    lua_runtime.execute(
        "ScenePrefabMgr.PlugMapDefaultLib = function(self, owid) return true end",
    )
    return lua_runtime.execute(CLIENT_LUA.read_text(encoding="utf-8"), name="client.lua")


def _request(lua: Any, bundle: Any, tool: str, data: dict[str, Any]) -> Any:
    payload = lua.table_from({"mcp_type": tool, "data": lua.table_from(data)})
    return bundle.OnRequest(bundle, payload)


def _field(value: Any, key: str) -> Any:
    return value[key] if hasattr(value, "__getitem__") else getattr(value, key)


def _lua_error(lua: Any, bundle: Any, tool: str, data: dict[str, Any]) -> Any:
    result = _request(lua, bundle, tool, data)
    assert _field(result, "success") is False
    return _field(result, "error")


def test_delete_prefab_without_confirm_is_coded_confirm_required(
    lua_runtime: Any,
    lua_bundle: Any,
) -> None:
    """Acceptance: the Lua handler itself supplies CONFIRM_REQUIRED."""
    error = _lua_error(lua_runtime, lua_bundle, "delete_prefab", {})
    assert _field(error, "code") == "CONFIRM_REQUIRED"

    result = _request(lua_runtime, lua_bundle, "delete_prefab", {})
    text = _field(result, "result")
    assert text == "CONFIRM_REQUIRED: delete_prefab requires confirm=true"

    # The response bridge forwards only success/result; Python still recovers
    # the code from the prefixed text.
    mapped = build_error({"success": False, "result": text})
    assert mapped["code"] == "CONFIRM_REQUIRED"
    assert mapped["upstream_message"] == text


def test_bad_lua_arguments_are_coded_invalid_params(
    lua_runtime: Any,
    lua_bundle: Any,
) -> None:
    error = _lua_error(lua_runtime, lua_bundle, "add_node", {})
    assert _field(error, "code") == "INVALID_PARAMS"


def test_remove_node_without_confirm_is_coded_confirm_required(
    lua_runtime: Any,
    lua_bundle: Any,
) -> None:
    error = _lua_error(lua_runtime, lua_bundle, "remove_node", {})
    assert _field(error, "code") == "CONFIRM_REQUIRED"


def test_unknown_lua_tool_is_inferred_as_unknown_tool(
    lua_runtime: Any,
    lua_bundle: Any,
) -> None:
    result = _request(lua_runtime, lua_bundle, "definitely_not_a_tool", {})
    assert _field(result, "success") is False

    mapped = build_error({"success": False, "result": _field(result, "result")})
    assert mapped["code"] == "UNKNOWN_TOOL"
