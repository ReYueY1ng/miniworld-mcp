"""Every native MCP tool must carry an explicit, honest four-hint set.

The sets below are pinned on purpose: a new tool, a flipped hint, or a hint
that only exists on the FastMCP registration call but not in the registry
must fail here. Nothing in this file builds a second annotation table - all
values come from ``ToolDef`` in ``tool_defs.py``.  Bridged tools take their
annotations from the catalog and are pinned by ``test_bridge_registration``.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest
from fastmcp import FastMCP

ROOT = Path(__file__).resolve().parent.parent
TOOL_DEFS_PATH = ROOT / "tool_defs.py"

# Tools whose worst case destroys or overwrites existing game data.
DESTRUCTIVE = {
    "delete_prefab",
    "remove_node",
    "remove_component",
    "delete_resource",
    "save_component_code",
    "exec_code",
    "exec_ugc_code",
    "array_op",
    "read_debug_log",  # action=clear
    "place_blueprint",  # replaceAll
}

# Pure readers: readOnlyHint=true and destructiveHint=false explicitly.
READ_ONLY = {
    "get_state",
    "get_component_info",
    "get_component_code",
    "get_cur_map_mods",
    "ping",
    "mcp_status",
    "list_component_types",
    "list_scene_data_types",
    "list_prefabs",
    "get_prefab_tree",
    "get_prefab_dependencies",
    "list_nodes",
    "list_node_components",
    "get_component_schema_for_node",
    "get_prefab_refer",
    "find_prefab_refers",
    "list_resources",
    "wait_saved",
    "list_presets",
    "get_preset",
    "validate_prefab",
    "accept_prefab",
    "accept_resources_by_prefix",
    "run_acceptance_batch",
    "list_blueprints",
}

# Moves, arrangements, additive creates and arbitrary code: not idempotent.
NON_IDEMPOTENT = {
    "create_prefab",
    "add_node",
    "add_component",
    "create_config_asset",
    "create_material_asset",
    "create_effect_asset",
    "create_script_component",
    "create_trigger_component",
    "create_ui_project",
    "create_ai_tree",
    "create_from_preset",
    "create_preset_batch",
    "exec_code",
    "exec_ugc_code",
    "array_op",
    "read_debug_log",
    "place_blueprint",
}

HINT_KEYS = {"readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"}


def _load_module(name: str, filename: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, ROOT / filename)
    assert spec is not None and spec.loader is not None, f"{filename} missing"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def td_mod() -> Any:
    return _load_module("tool_defs_annotations", "tool_defs.py")


@pytest.fixture(scope="module")
def defs(td_mod: Any) -> list[Any]:
    return list(td_mod.TOOL_DEFS)


def test_every_tool_has_a_unique_name(defs: list[Any]) -> None:
    names = [td.name for td in defs]
    assert len(names) == 52
    assert len(set(names)) == 52


def test_every_tool_exposes_all_four_hints(defs: list[Any]) -> None:
    for td in defs:
        hints = td.annotations()
        assert set(hints) == HINT_KEYS, f"{td.name}: hints {sorted(hints)}"
        for key, value in hints.items():
            assert isinstance(value, bool), f"{td.name}: {key} is {value!r}, not bool"


def test_read_only_set_is_exact(defs: list[Any]) -> None:
    actual = {td.name for td in defs if td.annotations()["readOnlyHint"]}
    assert actual == READ_ONLY, (
        f"read-only mismatch; missing: {READ_ONLY - actual}; extra: {actual - READ_ONLY}"
    )


def test_destructive_set_is_exact(defs: list[Any]) -> None:
    actual = {td.name for td in defs if td.annotations()["destructiveHint"]}
    assert actual == DESTRUCTIVE, (
        f"destructive mismatch; missing: {DESTRUCTIVE - actual}; extra: {actual - DESTRUCTIVE}"
    )


def test_read_only_tools_are_not_destructive(defs: list[Any]) -> None:
    for td in defs:
        if td.annotations()["readOnlyHint"]:
            assert td.annotations()["destructiveHint"] is False, td.name


def test_non_idempotent_set_is_exact(defs: list[Any]) -> None:
    actual = {td.name for td in defs if not td.annotations()["idempotentHint"]}
    assert actual == NON_IDEMPOTENT, (
        f"idempotent mismatch; missing: {NON_IDEMPOTENT - actual}; extra: {actual - NON_IDEMPOTENT}"
    )


def test_only_exec_code_is_open_world(defs: list[Any]) -> None:
    actual = {td.name for td in defs if td.annotations()["openWorldHint"]}
    assert actual == {"exec_code"}, actual


def test_additive_creates_are_never_destructive(defs: list[Any]) -> None:
    # create_table_var arrives with the bridged tools (todo 19); this rule
    # keeps it and every other additive create out of the destructive set.
    for td in defs:
        if td.name.startswith("create_"):
            assert td.annotations()["destructiveHint"] is False, td.name


def test_pinned_examples(defs: list[Any]) -> None:
    by_name = {td.name: td.annotations() for td in defs}
    assert by_name["exec_code"]["destructiveHint"] is True
    assert by_name["list_prefabs"] == {
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    }
    assert by_name["read_debug_log"]["destructiveHint"] is True
    assert by_name["place_blueprint"]["destructiveHint"] is True


async def test_registered_fastmcp_tools_carry_the_registry_hints(
    defs: list[Any], td_mod: Any
) -> None:
    import handler_factory
    import plugin

    class _StubRM:
        async def send_event(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
            return {}

    mcp = FastMCP("annotations-test")
    plugin._register_tools(
        mcp,
        defs,
        handler_factory.make_handler,
        _StubRM(),
        td_mod._UNSET,
        td_mod.ScriptSourceType,
    )
    registered = {tool.name: tool.annotations for tool in await mcp.list_tools()}
    assert set(registered) == {td.name for td in defs}
    for td in defs:
        actual = registered[td.name]
        assert actual is not None, f"{td.name}: FastMCP has no annotations"
        actual_hints = {key: getattr(actual, key) for key in HINT_KEYS}
        assert actual_hints == td.annotations(), f"{td.name}: {actual_hints}"
