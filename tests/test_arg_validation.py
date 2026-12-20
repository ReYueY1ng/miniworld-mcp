"""Pre-dispatch validation, error passthrough and the discovery surface.

Every assertion here names a failure an agent would otherwise hit after a full
round trip to the game: a refused call must not reach the wire, a binding
failure must carry the same six-key ``error`` object as any other failure, and
the game's own retry hint must survive the bridge.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from typing import Any

import harness
import pytest
from fastmcp import Client, FastMCP

import handler_factory
import request_manager

ROOT = harness.PLUGIN_ROOT
ERROR_KEYS = {
    "code",
    "message",
    "outcome",
    "retryable",
    "upstream_code",
    "upstream_message",
}


def _load_module(name: str, filename: str) -> Any:
    path = ROOT / filename
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def td_mod() -> Any:
    return _load_module("tool_defs_arg_validation", "tool_defs.py")


@pytest.fixture(scope="module")
def srv_mod() -> Any:
    return _load_module("plugin_arg_validation", "plugin.py")


class _FrameRM:
    def __init__(self, result: dict[str, Any] | None = None) -> None:
        self.frames: list[dict[str, Any]] = []
        self.result = result if result is not None else {"success": True, "result": {"ok": True}}

    async def send_event(
        self,
        event: str,
        data: Any = None,
        timeout: float = 30.0,  # noqa: ASYNC109 - mirrors RequestManager.send_event
        **_: Any,
    ) -> Any:
        self.frames.append({"event": event, "data": data})
        return self.result

    def current_request_tag(self) -> None:
        return None


def _bridged(td_mod: Any, name: str) -> Any:
    return next(td for td in td_mod.BRIDGED_TOOL_DEFS if td.name == name)


async def _call(handler: Any, **kwargs: Any) -> Any:
    return await asyncio.wait_for(handler(**kwargs), 10.0)


def test_schema_validator_reports_the_same_wording_as_the_game(td_mod: Any) -> None:
    schema = _bridged(td_mod, "open_prefab").parameters

    missing = handler_factory.validate_arguments(schema, {})
    unknown = handler_factory.validate_arguments(schema, {"uuid": "x", "bogus": 1})
    wrong_type = handler_factory.validate_arguments(schema, {"uuid": 7})
    valid = handler_factory.validate_arguments(schema, {"uuid": "x"})

    assert missing == ["uuid required"]
    assert unknown == ["unknown parameter: bogus"]
    assert wrong_type == ["uuid must be a string (got integer)"]
    assert valid == []


async def test_bridged_call_is_refused_before_the_wire(td_mod: Any) -> None:
    rm = _FrameRM()
    td = _bridged(td_mod, "open_prefab")
    handler = handler_factory.make_bridged_handler(td, rm)

    refused = await _call(handler)
    unknown = await _call(handler, uuid="x", bogus=1)
    accepted = await _call(handler, uuid="x")

    assert refused.is_error is False
    assert refused.structured_content["error"]["code"] == "INVALID_PARAMS"
    assert unknown.is_error is False
    assert "bogus" in json.dumps(unknown.structured_content)
    assert accepted == {"success": True, "result": {"ok": True}}
    assert len(rm.frames) == 1, "only the valid call may reach the game"


async def test_required_argument_that_is_null_is_refused(td_mod: Any) -> None:
    rm = _FrameRM()
    td = next(td for td in td_mod.TOOL_DEFS if td.name == "set_property")
    handler = handler_factory.make_handler(td, rm, td_mod._UNSET, td_mod.ScriptSourceType)

    result = await _call(
        handler,
        prefab_uuid="p",
        node_uuid="n",
        component_name="c",
        property_name="x",
        value=None,
    )

    assert result.is_error is False
    assert result.structured_content["error"]["code"] == "INVALID_PARAMS"
    assert "value required" in result.structured_content["error"]["message"]
    assert rm.frames == []


async def test_binding_failure_carries_the_documented_error_object(td_mod: Any) -> None:
    mcp = FastMCP("arg-validation")
    mcp.add_middleware(handler_factory.ArgumentErrorMiddleware())
    td = next(td for td in td_mod.TOOL_DEFS if td.name == "get_prefab_tree")
    mcp.tool(annotations=td.annotations(), timeout=td.timeout + 10)(
        handler_factory.make_handler(td, _FrameRM(), td_mod._UNSET, td_mod.ScriptSourceType)
    )

    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_prefab_tree", {"prefab_uuid": "x"}, raise_on_error=False
        )

    assert result.is_error is False
    structured = result.structured_content
    assert structured is not None
    error = structured["error"]
    assert set(error) == ERROR_KEYS
    assert error["code"] == "INVALID_PARAMS"
    assert "uuid" in error["message"]
    assert "pydantic" not in str(structured).lower()


def test_game_error_table_survives_the_bridge(app_context: Any) -> None:
    app_context.active_client = object()

    rm = request_manager.RequestManager()
    rm.init()
    captured: dict[str, Any] = {}

    async def fake_send(event: str, payload: dict) -> None:
        captured.update(payload)
        rm._on_response(
            {
                "tag": payload["tag"],
                "success": False,
                "result": "NOT_FOUND: nope",
                "error": {
                    "code": "NOT_FOUND",
                    "message": "nope",
                    "outcome": "unknown",
                    "retryable": True,
                },
            }
        )

    rm._send_on_host_loop = fake_send  # type: ignore[method-assign]
    reply = asyncio.run(rm.send_event("get_prefab_tree", {"uuid": "x"}))

    assert captured["tag"]
    assert reply["error"]["code"] == "NOT_FOUND"
    assert reply["error"]["outcome"] == "unknown"
    assert reply["error"]["retryable"] is True
    assert reply["error"]["upstream_code"] == "NOT_FOUND"


async def test_server_publishes_instructions_and_knowledge_resources(srv_mod: Any) -> None:
    plugin = srv_mod.MiniWorldMCPPlugin()

    async with Client(plugin._mcp) as client:
        init = client.initialize_result
        data = init.model_dump() if hasattr(init, "model_dump") else init
        instructions = str((data or {}).get("instructions") or "")
        resources = await client.list_resources()
        uris = {str(item.uri) for item in resources}
        quickstart = "".join(
            getattr(part, "text", "")
            for part in await client.read_resource("miniworld-mcp://knowledge/quickstart")
        )
        legacy = "".join(
            getattr(part, "text", "")
            for part in await client.read_resource("mwrc://knowledge/quickstart")
        )
        nested = "".join(
            getattr(part, "text", "")
            for part in await client.read_resource("miniworld-mcp://knowledge/ui-agent/ui_runtime")
        )

    assert 'detail="bridge"' in instructions
    assert "status" in instructions
    assert "INVALID_PARAMS" in instructions
    assert "miniworld-mcp://knowledge/quickstart" in uris
    assert "mwrc://knowledge/quickstart" in uris
    assert "miniworld-mcp://knowledge/ui-agent/ui_runtime" in uris
    assert len(uris) >= 15
    assert len(quickstart) > 1000
    assert legacy == quickstart
    assert len(nested) > 1000


def test_destructive_native_tools_require_confirm(td_mod: Any) -> None:
    for name in ("delete_prefab", "remove_node", "remove_component", "delete_resource"):
        td = next(td for td in td_mod.TOOL_DEFS if td.name == name)
        confirm = next(param for param in td.params if param.name == "confirm")
        assert confirm.required, f"{name}: confirm must be required"
