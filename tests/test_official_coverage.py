"""Coverage and partition tests for the vendored official tool contract.

The plan's measured partition is 118 official tools: 36 exact-name native,
14 folded into 8 published plugin tools, 68 bridged (57 missing + 11 UI tools
re-pointed), 8 plugin-only tools, and 120 advertised tools in total.  These
tests pin that partition and the per-entry integrity of the committed JSON.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from typing import Any

import harness
import pytest

PLUGIN_ROOT = harness.PLUGIN_ROOT
CATALOG_PATH = PLUGIN_ROOT / "contract" / "official_catalog.json"
TOOL_DEFS_PATH = PLUGIN_ROOT / "tool_defs.py"
GENERATOR_PATH = PLUGIN_ROOT / "tools" / "gen_official_contract.py"

PLUGIN_ONLY = {
    "get_state",
    "get_component_info",
    "get_component_code",
    "get_cur_map_mods",
    "save_component_code",
    "exec_ugc_code",
    "exec_code",
    "read_debug_log",
}

REQUIRED_ENTRY_FIELDS = {
    "name",
    "module",
    "symbol",
    "file",
    "line",
    "description",
    "inputSchema",
    "sha256",
    "surface",
    "timeout",
    "annotations",
    "aliases",
}


def _load_generator() -> Any:
    spec = importlib.util.spec_from_file_location("gen_official_contract_coverage", GENERATOR_PATH)
    assert spec is not None and spec.loader is not None, f"missing {GENERATOR_PATH}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _load_tool_defs() -> Any:
    spec = importlib.util.spec_from_file_location("tool_defs_coverage", TOOL_DEFS_PATH)
    assert spec is not None and spec.loader is not None, f"missing {TOOL_DEFS_PATH}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def catalog() -> dict[str, Any]:
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def tools(catalog: dict[str, Any]) -> list[dict[str, Any]]:
    return catalog["tools"]


@pytest.fixture(scope="module")
def by_name(tools: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {entry["name"]: entry for entry in tools}


@pytest.fixture(scope="module")
def plugin_defs() -> dict[str, Any]:
    return {definition.name: definition for definition in _load_tool_defs().TOOL_DEFS}


def _surface_names(tools: list[dict[str, Any]], surface: str) -> set[str]:
    return {entry["name"] for entry in tools if entry["surface"] == surface}


def test_official_surface_parity(catalog: dict[str, Any], tools: list[dict[str, Any]]) -> None:
    """The vendored official contract: 118 tools = 36 native + 68 bridged + 14 folded.

    These four numbers are the only hand-written constants left in the suite: they
    describe the *official* surface we mirror, so they change when that surface
    changes, not when we add a plugin tool.
    """
    assert catalog["tool_count"] == 118
    assert len(tools) == 118
    assert len(_surface_names(tools, "native")) == 36
    assert len(_surface_names(tools, "bridged")) == 68
    assert len(_surface_names(tools, "folded")) == 14
    assert len(_surface_names(tools, "implicit")) == 0











def test_native_tools_accept_every_official_parameter(
    tools: list[dict[str, Any]], plugin_defs: dict[str, Any]
) -> None:
    """A native tool must accept every parameter its official twin accepts.

    An extra native parameter is fine (a superset) and an officially required
    parameter may stay optional here, but the reverse breaks a client written
    against the official schema.
    """
    for entry in tools:
        if entry["surface"] != "native":
            continue
        schema = entry["inputSchema"]
        definition = plugin_defs[entry["name"]]
        native = {param.name: param for param in definition.params}
        missing = set(schema["properties"]) - set(native)
        assert missing == set(), f"{entry['name']} drops official parameters: {sorted(missing)}"
        official_required = set(schema.get("required") or ())
        native_required = {name for name, param in native.items() if param.required}
        assert native_required <= official_required, (
            f"{entry['name']} requires parameters the official tool does not: "
            f"{sorted(native_required - official_required)}"
        )










def test_timeout_classes_are_honest(
    by_name: dict[str, dict[str, Any]], tools: list[dict[str, Any]]
) -> None:
    for entry in tools:
        assert entry["timeout"] in {10, 30, 60, 120}
    assert by_name["accept_ai_tree"]["timeout"] == 120
    assert by_name["accept_skill_bundle"]["timeout"] == 120
    assert by_name["save_ai_tree"]["timeout"] == 60
    assert by_name["save_ui_project"]["timeout"] == 60
    assert by_name["list_ai_trees"]["timeout"] == 10
    assert by_name["get_ui_tree"]["timeout"] == 10
    assert by_name["set_ai_node_param"]["timeout"] == 30


def test_destructive_hints_follow_the_policy(tools: list[dict[str, Any]]) -> None:
    generator = _load_generator()
    destructive = {entry["name"] for entry in tools if entry["annotations"]["destructiveHint"]}
    bridged_destructive = {
        entry["name"]
        for entry in tools
        if entry["surface"] == "bridged" and entry["annotations"]["destructiveHint"]
    }
    for name in (
        "remove_ai_node",
        "delete_ai_blackboard_variable",
        "finalize_ai_tree",
        "accept_ai_tree",
        "delete_skill_bundle",
        "delete_timeline_asset",
        "remove_timeline_node",
        "accept_skill_bundle",
        "create_asset_from_preset",
        "remove_ui_node",
    ):
        assert name in destructive
    assert bridged_destructive <= set(generator.BRIDGED_DESTRUCTIVE)
    for entry in tools:
        if entry["annotations"]["destructiveHint"]:
            assert entry["annotations"]["readOnlyHint"] is False


def test_schema_fidelity_spot_checks(by_name: dict[str, dict[str, Any]]) -> None:
    template = by_name["create_prefab_from_template"]
    assert template["inputSchema"]["properties"]["classType"] == {}
    assert template["inputSchema"]["required"] == ["template_id"]

    accept_ai = by_name["accept_ai_tree"]
    assert accept_ai["inputSchema"]["required"] == ["tree_uuid"]

    add_ai = by_name["add_ai_node"]
    assert add_ai["inputSchema"]["properties"]["position"]["required"] == ["x", "y"]
    assert add_ai["inputSchema"]["properties"]["position"]["additionalProperties"] is False

    ui_tree = by_name["get_ui_tree"]
    assert ui_tree["inputSchema"]["required"] == ["uiid"]
    assert "uiid" in ui_tree["inputSchema"]["properties"]

    skill_bundle = by_name["create_skill_bundle"]
    assert skill_bundle["inputSchema"]["required"] == ["skill_name", "expected_revision"]
    assert "$defs" in skill_bundle["inputSchema"]
