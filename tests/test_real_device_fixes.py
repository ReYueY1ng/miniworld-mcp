from __future__ import annotations

import json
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
    lua.globals().MiniWorldMCP = mw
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
    assert "array length 0" in result.error.message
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


def test_array_set_member_rejects_unknown_member_name(client: SimpleNamespace) -> None:
    client.lua.execute(
        """
        ARRAY_CALLS = {}
        local prop = {
            name = "items", __type__ = "Array", itemtype = 28,
            value = { { __type__ = "CustomData", value = { fieldA = "", fieldB = 0 } } },
        }
        function prop:GetItems() return self.value end
        function prop:GetItemtype() return self.itemtype end
        function prop:SetItemMemberValue(index, key, value)
            ARRAY_CALLS.set_member = true
            self.value[index].value[key] = value
            return true
        end
        ARRAY_PROP = prop
        """
    )
    _install_resource_prefab(client, client.lua.globals().ARRAY_PROP)

    result = _dispatch(
        client,
        "array_op",
        {
            "prefab_uuid": "p-arr",
            "node_uuid": "n-root",
            "component_name": "Script",
            "property_name": "items",
            "action": "set_member",
            "index": 1,
            "member_name": "nope",
            "value": 1,
        },
    )

    assert result.success is False
    assert result.error.code == "INVALID_PARAMS"
    assert "unknown member_name" in result.error.message
    assert client.lua.globals().ARRAY_CALLS.set_member is None


def test_read_debug_log_rejects_invalid_script_type_and_level(client: SimpleNamespace) -> None:
    bad_type = _dispatch(client, "read_debug_log", {"script_type": "bogus"})
    assert bad_type.success is False
    assert bad_type.error.code == "INVALID_PARAMS"
    assert "script_type" in bad_type.error.message

    bad_level = _dispatch(client, "read_debug_log", {"level": 999})
    assert bad_level.success is False
    assert bad_level.error.code == "INVALID_PARAMS"
    assert "level" in bad_level.error.message


def test_asset_and_component_argument_errors_are_invalid_params(client: SimpleNamespace) -> None:
    client.lua.execute(
        "UGCResourceDef = { MaterialType = { object = 3 } }; "
        "UGCGetInst = function(name) return nil end"
    )
    material = _dispatch(client, "create_material_asset", {"material_kind": "bogus"})
    assert material.success is False
    assert material.error.code == "INVALID_PARAMS"
    assert "unknown material_kind" in material.error.message

    config = _dispatch(client, "create_config_asset", {"asset_kind": "bogus"})
    assert config.success is False
    assert config.error.code == "INVALID_PARAMS"
    assert "unknown asset_kind" in config.error.message

    trigger = _dispatch(client, "create_trigger_component", {"name": "t", "open_editor": False})
    assert trigger.success is False
    assert trigger.error.code == "INVALID_PARAMS"

    client.lua.execute("DUMMY_PROP = { name = 'dummy', __type__ = 'Number', value = 0 }")
    _install_resource_prefab(client, client.lua.globals().DUMMY_PROP)
    client.lua.execute("ARRAY_PREFAB.root.CreateComponent = function() return nil end")
    component = _dispatch(
        client,
        "add_component",
        {"prefab_uuid": "p-arr", "node_uuid": "n-root", "component_name": "NoSuch"},
    )
    assert component.success is False
    assert component.error.code == "INVALID_PARAMS"


def test_bridged_ui_and_capability_responses_are_normalized(client: SimpleNamespace) -> None:
    client.lua.execute(
        """
        FAKE_ENGINE.instances.UIEditorModelManager = {
            getEditorModel = function(_self, uiid)
                if uiid == "ui-1" then
                    return { getUINodeData = function()
                        return { pDevUINode = {}, children = { {} } } end }
                end
            end,
        }
        local editor = {}
        function editor:getName() return "UIEditorNode" end
        function editor:isVisible() return true end
        function editor:numChildren() return 0 end
        local groot = {}
        function groot:getName() return "" end
        function groot:numChildren() return 1 end
        function groot:getChildAt(i) if i == 0 then return editor end end
        GRoot = { getInstance = function() return groot end }
        package.preload["luascript.ugc.mcp.tools.UINodeTools"] = function()
            return {
                get_ui_tree = { name = "get_ui_tree", run = function(args)
                    return {
                        uiid = args.uiid,
                        root = {
                            id = "root", child_ids = {},
                            children = { { id = "n1", children = {}, child_ids = {} } },
                        },
                    }
                end },
                set_ui_node_props = { name = "set_ui_node_props", run = function(args)
                    return {
                        uiid = args.uiid, node_id = args.node_id, applied = {},
                        failed = { { property = "bogus", error = "unsupported property: bogus" } },
                    }
                end },
                add_ui_node = { name = "add_ui_node", run = function(args)
                    return {
                        uiid = args.uiid,
                        node = { id = "n2", children = {}, child_ids = {} },
                    }
                end },
            }
        end
        package.preload["luascript.ugc.mcp.tools.PrefabCapabilityTools"] = function()
            return {
                list_prefab_capabilities = { name = "list_prefab_capabilities", run = function()
                    return {
                        notes = { "poll wait_resource_saved with request_id" },
                        resource_tools = {
                            { name = "list_map_resources", display = "List" },
                            { name = "wait_resource_saved", display = "Poll" },
                        },
                        editor_project_assets = {
                            { kind = "ui_project", tool = "create_ui_project",
                              assetType = "PREFAB", assetTypeId = 7 },
                        },
                        component_assets = {
                            { kind = "script_component", tool = "create_script_component" },
                        },
                    }
                end },
            }
        end
        """
    )

    tree = _dispatch(client, "get_ui_tree", {"uiid": "ui-1"})
    assert tree.success is True, tree.result
    root_child_ids = tree.result.root["child_ids"]
    assert root_child_ids["__mcp_empty_array"] is True
    leaf = tree.result.root["children"][1]
    assert leaf["children"]["__mcp_empty_array"] is True
    assert leaf["child_ids"]["__mcp_empty_array"] is True

    added = _dispatch(client, "add_ui_node", {"uiid": "ui-1", "ui_type": "label"})
    assert added.success is True, added.result
    added_node = added.result["node"]
    assert added_node["children"]["__mcp_empty_array"] is True
    assert added_node["child_ids"]["__mcp_empty_array"] is True

    rejected = _dispatch(
        client,
        "set_ui_node_props",
        {"uiid": "ui-1", "node_id": "n1", "props": {"bogus": 1}},
    )
    assert rejected.success is False
    assert rejected.error.code == "INVALID_PARAMS"
    assert "no UI properties applied" in rejected.error.message

    capability = _dispatch(client, "list_prefab_capabilities", {"category": "prefab"})
    assert capability.success is True, capability.result
    resource_tools = capability.result["resource_tools"]
    assert resource_tools[1].name == "list_resources"
    assert resource_tools[2].name == "wait_saved"
    assert "wait_saved" in capability.result["notes"][1]
    ui_asset = capability.result["editor_project_assets"][1]
    assert ui_asset.assetType == "UI"
    assert ui_asset.tool == "ui_project"
    assert capability.result["component_assets"][1].tool == "create_component"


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
        FAKE_ENGINE.instances.UIEditorModelManager = {
            getEditorModel = function(_self, uiid)
                if uiid == "ui-1" then
                    return { getUINodeData = function()
                        return { pDevUINode = {}, children = { {} } } end }
                end
            end,
        }
        local editor = {}
        function editor:getName() return "UIEditorNode" end
        function editor:isVisible() return true end
        function editor:numChildren() return 0 end
        local groot = {}
        function groot:getName() return "" end
        function groot:numChildren() return 1 end
        function groot:getChildAt(i) if i == 0 then return editor end end
        GRoot = { getInstance = function() return groot end }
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


def test_preset_wait_prefers_wait_prefab_saved(client: SimpleNamespace) -> None:
    client.lua.execute(
        "PRESETS = { mk = { id = 'mk', kind = 'prefab', root = {}, "
        "  create = { tool = 'fake_create', args = {} } } } "
        "package.preload['luascript.ugc.mcp.tools.PrefabPresetDef'] = function() "
        "  return { Find = function(id) return PRESETS[id] end } "
        "end "
        "MiniWorldMCP.tools.fake_create = function(args) "
        "  return { success = true, result = { prefab = { uuid = 'p-1' } } } "
        "end "
        "MiniWorldMCP.tools.list_nodes = function(args) "
        "  return { success = true, result = { root_uuid = 'root', total = 1 } } "
        "end "
        "PRESET_CALLS = { wait_prefab = 0, wait_saved = 0 } "
        "MiniWorldMCP.tools.wait_prefab_saved = function(args) "
        "  PRESET_CALLS.wait_prefab = PRESET_CALLS.wait_prefab + 1 "
        "  PRESET_CALLS.prefab_uuid = args.uuid "
        "  return { success = true, result = { ready = true, memory_ready = true, "
        "    resource_data_ready = true } } "
        "end "
        "MiniWorldMCP.tools.wait_saved = function(args) "
        "  PRESET_CALLS.wait_saved = PRESET_CALLS.wait_saved + 1 "
        "  return { success = true, result = { ready = false } } "
        "end"
    )

    result = _dispatch(
        client,
        "create_from_preset",
        {
            "preset_id": "mk",
            "validate": False,
            "save": False,
            "wait_saved": True,
        },
    )

    assert result.success is True, result.result
    assert result.result.wait_saved.ready is True
    assert client.lua.globals().PRESET_CALLS.wait_prefab == 1
    assert client.lua.globals().PRESET_CALLS.wait_saved == 0
    assert client.lua.globals().PRESET_CALLS.prefab_uuid == "p-1"


def _install_resource_world(client: SimpleNamespace) -> None:
    client.lua.execute(
        r"""
        RES_CALLS = {
            map_deleted = {}, dirs_deleted = {}, ui_models = {},
            ui_objects = {}, ai_deleted = {}, file_deleted = {},
        }

        local rows = {
            prefab1 = { uniqueID = "prefab1", resourceID = 400001, uuid = "r0_111",
                resourceName = "audit_prefab", assetType = 1, firstClassify = 2,
                secondClassify = 19, libraryId = 1, fileData = { tag = "one" } },
            prefab1ghost = { uniqueID = "prefab1ghost", resourceID = 400001, uuid = "r0_111",
                resourceName = "audit_prefab", assetType = nil, libraryId = 1 },
            prefab2 = { uniqueID = "prefab2", resourceID = 400002, uuid = "r0_222",
                resourceName = "audit_prefab2", assetType = 1, firstClassify = 2,
                secondClassify = 19, libraryId = 1 },
            prefab3 = { uniqueID = "prefab3", resourceID = 400003, uuid = "r0_333",
                resourceName = "audit_prefab3", assetType = 1, firstClassify = 2,
                secondClassify = 19, libraryId = 1 },
            ui1 = { uniqueID = "ui1", resourceID = "ui-uuid", uuid = "ui-uuid",
                resourceName = "audit_ui", assetType = 1, firstClassify = 5,
                secondClassify = 19, libraryId = 1 },
            ai1 = { uniqueID = "ai1", resourceID = "ai-uuid", uuid = "ai-uuid",
                resourceName = "audit_ai", assetType = 100, firstClassify = 7,
                secondClassify = 19, libraryId = 1 },
        }

        local dataMgr = {
            datas = rows,
            curLibrary = 1,
            GetResDataByuuid = function(self, uuid)
                local target = tostring(uuid)
                for _, row in pairs(self.datas) do
                    if tostring(row.uuid or "") == target
                        or tostring(row.resourceID or "") == target
                        or tostring(row.id or "") == target then
                        return row
                    end
                end
            end,
            DeleteResourceData = function(self, list)
                for _, row in ipairs(list) do
                    for key, value in pairs(self.datas) do
                        if value == row then self.datas[key] = nil end
                    end
                    RES_CALLS.data_deleted = (RES_CALLS.data_deleted or 0) + 1
                end
            end,
            DeleteResDataByuniqueID = function(self, uniqueID)
                self.datas[uniqueID] = nil
                RES_CALLS.by_unique = (RES_CALLS.by_unique or 0) + 1
            end,
        }
        FAKE_ENGINE.instances["ResourceDataMgr"] = dataMgr

        local mapRows = {
            { id = "r0_111", resourceID = "r0_111", resourceName = "audit_prefab",
              assetType = 1, firstClassify = 2, folderIdx = 119, pType = 1 },
            { id = "r0_222", resourceID = "r0_222", resourceName = "audit_prefab2",
              assetType = 1, firstClassify = 2, folderIdx = 119, pType = 1 },
            { id = "r0_333", resourceID = "r0_333", resourceName = "audit_prefab3",
              assetType = 1, firstClassify = 2, folderIdx = 119, pType = 1 },
            { id = "ui-uuid", resourceID = "ui-uuid", resourceName = "audit_ui",
              assetType = 1, firstClassify = 5, folderIdx = 119, pType = 1 },
            { id = "ai-uuid", resourceID = "ai-uuid", resourceName = "audit_ai",
              assetType = 100, firstClassify = 7, folderIdx = 119 },
        }
        local resPoint = {
            GetResCount = function(self, assetType)
                local n = 0
                for _, row in ipairs(mapRows) do
                    if row.assetType == assetType then n = n + 1 end
                end
                return n
            end,
            GetResBase = function(self, assetType, index)
                local found = {}
                for _, row in ipairs(mapRows) do
                    if row.assetType == assetType then found[#found + 1] = row end
                end
                local row = found[index + 1]
                if row then return { info = row } end
            end,
        }
        local curMap = {
            GetMapResPoint = function() return resPoint end,
            ResToAssetType = function(self, rb) return rb end,
            ConverResBaseToInfo = function(self, rb) return rb.info end,
            GetResourceBaseInfo = function(self, uuid)
                for _, row in ipairs(mapRows) do
                    if tostring(row.id) == tostring(uuid)
                        or tostring(row.resourceID) == tostring(uuid) then
                        return row
                    end
                end
            end,
        }
        local mapMgr = {
            GetCurMap = function() return curMap end,
            DeleteAsset = function(self, resId, assetType)
                table.insert(RES_CALLS.map_deleted, { resId = resId, assetType = assetType })
                return true
            end,
        }
        FAKE_ENGINE.instances["UGCMapResourceMgr"] = mapMgr

        local spm = FAKE_ENGINE.instances["ScenePrefabMgr"]
        spm.logoned = true
        spm.LibDB = { lib1 = {
            ["r0_111"] = { uuid = "r0_111", name = "audit_prefab", uin = 10001, libdir = "lib1" },
        } }
        spm.curPrefab = nil
        spm.DeletePrefab = function(self, libdir, uuid)
            RES_CALLS.prefab_delete = { libdir = libdir, uuid = uuid }
            if self.LibDB[libdir] then self.LibDB[libdir][uuid] = nil end
            return true
        end

        FAKE_ENGINE.instances["SceneTreeFileMgr"] = {
            DeleteFile = function(self, uuid, assetType)
                table.insert(RES_CALLS.file_deleted, { uuid = uuid, assetType = assetType })
                return true
            end,
        }
        FAKE_ENGINE.instances["UgcFileSystem"] = {
            DeleteDir = function(self, path)
                table.insert(RES_CALLS.dirs_deleted, path)
                return true
            end,
        }
        FAKE_ENGINE.instances["UIEditorModelManager"] = {
            delModOrMapModel = function(self, uiid)
                table.insert(RES_CALLS.ui_models, { op = "delModOrMapModel", uiid = uiid })
            end,
            delTotalModel = function(self, uiid)
                table.insert(RES_CALLS.ui_models, { op = "delTotalModel", uiid = uiid })
            end,
        }
        FAKE_ENGINE.instances["UIObjectMgr"] = {
            DeleteUIProject = function(self, uiid)
                table.insert(RES_CALLS.ui_objects, uiid)
            end,
        }
        FAKE_ENGINE.instances["AIProjectManager"] = {
            LibDB = { ["data/w1001/CustomAI"] = { { uuid = "ai-uuid" } } },
            DeleteProject = function(self, libdir, uuid)
                table.insert(RES_CALLS.ai_deleted, { libdir = libdir, uuid = uuid })
                self.LibDB[libdir] = nil
                return true
            end,
        }
        """
    )


def test_list_resources_merges_cfg_uuid_and_drops_ghosts(client: SimpleNamespace) -> None:
    _install_resource_world(client)

    listed = _dispatch(client, "list_resources", {"name_prefix": "audit_prefab"})

    assert listed.success is True, listed.result
    assert listed.result.total == 3
    resources = listed.result["resources"]
    rows = [resources[i] for i in range(1, len(resources) + 1)]
    assert len(rows) == 3
    by_uuid = {str(row.uuid): row for row in rows}
    assert set(by_uuid) == {"r0_111", "r0_222", "r0_333"}
    first = by_uuid["r0_111"]
    assert first.cfgId == 400001
    alias_table = first["aliasIds"]
    aliases = {str(alias_table[i]) for i in range(1, len(alias_table) + 1)}
    assert "400001" in aliases
    assert "r0_111" in aliases

    by_cfg = _dispatch(client, "list_resources", {"uuid": "400001"})
    assert by_cfg.success is True
    assert by_cfg.result.found is True
    assert by_cfg.result.resource.uuid == "r0_111"

    by_real = _dispatch(client, "list_resources", {"uuid": "r0_111"})
    assert by_real.success is True
    assert by_real.result.found is True


def test_accept_resources_uses_prefab_uuid_not_cfg_id(client: SimpleNamespace) -> None:
    _install_resource_world(client)
    client.lua.execute(
        "ACCEPT_UUIDS = {} "
        "MiniWorldMCP.tools.validate_prefab = function(args) "
        "  ACCEPT_UUIDS[#ACCEPT_UUIDS + 1] = tostring(args.prefab_uuid) "
        "  return { success = true, result = { ok = true, "
        "    counts = { errors = 0, warnings = 0 } } } "
        "end "
        "MiniWorldMCP.tools.wait_saved = function(args) "
        "  return { success = true, result = { ready = true, found = true } } "
        "end "
        "MiniWorldMCP.tools.find_prefab_refers = function(args) "
        "  return { success = true, result = { refers = {}, total = 0 } } "
        "end "
        "MiniWorldMCP.tools.list_nodes = function(args) "
        "  return { success = true, result = { root_uuid = 'root', total = 1 } } "
        "end "
        "MiniWorldMCP.tools.list_node_components = function(args) "
        "  return { success = true, result = { components = {}, total = 0 } } "
        "end"
    )

    result = _dispatch(
        client, "accept_resources_by_prefix", {"name_prefix": "audit_prefab", "strict": True}
    )

    assert result.success is True, result.result
    assert result.result.summary.passed == 3
    assert result.result.summary.failed == 0
    assert result.result.summary.manual_required == 0
    called = [client.lua.globals().ACCEPT_UUIDS[i] for i in range(1, 4)]
    assert set(called) == {"r0_111", "r0_222", "r0_333"}


def test_list_resources_keeps_distinct_cfgless_resources_separate(
    client: SimpleNamespace,
) -> None:
    _install_resource_world(client)
    client.lua.execute(
        """
        local datas = FAKE_ENGINE.instances.ResourceDataMgr.datas
        datas.cfgfree1 = { uniqueID = "cfgfree1", uuid = "r7_aaa",
            resourceName = "audit_cfgfree_one", assetType = 1,
            firstClassify = 2, secondClassify = 119 }
        datas.cfgfree2 = { uniqueID = "cfgfree2", uuid = "r7_bbb",
            resourceName = "audit_cfgfree_two", assetType = 1,
            firstClassify = 2, secondClassify = 119 }
        """
    )

    listed = _dispatch(client, "list_resources", {"name_contains": "audit_cfgfree"})

    assert listed.success is True, listed.result
    assert listed.result.total == 2
    resources = listed.result["resources"]
    rows = [resources[i] for i in range(1, len(resources) + 1)]
    by_name = {str(row.name): row for row in rows}
    assert set(by_name) == {"audit_cfgfree_one", "audit_cfgfree_two"}
    assert str(by_name["audit_cfgfree_one"].uuid) == "r7_aaa"
    assert str(by_name["audit_cfgfree_two"].uuid) == "r7_bbb"
    aliases = by_name["audit_cfgfree_one"]["aliasIds"]
    alias_values = {str(aliases[i]) for i in range(1, len(aliases) + 1)}
    assert "r7_bbb" not in alias_values


def test_list_resources_merge_keeps_individual_sources_without_combined_entries(
    client: SimpleNamespace,
) -> None:
    _install_resource_world(client)
    client.lua.execute(
        """
        local datas = FAKE_ENGINE.instances.ResourceDataMgr.datas
        datas.prefab1extra = { uniqueID = "prefab1extra", resourceID = 400001, uuid = "r0_111",
            resourceName = "audit_prefab", assetType = 1, firstClassify = 2,
            secondClassify = 19, libraryId = 1 }
        local curMap = FAKE_ENGINE.instances.UGCMapResourceMgr:GetCurMap()
        local oldRP = curMap:GetMapResPoint()
        local extraMapRow = { id = "r0_111", resourceID = "r0_111",
            resourceName = "audit_prefab", assetType = 1, firstClassify = 2,
            folderIdx = 119, pType = 1 }
        local newRP = {
            GetResCount = function(_, at)
                local n = oldRP:GetResCount(at)
                if at == 1 then n = n + 1 end
                return n
            end,
            GetResBase = function(_, at, i)
                local n = oldRP:GetResCount(at)
                if i < n then return oldRP:GetResBase(at, i) end
                if at == 1 and i == n then return { info = extraMapRow } end
                return nil
            end,
        }
        curMap.GetMapResPoint = function() return newRP end
        """
    )

    listed = _dispatch(client, "list_resources", {"name": "audit_prefab"})

    assert listed.success is True, listed.result
    assert listed.result.total == 1
    row = listed.result["resources"][1]
    sources_table = row["sources"]
    sources = [str(sources_table[i]) for i in range(1, len(sources_table) + 1)]
    assert sorted(sources) == ["ResourceDataMgr", "UGCMapResource"]
    assert all("," not in source for source in sources)
    source_ids = row["sourceIds"]
    assert str(source_ids["ResourceDataMgr"]) == "r0_111"
    assert str(source_ids["UGCMapResource"]) == "r0_111"


def test_delete_resource_prefab_allows_cleanup_and_removes_ghosts(
    client: SimpleNamespace,
) -> None:
    _install_resource_world(client)

    denied = _dispatch(client, "delete_resource", {"uuid": "r0_111", "confirm": True})
    assert denied.success is False
    assert denied.error.code == "INVALID_PARAMS"

    deleted = _dispatch(
        client, "delete_resource", {"uuid": "r0_111", "confirm": True, "allow_prefab": True}
    )

    assert deleted.success is True, deleted.result
    assert deleted.result.prefab_deleted is True
    assert deleted.result.map_cleaned is True
    assert deleted.result.resource_cleaned is True
    assert deleted.result.resource_rows_deleted >= 2
    assert client.lua.globals().RES_CALLS.prefab_delete.uuid == "r0_111"
    remaining = client.lua.eval(
        "(function() local n=0 for _,row in pairs(FAKE_ENGINE.instances.ResourceDataMgr.datas) do "
        'if tostring(row.uuid)=="r0_111" or tostring(row.resourceID)=="400001" then n=n+1 end '
        "end return n end)()"
    )
    assert remaining == 0
    deleted_map_ids = {
        str(client.lua.globals().RES_CALLS.map_deleted[i].resId)
        for i in range(1, len(client.lua.globals().RES_CALLS.map_deleted) + 1)
    }
    assert "r0_111" in deleted_map_ids


def test_delete_resource_cleans_ui_and_ai_disk_projects(client: SimpleNamespace) -> None:
    _install_resource_world(client)

    refused = _dispatch(
        client, "delete_resource", {"uuid": "ui-uuid", "confirm": True, "allow_prefab": True}
    )
    assert refused.success is False
    assert refused.error.code == "INVALID_PARAMS"
    ui = _dispatch(
        client,
        "delete_resource",
        {"uuid": "ui-uuid", "confirm": True, "asset_kind": "ui_project"},
    )
    assert ui.success is True, ui.result
    assert ui.result.ui_project_cleaned is True
    assert len(client.lua.globals().RES_CALLS.ui_objects) == 1
    ui_model_ops = client.lua.globals().RES_CALLS.ui_models
    assert any(ui_model_ops[i].op == "delModOrMapModel" for i in range(1, len(ui_model_ops) + 1))
    dirs = [
        str(client.lua.globals().RES_CALLS.dirs_deleted[i])
        for i in range(1, len(client.lua.globals().RES_CALLS.dirs_deleted) + 1)
    ]
    assert any("customui/userdefault/ui-uuid" in path for path in dirs)

    ai = _dispatch(client, "delete_resource", {"uuid": "ai-uuid", "confirm": True})
    assert ai.success is True, ai.result
    assert ai.result.ai_project_cleaned is True
    assert client.lua.globals().RES_CALLS.ai_deleted[1].uuid == "ai-uuid"
    dirs = [
        str(client.lua.globals().RES_CALLS.dirs_deleted[i])
        for i in range(1, len(client.lua.globals().RES_CALLS.dirs_deleted) + 1)
    ]
    assert any("CustomAI/ai-uuid" in path for path in dirs)


def test_delete_prefab_deletes_disk_only_resource_after_restart(
    client: SimpleNamespace,
) -> None:
    _install_resource_world(client)
    client.lua.execute(
        "FAKE_ENGINE.instances.ResourceDataMgr.datas.prefab_disk_only = {"
        "uniqueID='prefab_disk_only', resourceID=400009, uuid='r0_999', "
        "resourceName='disk_only', assetType=1, firstClassify=2, libraryId=1}"
    )

    result = _dispatch(client, "delete_prefab", {"uuid": "r0_999", "confirm": True})

    assert result.success is True, result.result
    assert result.result.deleted is True
    assert result.result.prefab_deleted is True
    assert client.lua.globals().RES_CALLS.file_deleted[1].uuid == "r0_999"

    missing = _dispatch(client, "delete_prefab", {"uuid": "r0_missing", "confirm": True})
    assert missing.success is False
    assert missing.error.code == "NOT_FOUND"


def test_empty_lua_arrays_are_marked_and_normalized(client: SimpleNamespace) -> None:
    _install_resource_world(client)
    empty = _dispatch(client, "list_resources", {"name_prefix": "no-such-prefix"})
    assert empty.success is True
    marker = empty.result["resources"]["__mcp_empty_array"]
    assert marker is True

    from request_manager import _normalize_lua_arrays

    normalized = _normalize_lua_arrays(
        {
            "resources": {"__mcp_empty_array": True},
            "warnings": {},
            "events": {},
            "children": {},
            "components": {},
            "entries": {},
            "_debug_cache_keys": {},
            "matches": {},
            "issues": {},
            "infos": {},
            "node": {"uuid": "n1", "components": {}},
            "schema": {"components": {}},
        }
    )
    assert normalized["resources"] == []
    assert normalized["warnings"] == []
    assert normalized["events"] == []
    assert normalized["children"] == []
    assert normalized["components"] == []
    assert normalized["entries"] == []
    assert normalized["_debug_cache_keys"] == []
    assert normalized["matches"] == []
    assert normalized["issues"] == []
    assert normalized["infos"] == []
    assert normalized["node"]["components"] == []
    assert normalized["schema"]["components"] == {}


def test_empty_array_handlers_mark_empty_lists(client: SimpleNamespace) -> None:
    client.lua.execute(
        r"""
        FAKE_ENGINE.instances["ModPacksDataManager"] = {
            GetMapStoreMods = function() return {} end,
        }
        FAKE_ENGINE.instances["ScriptLog"] = {
            IsOpenDebug = function() return true end,
            GetDebugCache = function() return nil end,
        }
        """
    )

    mods = _dispatch(client, "get_cur_map_mods", {})
    assert mods.success is True, mods.result
    assert mods.result["__mcp_empty_array"] is True

    log = _dispatch(client, "read_debug_log", {})
    assert log.success is True, log.result
    assert log.result.entries["__mcp_empty_array"] is True


def test_restart_reloads_prefabs_from_scene_tree_file_mgr(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        r"""
        local spm = FAKE_ENGINE.instances.ScenePrefabMgr
        spm.LibDB = {}
        spm.LoadPrefab = function(self, id)
            if tostring(id) == "r0_reload" then
                return { uuid = "r0_reload", name = "Reloaded", uin = self.uin or 10001,
                    classType = 1, root = { uuid = "root", children = {} } }
            end
        end
        spm.AddPrefab = function(self, libdir, prefab)
            self.LibDB[libdir] = self.LibDB[libdir] or {}
            self.LibDB[libdir][prefab.uuid] = prefab
            return true
        end
        spm.OnPrefabLoaded = function(self, prefab)
            RELOAD_CALLS = (RELOAD_CALLS or 0) + 1
        end
        FAKE_ENGINE.instances["SceneTreeFileMgr"] = {
            GetResListByType = function(self, assetType)
                if assetType == 1 then return { { id = "r0_reload" } } end
                return {}
            end,
        }
        """
    )

    listed = _dispatch(client, "list_prefabs", {"owid": 1001})

    assert listed.success is True, listed.result
    assert listed.result.total == 1
    prefab = listed.result["prefabs"][1]
    assert prefab.uuid == "r0_reload"
    assert prefab.name == "Reloaded"
    assert client.lua.globals().RELOAD_CALLS == 1


def test_restart_reloads_prefabs_when_asset_globals_start_unset(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        r"""
        UgcAssetType = nil
        package.preload["luascript.ugc.resource.UGCResourceDef"] = function()
            UgcAssetType = { PREFAB = 7, ENVSET = 17 }
            return {}
        end
        local spm = FAKE_ENGINE.instances.ScenePrefabMgr
        spm.LibDB = {}
        spm.LoadPrefab = function(self, id)
            if tostring(id) == "r0_reload" then
                return { uuid = "r0_reload", name = "Reloaded", uin = self.uin or 10001,
                    classType = 1, root = { uuid = "root", children = {} } }
            end
        end
        spm.AddPrefab = function(self, libdir, prefab)
            self.LibDB[libdir] = self.LibDB[libdir] or {}
            self.LibDB[libdir][prefab.uuid] = prefab
            return true
        end
        FAKE_ENGINE.instances["SceneTreeFileMgr"] = {
            GetResListByType = function(self, assetType)
                if assetType == 7 then return { { id = "r0_reload" } } end
                return {}
            end,
        }
        """
    )

    listed = _dispatch(client, "list_prefabs", {"owid": 1001})

    assert listed.success is True, listed.result
    assert listed.result.total == 1
    assert listed.result["prefabs"][1].uuid == "r0_reload"


def test_restart_reloads_prefabs_via_file_and_project_serializers(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        r"""
        local spm = FAKE_ENGINE.instances.ScenePrefabMgr
        spm.LibDB = {}
        spm.LoadPrefab = function() error("LoadPrefab must not be used when parsers exist") end
        spm.AddPrefab = nil
        spm.OnPrefabLoaded = nil
        FAKE_ENGINE.instances["SceneTreeFileMgr"] = {
            GetResListByType = function(self, assetType)
                if assetType == 1 then return { { id = "r0_new" } } end
                return {}
            end,
            UnSerializeFileToTable = function(self, id, assetType)
                if id == "r0_new" and assetType == 1 then
                    return { uuid = "r0_new", name = "Raw" }
                end
                return nil
            end,
        }
        FAKE_ENGINE.instances["SceneProjectMgr"] = {
            UnSerializeObject = function(self, raw)
                raw.name = "Runtime"
                raw.root = { uuid = "root", children = {} }
                return raw
            end,
        }
        """
    )

    listed = _dispatch(client, "list_prefabs", {"owid": 1001})

    assert listed.success is True, listed.result
    assert listed.result.total == 1
    prefab = listed.result["prefabs"][1]
    assert prefab.uuid == "r0_new"
    assert prefab.name == "Runtime"


def _install_blueprint_world(client: SimpleNamespace, live_names=None) -> None:
    live_names = live_names or {}
    name1 = json.dumps(live_names.get("k1", "Mini舞台"), ensure_ascii=False)
    name2 = json.dumps(live_names.get("k2", "中式石灯"), ensure_ascii=False)
    script = """
        CustomBluePrint = 0; OfficialBluePrint = 1; ResBluePrint = 2; VarLibBluePrint = 3
        PLACE_CALLS = {} BPS = {}
        local function mkbp(key, name)
          local b = { key = key, name = name, modPath = '', dim = { x = 1, y = 1, z = 1 } }
          function b:GetKey() return self.key end
          function b:GetName() return self.name end
          function b:GetModPath() return self.modPath end
          function b:GetDim() return self.dim end
          return b
        end
        BPS[1] = mkbp('k1', __NAME1__)
        BPS[2] = mkbp('k2', __NAME2__)
        UGCBluePrintMgrIns = {
          GetBluePrintNums = function(self, t) if t == 0 then return #BPS end return 0 end,
          GetBluePrint = function(self, t, i) if t == 0 then return BPS[i + 1] end end,
          GetBluePrintByKey = function(self, t, key, modPath)
            for _, b in ipairs(BPS) do if b.key == key then return b end end
          end,
          BuildBluePrintByKeyForTrigger = function(
              self, x, y, z, key, typ, angle, mirror, replace, modPath)
            PLACE_CALLS[#PLACE_CALLS + 1] = key
            for _, b in ipairs(BPS) do
              if b.key == key then
                if key == 'k1' then
                  b.name = '_1678675721_0_'; b.dim = { x = 20, y = 11, z = 20 }
                end
                if key == 'k2' then
                  b.name = '4'; b.dim = { x = 6, y = 6, z = 6 }
                end
              end
            end
            return true
          end,
        }
        """
    client.lua.execute(script.replace("__NAME1__", name1).replace("__NAME2__", name2))


def test_blueprint_placement_keeps_names_and_real_dims(client: SimpleNamespace) -> None:
    _install_blueprint_world(client)

    first = _dispatch(client, "list_blueprints", {})
    assert first.success is True, first.result
    rows = [first.result["blueprints"][i] for i in range(1, len(first.result["blueprints"]) + 1)]
    by_name = {row.name: row for row in rows}
    assert set(by_name) == {"Mini舞台", "中式石灯"}
    assert by_name["Mini舞台"].dim_placeholder is True
    assert by_name["Mini舞台"].dim_loaded is False

    placed = _dispatch(
        client,
        "place_blueprint",
        {"name": "Mini舞台", "position": {"x": 200, "y": 60, "z": 200}, "rotate": 90},
    )
    assert placed.success is True, placed.result
    assert placed.result.placed is True
    assert placed.result.name == "Mini舞台"
    assert placed.result.blueprint.dim.x == 20
    assert placed.result.blueprint.dim_loaded is True

    after = _dispatch(client, "list_blueprints", {})
    rows = [after.result["blueprints"][i] for i in range(1, len(after.result["blueprints"]) + 1)]
    by_name = {row.name: row for row in rows}
    assert set(by_name) == {"Mini舞台", "中式石灯"}
    assert by_name["Mini舞台"].dim.x == 20
    assert by_name["Mini舞台"].dim.y == 11
    assert by_name["Mini舞台"].dim_loaded is True

    placed_again = _dispatch(
        client, "place_blueprint", {"name": "Mini舞台", "position": {"x": 200, "y": 60, "z": 200}}
    )
    assert placed_again.success is True, placed_again.result
    placed_lamp = _dispatch(
        client,
        "place_blueprint",
        {"name_contains": "石灯", "position": {"x": 210, "y": 60, "z": 210}},
    )
    assert placed_lamp.success is True, placed_lamp.result
    assert placed_lamp.result.name == "中式石灯"
    assert placed_lamp.result.blueprint.dim.x == 6

    final = _dispatch(client, "list_blueprints", {})
    rows = [final.result["blueprints"][i] for i in range(1, len(final.result["blueprints"]) + 1)]
    assert {row.name for row in rows} == {"Mini舞台", "中式石灯"}
    assert any(row.dim.x == 6 for row in rows)


def test_blueprint_desc_db_recovers_generated_live_name(client: SimpleNamespace) -> None:
    _install_blueprint_world(client, live_names={"k1": "_1678675721_0_", "k2": "4"})
    client.lua.execute(
        "UgcBluePrintListDesc = { GetBluePrintDescDB = function(self, t) "
        "  return { { key = 'k1', name = 'Mini舞台' }, { key = 'k2', name = '中式石灯' } } "
        "end } "
        "FAKE_ENGINE.instances['UgcBluePrintListDesc'] = UgcBluePrintListDesc"
    )

    listed = _dispatch(client, "list_blueprints", {})
    rows = [listed.result["blueprints"][i] for i in range(1, len(listed.result["blueprints"]) + 1)]
    assert {row.name for row in rows} == {"Mini舞台", "中式石灯"}


def test_official_business_errors_are_not_upstream(client: SimpleNamespace) -> None:
    client.lua.execute(
        r"""
        FAKE_ENGINE.instances.UIEditorModelManager = {
            getEditorModel = function(_self, uiid)
                if uiid == "u1" then
                    return { getUINodeData = function()
                        return { pDevUINode = {}, children = { {} } } end }
                end
            end,
        }
        local editor = {}
        function editor:getName() return "UIEditorNode" end
        function editor:isVisible() return true end
        function editor:numChildren() return 0 end
        local groot = {}
        function groot:getName() return "" end
        function groot:numChildren() return 1 end
        function groot:getChildAt(i) if i == 0 then return editor end end
        GRoot = { getInstance = function() return groot end }
        package.preload["luascript.ugc.mcp.tools.UINodeTools"] = function()
            return {
                add_ui_node = {
                    name = "add_ui_node",
                    run = function()
                        return { __rpc_error = {
                            code = -32000, message = "unknown ui_type: bogus",
                        } }
                    end,
                },
                remove_ui_node = {
                    name = "remove_ui_node",
                    run = function()
                        return { __rpc_error = {
                            code = -32000,
                            message = "remove_ui_node requires confirm=true",
                        } }
                    end,
                },
                set_ui_component_property = {
                    name = "set_ui_component_property",
                    run = function()
                        return { __rpc_error = {
                            code = -32000,
                            message = "set property failed: unsupported property",
                        } }
                    end,
                },
            }
        end
        package.preload["luascript.ugc.mcp.tools.AITreeTools"] = function()
            return {
                add_ai_node = {
                    name = "add_ai_node",
                    run = function()
                        return { __rpc_error = {
                            code = -32000,
                            message = "node_type_id is not present in the catalog",
                            data = { code = "AI_NODE_TYPE_NOT_FOUND" },
                        } }
                    end,
                },
                arrange_ai_tree = {
                    name = "arrange_ai_tree",
                    run = function()
                        return { __rpc_error = {
                            code = -32000,
                            message = "target AI tree is not open in the editor",
                            data = { code = "AI_TREE_EDITOR_NOT_READY" },
                        } }
                    end,
                },
                finalize_ai_tree = {
                    name = "finalize_ai_tree",
                    run = function(args)
                        FINALIZE_FALLBACK_ARGS = args
                        return {
                            ok = true, arranged_node_count = 1,
                            layout_mode = "headless_exact", dirty = true,
                        }
                    end,
                },
            }
        end
        """
    )

    unknown_ui = _dispatch(client, "add_ui_node", {"uiid": "u1", "ui_type": "bogus"})
    assert unknown_ui.success is False
    assert unknown_ui.error.code == "INVALID_PARAMS"

    bad_prop = _dispatch(
        client,
        "set_ui_component_property",
        {"uiid": "u1", "node_id": "n1", "property": "bogusprop", "value": 1},
    )
    assert bad_prop.success is False
    assert bad_prop.error.code == "INVALID_PARAMS"

    confirm = _dispatch(client, "remove_ui_node", {"uiid": "u1", "node_id": "n1", "confirm": False})
    assert confirm.success is False
    assert confirm.error.code == "CONFIRM_REQUIRED"

    node_type = _dispatch(
        client,
        "add_ai_node",
        {"tree_uuid": "t1", "expected_revision": "r1", "node_type_id": 999999, "relation": "top"},
    )
    assert node_type.success is False
    assert node_type.error.code == "NOT_FOUND"
    assert node_type.error.upstream_code == "AI_NODE_TYPE_NOT_FOUND"

    arranged = _dispatch(client, "arrange_ai_tree", {"tree_uuid": "t1", "expected_revision": "r1"})
    assert arranged.success is True, arranged.result
    assert arranged.result.arrange_fallback is True
    assert arranged.result.fallback == "headless_finalize"
    finalize_args = client.lua.globals().FINALIZE_FALLBACK_ARGS
    assert finalize_args.save is False
    assert finalize_args.layout_mode == "headless_exact"


def _install_ai_blackboard_stub(client: SimpleNamespace, tool3: bool = False) -> None:
    tool3_lua = "true" if tool3 else "false"
    client.lua.execute(
        f"""
        AIDefine = {{ VarDatacfg = {{
            [1005] = {{ checktype = 17 }},
            [1010] = {{ checktype = 18 }},
            [1014] = {{ checktype = 20 }},
        }} }}
        AI_CALLS = {{}}
        package.preload["luascript.ugc.mcp.tools.AITreeTools"] = function()
            return {{
                create_ai_blackboard_variable = {{
                    name = "create_ai_blackboard_variable",
                    run = function(args)
                        table.insert(AI_CALLS, args.var_type)
                        return {{ __rpc_error = {{
                            code = -32000,
                            message = "blackboard rejected variable creation",
                            data = {{ code = "AI_MODULE_UNAVAILABLE" }},
                        }} }}
                    end,
                }},
            }}
        end
        local bb = {{ data = {{}}, propertys = {{}} }}
        function bb:CreateVariable(varType, name, defaultValue, uuid)
            local key = "var_" .. tostring(varType)
            self.data[key] = self.data[key] or {{}}
            local id = uuid or ("var-" .. tostring(#self.data[key] + 1))
            table.insert(self.data[key], {{
                Type = varType, uuid = id, name = name, defaultval = defaultValue,
            }})
            return id
        end
        AI_PROJECT = {{
            blackboard = bb, dirty = false,
            SetDirty = function(self, v) self.dirty = v end,
        }}
        package.preload["luascript.ugc.mcp.tools.AITreeResolver"] = function()
            return {{ ResolveProject = function() return AI_PROJECT end }}
        end
        package.preload["luascript.ugc.mcp.tools.AITreeEditingAdapter"] = function()
            return {{ new = function()
                return {{ GetRevision = function() return "rev-after" end }}
            end }}
        end
        FAKE_ENGINE.instances["UGCMgr"] = {{
            CurWorldIsTool3 = function(self) return {tool3_lua} end,
        }}
        """
    )


def test_ai_blackboard_var_type_name_and_fallback_creation(client: SimpleNamespace) -> None:
    _install_ai_blackboard_stub(client, tool3=False)

    result = _dispatch(
        client,
        "create_ai_blackboard_variable",
        {
            "tree_uuid": "t1",
            "expected_revision": "rev-before",
            "var_type": "string",
            "name": "greeting",
        },
    )

    assert result.success is True, result.result
    assert result.result.variable_uuid == "var-1"
    assert result.result.revision == "rev-after"
    assert result.result.fallback == "direct_blackboard_create"
    assert client.lua.globals().AI_CALLS[1] == 1010
    assert client.lua.eval("AI_PROJECT.dirty") is True
    assert client.lua.eval("#AI_PROJECT.blackboard.data.var_1010") == 1


def test_ai_blackboard_tool3_fallback_creates_property_metadata(client: SimpleNamespace) -> None:
    _install_ai_blackboard_stub(client, tool3=True)

    result = _dispatch(
        client,
        "create_ai_blackboard_variable",
        {
            "tree_uuid": "t1",
            "expected_revision": "rev-before",
            "var_type": "bool",
            "name": "enabled",
        },
    )

    assert result.success is True, result.result
    prop = client.lua.eval("AI_PROJECT.blackboard.propertys[1]")
    assert prop is not None
    assert prop.displayName == "enabled"
    assert prop.varType == 1014
    assert prop.type == 20
    assert prop.uuid == result.result.variable_uuid


def test_ai_blackboard_invalid_var_type_is_invalid_params(client: SimpleNamespace) -> None:
    _install_ai_blackboard_stub(client, tool3=False)

    bad = _dispatch(
        client,
        "create_ai_blackboard_variable",
        {
            "tree_uuid": "t1",
            "expected_revision": "rev-before",
            "var_type": 4,
            "name": "x",
        },
    )
    bad_name = _dispatch(
        client,
        "create_ai_blackboard_variable",
        {
            "tree_uuid": "t1",
            "expected_revision": "rev-before",
            "var_type": "bogus",
            "name": "x",
        },
    )

    assert bad.success is False
    assert bad.error.code == "INVALID_PARAMS"
    assert "AIDefine.VarDatacfg" in bad.error.message
    assert bad_name.success is False
    assert bad_name.error.code == "INVALID_PARAMS"
    assert client.lua.eval("#AI_CALLS") == 0


def test_open_ui_project_reloads_model_and_reports_missing(client: SimpleNamespace) -> None:
    client.lua.execute(
        r"""
        OPEN_MODELS = { ["ui-open"] = { getName = function() return "Reopened" end } }
        FAKE_ENGINE.instances["UIEditorModelManager"] = {
            addEditorModel = function() end,
            openMapAndModModel = function(self, uiid) return OPEN_MODELS[uiid] end,
            getMapModel = function(self, uiid) return OPEN_MODELS[uiid] end,
        }
        """
    )

    opened = _dispatch(client, "open_ui_project", {"uiid": "ui-open"})
    assert opened.success is True, opened.result
    assert opened.result.opened is True
    assert opened.result.ui_project.uiid == "ui-open"
    assert opened.result.ui_project.assetType == "UI"
    assert opened.result.ui_project.name == "Reopened"

    missing = _dispatch(client, "open_ui_project", {"uiid": "missing"})
    assert missing.success is False
    assert missing.error.code == "NOT_FOUND"


def test_close_ui_project_waits_for_pending_close_and_closes_view(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        r"""
        CLOSE_CALLS = 0
        package.preload["luascript.ugc.mcp.tools.UINodeTools"] = function()
            return {
                close_ui_project = {
                    name = "close_ui_project",
                    run = function(args)
                        CLOSE_CALLS = CLOSE_CALLS + 1
                        local mgr = FAKE_ENGINE.instances.UIEditorModelManager
                        mgr.isWaitingClose = true
                        mgr._pendingProjectClose = { uiid = args.uiid }
                        return { closed = true, saved = true, uiid = args.uiid }
                    end,
                },
            }
        end
        local manager = {
            isWaitingClose = false,
            _pendingProjectClose = nil,
            addEditorModel = function() end,
        }
        FAKE_ENGINE.instances["UIEditorModelManager"] = manager
        threadpool = {
            work = function(self, fn) fn() end,
            wait = function(self, seconds)
                manager.isWaitingClose = false
                manager._pendingProjectClose = nil
            end,
        }
        function run_deferred(tool, args)
            DEFERRED_RESULT = nil
            local out = MiniWorldMCP.tools[tool](args)
            if type(out) == "table" and type(out.__deferred) == "function" then
                out.__deferred(function(result) DEFERRED_RESULT = result end)
            else
                DEFERRED_RESULT = out
            end
            return DEFERRED_RESULT
        end
        """
    )

    closed = client.lua.eval('run_deferred("close_ui_project", { uiid = "ui-open" })')
    assert closed.success is True, closed.result
    assert closed.result.closed is True
    assert closed.result.waited_for_close is True
    assert closed.result.saved is True
    assert closed.result.uiid == "ui-open"
    assert closed.result.editor_closed is False
    assert client.lua.globals().CLOSE_CALLS == 1

    client.lua.execute(
        r"""
        VIEW_CLOSED = false
        local view = {
            _exited = false,
            closeNode = function(self)
                self._exited = true
                VIEW_CLOSED = true
            end,
        }
        g_developerUI = { uiEditorNode = view }
        """
    )
    view_closed = client.lua.eval('run_deferred("close_ui_project", { uiid = "ui-open" })')
    assert view_closed.success is True, view_closed.result
    assert view_closed.result.editor_closed is True
    assert client.lua.globals().VIEW_CLOSED is True
    assert client.lua.globals().CLOSE_CALLS == 1


def test_finalize_ai_tree_failure_includes_validation_issues(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        r"""
        package.preload["luascript.ugc.mcp.tools.AITreeTools"] = function()
            return {
                finalize_ai_tree = {
                    name = "finalize_ai_tree",
                    run = function()
                        return { __rpc_error = {
                            code = -32000,
                            message = "AI tree validation failed",
                            data = { code = "AI_TREE_VALIDATION_FAILED" },
                        } }
                    end,
                },
                validate_ai_tree = {
                    name = "validate_ai_tree",
                    run = function(args)
                        VALIDATE_ARGS = args
                        return {
                            tree_uuid = args.tree_uuid,
                            errors = { { code = "EMPTY_TREE", message = "root has no nodes" } },
                            warnings = {},
                            ok = false,
                        }
                    end,
                },
            }
        end
        """
    )

    result = _dispatch(
        client,
        "finalize_ai_tree",
        {"tree_uuid": "t1", "expected_revision": "rev-1"},
    )

    assert result.success is False
    assert result.error.code == "VALIDATION_FAILED"
    assert "root has no nodes" in result.error.message
    assert result.result.startswith("VALIDATION_FAILED:")
    assert "root has no nodes" in result.result
    assert result.validation.ok is False
    assert result.validation.errors[1].code == "EMPTY_TREE"
    assert client.lua.globals().VALIDATE_ARGS.tree_uuid == "t1"
    assert client.lua.globals().VALIDATE_ARGS.revision == "rev-1"


def test_save_ui_project_with_open_editor_uses_editor_model_save(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        r"""
        DIRECT_SAVE_CALLS = 0
        EDITOR_SAVE_CALLS = 0
        package.preload["luascript.ugc.mcp.tools.UINodeTools"] = function()
            return {
                save_ui_project = {
                    name = "save_ui_project",
                    run = function(args)
                        DIRECT_SAVE_CALLS = DIRECT_SAVE_CALLS + 1
                        return { saved = true, uiid = args.uiid }
                    end,
                },
            }
        end
        FAKE_ENGINE.instances["UIEditorModelManager"] = {
            data = { currentOpenUiid = "ui-open" },
            saveEditorProject = function(self)
                EDITOR_SAVE_CALLS = EDITOR_SAVE_CALLS + 1
            end,
        }
        g_developerUI = { uiEditorNode = { _exited = false } }
        """
    )

    saved = _dispatch(client, "save_ui_project", {"uiid": "ui-open"})
    assert saved.success is True, saved.result
    assert saved.result.saved is True
    assert saved.result.via == "UIEditorModelManager.saveEditorProject"
    assert client.lua.globals().DIRECT_SAVE_CALLS == 0
    assert client.lua.globals().EDITOR_SAVE_CALLS == 1


def test_get_ui_tree_reopens_a_stale_empty_model(client: SimpleNamespace) -> None:
    client.lua.execute(
        r"""
        UIGET_CALLS = 0
        OPENED_UI = false
        package.preload["luascript.ugc.mcp.tools.UINodeTools"] = function()
            return {
                get_ui_tree = {
                    name = "get_ui_tree",
                    run = function(args)
                        UIGET_CALLS = UIGET_CALLS + 1
                        if OPENED_UI then
                            return { uiid = args.uiid, root = {
                                id = "root", children = { { id = "child1" } } } }
                        end
                        return { uiid = args.uiid, root = { id = "root", children = {} } }
                    end,
                },
            }
        end
        FAKE_ENGINE.instances["UIEditorModelManager"] = {
            addEditorModel = function() end,
            openMapAndModModel = function(self, uiid)
                OPENED_UI = true
                return { uiid = uiid }
            end,
        }
        """
    )

    result = _dispatch(client, "get_ui_tree", {"uiid": "ui-1"})
    assert result.success is True, result.result
    assert result.result.reopened is True
    assert len(result.result.root["children"]) == 1
    assert client.lua.globals().UIGET_CALLS == 2


def test_mcp_status_exposes_compact_skill_root_cause(client: SimpleNamespace) -> None:
    _dispatch(client, "list_prefabs", {"owid": 1001})
    status = _dispatch(client, "mcp_status", {})
    assert status.success is True, status.result
    cause = status.result.skill_session_root_cause
    assert cause is not None
    assert "Skill" in str(cause)
    assert "\n" not in str(cause)


def test_create_prefab_empty_saves_and_registers_a_resource(client: SimpleNamespace) -> None:
    client.lua.execute(
        r"""
        SAVE_CALLS = 0
        SceneTreeDefine = { SerializeType = { NormalSerialize = 1 } }
        package.preload["luascript.ugc.mcp.tools.DependencyScanner"] = function()
            return { Scan = function() return {} end }
        end
        FAKE_ENGINE.instances["SceneProjectMgr"] = {
            SerializeObject = function(self, prefab, mode) return { root = {} } end,
            FindProject = function() return nil end,
            AddProject = function() end,
            NewPrefab = function(self, isNew, classType)
                return {
                    uuid = "r0_newsave", name = "new_prefab", uin = 10001,
                    classType = classType or 1, root = { uuid = "root", children = {} },
                }
            end,
        }
        FAKE_ENGINE.instances["SceneTreeFileMgr"] = {
            table2json = function(self, value) return "{}" end,
            DeleteFile = function() return true end,
        }
        local dataMgr = { datas = {}, curLibrary = 1 }
        FAKE_ENGINE.instances["ResourceDataMgr"] = dataMgr
        FAKE_ENGINE.instances["UGCMapResourceMgr"] = {
            SaveContent = function(
                self, resId, assetType, json, unzip, deps, prefabType, extendData)
                SAVE_CALLS = SAVE_CALLS + 1
                local row = {
                    uniqueID = "u-new", resourceID = resId, uuid = resId,
                    resourceName = extendData.name, assetType = assetType, libraryId = 1,
                    prefabType = prefabType,
                }
                dataMgr.datas["u-new"] = row
                return true
            end,
        }
        local spm = FAKE_ENGINE.instances.ScenePrefabMgr
        spm.uin = 10001
        spm.logoned = true
        spm.LibDB = { lib = {} }
        spm.AddPrefab = function(self, libdir, prefab)
            self.LibDB[libdir] = self.LibDB[libdir] or {}
            self.LibDB[libdir][prefab.uuid] = prefab
            return true
        end
        """
    )

    created = _dispatch(
        client,
        "create_prefab",
        {"name": "new_prefab", "classType": "Entity", "libdir": "lib"},
    )

    assert created.success is True, created.result
    assert created.result.saved is True
    assert created.result.resource_created is True
    assert client.lua.globals().SAVE_CALLS == 1


def test_array_op_add_custom_data_writes_members_and_keeps_defaults(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        r"""
        ARRAY_CALLS = { set_item_value = 0, members = {} }
        local item = {
            __type__ = "CustomData",
            value = {
                material = "default", alpha = 1, matTemplate = 77,
                color = { r = 1, g = 2, b = 3 }, pureColor = true,
            },
        }
        local prop = { name = "items", __type__ = "Array", itemtype = 28, value = {} }
        function prop:GetItems() return self.value end
        function prop:GetItemtype() return self.itemtype end
        function prop:CreateItem(index, replace)
            if index then
                if self.value[index] and replace then self.value[index] = item
                else table.insert(self.value, index, item) end
            else
                self.value[#self.value + 1] = item
            end
            return item
        end
        function prop:SetItemValue(index, value)
            ARRAY_CALLS.set_item_value = ARRAY_CALLS.set_item_value + 1
            if self.value[index] then self.value[index].value = value end
            return true
        end
        function prop:SetItemMemberValue(index, key, value)
            local target = self.value[index]
            if not target then return false end
            target.value[key] = value
            ARRAY_CALLS.members[key] = value
            return true
        end
        ARRAY_PROP = prop
        """
    )
    _install_resource_prefab(client, client.lua.globals().ARRAY_PROP)

    added = client.mw.dispatch(
        "array_op",
        client.lua.eval(
            "{ prefab_uuid = 'p-arr', node_uuid = 'n-root', "
            "  component_name = 'Script', property_name = 'items', action = 'add', "
            "  value = { material = 'stone', alpha = 0.25 } }"
        ),
    )
    assert added.success is True, added.result
    assert added.result.value_applied is True
    assert client.lua.globals().ARRAY_CALLS.set_item_value == 0
    assert client.lua.globals().ARRAY_CALLS.members["material"] == "stone"
    assert client.lua.globals().ARRAY_CALLS.members["alpha"] == 0.25
    item_value = added.result["item"]["value"]
    assert item_value["matTemplate"] == 77
    assert item_value["pureColor"] is True
    assert item_value["color"]["b"] == 3

    updated = _dispatch(
        client,
        "array_op",
        {
            "prefab_uuid": "p-arr",
            "node_uuid": "n-root",
            "component_name": "Script",
            "property_name": "items",
            "action": "set_member",
            "index": 1,
            "member_name": "alpha",
            "value": 0.5,
        },
    )
    assert updated.success is True, updated.result
    assert client.lua.globals().ARRAY_CALLS.members["alpha"] == 0.5


def test_bridge_maps_ai_capacity_and_official_prefab_nil_errors(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        r"""
        package.preload["luascript.ugc.mcp.tools.AITreeTools"] = function()
            return {
                add_ai_node = {
                    name = "add_ai_node",
                    run = function()
                        return { __rpc_error = {
                            code = -32000,
                            message = "parent has no available slot for this relation",
                            data = {
                                code = "AI_TREE_CHILD_CAPACITY",
                                message = "parent has no available slot for this relation",
                                max_children = 1,
                            },
                        } }
                    end,
                },
            }
        end
        package.preload["luascript.ugc.mcp.tools.PrefabTemplateTools"] = function()
            return {
                create_official_prefab_copy = {
                    name = "create_official_prefab_copy",
                    run = function()
                        return { __rpc_error = {
                            code = -32000,
                            message = "create prefab returned nil",
                        } }
                    end,
                },
            }
        end
        """
    )

    ai = _dispatch(
        client,
        "add_ai_node",
        {
            "tree_uuid": "tree-1",
            "expected_revision": "rev-1",
            "node_type_id": 1,
            "relation": "child",
            "parent_uuid": "parent-1",
        },
    )
    assert ai.success is False
    assert ai.error.code == "VALIDATION_FAILED"
    assert "max_children=1" in ai.error.message
    assert ai.error.upstream_code == "AI_TREE_CHILD_CAPACITY"

    official = _dispatch(
        client, "create_official_prefab_copy", {"resource_name": "no_such_official_xyz"}
    )
    assert official.success is False
    assert official.error.code == "NOT_FOUND"
    assert "no_such_official_xyz" in official.error.message


def test_bridge_localizes_ai_node_catalog_names_and_descriptions(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        r"""
        function GetS(id)
            if id == 0 then return "受击事件" end
            if id == 9401001 then return "当此单位被攻击时" end
            return ""
        end
        package.preload["luascript.ugc.mcp.tools.AITreeTools"] = function()
            local function node()
                return { node_type_id = 100001, name = 0, description = 9401001 }
            end
            return {
                list_ai_node_types = {
                    name = "list_ai_node_types",
                    run = function() return { node_types = { node() }, total = 1 } end,
                },
                get_ai_node_schema = {
                    name = "get_ai_node_schema",
                    run = function()
                        local n = node()
                        n.parameters = { { name = 0, description = 9401001 } }
                        return { node_type_id = 100001, schema = n }
                    end,
                },
            }
        end
        """
    )

    listed = _dispatch(client, "list_ai_node_types", {})
    assert listed.success is True, listed.result
    entry = listed.result.node_types[1]
    assert entry.name == "受击事件"
    assert entry.description == "当此单位被攻击时"

    schema = _dispatch(client, "get_ai_node_schema", {"node_type_id": 100001})
    assert schema.success is True, schema.result
    assert schema.result.schema.name == "受击事件"
    assert schema.result.schema.description == "当此单位被攻击时"
    assert schema.result.schema.parameters[1].name == "受击事件"
    assert schema.result.schema.parameters[1].description == "当此单位被攻击时"


def test_bridge_localizes_ai_description_newlines(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        r"""
        function GetS(id)
            if id == 0 then return "受击事件" end
            if id == 9401001 then
                return "当此单位被攻击时" .. string.char(92) .. "n可制作反击逻辑"
            end
            return ""
        end
        package.preload["luascript.ugc.mcp.tools.AITreeTools"] = function()
            return {
                list_ai_node_types = {
                    name = "list_ai_node_types",
                    run = function()
                        return {
                            node_types = {
                                { node_type_id = 100001, name = 0, description = 9401001 },
                            },
                            total = 1,
                        }
                    end,
                },
            }
        end
        """
    )

    listed = _dispatch(client, "list_ai_node_types", {})

    assert listed.success is True, listed.result
    entry = listed.result.node_types[1]
    assert entry.description == "当此单位被攻击时\n可制作反击逻辑"


def test_ai_child_capacity_error_includes_effective_max_children(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        r"""
        package.preload["luascript.ugc.mcp.tools.AITreeTools"] = function()
            return {
                add_ai_node = {
                    name = "add_ai_node",
                    run = function()
                        return { __rpc_error = {
                            code = -32000,
                            message = "parent has no available slot for this relation",
                            data = {
                                code = "AI_TREE_CHILD_CAPACITY",
                                message = "parent has no available slot for this relation",
                            },
                        } }
                    end,
                },
                get_ai_tree = {
                    name = "get_ai_tree",
                    run = function()
                        return {
                            tree_uuid = "tree-1",
                            snapshot = {
                                project = { rootnode = { uuid = "root-1" } },
                                node_db = {
                                    { uuid = "root-1", node = {
                                        uuid = "root-1", Type = 10, Name = "根",
                                    } },
                                },
                            },
                        }
                    end,
                },
            }
        end
        """
    )

    result = _dispatch(
        client,
        "add_ai_node",
        {
            "tree_uuid": "tree-1",
            "expected_revision": "rev-1",
            "node_type_id": 100001,
            "relation": "child",
            "parent_uuid": "root-1",
        },
    )

    assert result.success is False
    assert result.error.code == "VALIDATION_FAILED"
    assert result.error.upstream_code == "AI_TREE_CHILD_CAPACITY"
    assert "max_children=1" in result.error.message


def test_prefab_template_creation_uses_native_validation_and_skips_save(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        r"""
        PREFAB_TEMPLATE_SAVES = 0
        VALIDATION_TOOL_CALLS = 0
        FAKE_ENGINE.prefabs["p-dangle"] = {
            uuid = "p-dangle",
            classType = 3,
            root = {
                uuid = "root-1",
                name = "Root",
                children = {},
                prefabrefer = { PrefabUUID = "missing-target" },
            },
        }
        package.preload["luascript.ugc.mcp.tools.ValidationTools"] = function()
            return {
                validate_prefab = {
                    name = "validate_prefab",
                    run = function()
                        VALIDATION_TOOL_CALLS = VALIDATION_TOOL_CALLS + 1
                        return {
                            ok = true,
                            warnings = { { code = "dangling_refer" } },
                            errors = {},
                        }
                    end,
                },
            }
        end
        package.preload["luascript.ugc.mcp.tools.PrefabTemplateTools"] = function()
            return {
                create_official_prefab_copy = {
                    name = "create_official_prefab_copy",
                    run = function(args)
                        local ValidationTools = require(
                            "luascript.ugc.mcp.tools.ValidationTools")
                        local validation = ValidationTools.validate_prefab.run({
                            owid = args.owid,
                            libdir = args.libdir,
                            prefab_uuid = "p-dangle",
                        })
                        local saved = false
                        if validation.ok ~= false then
                            PREFAB_TEMPLATE_SAVES = PREFAB_TEMPLATE_SAVES + 1
                            saved = true
                        end
                        return {
                            prefab = { uuid = "p-dangle", name = "cube" },
                            resource_name = args.resource_name,
                            validation = validation,
                            saved = saved,
                        }
                    end,
                },
            }
        end
        """
    )

    created = _dispatch(
        client,
        "create_official_prefab_copy",
        {"resource_name": "cube", "libdir": "lib"},
    )

    assert created.success is True, created.result
    validation = created.result["validation"]
    assert validation["ok"] is False
    assert validation["errors"][1]["code"] == "dangling_refer"
    assert validation["warnings"]["__mcp_empty_array"] is True
    assert created.result["saved"] is False
    assert client.lua.globals().PREFAB_TEMPLATE_SAVES == 0

    direct = _dispatch(
        client,
        "validate_prefab",
        {"prefab_uuid": "p-dangle", "libdir": "lib"},
    )
    assert direct.success is True, direct.result
    assert direct.result["ok"] == validation["ok"]
    assert direct.result["errors"][1]["code"] == validation["errors"][1]["code"]


def _install_empty_resource_index(client: SimpleNamespace) -> None:
    client.lua.execute(
        r"""
        DEL_CALLS = { dirs = {}, ai = {}, templates = {}, vars = {}, map = {} }
        FAKE_ENGINE.instances["ResourceDataMgr"] = {
            datas = {}, curLibrary = 1,
            GetResDataByuuid = function() return nil end,
            DeleteResourceData = function() end,
        }
        FAKE_ENGINE.instances["UGCMapResourceMgr"] = {
            GetCurMap = function() return nil end,
            DeleteAsset = function(self, resId, assetType)
                table.insert(DEL_CALLS.map, { resId = resId, assetType = assetType })
            end,
        }
        FAKE_ENGINE.instances["UgcFileSystem"] = {
            DeleteDir = function(self, path)
                table.insert(DEL_CALLS.dirs, path)
                return true
            end,
        }
        """
    )


def test_delete_resource_deletes_ai_tree_when_resource_index_misses(
    client: SimpleNamespace,
) -> None:
    _install_empty_resource_index(client)
    client.lua.execute(
        r"""
        local aim = { LibDB = { ["data/w1001/CustomAI"] = {
            { uuid = "ai-zombie", name = "zombie" },
        } } }
        function aim:GetProjectDirByTreeid(id)
            for libdir, projects in pairs(self.LibDB or {}) do
                for _, p in ipairs(projects) do
                    if tostring(p.uuid) == tostring(id) then return libdir end
                end
            end
        end
        function aim:DeleteProject(libdir, uuid)
            table.insert(DEL_CALLS.ai, { libdir = libdir, uuid = uuid })
            local list = self.LibDB[libdir]
            if list then
                for i = #list, 1, -1 do
                    if tostring(list[i].uuid) == tostring(uuid) then table.remove(list, i) end
                end
            end
            return true
        end
        FAKE_ENGINE.instances["AIProjectManager"] = aim
        """
    )

    deleted = _dispatch(
        client, "delete_resource", {"uuid": "ai-zombie", "confirm": True, "asset_kind": "ai_tree"}
    )

    assert deleted.success is True, deleted.result
    assert deleted.result.kind == "ai_tree"
    assert deleted.result.ai_project_cleaned is True
    calls = client.lua.globals().DEL_CALLS.ai
    assert len(calls) == 1
    assert calls[1].uuid == "ai-zombie"
    assert calls[1].libdir == "data/w1001/CustomAI"
    dirs = client.lua.globals().DEL_CALLS.dirs
    assert any("CustomAI/ai-zombie" in str(dirs[i]) for i in range(1, len(dirs) + 1))

    missing = _dispatch(
        client, "delete_resource", {"uuid": "ai-zombie", "confirm": True, "asset_kind": "ai_tree"}
    )
    assert missing.success is False
    assert missing.error.code == "NOT_FOUND"


def test_delete_resource_auto_resolves_ai_tree_but_prefab_only_guard_refuses(
    client: SimpleNamespace,
) -> None:
    _install_empty_resource_index(client)
    client.lua.execute(
        r"""
        local aim = { LibDB = { ["data/w1001/CustomAI"] = {
            { uuid = "ai-auto", name = "auto" }, { uuid = "ai-guard", name = "guard" },
        } } }
        function aim:DeleteProject(libdir, uuid)
            table.insert(DEL_CALLS.ai, { libdir = libdir, uuid = uuid })
            local list = self.LibDB[libdir]
            for i = #list, 1, -1 do
                if tostring(list[i].uuid) == tostring(uuid) then table.remove(list, i) end
            end
            return true
        end
        FAKE_ENGINE.instances["AIProjectManager"] = aim
        """
    )

    guarded = _dispatch(
        client,
        "delete_resource",
        {"uuid": "ai-guard", "confirm": True, "_prefab_only": True},
    )
    assert guarded.success is False
    assert guarded.error.code == "NOT_FOUND"
    assert len(client.lua.globals().DEL_CALLS.ai) == 0

    resolved = _dispatch(client, "delete_resource", {"uuid": "ai-auto", "confirm": True})
    assert resolved.success is True, resolved.result
    assert resolved.result.kind == "ai_tree"
    assert client.lua.globals().DEL_CALLS.ai[1].uuid == "ai-auto"


def test_delete_resource_deletes_ui_template_model_and_disk(client: SimpleNamespace) -> None:
    _install_empty_resource_index(client)
    client.lua.execute(
        r"""
        local models = {
            ["tpl-1"] = { data = { uiid = "tpl-1", name = "audit_tpl" } },
            ["tpl-auto"] = { data = { uiid = "tpl-auto", name = "audit_tpl_auto" } },
        }
        local mgr = {
            getTemplateModel = function(self, uiid)
                return models[uiid], models[uiid] ~= nil and 0 or -1
            end,
            delTemplateModel = function(self, uiid)
                table.insert(DEL_CALLS.templates, uiid)
                models[uiid] = nil
            end,
        }
        FAKE_ENGINE.instances["UIEditorModelManager"] = mgr
        """
    )

    explicit = _dispatch(
        client,
        "delete_resource",
        {"uuid": "tpl-1", "confirm": True, "asset_kind": "ui_template"},
    )
    assert explicit.success is True, explicit.result
    assert explicit.result.kind == "ui_template"
    assert explicit.result.ui_template_cleaned is True
    assert client.lua.globals().DEL_CALLS.templates[1] == "tpl-1"
    dirs = client.lua.globals().DEL_CALLS.dirs
    assert any("data/customui/template_user/tpl-1" in str(dirs[i]) for i in range(1, len(dirs) + 1))

    auto = _dispatch(client, "delete_resource", {"uuid": "tpl-auto", "confirm": True})
    assert auto.success is True, auto.result
    assert auto.result.kind == "ui_template"
    assert client.lua.globals().DEL_CALLS.templates[2] == "tpl-auto"

    missing = _dispatch(client, "delete_resource", {"uuid": "tpl-1", "confirm": True})
    assert missing.success is False
    assert missing.error.code == "NOT_FOUND"


def test_delete_resource_deletes_table_variable_via_var_mgr(client: SimpleNamespace) -> None:
    _install_empty_resource_index(client)
    client.lua.execute(
        r"""
        local vm = {
            defDatas = { audit_tbl = { name = "audit_tbl_name", scope = 1, vartype = 28 } },
        }
        function vm:GetDef(id) return self.defDatas[id] end
        function vm:DelVar(id)
            table.insert(DEL_CALLS.vars, id)
            local existed = self.defDatas[id] ~= nil
            self.defDatas[id] = nil
            return existed
        end
        FAKE_ENGINE.instances["VarMgr"] = vm
        """
    )

    deleted = _dispatch(client, "delete_resource", {"uuid": "audit_tbl", "confirm": True})

    assert deleted.success is True, deleted.result
    assert deleted.result.kind == "table_var"
    assert deleted.result.table_var_deleted is True
    assert client.lua.globals().DEL_CALLS.vars[1] == "audit_tbl"
    assert client.lua.globals().FAKE_ENGINE.instances.VarMgr.defDatas["audit_tbl"] is None

    missing = _dispatch(client, "delete_resource", {"uuid": "audit_tbl", "confirm": True})
    assert missing.success is False
    assert missing.error.code == "NOT_FOUND"


def test_open_ui_project_aligns_with_official_editor_open_flow(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        r"""
        OPEN_EVENTS = {
            close_old = 0, resume = nil, show = nil, change_model = nil,
            dispatch = nil, reload = 0, set_ui_param = nil, clear_last = 0,
            open_calls = 0,
        }
        UIEditorDef = {
            projectOpening = false,
            last_open_id = nil,
            UIEDITOR_STATUS = { normal = 1 },
            checkCondition = function(self) return true end,
            SetResumeFlag = function(self, flag) OPEN_EVENTS.resume = flag end,
        }
        UIEditorMsg = { UIEDITOR_MSG = { change_editor_mode = 5 } }
        FAKE_ENGINE.instances["UIEditorModelManager"] = {
            addEditorModel = function() end,
            finishPendingProjectClose = function(self) return true end,
            isWaitingClose = false,
            openMapAndModModel = function(self, uiid)
                OPEN_EVENTS.open_calls = OPEN_EVENTS.open_calls + 1
                if uiid ~= "ui-open" then return nil end
                return { getName = function() return "Reopened" end }
            end,
            getMapModel = function(self, uiid)
                if uiid == "ui-open" then return { getName = function() return "Reopened" end } end
            end,
            getEditorModel = function() return nil end,
        }
        FAKE_ENGINE.instances["UIEditorMgr"] = { GetIsSaving = function() return false end }
        FAKE_ENGINE.instances["UIEditorFunction"] = {
            ReloadFile = function() OPEN_EVENTS.reload = OPEN_EVENTS.reload + 1 end,
        }
        FAKE_ENGINE.instances["VisualCodeInterface"] = {
            SetUIParam = function(self, param) OPEN_EVENTS.set_ui_param = param end,
        }
        FAKE_ENGINE.instances["SceneEditorUIDataCenter"] = {
            SetLastOpenCustomUIId = function(self, id)
                OPEN_EVENTS.clear_last = OPEN_EVENTS.clear_last + 1
                OPEN_EVENTS.last_custom_ui = id
            end,
        }
        FAKE_ENGINE.instances["UIEditorInfo"] = {
            changeEditorModel = function(self, status) OPEN_EVENTS.change_model = status end,
        }
        g_developerUI = {
            uiEditorNode = nil,
            closeOldNode = function(self) OPEN_EVENTS.close_old = OPEN_EVENTS.close_old + 1 end,
            showUiEditorNode = function(self, param) OPEN_EVENTS.show = param end,
            dispatcher = function(self, name, status)
                OPEN_EVENTS.dispatch = { name = name, status = status }
            end,
        }
        """
    )

    opened = _dispatch(client, "open_ui_project", {"uiid": "ui-open", "open_editor": True})

    assert opened.success is True, opened.result
    assert opened.result.opened is True
    assert opened.result.ui_project.opened_editor is True
    assert opened.result.ui_project.name == "Reopened"
    events = client.lua.globals().OPEN_EVENTS
    assert events.open_calls == 1
    assert events.close_old == 1
    assert events.resume is False
    assert client.lua.globals().UIEditorDef.last_open_id == "ui-open"
    assert events.show is not None
    assert events.show.isNew is False
    assert events.show.uiid == "ui-open"
    assert events.change_model == 1
    assert events.dispatch.name == 5
    assert events.dispatch.status == 1
    assert events.reload == 1
    assert events.clear_last == 1
    assert events.last_custom_ui is None
    assert events.set_ui_param is not None
    assert events.set_ui_param.uiid == "ui-open"


def test_open_ui_project_rejects_busy_or_opening_editor(client: SimpleNamespace) -> None:
    client.lua.execute(
        r"""
        OPEN_CALLS = 0
        UIEditorDef = {
            projectOpening = true,
            checkCondition = function() return true end,
        }
        FAKE_ENGINE.instances["UIEditorModelManager"] = {
            addEditorModel = function() end,
            finishPendingProjectClose = function(self) return true end,
            isWaitingClose = false,
            openMapAndModModel = function(self, uiid)
                OPEN_CALLS = OPEN_CALLS + 1
                return { getName = function() return "Reopened" end }
            end,
            getMapModel = function(self) return nil end,
            getEditorModel = function(self) return nil end,
        }
        FAKE_ENGINE.instances["UIEditorMgr"] = { GetIsSaving = function() return false end }
        """
    )

    opening = _dispatch(client, "open_ui_project", {"uiid": "ui-open"})
    assert opening.success is False
    assert opening.error.code == "SESSION_UNAVAILABLE"
    assert client.lua.globals().OPEN_CALLS == 0

    client.lua.execute("UIEditorDef.projectOpening = false")
    client.lua.execute(
        "FAKE_ENGINE.instances.UIEditorModelManager.finishPendingProjectClose = function() "
        "  return false end"
    )
    closing = _dispatch(client, "open_ui_project", {"uiid": "ui-open"})
    assert closing.success is False
    assert closing.error.code == "SESSION_UNAVAILABLE"
    assert client.lua.globals().OPEN_CALLS == 0

    client.lua.execute(
        "FAKE_ENGINE.instances.UIEditorModelManager.finishPendingProjectClose = function() "
        "  return true end"
    )
    client.lua.execute("FAKE_ENGINE.instances.UIEditorMgr.GetIsSaving = function() return true end")
    saving = _dispatch(client, "open_ui_project", {"uiid": "ui-open"})
    assert saving.success is False
    assert saving.error.code == "SESSION_UNAVAILABLE"
    assert client.lua.globals().OPEN_CALLS == 0


def _install_ui_create_fake(client: SimpleNamespace, ready_after: int) -> None:
    client.lua.execute(
        f"UI_CREATE_READY_AFTER = {ready_after}\n"
        """
        UI_CREATE_CALLS = { load = 0, init = 0, get_map = 0 }
        local found = false
        local ready = false
        UIEditorDef = { UIEDITOR_LIB_TYPE = { MAP = 1 } }
        UILIBTYPE_MAP = 1
        UIProjectLibMgr = {
            GetProjcet = function(self, libType, uiid)
                if found and uiid == "ui-1" then return { uiid = uiid } end
                return nil
            end,
        }
        FAKE_ENGINE.instances["UIEditorModelManager"] = {
            addEditorModel = function() end,
            data = { num = { [1] = {} } },
            LoadMapProject = function(self, owid)
                UI_CREATE_CALLS.load = UI_CREATE_CALLS.load + 1
                found = true
            end,
            initLibrary = function(self, libType, mapType)
                UI_CREATE_CALLS.init = UI_CREATE_CALLS.init + 1
                if UI_CREATE_READY_AFTER <= UI_CREATE_CALLS.init then ready = true end
            end,
            getMapModel = function(self, uiid)
                UI_CREATE_CALLS.get_map = UI_CREATE_CALLS.get_map + 1
                if ready and uiid == "ui-1" then return { uiid = uiid } end
                return nil
            end,
        }
        package.preload["luascript.ugc.mcp.tools.EditorProjectAssetTools"] = function()
            return {
                create_ui_project = {
                    name = "create_ui_project",
                    run = function(args)
                        return {
                            resource_found = true,
                            ui_project = {
                                uiid = "ui-1",
                                assetType = "PREFAB",
                                map_library_refreshed = false,
                                map_library_refresh_error = "stale indexing error",
                                map_library_project_found = false,
                            },
                        }
                    end,
                },
            }
        end
        """
    )


def test_create_ui_project_retries_and_clears_refresh_error(
    client: SimpleNamespace,
) -> None:
    _install_ui_create_fake(client, ready_after=1)

    created = _dispatch(client, "create_ui_project", {"name": "Created"})

    assert created.success is True, created.result
    project = created.result["ui_project"]
    assert project["uiid"] == "ui-1"
    assert project["assetType"] == "UI"
    assert project["map_library_project_found"] is True
    assert project["map_library_refreshed"] is True
    assert project["map_library_refresh_error"] is None
    assert project["model_resolvable"] is True
    calls = client.lua.globals().UI_CREATE_CALLS
    assert calls.load == 1
    assert calls.init == 1
    assert calls.get_map >= 2


def test_create_ui_project_rejects_created_but_unresolvable_model(
    client: SimpleNamespace,
) -> None:
    _install_ui_create_fake(client, ready_after=99)
    client.lua.execute(
        r"""
        UI_CLEANUP_CALLS = {}
        UI_EDITOR_WINDOW_CLOSED = 0
        UI_EDITOR_MODEL_CLOSED = 0
        MiniWorldMCP.tools.delete_prefab = function(args)
            UI_CLEANUP_CALLS[#UI_CLEANUP_CALLS + 1] = args
            return { success = true, result = { deleted = true } }
        end
        g_developerUI = {
            uiEditorNode = {
                _exited = false,
                closeNode = function(self)
                    UI_EDITOR_WINDOW_CLOSED = UI_EDITOR_WINDOW_CLOSED + 1
                    self._exited = true
                end,
            },
        }
        FAKE_ENGINE.instances.UIEditorModelManager.closeEditorProject = function()
            UI_EDITOR_MODEL_CLOSED = UI_EDITOR_MODEL_CLOSED + 1
        end
        """
    )

    created = _dispatch(client, "create_ui_project", {"name": "Broken"})

    assert created.success is False
    assert created.error.code == "EXEC_FAILED"
    assert "not resolvable" in created.error.message
    assert "ui-1" in created.error.message
    assert "cleaned up" in created.error.message
    calls = client.lua.globals().UI_CREATE_CALLS
    assert calls.init == 3
    assert calls.load == 1
    cleanup_calls = client.lua.globals().UI_CLEANUP_CALLS
    assert len(cleanup_calls) == 1
    assert cleanup_calls[1].uuid == "ui-1"
    assert cleanup_calls[1].confirm is True
    assert client.lua.globals().UI_EDITOR_WINDOW_CLOSED == 1
    assert client.lua.globals().UI_EDITOR_MODEL_CLOSED == 1


def test_create_ui_project_resolves_via_editor_model_without_map_index(
    client: SimpleNamespace,
) -> None:
    _install_ui_create_fake(client, ready_after=99)
    client.lua.execute(
        r"""
        package.preload["luascript.ugc.mcp.tools.UIEditorResolver"] = function()
            error("resolver unavailable in test")
        end
        local mgr = FAKE_ENGINE.instances.UIEditorModelManager
        mgr.LoadMapProject = function(self, owid)
            UI_CREATE_CALLS.load = UI_CREATE_CALLS.load + 1
        end
        mgr.getEditorModel = function(self, uiid)
            if uiid == "ui-1" then
                return {
                    getName = function() return "dialog_panel" end,
                    getUINodeData = function() return { id = "root" } end,
                }
            end
            return nil
        end
        """
    )

    created = _dispatch(client, "create_ui_project", {"name": "EditorOpen"})

    assert created.success is True, created.result
    project = created.result["ui_project"]
    assert project["assetType"] == "UI"
    assert project["model_resolvable"] is True
    assert project["map_library_project_found"] is False
    assert project["map_library_refreshed"] is False
    assert project["map_library_refresh_error"] is None
    assert "editor" in str(project["resolved_via"]).lower()
    calls = client.lua.globals().UI_CREATE_CALLS
    assert calls.load == 0
    assert calls.init == 0


def test_capability_emitter_runtime_probe_marks_unavailable(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        """
        package.preload["luascript.ugc.framework.mod.emmiter.EmitterEdit"] = function()
            return true
        end
        package.preload["luascript.ugc.mcp.tools.PrefabCapabilityTools"] = function()
            return {
                list_prefab_capabilities = {
                    name = "list_prefab_capabilities",
                    run = function()
                        return {
                            config_assets = {
                                { display = "Emitter", assetType = "EMITTERSET",
                                  kind = "emitter", status = "available_unverified" },
                                { display = "Skybox", assetType = "ENVSET",
                                  kind = "skybox", status = "available_unverified" },
                            },
                            notes = {},
                        }
                    end,
                },
            }
        end
        """
    )

    capability = _dispatch(client, "list_prefab_capabilities", {"category": "asset"})

    assert capability.success is True, capability.result
    emitter = capability.result["config_assets"][1]
    assert emitter["status"] == "unavailable"
    assert emitter["available"] is False
    assert emitter["reason"] == "EmitterEdit.GetDefaultData not available"
    probe = capability.result["runtime_probes"]["emitter"]
    assert probe["available"] is False
    assert probe["reason"] == "EmitterEdit.GetDefaultData not available"
    skybox = capability.result["config_assets"][2]
    assert skybox["status"] == "available_unverified"


def test_capability_emitter_runtime_probe_marks_available(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        """
        package.preload["luascript.ugc.framework.mod.emmiter.EmitterEdit"] = function()
            return { GetDefaultData = function() return { Name = "Emitter" } end }
        end
        package.preload["luascript.ugc.mcp.tools.PrefabCapabilityTools"] = function()
            return {
                list_prefab_capabilities = {
                    name = "list_prefab_capabilities",
                    run = function()
                        return {
                            config_assets = {
                                { display = "Emitter", kind = "emitter",
                                  status = "available_unverified" },
                            },
                            notes = {},
                        }
                    end,
                },
            }
        end
        """
    )

    capability = _dispatch(client, "list_prefab_capabilities", {"category": "asset"})

    assert capability.success is True, capability.result
    emitter = capability.result["config_assets"][1]
    assert emitter["status"] == "available"
    assert emitter["available"] is True
    assert emitter["reason"] is None
    assert capability.result["runtime_probes"]["emitter"]["available"] is True


def test_skill_capabilities_unavailable_returns_structured_probe(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        """
        package.preload["luascript.ugc.mcp.tools.SkillTools"] = function()
            return {
                list_skill_capabilities = {
                    name = "list_skill_capabilities",
                    run = function()
                        return {
                            __rpc_error = {
                                code = -32000,
                                message = "Skill session is not initialized",
                                data = { code = "SKILL_SESSION_UNAVAILABLE" },
                            },
                        }
                    end,
                },
            }
        end
        package.preload["luascript.ugc.mcp.tools.SkillConfigBridge"] = function()
            return {
                GetStatus = function()
                    return {
                        ok = false,
                        code = "SKILL_SESSION_UNAVAILABLE",
                        message = "Skill session is not initialized",
                    }
                end,
            }
        end
        """
    )

    result = _dispatch(client, "list_skill_capabilities", {})

    assert result.success is True, result.result
    assert result.result["available"] is False
    assert result.result["status"] == "unavailable"
    assert result.result["reason"] == "SkillConfigAssetService is not registered"
    assert result.result["capabilities"]["skill"]["available"] is False
    assert result.result["capabilities"]["timeline"]["available"] is False
    assert (
        result.result["capabilities"]["timeline"]["reason"]
        == "SkillConfigAssetService is not registered"
    )


def test_wait_prefab_saved_exposes_found_flag(client: SimpleNamespace) -> None:
    client.lua.execute(
        r"""
        WAIT_PREFAB_READY = false
        package.preload["luascript.ugc.mcp.tools.PrefabTools"] = function()
            return {
                wait_prefab_saved = {
                    name = "wait_prefab_saved",
                    run = function(args)
                        if WAIT_PREFAB_READY then
                            return {
                                uuid = args.uuid,
                                memory_ready = true,
                                resource_data_ready = true,
                                ready = true,
                                cfgId = 4,
                            }
                        end
                        return {
                            uuid = args.uuid,
                            memory_ready = false,
                            resource_data_ready = false,
                            ready = false,
                            cfgId = 0,
                        }
                    end,
                },
            }
        end
        """
    )

    missing = _dispatch(
        client,
        "wait_prefab_saved",
        {"uuid": "missing-prefab", "libdir": "lib"},
    )
    assert missing.success is True, missing.result
    assert missing.result["found"] is False
    assert missing.result["ready"] is False

    client.lua.execute("WAIT_PREFAB_READY = true")
    present = _dispatch(
        client,
        "wait_prefab_saved",
        {"uuid": "existing-prefab", "libdir": "lib"},
    )
    assert present.success is True, present.result
    assert present.result["found"] is True
    assert present.result["ready"] is True


def test_prefab_node_get_missing_is_not_found(client: SimpleNamespace) -> None:
    client.lua.execute(
        r"""
        package.preload["luascript.ugc.mcp.tools.NodeTools"] = function()
            return {
                get_node = {
                    name = "get_node",
                    run = function(args)
                        return {
                            __rpc_error = {
                                code = -32602,
                                message = "node_uuid not found: " .. tostring(args.node_uuid),
                                data = { code = "INVALID_PARAMS" },
                            },
                        }
                    end,
                },
            }
        end
        """
    )

    result = _dispatch(
        client,
        "get_node",
        {"prefab_uuid": "p-1", "node_uuid": "missing-node"},
    )

    assert result.success is False
    assert result.error.code == "NOT_FOUND"
    assert result.error.upstream_code == "INVALID_PARAMS"
    assert "missing-node" in result.error.message


def test_validate_prefab_dangling_refer_is_error(client: SimpleNamespace) -> None:
    client.lua.execute(
        r"""
        FAKE_ENGINE.prefabs["p-dangle"] = {
            uuid = "p-dangle",
            classType = 3,
            root = {
                uuid = "root-1",
                name = "Root",
                children = {},
                prefabrefer = { PrefabUUID = "missing-target" },
            },
        }
        """
    )

    result = _dispatch(
        client,
        "validate_prefab",
        {"prefab_uuid": "p-dangle", "libdir": "lib"},
    )

    assert result.success is True, result.result
    assert result.result["ok"] is False
    errors = result.result["errors"]
    dangling = [
        errors[i] for i in range(1, len(errors) + 1) if errors[i]["code"] == "dangling_refer"
    ]
    assert len(dangling) == 1
    assert "missing-target" in dangling[0]["message"]
    warnings = result.result["warnings"]
    assert all(warnings[i]["code"] != "dangling_refer" for i in range(1, len(warnings) + 1))


def test_save_component_code_syntax_failure_is_validation_failed(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        r"""
        SAVE_COMPONENT_CALLS = 0
        FAKE_ENGINE.instances.ComponentsMgr = {
            scriptInfo = { c1 = { sourceType = 1 } },
            CheckCmpCode = function(self, content)
                return false, "syntax error near line 1"
            end,
            SaveScript = function(self, id, content)
                SAVE_COMPONENT_CALLS = SAVE_COMPONENT_CALLS + 1
            end,
        }
        """
    )

    result = _dispatch(
        client,
        "save_component_code",
        {"component_id": "c1", "content": "function broken(", "check": True},
    )

    assert result.success is False
    assert result.error.code == "VALIDATION_FAILED"
    assert "syntax error" in result.error.message
    assert client.lua.globals().SAVE_COMPONENT_CALLS == 0


def test_open_ui_project_editor_open_without_flag_is_invalid_params(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        r"""
        OPEN_UI_CALLS = 0
        UIEditorDef = {
            projectOpening = false,
            checkCondition = function() return true end,
        }
        FAKE_ENGINE.instances.UIEditorModelManager = {
            addEditorModel = function() end,
            finishPendingProjectClose = function(self) return true end,
            isWaitingClose = false,
            openMapAndModModel = function(self, uiid)
                OPEN_UI_CALLS = OPEN_UI_CALLS + 1
                return { getName = function() return "UI" end }
            end,
            getMapModel = function(self, uiid) return {} end,
        }
        FAKE_ENGINE.instances.UIEditorMgr = { GetIsSaving = function() return false end }
        g_developerUI = {
            uiEditorNode = { _exited = false },
            showUiEditorNode = function() end,
        }
        """
    )

    rejected = _dispatch(client, "open_ui_project", {"uiid": "ui-1"})

    assert rejected.success is False
    assert rejected.error.code == "INVALID_PARAMS"
    assert "editor window is open" in rejected.error.message
    assert client.lua.globals().OPEN_UI_CALLS == 0


def test_list_resources_stable_sort_ties_by_uuid(client: SimpleNamespace) -> None:
    client.lua.execute(
        r"""
        local ids = {
            "r-09", "r-03", "r-12", "r-01", "r-08", "r-02",
            "r-11", "r-04", "r-10", "r-06", "r-13", "r-05", "r-07",
        }
        local datas = {}
        for _, id in ipairs(ids) do
            datas[id] = { resourceID = id, resourceName = "same-name", assetType = 1 }
        end
        local rdm = { datas = datas }
        function rdm:GetResDataByuuid(uuid) return self.datas[uuid] end
        FAKE_ENGINE.instances.ResourceDataMgr = rdm
        """
    )

    listed = _dispatch(client, "list_resources", {"dedupe": False, "limit": 50})

    assert listed.success is True, listed.result
    rows = listed.result["resources"]
    uuids = [rows[i]["uuid"] for i in range(1, len(rows) + 1)]
    assert uuids == sorted(uuids)
    assert len(uuids) == 13


def test_list_blueprints_offset_windows_filtered_list(client: SimpleNamespace) -> None:
    _install_blueprint_world(client)

    full = _dispatch(client, "list_blueprints", {"limit": 10})
    assert full.success is True, full.result
    rows = full.result["blueprints"]
    assert len(rows) == 2

    paged = _dispatch(client, "list_blueprints", {"limit": 1, "offset": 1})

    assert paged.success is True, paged.result
    assert paged.result["offset"] == 1
    assert paged.result["total"] == 2
    assert paged.result["returned"] == 1
    assert len(paged.result["blueprints"]) == 1
    assert paged.result["blueprints"][1]["key"] == rows[2]["key"]

    beyond = _dispatch(client, "list_blueprints", {"limit": 1, "offset": 99})
    assert beyond.success is True, beyond.result
    assert beyond.result["offset"] == 99
    assert beyond.result["total"] == 2
    assert beyond.result["returned"] == 0
    assert beyond.result["blueprints"]["__mcp_empty_array"] is True


def test_create_from_preset_wait_saved_polls_until_ready(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        r"""
        PRESET_POLL_CALLS = 0
        PRESETS = { mk = { id = "mk", kind = "prefab", root = {},
          create = { tool = "fake_create", args = {} } } }
        package.preload["luascript.ugc.mcp.tools.PrefabPresetDef"] = function()
            return { Find = function(id) return PRESETS[id] end }
        end
        MiniWorldMCP.tools.fake_create = function(args)
            return { success = true, result = { prefab = { uuid = "p-poll" } } }
        end
        MiniWorldMCP.tools.list_nodes = function(args)
            return { success = true, result = { root_uuid = "root", total = 1 } }
        end
        MiniWorldMCP.tools.wait_saved = function(args)
            PRESET_POLL_CALLS = PRESET_POLL_CALLS + 1
            local ready = PRESET_POLL_CALLS >= 3
            return { success = true, result = { ready = ready, memory_ready = ready } }
        end
        threadpool = {
            work = function(self, fn) fn() end,
            wait = function(self, seconds) end,
        }
        function run_preset_deferred(args)
            PRESET_DEFERRED_RESULT = nil
            local out = MiniWorldMCP.tools.create_from_preset(args)
            if type(out) == "table" and type(out.__deferred) == "function" then
                out.__deferred(function(result) PRESET_DEFERRED_RESULT = result end)
            else
                PRESET_DEFERRED_RESULT = out
            end
            return PRESET_DEFERRED_RESULT
        end
        """
    )

    result = client.lua.eval(
        "run_preset_deferred({ preset_id = 'mk', validate = false, save = false, "
        "  wait_saved = true })"
    )

    assert result.success is True, result.result
    assert result.result["wait_saved"]["ready"] is True
    assert result.result["wait_attempts"] == 3
    assert client.lua.globals().PRESET_POLL_CALLS == 3


def test_create_preset_batch_wait_saved_polls_pending_items(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        r"""
        PRESET_BATCH_POLLS = 0
        PRESETS = { mk = { id = "mk", kind = "prefab", root = {},
          create = { tool = "fake_create", args = {} } } }
        package.preload["luascript.ugc.mcp.tools.PrefabPresetDef"] = function()
            return { Find = function(id) return PRESETS[id] end }
        end
        MiniWorldMCP.tools.fake_create = function(args)
            return { success = true, result = { prefab = { uuid = "p-batch-poll" } } }
        end
        MiniWorldMCP.tools.list_nodes = function(args)
            return { success = true, result = { root_uuid = "root", total = 1 } }
        end
        MiniWorldMCP.tools.wait_saved = function(args)
            PRESET_BATCH_POLLS = PRESET_BATCH_POLLS + 1
            local ready = PRESET_BATCH_POLLS >= 4
            return { success = true, result = { ready = ready, memory_ready = ready } }
        end
        threadpool = {
            work = function(self, fn) fn() end,
            wait = function(self, seconds) end,
        }
        function run_preset_batch_deferred(args)
            PRESET_BATCH_RESULT = nil
            local out = MiniWorldMCP.tools.create_preset_batch(args)
            if type(out) == "table" and type(out.__deferred) == "function" then
                out.__deferred(function(result) PRESET_BATCH_RESULT = result end)
            else
                PRESET_BATCH_RESULT = out
            end
            return PRESET_BATCH_RESULT
        end
        """
    )

    result = client.lua.eval(
        "run_preset_batch_deferred({ items = {"
        " { preset_id = 'mk', validate = false, save = false },"
        " { preset_id = 'mk', validate = false, save = false } },"
        " validate = false, save = false, wait_saved = true })"
    )

    assert result.success is True, result.result
    items = result.result["items"]
    assert len(items) == 2
    assert items[1]["wait_saved"]["ready"] is True
    assert items[2]["wait_saved"]["ready"] is True
    assert items[1]["wait_attempts"] >= 2
    assert items[2]["wait_attempts"] >= 2
    assert client.lua.globals().PRESET_BATCH_POLLS >= 4
