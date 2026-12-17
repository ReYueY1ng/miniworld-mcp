"""Exact-schema registration for the bridged official surface (unit 13).

The catalog is the only schema source: every ``surface == "bridged"`` entry is
registered once with its verbatim ``inputSchema``, catalog timeout and four
annotations, while native handlers keep their names if a catalog entry ever
collides with one.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

import harness
import pytest
from fastmcp import Client, FastMCP

ROOT = harness.PLUGIN_ROOT
CATALOG_PATH = ROOT / "contract" / "official_catalog.json"
LUA_CONTRACT_PATH = ROOT / "src" / "lua" / "21_tool_contract.lua"
BUILD_SCRIPT = ROOT / "tools" / "build_client.py"
CLIENT_LUA = ROOT / "client.lua"

UI_TOOL_NAMES = {
    "get_ui_tree",
    "get_ui_node",
    "add_ui_node",
    "set_ui_node_props",
    "set_ui_component_property",
    "remove_ui_node",
    "move_ui_node",
    "save_ui_project",
    "close_ui_project",
    "list_ui_images",
    "list_ui_component_types",
}

HINT_KEYS = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")


class _StubRM:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def send_event(
        self,
        event: str,
        data: dict[str, Any] | None = None,
        timeout: float = 30.0,  # noqa: ASYNC109 - matches RequestManager.send_event
        *,
        mutating: bool = True,
    ) -> dict[str, Any]:
        self.calls.append(
            {
                "event": event,
                "data": data,
                "timeout": timeout,
                "mutating": mutating,
            }
        )
        return {"success": True, "result": {"event": event}}


def _load_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None, f"missing {path}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _plugin_modules() -> tuple[Any, Any, Any]:
    import handler_factory
    import plugin
    import tool_defs

    return plugin, tool_defs, handler_factory


def _hints(tool: Any) -> dict[str, Any]:
    annotations = tool.annotations
    return {key: getattr(annotations, key) for key in HINT_KEYS}


@pytest.fixture(scope="module")
def catalog() -> dict[str, Any]:
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def bridged(catalog: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {entry["name"]: entry for entry in catalog["tools"] if entry["surface"] == "bridged"}


async def _register_all() -> tuple[FastMCP, list[Any], _StubRM, list[str]]:
    plugin, td_mod, hf_mod = _plugin_modules()
    rm = _StubRM()
    mcp = FastMCP("bridge-registration-test", dereference_schemas=False)
    plugin._register_tools(
        mcp,
        td_mod.TOOL_DEFS,
        hf_mod.make_handler,
        rm,
        td_mod._UNSET,
        td_mod.ScriptSourceType,
    )
    shadowed = plugin._register_bridged_tools(
        mcp,
        td_mod.BRIDGED_TOOL_DEFS,
        hf_mod.make_bridged_tool,
        rm,
        {td.name for td in td_mod.TOOL_DEFS},
    )
    tools = await mcp.list_tools()
    return mcp, tools, rm, shadowed


async def test_only_bridged_and_native_surfaces_are_advertised(
    catalog: dict[str, Any], bridged: dict[str, dict[str, Any]]
) -> None:
    _, tools, _, shadowed = await _register_all()
    td_mod = _plugin_modules()[1]
    native = {td.name for td in td_mod.TOOL_DEFS}
    folded = {entry["name"] for entry in catalog["tools"] if entry["surface"] == "folded"}

    # No magic counts: the registration must equal the registry it was built from.
    assert native == {td.name for td in td_mod.TOOL_DEFS}
    assert not (native & set(bridged))
    assert shadowed == []
    assert {tool.name for tool in tools} == native | set(bridged)
    assert not (folded & {tool.name for tool in tools})


async def test_every_bridged_tool_uses_the_catalog_verbatim(
    bridged: dict[str, dict[str, Any]],
) -> None:
    _, tools, _, _ = await _register_all()
    by_name = {tool.name: tool for tool in tools}

    for name, entry in bridged.items():
        tool = by_name[name]
        assert tool.parameters == entry["inputSchema"], name
        assert tool.description == entry["description"], name
        assert tool.timeout == entry["timeout"] + 10, name
        assert _hints(tool) == entry["annotations"], name


async def test_mcp_wire_keeps_the_verbatim_catalog_schema(
    bridged: dict[str, dict[str, Any]],
) -> None:
    mcp, _, _, _ = await _register_all()

    async with Client(mcp) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}

    for name in ("add_timeline_node", "create_prefab_from_template", "get_ui_tree"):
        assert tools[name].inputSchema == bridged[name]["inputSchema"], name


async def test_ui_tools_have_exactly_one_advertised_schema(
    bridged: dict[str, dict[str, Any]],
) -> None:
    _, tools, _, _ = await _register_all()
    _, td_mod, _ = _plugin_modules()
    native = {td.name for td in td_mod.TOOL_DEFS}
    listed = [tool for tool in tools if tool.name in UI_TOOL_NAMES]

    assert set(bridged) >= UI_TOOL_NAMES
    assert UI_TOOL_NAMES.isdisjoint(native)
    assert len(listed) == len(UI_TOOL_NAMES)
    assert {tool.name for tool in listed} == UI_TOOL_NAMES
    for tool in listed:
        assert tool.parameters == bridged[tool.name]["inputSchema"]


async def test_native_collision_keeps_the_native_handler(
    bridged: dict[str, dict[str, Any]],
) -> None:
    plugin, td_mod, hf_mod = _plugin_modules()
    rm = _StubRM()
    mcp = FastMCP("bridge-collision-test")

    @mcp.tool(name="get_ui_tree", description="native UI handler")
    async def native_ui_tree() -> dict[str, bool]:
        return {"native": True}

    defs = [
        next(td for td in td_mod.BRIDGED_TOOL_DEFS if td.name == "get_ui_tree"),
        next(td for td in td_mod.BRIDGED_TOOL_DEFS if td.name == "get_ui_node"),
    ]
    shadowed = plugin._register_bridged_tools(
        mcp,
        defs,
        hf_mod.make_bridged_tool,
        rm,
        {"get_ui_tree"},
    )
    tools = {tool.name: tool for tool in await mcp.list_tools()}

    assert shadowed == ["get_ui_tree"]
    assert tools["get_ui_tree"].description == "native UI handler"
    assert tools["get_ui_node"].parameters == bridged["get_ui_node"]["inputSchema"]
    result = await mcp.call_tool("get_ui_tree", {})
    assert result.structured_content == {"native": True}


async def test_bridged_handler_forwards_caller_arguments() -> None:
    mcp, _, rm, _ = await _register_all()

    await mcp.call_tool(
        "get_node",
        {"prefab_uuid": "p-1", "node_uuid": "n-1", "libdir": "lib"},
    )

    assert rm.calls[-1] == {
        "event": "get_node",
        "data": {"prefab_uuid": "p-1", "node_uuid": "n-1", "libdir": "lib"},
        "timeout": 10.0,
        "mutating": False,
    }


def test_generated_lua_contract_matches_catalog_registration(
    bridged: dict[str, dict[str, Any]],
) -> None:
    lua = harness.new_lua_runtime()
    lua.globals().M = lua.table()
    lua.execute(LUA_CONTRACT_PATH.read_text(encoding="utf-8"), name="21_tool_contract.lua")
    contract = lua.globals().M.tool_contract

    assert contract.tool_count == 118
    lua_tools = contract.tools
    lua_bridged = {name: row for name, row in lua_tools.items() if row.surface == "bridged"}
    assert set(lua_bridged) == set(bridged)

    for name, entry in bridged.items():
        row = lua_bridged[name]
        assert row.module == entry["module"], name
        assert row.symbol == entry["symbol"], name
        assert int(row.timeout) == entry["timeout"], name
        assert {key for key, _ in row.inputSchema.properties.items()} == set(
            entry["inputSchema"]["properties"]
        ), name


def test_module_order_and_bundle_carry_the_dispatcher() -> None:
    build_client = _load_module("build_client_registration", BUILD_SCRIPT)
    assert "21_tool_contract.lua" in build_client.MODULE_ORDER
    assert "21_bridge_dispatch.lua" in build_client.MODULE_ORDER
    assert "19_tools_ui.lua" not in build_client.MODULE_ORDER
    assert build_client.MODULE_ORDER.index(
        "21_tool_contract.lua"
    ) < build_client.MODULE_ORDER.index("21_bridge_dispatch.lua")

    bundle = CLIENT_LUA.read_text(encoding="utf-8")
    assert "M.bridge_dispatch = bridge_dispatch" in bundle
    assert "MiniWorldMCP.bridge = Bridge" in bundle
