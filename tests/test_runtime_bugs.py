"""Regression tests for the three confirmed runtime bugs (plan unit 3).

* ``SchemaExporter`` is a ``UGCClass`` singleton.  The engine's plain
  ``GetInst`` cannot see ``UGCClassList`` entries, so every lookup must go
  through ``UGCGetInst`` (or ``SchemaExporter:GetInst()``).  The fixture below
  models that production split faithfully: ``GetInst("SchemaExporter")``
  returns nil while ``UGCGetInst("SchemaExporter")`` resolves the class.
* The UI bridge used to call ``def.run(def, args)``; official UI defs take
  ``def.run(args)``, so every bridged UI tool saw the def table as its
  arguments.  The stub records the received ``args``.
* Malformed input (a missing required UI arg) must still come back as a
  structured ``{success=false, result=<message>}``.

The tests dispatch through ``MiniWorldMCP.dispatch`` rather than loading a
single source module, so they keep working when the planned bridge dispatcher
takes over UI registration (it calls ``def.run(args)`` too).
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import harness
import pytest

CLIENT_LUA = harness.PLUGIN_ROOT / "client.lua"

# The fake engine resolves every named instance through GetInst, which is more
# permissive than the game.  This bootstrap restores the real split and adds
# the UGCClass registration, a prefab and the UI module stub.
BOOTSTRAP_LUA = r"""
local engine = FAKE_ENGINE

-- SchemaExporter is registered via UGCClass("SchemaExporter"), so it lives in
-- UGCClassList and is reachable only through UGCGetInst / SchemaExporter:GetInst().
local schema = {
    componentCalls = 0,
    sceneCalls = 0,
    BuildComponentCatalog = function(self)
        self.componentCalls = self.componentCalls + 1
        return {
            Script = {
                displayName = "Script",
                sourceType = 1,
                properties = {
                    speed = {
                        default = 42,
                        sptype = 3,
                        sptype_name = "Int",
                        enumDef = nil,
                        itemType = nil,
                        itemType_name = nil,
                        customDef = nil,
                    },
                },
            },
        }
    end,
    BuildSceneDataTypeList = function(self)
        self.sceneCalls = self.sceneCalls + 1
        return {
            { type = 1, classname = "SceneDataInt", sptype = 3, sptype_name = "Int" },
        }
    end,
}

local SchemaClass = { instance = function() return schema end }
function SchemaClass:GetInst() return schema end
rawset(UGCClassList, "SchemaExporter", SchemaClass)

-- Production GetInst does not know UGCClass singletons.
engine.instances.SchemaExporter = nil
engine.classes.SchemaExporter = nil

function GetInst(name)
    engine:record("GetInst", { name = name })
    if name == "SchemaExporter" then return nil end
    return engine.instances[name]
end

function UGCGetInst(name)
    engine:record("UGCGetInst", { name = name })
    if name == "SchemaExporter" then
        local class = rawget(UGCClassList, name)
        return class and class:GetInst() or nil
    end
    return engine.instances[name]
end

SCHEMA_STUB = schema

-- A prefab with one component so get_component_schema_for_node resolves.
local prop = { name = "speed", __type__ = "Int", value = 7 }
local comp = {
    __name__ = "Script",
    name = "Script",
    displayName = "Script",
    properties = { prop },
}
function comp:GetProperty(property_name)
    if property_name == "speed" then return prop end
    return nil
end
local node = { uuid = "n-1", name = "Root", children = {}, components = { comp } }
function node:GetComponentByName(component_name)
    for _, c in ipairs(self.components) do
        if c.__name__ == component_name then return c end
    end
    return nil
end
engine.prefabs["p-1"] = { uuid = "p-1", name = "P", root = node }
ScenePrefabMgr.GetPrefabByUUID = function(self, libdir, uuid)
    return engine.prefabs[uuid]
end

-- Official UI module stub.  run(args) records the arguments it received.
local ui_received = {}
package.preload["luascript.ugc.mcp.tools.UINodeTools"] = function()
    return {
        get_ui_tree = {
            name = "get_ui_tree",
            inputSchema = {
                type = "object",
                properties = { uiid = { type = "string" } },
                required = { "uiid" },
            },
            run = function(args)
                ui_received.get_ui_tree = args
                return { uiid = args.uiid }
            end,
        },
        get_ui_node = {
            name = "get_ui_node",
            inputSchema = {
                type = "object",
                properties = { uiid = { type = "string" } },
                required = { "uiid" },
            },
            run = function(args)
                if not args.uiid then
                    return { __rpc_error = { code = -32602, message = "uiid required" } }
                end
                return { uiid = args.uiid }
            end,
        },
    }
end

UI_RECEIVED = ui_received
"""


@pytest.fixture
def client(lua_runtime: Any, fake_engine: Any) -> SimpleNamespace:
    # world_id 0 skips PlugMapDefaultLib during ensure_session.
    fake_engine.WorldMgr.world_id = 0
    fake_engine.install(lua_runtime.globals())
    lua_runtime.globals().FAKE_ENGINE = fake_engine
    lua_runtime.execute(BOOTSTRAP_LUA, name="runtime_bugs_bootstrap")
    mw = lua_runtime.execute(CLIENT_LUA.read_text(encoding="utf-8"), name="client.lua")
    return SimpleNamespace(lua=lua_runtime, mw=mw, engine=fake_engine)


def _dispatch(client: SimpleNamespace, tool: str, args: dict) -> Any:
    return client.mw.dispatch(tool, client.lua.table_from(args))


def test_list_component_types_resolves_ugc_singleton(client: SimpleNamespace) -> None:
    result = _dispatch(client, "list_component_types", {"include_schema": True})

    assert result.success is True, result.result
    assert result.result.detail == "full"
    assert result.result.total == 1
    assert result.result.components["Script"].displayName == "Script"
    assert client.lua.globals().SCHEMA_STUB.componentCalls == 1

    calls = list(client.engine.calls.values())
    lookups = [call.args.name for call in calls if call.name == "UGCGetInst"]
    assert "SchemaExporter" in lookups
    # The broken lookup must never be consulted for a UGCClass singleton.
    failed = [
        call for call in calls if call.name == "GetInst" and call.args.name == "SchemaExporter"
    ]
    assert failed == []


def test_list_component_types_defaults_to_names_only(client: SimpleNamespace) -> None:
    result = _dispatch(client, "list_component_types", {})

    assert result.success is True, result.result
    assert result.result.detail == "names"
    assert result.result.components[1] == "Script"


def test_list_scene_data_types_resolves_ugc_singleton(client: SimpleNamespace) -> None:
    result = _dispatch(client, "list_scene_data_types", {})

    assert result.success is True, result.result
    types = result.result.types
    assert types[1].classname == "SceneDataInt"
    assert types[1].sptype_name == "Int"
    assert client.lua.globals().SCHEMA_STUB.sceneCalls == 1


def test_get_component_schema_for_node_resolves_ugc_singleton(
    client: SimpleNamespace,
) -> None:
    result = _dispatch(
        client,
        "get_component_schema_for_node",
        {
            "prefab_uuid": "p-1",
            "node_uuid": "n-1",
            "component_name": "Script",
            "libdir": "lib",
        },
    )

    assert result.success is True, result.result
    assert result.result.component_name == "Script"
    assert result.result.displayName == "Script"
    speed = result.result.properties["speed"]
    assert speed.type == "Int"
    assert speed.current_value == 7
    assert speed.default == 42
    assert speed.sptype_name == "Int"


def test_missing_schema_exporter_is_still_a_structured_error(
    lua_runtime: Any, client: SimpleNamespace
) -> None:
    """No silent fallback: removing the class leaves the existing error."""
    lua_runtime.execute("rawset(UGCClassList, 'SchemaExporter', nil)")

    result = _dispatch(client, "list_scene_data_types", {})

    assert result.success is False
    assert result.result == "SchemaExporter not available"


def test_ui_tool_receives_args_table(client: SimpleNamespace) -> None:
    result = _dispatch(client, "get_ui_tree", {"uiid": "ui-1"})

    assert result.success is True, result.result
    assert result.result.uiid == "ui-1"
    assert client.lua.globals().UI_RECEIVED.get_ui_tree.uiid == "ui-1"


def test_ui_tool_missing_arg_is_a_structured_error(client: SimpleNamespace) -> None:
    result = _dispatch(client, "get_ui_node", {})

    assert result.success is False
    assert isinstance(result.result, str)
    assert "uiid required" in result.result
