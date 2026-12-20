from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import harness
import pytest

CLIENT_LUA = harness.PLUGIN_ROOT / "client.lua"

BASE_LUA = r"""
UgcAssetType = {
    PREFAB = 1, ENVSET = 2, FILTERSET = 3, MATERIAL = 4, EFFECT = 5,
    SCRIPT = 7, TRIGGER = 8, UITEPLATE = 9, UITEMPLATE = 10,
    EMITTERSET = 22, AI = 100,
}
ComponentSourceType = { ScriptDev = 1, TriggerDev = 2 }
ObjType = { World = 1, Entity = 2, Block = 3, Item = 4 }
ComponentRunEnv = { RunAndEdit = 1, OnlyEdit = 2, OnlyRun = 3 }
VisualCodeDef = { ActorToObjType = 100 }
"""


def _load_client(lua: Any, engine: Any) -> SimpleNamespace:
    engine.WorldMgr.world_id = 1001
    engine.install(lua.globals())
    lua.globals().FAKE_ENGINE = engine
    lua.execute(BASE_LUA, name="real_device_fixes_base")
    lua.execute("FAKE_ENGINE.ScenePrefabMgr.PlugMapDefaultLib = function(self, owid) end")
    lua.execute(
        "FAKE_ENGINE.ScenePrefabMgr.GenMapDefaultLibDir = function(self, owid) return 'lib' end"
    )
    lua.execute(
        "FAKE_ENGINE.ScenePrefabMgr.GetPrefabByUUID = function(self, libdir, uuid) "
        "return FAKE_ENGINE.prefabs[uuid] end"
    )
    mw = lua.execute(CLIENT_LUA.read_text(encoding="utf-8"), name="client.lua")
    return SimpleNamespace(lua=lua, mw=mw, engine=engine)


@pytest.fixture
def client(lua_runtime: Any, fake_engine: Any) -> SimpleNamespace:
    return _load_client(lua_runtime, fake_engine)


def _dispatch(client: SimpleNamespace, tool: str, args: dict[str, Any] | None = None) -> Any:
    return client.mw.dispatch(tool, client.lua.table_from(args or {}))


def _install_resource_prefab(client: SimpleNamespace, prop: Any) -> Any:
    client.lua.execute(
        """
        local p = {
            uuid = "p-arr",
            name = "P",
            root = {
                uuid = "n-root",
                name = "Root",
                children = {},
                components = {
                    {
                        __name__ = "Script",
                        name = "Script",
                        properties = {},
                        GetProperty = function(self, name)
                            for _, prop in ipairs(self.properties) do
                                if prop.name == name then return prop end
                            end
                            return nil
                        end,
                    },
                },
            },
        }
        function p.root.GetComponentByName(self, name)
            for _, c in ipairs(self.components) do
                if c.__name__ == name then return c end
            end
            return nil
        end
        FAKE_ENGINE.prefabs["p-arr"] = p
        ARRAY_PREFAB = p
        """
    )
    comp = client.lua.globals().ARRAY_PREFAB.root.components[1]
    comp.properties[1] = prop
    return comp


def test_emitter_module_boolean_does_not_crash(client: SimpleNamespace) -> None:
    client.lua.execute(
        "UgcAssetType.EMITTERSET = 22; "
        "package.preload['luascript.ugc.framework.mod.emmiter.EmitterEdit'] = function() "
        "  return true end"
    )
    result = _dispatch(client, "create_config_asset", {"asset_kind": "emitter"})
    assert result.success is False
    assert result.error.code == "TOOL_UNAVAILABLE"
    assert "INTERNAL_ERROR" not in result.result


def _array_property_lua(lua: Any) -> Any:
    return lua.eval(
        """
        (function()
            local calls = {}
            local prop = {
                name = "items",
                __type__ = "Array",
                itemtype = 0,
                value = {},
                customDef = { large = string.rep("x", 2048) },
            }
            function prop:GetItems() return self.value end
            function prop:GetItemtype() return self.itemtype end
            function prop:CreateItem(index, replace)
                calls.create = (calls.create or 0) + 1
                local item = { __type__ = "CustomData", value = {} }
                if index ~= nil then
                    self.value[index] = item
                else
                    self.value[#self.value + 1] = item
                end
                return item
            end
            function prop:SetItemValue(index, value)
                if self.value[index] then self.value[index].value = value end
                return true
            end
            function prop:RemoveItem(index)
                table.remove(self.value, index)
                return false -- engine returns false without a runtime parent
            end
            function prop:SetItemMemberValue(index, key, value)
                if not self.value[index] then return false end
                self.value[index][key] = value
                return true
            end
            ARRAY_CALLS = calls
            return prop
        end)()
        """
    )


def test_array_add_rejects_out_of_range_index(client: SimpleNamespace) -> None:
    prop = _array_property_lua(client.lua)
    _install_resource_prefab(client, prop)

    result = _dispatch(
        client,
        "array_op",
        {
            "prefab_uuid": "p-arr",
            "node_uuid": "n-root",
            "component_name": "Script",
            "property_name": "items",
            "action": "add",
            "index": 5,
        },
    )

    assert result.success is False
    assert result.error.code == "INVALID_PARAMS"
    assert "out of range" in result.error.message
    assert client.lua.globals().ARRAY_CALLS.create is None
    assert prop.GetItems(prop)[1] is None


def test_array_add_keeps_items_contiguous(client: SimpleNamespace) -> None:
    prop = _array_property_lua(client.lua)
    _install_resource_prefab(client, prop)

    first = _dispatch(
        client,
        "array_op",
        {
            "prefab_uuid": "p-arr",
            "node_uuid": "n-root",
            "component_name": "Script",
            "property_name": "items",
            "action": "add",
            "index": 1,
        },
    )
    second = _dispatch(
        client,
        "array_op",
        {
            "prefab_uuid": "p-arr",
            "node_uuid": "n-root",
            "component_name": "Script",
            "property_name": "items",
            "action": "add",
            "index": 2,
        },
    )

    assert first.success is True, first.result
    assert second.success is True, second.result
    assert second.result.array.total == 2
    assert second.result.array["items"][1]["type"] is not None
    assert second.result.array["items"][2]["type"] is not None


def test_array_remove_accepts_false_when_item_was_removed(client: SimpleNamespace) -> None:
    prop = _array_property_lua(client.lua)
    _install_resource_prefab(client, prop)
    _dispatch(
        client,
        "array_op",
        {
            "prefab_uuid": "p-arr",
            "node_uuid": "n-root",
            "component_name": "Script",
            "property_name": "items",
            "action": "add",
            "index": 1,
        },
    )

    removed = _dispatch(
        client,
        "array_op",
        {
            "prefab_uuid": "p-arr",
            "node_uuid": "n-root",
            "component_name": "Script",
            "property_name": "items",
            "action": "remove",
            "index": 1,
        },
    )

    assert removed.success is True, removed.result
    assert removed.result.removed is True
    assert removed.result.runtime_synced is False
    assert removed.result.array.total == 0

    again = _dispatch(
        client,
        "array_op",
        {
            "prefab_uuid": "p-arr",
            "node_uuid": "n-root",
            "component_name": "Script",
            "property_name": "items",
            "action": "remove",
            "index": 1,
        },
    )
    assert again.success is False
    assert again.error.code == "INVALID_PARAMS"


def test_array_custom_def_is_opt_in_and_unknown_action_is_invalid_params(
    client: SimpleNamespace,
) -> None:
    prop = _array_property_lua(client.lua)
    _install_resource_prefab(client, prop)

    base = {
        "prefab_uuid": "p-arr",
        "node_uuid": "n-root",
        "component_name": "Script",
        "property_name": "items",
    }
    listed = _dispatch(client, "array_op", {**base, "action": "list"})
    included = _dispatch(client, "array_op", {**base, "action": "list", "include_custom_def": True})
    unknown = _dispatch(client, "array_op", {**base, "action": "bogus"})

    assert listed.success is True, listed.result
    assert listed.result.array.customDef is None
    assert included.result.array.customDef.large is not None
    assert unknown.success is False
    assert unknown.error.code == "INVALID_PARAMS"


def test_set_property_enum_accepts_names_and_rejects_out_of_range(client: SimpleNamespace) -> None:
    client.lua.execute(
        """
        package.preload["cjson"] = function() return { encode = function() return "{}" end,
            decode = function() return {} end, null = nil } end
        PhysicsType = { None = 0, Dynamic = 1, Static = 2, Trigger = 3 }
        """
    )
    prop = client.lua.eval(
        """
        (function()
            local prop = {
                name = "physicsType",
                __type__ = "Enum",
                value = 0,
                enumDef = { None = 0, Dynamic = 1, Static = 2, Trigger = 3 },
            }
            function prop:GetValue() return self.value end
            function prop:SetValue(v) self.value = v end
            return prop
        end)()
        """
    )
    _install_resource_prefab(client, prop)

    args = {
        "prefab_uuid": "p-arr",
        "node_uuid": "n-root",
        "component_name": "Script",
        "property_name": "physicsType",
    }
    by_name = _dispatch(client, "set_property", {**args, "value": "Trigger"})
    assert by_name.success is True, by_name.result
    assert by_name.result.applied.value == 3
    assert prop.GetValue(prop) == 3

    bad_value = _dispatch(client, "set_property", {**args, "value": 99})
    assert bad_value.success is False
    assert bad_value.error.code == "INVALID_PARAMS"
    assert prop.GetValue(prop) == 3

    bad_name = _dispatch(client, "set_property", {**args, "value": "Explode"})
    assert bad_name.success is False
    assert bad_name.error.code == "INVALID_PARAMS"


def test_set_property_enum_reads_schema_exporter_catalog(client: SimpleNamespace) -> None:
    enum_def = client.lua.table(**{"None": 0, "Dynamic": 1, "Static": 2, "Trigger": 3})
    registry = client.lua.table(
        Script=client.lua.table(
            properties=client.lua.table(physicsType=client.lua.table(enumDef=enum_def))
        )
    )

    def build(self: Any) -> Any:
        return registry

    client.engine.instances["SchemaExporter"] = client.lua.table(BuildComponentCatalog=build)
    prop = client.lua.eval(
        """
        (function()
            local prop = { name = "physicsType", __type__ = "Enum", value = 0 }
            function prop:GetValue() return self.value end
            function prop:SetValue(v) self.value = v end
            return prop
        end)()
        """
    )
    _install_resource_prefab(client, prop)

    result = _dispatch(
        client,
        "set_property",
        {
            "prefab_uuid": "p-arr",
            "node_uuid": "n-root",
            "component_name": "Script",
            "property_name": "physicsType",
            "value": "Static",
        },
    )
    assert result.success is True, result.result
    assert prop.GetValue(prop) == 2


def test_get_component_code_missing_is_not_found(client: SimpleNamespace) -> None:
    mgr = client.lua.table(ReadDataAsString=lambda _self, _cid, _mid: (None, None))
    client.lua.globals().UGCMapResourceMgr = mgr
    client.engine.instances["UGCMapResourceMgr"] = mgr
    result = _dispatch(client, "get_component_code", {"component_id": "missing-cmp"})
    assert result.success is False
    assert result.error.code == "NOT_FOUND"
    assert "failed to read component code" in result.result


def test_ui_node_add_unknown_parent_is_not_found_before_official_runs(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        """
        UI_ADD_CALLS = 0
        package.preload["luascript.ugc.mcp.tools.UIEditorResolver"] = function()
            return {
                ResolveModel = function() return { id = "model" } end,
                FindNode = function(_model, node_id)
                    if node_id == "root" then return { id = "root" } end
                    return nil
                end,
            }
        end
        package.preload["luascript.ugc.mcp.tools.UINodeTools"] = function()
            return {
                add_ui_node = {
                    name = "add_ui_node",
                    run = function(args)
                        UI_ADD_CALLS = UI_ADD_CALLS + 1
                        return { created = true, ui_type = args.ui_type }
                    end,
                },
            }
        end
        """
    )

    bad = _dispatch(
        client,
        "add_ui_node",
        {"uiid": "ui-1", "parent_id": "no-such-parent", "ui_type": "label"},
    )
    good = _dispatch(
        client,
        "add_ui_node",
        {"uiid": "ui-1", "parent_id": "root", "ui_type": "label"},
    )

    assert bad.success is False
    assert bad.error.code == "NOT_FOUND"
    assert "parent_id not found" in bad.error.message
    assert good.success is True
    assert client.lua.globals().UI_ADD_CALLS == 1


def test_get_preset_unknown_is_not_found(client: SimpleNamespace) -> None:
    client.lua.execute(
        "package.preload['luascript.ugc.mcp.tools.PrefabPresetDef'] = function() "
        "  return { Find = function() return nil end, List = function() return {} end } "
        "end"
    )
    result = _dispatch(client, "get_preset", {"preset_id": "missing"})
    assert result.success is False
    assert result.error.code == "NOT_FOUND"
