"""End-to-end MCP protocol check over FastMCP's in-memory transport.

Plan unit 6 acceptance (e): a real client must complete ``initialize``, see
``tools/list`` and get a dispatched ``tools/call`` back, while the request
manager still sends the game the same bounded envelope (including
``deadline_ms``) used on the wire.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import harness
import pytest
from fastmcp import Client, FastMCP

import request_manager
from handler_factory import make_handler

ROOT = harness.PLUGIN_ROOT
TOOL_DEFS_PATH = ROOT / "tool_defs.py"
DEADLOCK_GUARD_S = 10.0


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
    return _load_module("tool_defs_e2e", "tool_defs.py")


@pytest.fixture(scope="module")
def server_mod() -> Any:
    return _load_module("plugin_under_test", "plugin.py")


def _tool(td_mod: Any, name: str) -> Any:
    return next(td for td in td_mod.TOOL_DEFS if td.name == name)


def _rm(app_context: Any) -> request_manager.RequestManager:
    app_context.active_client = object()
    rm = request_manager.RequestManager()
    rm.init()
    return rm


def _write_evidence(payload: dict[str, Any]) -> None:
    target = os.environ.get("MWRC_EVIDENCE_PAYLOAD")
    if not target:
        return
    Path(target).write_text(json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n")


async def test_initialize_tools_list_and_dispatched_call(
    monkeypatch: pytest.MonkeyPatch,
    td_mod: Any,
    server_mod: Any,
    app_context: Any,
) -> None:
    mcp = FastMCP("miniworld-mcp-e2e")
    rm = _rm(app_context)
    sent: list[dict] = []

    async def respond(event_type: str, payload: dict) -> None:
        sent.append(dict(payload))
        reply = {"success": True, "result": {"pong": True, "os_time": 123}}
        asyncio.get_running_loop().call_soon(
            rm._on_response,
            {"tag": payload["tag"], **reply},
        )

    monkeypatch.setattr(request_manager, "send_remote_event", respond)
    server_mod._register_tools(
        mcp,
        td_mod.TOOL_DEFS,
        make_handler,
        rm,
        td_mod._UNSET,
        td_mod.ScriptSourceType,
    )

    # FastMCP's own per-tool timeout is the tool deadline plus 10 s.
    registered = {tool.name: tool for tool in await mcp._list_tools()}
    assert registered["save_prefab"].timeout == 70.0
    assert registered["accept_prefab"].timeout == 130.0

    async with Client(mcp) as client:
        init = client.initialize_result
        tools = await client.list_tools()
        call = await asyncio.wait_for(client.call_tool("ping", {}), DEADLOCK_GUARD_S)

    assert init is not None
    names = {tool.name for tool in tools}
    assert len(names) == len(td_mod.TOOL_DEFS)
    assert {"ping", "save_prefab", "accept_prefab"} <= names

    assert len(sent) == 1, "exactly one game request per tools/call"
    request = sent[0]
    assert request["mcp_type"] == "ping"
    assert "deadline_ms" in request

    assert call.is_error is False
    assert call.data["success"] is True
    assert call.data["result"]["pong"] is True

    _write_evidence(
        {
            "initialize": init.model_dump(mode="json"),
            "tools_list": {
                "count": len(names),
                "names": sorted(names),
            },
            "tools_call": {
                "request": request,
                "response": call.data,
                "is_error": call.is_error,
            },
        },
    )


async def test_timeout_is_surfaced_as_an_outcome_not_a_success(
    monkeypatch: pytest.MonkeyPatch,
    td_mod: Any,
    server_mod: Any,
    app_context: Any,
) -> None:
    mcp = FastMCP("miniworld-mcp-timeout-e2e")
    rm = _rm(app_context)

    async def never_answers(event_type: str, payload: dict) -> None:
        return None

    monkeypatch.setattr(request_manager, "send_remote_event", never_answers)
    td = replace(_tool(td_mod, "get_state"), timeout=0.2)
    server_mod._register_tools(
        mcp,
        [td],
        make_handler,
        rm,
        td_mod._UNSET,
        td_mod.ScriptSourceType,
    )

    async with Client(mcp) as client:
        call = await asyncio.wait_for(
            client.call_tool("get_state", {}, raise_on_error=False),
            DEADLOCK_GUARD_S,
        )

    # Plan unit 4: a timed-out call is an MCP error, never a success.
    assert call.is_error is True
    assert call.structured_content is not None
    assert call.structured_content["success"] is False
    assert call.structured_content["error"]["code"] == "TIMEOUT"
    assert call.structured_content["error"]["outcome"] == "unknown"
