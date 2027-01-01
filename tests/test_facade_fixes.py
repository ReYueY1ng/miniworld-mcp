"""Regression tests for the facade surface fixes.

Covers the four gaps found while comparing 3.0.0 with 2.1.0: merged properties
losing their declared type, per-action requirements missing from the
description, probes/fallbacks treating transport failures as missing objects,
and a missing catalog target taking the whole plugin down.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastmcp import Client, FastMCP

import handler_factory
import merged_tools
import plugin as plugin_mod
import tool_defs
from handler_factory import FoldedAliasMiddleware, _finish, native_schema


def _facades(native: tuple[Any, ...] = tool_defs.TOOL_DEFS) -> tuple[Any, ...]:
    facades, _ = merged_tools.build_facades(
        native,
        tool_defs.BRIDGED_TOOL_DEFS,
        native_schema,
        tool_defs._UNSET,
        tool_defs.ScriptSourceType,
    )
    return facades


def _facade(name: str) -> Any:
    return next(facade for facade in _facades() if facade.name == name)


class _RM:
    def __init__(self, replies: list[dict[str, Any]] | None = None) -> None:
        self.replies = list(replies or [{"success": True, "result": {"ok": True}}])
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def send_event(
        self,
        event: str,
        data: dict[str, Any] | None = None,
        timeout: float = 30.0,  # noqa: ASYNC109 - mirrors RequestManager
        **_: Any,
    ) -> dict[str, Any]:
        self.calls.append((event, dict(data or {})))
        reply = self.replies.pop(0) if self.replies else {"success": True, "result": {}}
        return reply


def _call(facade: Any, rm: _RM, **arguments: Any) -> Any:
    handler = merged_tools.make_handler(facade, rm, _finish)
    return asyncio.run(handler(**arguments))


def _envelope(result: Any) -> dict[str, Any]:
    if isinstance(result, dict):
        return result
    return result.structured_content


def test_shared_property_types_survive_the_union() -> None:
    offenders: list[tuple[str, str]] = []
    for facade in _facades():
        for name, merged in facade.parameters["properties"].items():
            if name == facade.selector:
                continue
            declarations = [
                entry["properties"][name]
                for entry in facade.resolved.values()
                if name in entry["properties"]
            ]
            types = {spec.get("type") for spec in declarations if spec.get("type") is not None}
            all_typed = declarations and all(spec.get("type") is not None for spec in declarations)
            if merged.get("anyOf") or merged.get("oneOf"):
                continue
            if all_typed and len(types) == 1 and merged.get("type") not in types:
                offenders.append((facade.name, name))
    assert not offenders, f"merged properties lost a shared type: {offenders}"


def test_only_genuinely_untyped_properties_stay_untyped() -> None:
    untyped = {
        (facade.name, name)
        for facade in _facades()
        for name, spec in facade.parameters["properties"].items()
        if name != facade.selector
        and "type" not in spec
        and "oneOf" not in spec
        and "anyOf" not in spec
        and "$ref" not in spec
        and "items" not in spec
    }
    assert untyped == {
        ("create_prefab", "classType"),
        ("node_component", "value"),
        ("ui_set", "value"),
        ("ai_node_param", "value"),
        ("ai_node_param", "fallback_value"),
        ("ai_blackboard", "default_value"),
        ("fgui", "data"),
        ("visualcode", "value"),
        ("world_block", "block_id"),
        ("world_edit", "block_id"),
        ("world_edit", "src_id"),
    }


def test_facade_description_states_per_action_requirements() -> None:
    node = _facade("prefab_node")
    assert "- update: prefab_uuid" in node.description
    assert "- list: prefab_uuid" in node.description
    assert "- get: prefab_uuid, node_uuid" in node.description
    assert "node_uuid" not in node.parameters.get("required", [])
    assert "node_path" in node.parameters["properties"]
    assert "remove" not in node.parameters["properties"][node.selector]["enum"]
    assert node.annotations()["destructiveHint"] is False

    delete = _facade("delete_asset")
    assert "- node: prefab_uuid, confirm" in delete.description
    assert "- component: prefab_uuid, component_name, confirm" in delete.description
    assert "- ui_node: uiid, node_id, confirm" in delete.description
    assert delete.annotations()["destructiveHint"] is True

    exec_lua = _facade("exec_lua")
    assert "MINIWORLD_MCP_ALLOW_GLOBAL_EXEC" in exec_lua.description


def test_delete_asset_prefab_fallback_is_prefab_only() -> None:
    delete = _facade("delete_asset")
    rm = _RM(
        [
            {
                "success": False,
                "result": "Prefab not found: p1",
                "error": {"code": "NOT_FOUND", "message": "Prefab not found: p1"},
            },
            {
                "success": False,
                "result": "resource is not a PREFAB: p1",
                "error": {"code": "NOT_FOUND", "message": "resource is not a PREFAB: p1"},
            },
        ]
    )

    result = _call(delete, rm, kind="prefab", uuid="p1", confirm=True)
    envelope = _envelope(result)

    assert envelope["success"] is False
    assert envelope["error"]["code"] == "NOT_FOUND"
    assert "Prefab not found" in envelope["error"]["message"]
    assert [event for event, _ in rm.calls] == ["delete_prefab", "delete_resource"]
    assert rm.calls[1][1]["_prefab_only"] is True
    assert rm.calls[1][1]["allow_prefab"] is True


def test_delete_asset_prefab_fallback_marks_success() -> None:
    delete = _facade("delete_asset")
    rm = _RM(
        [
            {
                "success": False,
                "result": "Prefab not found: p1",
                "error": {"code": "NOT_FOUND", "message": "Prefab not found: p1"},
            },
            {"success": True, "result": {"deleted": True}},
        ]
    )

    result = _call(delete, rm, kind="prefab", uuid="p1", confirm=True)
    envelope = _envelope(result)

    assert envelope["success"] is True
    assert envelope["result"]["deleted"] is True
    assert envelope["fallback"] == "delete_resource"
    assert envelope["target_tool"] == "delete_resource"


def test_facade_dispatch_validates_the_selected_target_schema() -> None:
    cases = [
        ("create_prefab", {"source": "empty", "classType": 123}, "classType must be a string"),
        (
            "list_editor_catalog",
            {"section": "ai_node", "category": "bogus"},
            "category must be one of",
        ),
        (
            "timeline_node",
            {"action": "schema", "node_type": "x" * 65},
            "node_type must be at most 64 characters",
        ),
    ]
    for name, arguments, expected in cases:
        rm = _RM()
        result = _call(_facade(name), rm, **arguments)
        envelope = _envelope(result)
        assert envelope["error"]["code"] == "INVALID_PARAMS"
        assert expected in envelope["error"]["message"]
        assert rm.calls == []

    rm = _RM()
    result = _call(_facade("create_prefab"), rm, source="empty", classType="Entity")
    assert _envelope(result)["success"] is True
    assert rm.calls[0][0] == "create_prefab"


def test_missing_target_disables_one_selector_only() -> None:
    native = tuple(td for td in tool_defs.TOOL_DEFS if td.name != "add_node")
    facades, _ = merged_tools.build_facades(
        native,
        tool_defs.BRIDGED_TOOL_DEFS,
        native_schema,
        tool_defs._UNSET,
        tool_defs.ScriptSourceType,
    )
    node = next(facade for facade in facades if facade.name == "prefab_node")
    assert node.resolved["add"]["unavailable"]
    assert "add" in node.parameters["properties"][node.selector]["enum"]

    rm = _RM()
    result = _call(node, rm, action="add", prefab_uuid="p")
    assert result.structured_content["error"]["code"] == "TOOL_UNAVAILABLE"
    assert rm.calls == []


def test_exec_lua_global_is_disabled_and_confirmed(monkeypatch: Any) -> None:
    exec_lua = _facade("exec_lua")
    monkeypatch.delenv(merged_tools.GLOBAL_EXEC_ENV, raising=False)

    disabled = _call(exec_lua, _RM(), mode="global", code="return 1")
    assert disabled.structured_content["error"]["code"] == "TOOL_UNAVAILABLE"

    monkeypatch.setenv(merged_tools.GLOBAL_EXEC_ENV, "1")
    rm = _RM()
    unconfirmed = _call(exec_lua, rm, mode="global", code="return 1")
    assert unconfirmed.structured_content["error"]["code"] == "CONFIRM_REQUIRED"
    assert rm.calls == []

    allowed = _call(exec_lua, rm, mode="global", code="return 1", confirm=True)
    assert _envelope(allowed)["success"] is True
    assert len(rm.calls) == 1
    event, data = rm.calls[0]
    assert event == "exec_code"
    assert data["code"] == "return 1"
    assert "confirm" not in data


def test_open_probe_transport_failure_is_not_not_found() -> None:
    session = _facade("prefab_session")
    rm = _RM(
        [
            {"success": False, "result": "TIMEOUT: probe"},
            {"success": True, "result": {"opened": True}},
        ]
    )
    result = _call(session, rm, action="open", uuid="p1")
    assert _envelope(result)["success"] is True
    assert [event for event, _ in rm.calls] == ["wait_prefab_saved", "open_prefab"]


def test_ai_tree_finalize_persists_by_default_in_the_facade() -> None:
    tree = _facade("ai_tree")
    rm = _RM()
    result = _call(tree, rm, action="finalize", tree_uuid="t1", expected_revision="r1")
    assert _envelope(result)["success"] is True
    assert rm.calls[0][0] == "finalize_ai_tree"
    assert rm.calls[0][1]["save"] is True

    rm_explicit = _RM()
    _call(tree, rm_explicit, action="finalize", tree_uuid="t1", expected_revision="r1", save=False)
    assert rm_explicit.calls[0][1]["save"] is False


def test_init_requires_owid_and_keeps_skill_warning_for_prefab() -> None:
    init = _facade("init")
    assert "owid" in init.parameters["required"]

    missing = _call(init, _RM(), target="prefab")
    assert missing.structured_content["error"]["code"] == "INVALID_PARAMS"

    partial = _call(
        init,
        _RM(
            [
                {
                    "success": True,
                    "result": {
                        "partial": True,
                        "skill_session_error": "SkillConfigBridge unavailable",
                    },
                }
            ]
        ),
        target="prefab",
        owid=1001,
    )
    envelope = _envelope(partial)
    assert envelope["success"] is True, envelope
    assert envelope["result"]["partial"] is True
    assert "SkillConfigBridge" in envelope["result"]["skill_session_error"]

    other = _call(
        init,
        _RM(
            [
                {
                    "success": True,
                    "result": {
                        "partial": True,
                        "skill_session_error": "SkillConfigBridge unavailable",
                    },
                }
            ]
        ),
        target="ai",
        owid=1001,
    )
    other_envelope = _envelope(other)
    assert other_envelope["success"] is False
    assert other_envelope["error"]["code"] == "SESSION_UNAVAILABLE"
    assert "SkillConfigBridge" in other_envelope["error"]["message"]


def test_union_schema_marks_selector_specific_parameters() -> None:
    catalog = _facade("list_editor_catalog")
    limit_desc = catalog.parameters["properties"]["limit"]["description"]
    assert limit_desc
    for section in (
        "component",
        "scene_data",
        "ui_type",
        "ui_image",
        "ai_node",
        "timeline_node",
    ):
        assert "limit" in catalog.resolved[section]["properties"]
        assert "offset" in catalog.resolved[section]["properties"]

    tree = _facade("ai_tree")
    assert "persists by default" in tree.description
    assert "falls back to headless finalize" in tree.description

    blackboard = _facade("ai_blackboard")
    var_type = blackboard.parameters["properties"]["var_type"]
    assert "anyOf" in var_type
    assert "1005=number" in var_type["description"]

    fgui = _facade("fgui")
    probe_text = _call(
        fgui, _RM(), action="probe", target={"ref": "x"}, condition="text", text="hi"
    )
    assert _envelope(probe_text)["success"] is True
    assert "action=probe" in fgui.parameters["properties"]["text"]["description"]

    ui_project = _facade("ui_project")
    opened = _call(ui_project, _RM(), action="open", uiid="ui-1")
    assert _envelope(opened)["success"] is True
    assert ui_project.resolved["open"]["target"] == "open_ui_project"

    prefab_node = _facade("prefab_node")
    assert "action=update" in prefab_node.parameters["properties"]["position"]["description"]
    assert "action=add" not in prefab_node.parameters["properties"]["position"]["description"]


def test_ai_blackboard_var_type_names_pass_target_validation() -> None:
    blackboard = _facade("ai_blackboard")
    for action, kwargs in (
        (
            "create",
            {
                "tree_uuid": "t1",
                "expected_revision": "rev-1",
                "var_type": "number",
                "name": "count",
            },
        ),
        (
            "update",
            {
                "tree_uuid": "t1",
                "expected_revision": "rev-1",
                "variable_uuid": "var-1",
                "var_type": "bool",
            },
        ),
    ):
        rm = _RM()
        result = _call(blackboard, rm, action=action, **kwargs)
        envelope = _envelope(result)
        assert envelope["success"] is True, envelope
        assert rm.calls and rm.calls[0][0] == f"{action}_ai_blackboard_variable"
        assert rm.calls[0][1]["var_type"] == kwargs["var_type"]


def test_list_editor_catalog_limit_applies_to_sections_without_native_paging() -> None:
    catalog = _facade("list_editor_catalog")
    rm = _RM(
        [
            {
                "success": True,
                "result": {
                    "types": [{"name": "a"}, {"name": "b"}, {"name": "c"}],
                    "total": 3,
                },
            }
        ]
    )

    result = _call(catalog, rm, section="ui_type", limit=2)
    envelope = _envelope(result)

    assert envelope["success"] is True, envelope
    assert rm.calls[0][0] == "list_ui_component_types"
    assert "limit" not in rm.calls[0][1]
    assert envelope["result"]["returned"] == 2
    assert envelope["result"]["total"] == 3
    assert len(envelope["result"]["types"]) == 2

    bad = _call(catalog, _RM(), section="ui_type", limit="two")
    assert _envelope(bad)["error"]["code"] == "INVALID_PARAMS"

    rm_offset = _RM(
        [
            {
                "success": True,
                "result": {
                    "types": [{"name": "a"}, {"name": "b"}, {"name": "c"}],
                    "total": 3,
                },
            }
        ]
    )
    paged = _call(catalog, rm_offset, section="ui_type", limit=1, offset=1)
    paged_envelope = _envelope(paged)
    assert paged_envelope["success"] is True, paged_envelope
    assert rm_offset.calls[0][0] == "list_ui_component_types"
    assert "limit" not in rm_offset.calls[0][1]
    assert "offset" not in rm_offset.calls[0][1]
    assert paged_envelope["result"]["offset"] == 1
    assert paged_envelope["result"]["returned"] == 1
    assert paged_envelope["result"]["total"] == 3
    assert [item["name"] for item in paged_envelope["result"]["types"]] == ["b"]

    bad_offset = _call(catalog, _RM(), section="ui_type", offset="one")
    assert _envelope(bad_offset)["error"]["code"] == "INVALID_PARAMS"


def test_list_editor_catalog_ui_image_forwards_offset() -> None:
    catalog = _facade("list_editor_catalog")
    rm = _RM(
        [
            {
                "success": True,
                "result": {
                    "images": [{"resId": "1"}, {"resId": "2"}, {"resId": "3"}],
                    "total": 3,
                },
            }
        ]
    )

    result = _call(catalog, rm, section="ui_image", limit=2, offset=1)
    envelope = _envelope(result)

    assert envelope["success"] is True, envelope
    assert rm.calls[0][0] == "list_ui_images"
    assert rm.calls[0][1]["offset"] == 1
    assert rm.calls[0][1]["limit"] == 2


def test_prefab_session_close_missing_prefab_is_not_found() -> None:
    session = _facade("prefab_session")
    rm = _RM([{"success": True, "result": {"memory_ready": False}}])

    result = _call(session, rm, action="close", uuid="p-missing")
    envelope = _envelope(result)

    assert envelope["success"] is False
    assert envelope["error"]["code"] == "NOT_FOUND"
    assert [event for event, _ in rm.calls] == ["wait_prefab_saved"]
    assert rm.calls[0][1]["uuid"] == "p-missing"


def test_delete_asset_confirm_missing_and_false_are_confirm_required() -> None:
    delete = _facade("delete_asset")
    for arguments in (
        {"kind": "resource", "uuid": "u1"},
        {"kind": "resource", "uuid": "u1", "confirm": False},
    ):
        rm = _RM()
        result = _call(delete, rm, **arguments)
        envelope = _envelope(result)
        assert envelope["success"] is False
        assert envelope["error"]["code"] == "CONFIRM_REQUIRED"
        assert rm.calls == []


def test_open_probe_confirmed_missing_stops_before_open() -> None:
    session = _facade("prefab_session")
    rm = _RM([{"success": True, "result": {"memory_ready": False}}])
    result = _call(session, rm, action="open", uuid="p1")
    assert result.structured_content["error"]["code"] == "NOT_FOUND"
    assert [event for event, _ in rm.calls] == ["wait_prefab_saved"]


def test_long_audit_arguments_are_elided() -> None:
    line = handler_factory.format_audit_line(
        "save_component_code",
        {"component_id": "c1", "content": "x" * 500},
        {"success": True, "result": None},
        1.0,
    )
    record = json.loads(line[len("AUDIT ") :])
    assert record["args"]["component_id"] == "c1"
    assert record["args"]["content"] == "<str len=500>"


def test_folded_alias_middleware_routes_and_injects_action() -> None:
    mcp = FastMCP("alias-test")
    seen: dict[str, Any] = {}

    async def prefab_node(
        action: str,
        prefab_uuid: str,
        node_uuid: str,
        position: list[float] | None = None,
    ) -> dict[str, Any]:
        seen.update(
            {
                "tool": "prefab_node",
                "action": action,
                "prefab_uuid": prefab_uuid,
                "node_uuid": node_uuid,
                "position": position,
            }
        )
        return {"ok": True}

    async def array_op(
        action: str,
        prefab_uuid: str,
        node_uuid: str,
        component_name: str,
        property_name: str,
        value: int | None = None,
    ) -> dict[str, Any]:
        seen.update({"tool": "array_op", "action": action, "value": value})
        return {"ok": True}

    async def list_resources(uuid: str | None = None) -> dict[str, Any]:
        seen.update({"tool": "list_resources", "uuid": uuid})
        return {"ok": True}

    mcp.tool(name="prefab_node")(prefab_node)
    mcp.tool(name="array_op")(array_op)
    mcp.tool(name="list_resources")(list_resources)
    mcp.add_middleware(FoldedAliasMiddleware(merged_tools.load_folded_aliases()))

    async def run() -> Any:
        async with Client(mcp) as client:
            names = {tool.name for tool in await client.list_tools()}
            assert names == {"prefab_node", "array_op", "list_resources"}
            await client.call_tool(
                "set_transform",
                {"prefab_uuid": "p", "node_uuid": "n", "position": [1, 2, 3]},
            )
            assert seen == {
                "tool": "prefab_node",
                "action": "update",
                "prefab_uuid": "p",
                "node_uuid": "n",
                "position": [1, 2, 3],
            }
            seen.clear()
            await client.call_tool(
                "array_add_item",
                {
                    "prefab_uuid": "p",
                    "node_uuid": "n",
                    "component_name": "c",
                    "property_name": "x",
                    "value": 5,
                },
            )
            assert seen == {"tool": "array_op", "action": "add", "value": 5}

            missing = await client.call_tool("get_resource_info", {}, raise_on_error=False)
            assert missing.is_error is False
            assert missing.structured_content["error"]["code"] == "INVALID_PARAMS"

    asyncio.run(run())


def test_real_plugin_routes_a_folded_name_through_the_facade() -> None:
    instance = plugin_mod.MiniWorldMCPPlugin()
    calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_send_event(
        event: str,
        data: dict[str, Any] | None = None,
        timeout: float = 30.0,  # noqa: ASYNC109 - mirrors RequestManager
        **_: Any,
    ) -> dict[str, Any]:
        calls.append((event, dict(data or {})))
        return {"success": True, "result": {}}

    instance._rm.send_event = fake_send_event

    async def run() -> None:
        async with Client(instance._mcp) as client:
            await client.call_tool(
                "set_transform",
                {"prefab_uuid": "p", "node_uuid": "n", "position": [1, 2, 3]},
            )

    asyncio.run(run())

    assert calls == [("update_node", {"prefab_uuid": "p", "node_uuid": "n", "position": [1, 2, 3]})]


def test_delete_asset_exposes_project_asset_deletion_kinds() -> None:
    delete = _facade("delete_asset")
    kinds = set(delete.parameters["properties"]["kind"]["enum"])
    assert {"ai_tree", "ui_template", "table_var"} <= kinds

    for kind, uuid in (
        ("ai_tree", "ai-1"),
        ("ui_template", "tpl-1"),
        ("table_var", "var-1"),
    ):
        rm = _RM([{"success": True, "result": {"deleted": True, "kind": kind}}])
        result = _call(delete, rm, kind=kind, uuid=uuid, confirm=True)
        envelope = _envelope(result)
        assert envelope["success"] is True, envelope
        assert len(rm.calls) == 1
        event, payload = rm.calls[0]
        assert event == "delete_resource"
        assert payload["uuid"] == uuid
        assert payload["confirm"] is True
        assert payload["asset_kind"] == kind
