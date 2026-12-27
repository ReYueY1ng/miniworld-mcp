from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import harness
import pytest

import handler_factory
import merged_tools
import tool_defs

CLIENT_LUA = harness.PLUGIN_ROOT / "client.lua"

BASE_LUA = r"""
UgcAssetType = {
    PREFAB = 1, ENVSET = 2, FILTERSET = 3, MATERIAL = 4, EFFECT = 5,
    SCRIPT = 7, TRIGGER = 8, UITEPLATE = 9, UITEMPLATE = 10,
    EMITTERSET = 22, AI = 100,
}
ComponentSourceType = { ScriptDev = 1, TriggerDev = 2 }
ObjType = { World = 1, Entity = 2, Block = 3, Item = 4 }
SceneTreeDefine = {
    SerializeType = { NormalSerialize = 1 },
    DataType = { AssetPrefab = { type = "AssetPrefab" }, AssetScene = { type = "AssetScene" } },
}
Mod_UI = 77
"""

FIXTURE_LUA = r"""
local F = {}

local Node = {}
Node.__index = Node
function Node:SetName(name) self.name = name end
function Node:GetComponentByName(name)
    for _, c in ipairs(self.components or {}) do
        if c.__name__ == name then return c end
    end
    return nil
end
function Node:CreateComponent(name)
    local c = { __name__ = name, name = name, displayName = name, properties = {} }
    function c:GetProperty(property_name)
        for _, p in ipairs(self.properties) do
            if p.name == property_name then return p end
        end
        return nil
    end
    function c:AddProperty(property_name, value)
        local p = { name = property_name, value = value, __type__ = "Int" }
        function p:GetValue() return self.value end
        function p:SetValue(v) self.value = v end
        self.properties[#self.properties + 1] = p
        return p
    end
    self.components[#self.components + 1] = c
    return c
end

local Prefab = {}
Prefab.__index = Prefab
function Prefab:SetLibDir(libdir) self.libdir = libdir end
function Prefab:SetForceSave(value) self.forcesave = value end
function Prefab:SetDirty(value) self.dirty = value end

function F.make_node(uuid, name, index, parent)
    return setmetatable({
        uuid = uuid, name = name, index = index, active = true,
        children = {}, components = {}, parent = parent,
    }, Node)
end

function F.make_prefab(uuid, name)
    local root = F.make_node(uuid .. "-root", "Root", 1, nil)
    local child = F.make_node(uuid .. "-child", "Child", 2, root)
    root.children[1] = child
    return setmetatable({
        uuid = uuid, name = name or "Prefab", uin = 10001, classType = 1,
        root = root, libdir = "lib", dirty = false, forcesave = false,
        createtime = 1,
    }, Prefab)
end

function F.install(engine)
    local spm = engine.instances.ScenePrefabMgr
    spm.LibDB = {}
    spm.logoned = true
    spm.uin = 10001
    spm.PlugMapDefaultLib = function() return true end
    spm.GenMapDefaultLibDir = function() return "lib" end
    spm.GetPrefabByUUID = function(self, libdir, uuid)
        local bucket = self.LibDB and self.LibDB[libdir]
        if bucket then return bucket[uuid] end
        return nil
    end
    spm.DeletePrefab = function(self, libdir, uuid)
        local bucket = self.LibDB and self.LibDB[libdir]
        if not bucket or not bucket[uuid] then return false end
        bucket[uuid] = nil
        return true
    end
    engine.instances["SceneTreeFileMgr"] = {
        GetResListByType = function() return {} end,
        table2json = function(self, value) LAST_JSON_DESC = value; return "{}" end,
        DeleteFile = function(self, uuid)
            DELETED_FILES = DELETED_FILES or {}
            table.insert(DELETED_FILES, tostring(uuid))
            return true
        end,
    }
    engine.instances["ResourceDataMgr"] = { datas = {}, curLibrary = 1 }
    engine.instances["UGCMapResourceMgr"] = {
        SaveContent = function()
            SAVE_CALLS = (SAVE_CALLS or 0) + 1
            return true
        end,
        DeleteAsset = function()
            DELETE_CALLS = (DELETE_CALLS or 0) + 1
            return true
        end,
        CancelSaveContent = function()
            CANCEL_CALLS = (CANCEL_CALLS or 0) + 1
            return true
        end,
    }
end

return F
"""


def _load_client(lua: Any, engine: Any) -> SimpleNamespace:
    engine.install(lua.globals())
    lua.globals().FAKE_ENGINE = engine
    lua.execute(BASE_LUA, name="round6_base")
    fixture = lua.execute(FIXTURE_LUA, name="round6_fixture")
    fixture.install(engine)
    lua.globals().fixture = fixture
    mw = lua.execute(CLIENT_LUA.read_text(encoding="utf-8"), name="client.lua")
    lua.globals().MiniWorldMCP = mw
    return SimpleNamespace(lua=lua, mw=mw, engine=engine, fixture=fixture)


@pytest.fixture
def client(lua_runtime: Any, fake_engine: Any) -> SimpleNamespace:
    return _load_client(lua_runtime, fake_engine)


def _dispatch(client: SimpleNamespace, tool: str, args: dict[str, Any] | None = None) -> Any:
    return client.mw.dispatch(tool, client.lua.table_from(args or {}))


def test_reload_merges_ui_live_object_without_init(client: SimpleNamespace) -> None:
    client.lua.execute(
        r"""
        local prefab = fixture.make_prefab("ui-live", "UIPrefab")
        local spm = FAKE_ENGINE.instances.ScenePrefabMgr
        spm.LibDB = { lib = { old = fixture.make_prefab("old", "Old") } }
        FAKE_ENGINE.instances["SceneProjectMgr"] = {
            LibDB = { lib = { ["ui-live"] = prefab } },
            curProject = prefab,
        }
        UI_PREFAB_OBJ = prefab
        """
    )
    listed = _dispatch(client, "list_prefabs", {"owid": 1001, "include_unsaved": True})
    assert listed.success is True, listed.result
    rows = [listed.result["prefabs"][i] for i in range(1, len(listed.result["prefabs"]) + 1)]
    by_uuid = {row["uuid"]: row for row in rows}
    assert set(by_uuid) == {"old", "ui-live"}
    live = by_uuid["ui-live"]
    assert live["libdir"] == "lib"
    assert live["source"] == "project"
    assert live["opened_in_ui"] is True
    assert live["saved"] is False
    same = client.lua.eval(
        "FAKE_ENGINE.instances.ScenePrefabMgr.LibDB.lib['ui-live'] == UI_PREFAB_OBJ"
    )
    assert same is True
    filtered = _dispatch(client, "list_prefabs", {"owid": 1001, "include_unsaved": False})
    assert filtered.result.total == 0
    assert filtered.result.unsaved_count == 2


def test_reload_scans_disk_when_bucket_is_non_empty(client: SimpleNamespace) -> None:
    client.lua.execute(
        r"""
        local spm = FAKE_ENGINE.instances.ScenePrefabMgr
        local old = fixture.make_prefab("old-mem", "OldMem")
        old.dirty = true
        spm.LibDB = { lib = { ["old-mem"] = old } }
        FAKE_ENGINE.instances["SceneTreeFileMgr"].GetResListByType = function(self, assetType)
            if assetType == 1 then return { { id = "disk-new" } } end
            return {}
        end
        FAKE_ENGINE.instances["SceneTreeFileMgr"].UnSerializeFileToTable = function(self, id, t)
            if id == "disk-new" and t == 1 then
                return { uuid = "disk-new", name = "DiskNew", root = { uuid = "r", children = {} } }
            end
        end
        FAKE_ENGINE.instances["SceneProjectMgr"] = {
            UnSerializeObject = function(self, raw)
                raw.root = { uuid = "r", children = {} }
                return raw
            end,
        }
        """
    )
    listed = _dispatch(client, "list_prefabs", {"owid": 1001, "include_unsaved": True})
    assert listed.success is True, listed.result
    rows = [listed.result["prefabs"][i] for i in range(1, len(listed.result["prefabs"]) + 1)]
    by_uuid = {row["uuid"]: row for row in rows}
    assert set(by_uuid) == {"old-mem", "disk-new"}
    assert by_uuid["old-mem"]["dirty"] is True


def test_node_selector_fallback_and_node_meta_path(client: SimpleNamespace) -> None:
    client.lua.execute(
        r"""
        local prefab = fixture.make_prefab("p-node", "NodeP")
        local spm = FAKE_ENGINE.instances.ScenePrefabMgr
        spm.LibDB = { lib = { ["p-node"] = prefab } }
        """
    )
    updated = _dispatch(
        client,
        "update_node",
        {"prefab_uuid": "p-node", "node_path": "0/0", "name": "RenamedByPath", "libdir": "lib"},
    )
    assert updated.success is True, updated.result
    assert updated.result.node.name == "RenamedByPath"
    assert updated.result.node.path == "0/0"
    assert updated.result.node.index == 2

    updated_by_name = _dispatch(
        client,
        "update_node",
        {"prefab_uuid": "p-node", "node_name": "RenamedByPath", "active": False},
    )
    assert updated_by_name.success is True, updated_by_name.result
    assert updated_by_name.result.node.active is False

    listed = _dispatch(client, "list_nodes", {"prefab_uuid": "p-node"})
    paths = [listed.result["nodes"][i]["path"] for i in range(1, 3)]
    assert paths == ["0", "0/0"]
    result = _dispatch(
        client,
        "list_node_components",
        {"prefab_uuid": "p-node", "node_index": 2},
    )
    assert result.success is True, result.result
    assert result.result.node_uuid == "p-node-child"


def test_node_uuid_survives_save_reload(client: SimpleNamespace) -> None:
    client.lua.execute(
        r"""
        local prefab = fixture.make_prefab("p-stable", "Stable")
        local spm = FAKE_ENGINE.instances.ScenePrefabMgr
        spm.LibDB = { lib = { ["p-stable"] = prefab } }
        FAKE_ENGINE.instances["SceneProjectMgr"] = {
            SerializeObject = function(self, obj)
                local function dump(node)
                    local desc = {
                        __type__ = "Node", name = node.name, index = node.index, children = {}
                    }
                    for i, child in ipairs(node.children or {}) do
                        desc.children[i] = dump(child)
                    end
                    return desc
                end
                return { __type__ = "AssetPrefab", uuid = "p-stable", root = dump(obj.root) }
            end,
            UnSerializeObject = function(self, raw)
                local function rebuild(desc)
                    local node = {
                        uuid = "fresh-" .. tostring(desc.name) .. tostring(desc.index),
                        name = desc.name, index = desc.index, children = {}, components = {},
                    }
                    function node:GetComponentByName() return nil end
                    for i, child in ipairs(desc.children or {}) do
                        node.children[i] = rebuild(child)
                    end
                    return node
                end
                local prefab = {
                    uuid = raw.uuid, name = raw.name or "Stable", uin = 10001,
                    classType = 1, root = rebuild(raw.root), libdir = "lib",
                }
                function prefab:SetLibDir(libdir) self.libdir = libdir end
                return prefab
            end,
            FindProject = function() return nil end,
            AddProject = function() end,
        }
        package.preload["luascript.ugc.mcp.tools.DependencyScanner"] = function()
            return { Scan = function() return {} end }
        end
        """
    )
    client.lua.execute("CLOCK = 2000; os.time = function() CLOCK = CLOCK + 1; return CLOCK end")
    saved = _dispatch(client, "save_prefab", {"uuid": "p-stable", "libdir": "lib"})
    assert saved.success is True, saved.result
    assert client.lua.eval("LAST_JSON_DESC.root.uuid") == "p-stable-root"
    assert client.lua.eval("LAST_JSON_DESC.root.children[1].uuid") == "p-stable-child"
    first_saved_at = saved.result.last_saved_at
    assert first_saved_at == 2001
    assert saved.result.dirty is False

    updated = _dispatch(
        client,
        "update_node",
        {"prefab_uuid": "p-stable", "node_path": "0/0", "name": "DirtyChild", "libdir": "lib"},
    )
    assert updated.success is True, updated.result
    listed_dirty = _dispatch(client, "list_prefabs", {"libdir": "lib", "include_unsaved": True})
    stable_row = next(
        listed_dirty.result["prefabs"][i]
        for i in range(1, len(listed_dirty.result["prefabs"]) + 1)
        if listed_dirty.result["prefabs"][i]["uuid"] == "p-stable"
    )
    assert stable_row["dirty"] is True
    saved_again = _dispatch(client, "save_prefab", {"uuid": "p-stable", "libdir": "lib"})
    assert saved_again.success is True, saved_again.result
    assert saved_again.result.dirty is False
    assert saved_again.result.last_saved_at == 2002

    client.lua.execute(
        r"""
        local spm = FAKE_ENGINE.instances.ScenePrefabMgr
        spm.LibDB = { lib = {} }
        FAKE_ENGINE.instances["SceneTreeFileMgr"].GetResListByType = function(self, t)
            if t == 1 then return { { id = "p-stable" } } end
            return {}
        end
        FAKE_ENGINE.instances["SceneTreeFileMgr"].UnSerializeFileToTable = function(self, id)
            if id == "p-stable" then return LAST_JSON_DESC end
        end
        FAKE_ENGINE.instances.SceneTreeFileMgr.GetResListByType = function(self, t)
            if t == 1 then return { { id = "p-stable" } } end
            return {}
        end
        """
    )
    nodes = _dispatch(client, "list_nodes", {"prefab_uuid": "p-stable", "libdir": "lib"})
    assert nodes.success is True, nodes.result
    got = [nodes.result["nodes"][i]["uuid"] for i in range(1, 3)]
    assert got == ["p-stable-root", "p-stable-child"]


def test_delete_open_prefab_detaches_editor_and_prevents_resurrection(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        r"""
        local prefab = fixture.make_prefab("p-open", "OpenP")
        local spm = FAKE_ENGINE.instances.ScenePrefabMgr
        spm.LibDB = { lib = { ["p-open"] = prefab } }
        FAKE_ENGINE.instances["SceneProjectMgr"] = {
            LibDB = { lib = { ["p-open"] = prefab } },
            curProject = prefab,
            DeleteProject = function(self, libdir, uuid)
                local b = self.LibDB and self.LibDB[libdir]
                if b then b[uuid] = nil end
                LOCAL_DELETE_CALLS = (LOCAL_DELETE_CALLS or 0) + 1
                return true
            end,
        }
        """
    )
    deleted = _dispatch(
        client,
        "delete_prefab",
        {"uuid": "p-open", "confirm": True, "libdir": "lib"},
    )
    assert deleted.success is True, deleted.result
    assert deleted.result.editor_detached is True
    assert deleted.result.project_lib_cleaned is True
    assert deleted.result.async_save_cancelled is True
    assert client.lua.eval("FAKE_ENGINE.instances.SceneProjectMgr.curProject == nil") is True
    assert (
        client.lua.eval("FAKE_ENGINE.instances.SceneProjectMgr.LibDB.lib['p-open'] == nil") is True
    )
    assert client.lua.eval("CANCEL_CALLS or 0") >= 1
    assert client.lua.eval("SAVE_CALLS or 0") == 0
    save = _dispatch(client, "save_prefab", {"uuid": "p-open", "libdir": "lib"})
    assert save.success is False
    assert save.error.code == "NOT_FOUND"
    assert client.lua.eval("SAVE_CALLS or 0") == 0


def test_delete_resource_ui_project_and_ui_template_fallback(client: SimpleNamespace) -> None:
    client.lua.execute(
        r"""
        local function add_ui_row(id, unique)
            local row = {
                resourceID = id, uuid = id, uniqueID = unique,
                resourceName = id, name = id, assetType = UgcAssetType.PREFAB,
                prefabType = Mod_UI, firstClassify = 5, libraryId = 1,
            }
            local rdm = FAKE_ENGINE.instances.ResourceDataMgr
            rdm.datas[unique] = row
        end
        add_ui_row("ui-proj-1", "u-ui-1")
        add_ui_row("ui-proj-2", "u-ui-2")
        add_ui_row("ui-proj-3", "u-ui-3")
        local rdm = FAKE_ENGINE.instances.ResourceDataMgr
        function rdm:GetResDataByuuid(uuid)
            for _, row in pairs(self.datas) do
                if row.resourceID == uuid then return row end
            end
        end
        function rdm:DeleteResourceData() return true end
        function rdm:DeleteResDataByuniqueID() return true end
        PROJECT_CLEAN = 0
        FAKE_ENGINE.instances["UIEditorModelManager"] = {
            delModOrMapModel = function() PROJECT_CLEAN = PROJECT_CLEAN + 1; return true end,
            delTotalModel = function() return true end,
            getTemplateModel = function() return nil end,
        }
        FAKE_ENGINE.instances["UIObjectMgr"] = {
            DeleteUIProject = function() PROJECT_CLEAN = PROJECT_CLEAN + 1; return true end,
        }
        FAKE_ENGINE.instances["UgcFileSystem"] = {
            DeleteDir = function() return true end,
        }
        """
    )
    project = _dispatch(
        client,
        "delete_resource",
        {"uuid": "ui-proj-1", "confirm": True, "asset_kind": "ui_project"},
    )
    assert project.success is True, project.result
    assert project.result.kind == "ui_project"
    assert project.result.ui_project_cleaned is True
    assert client.lua.eval("PROJECT_CLEAN") >= 1

    template = _dispatch(
        client,
        "delete_resource",
        {"uuid": "ui-proj-2", "confirm": True, "asset_kind": "ui_template"},
    )
    assert template.success is True, template.result
    assert template.result.kind == "ui_project"

    guarded = _dispatch(
        client,
        "delete_resource",
        {
            "uuid": "ui-proj-3",
            "confirm": True,
            "allow_prefab": True,
            "_prefab_only": True,
        },
    )
    assert guarded.success is False
    assert guarded.error.code == "NOT_FOUND"
    prefab_kind = _dispatch(
        client,
        "delete_prefab",
        {"uuid": "ui-proj-3", "confirm": True},
    )
    assert prefab_kind.success is False
    assert prefab_kind.error.code == "NOT_FOUND"
    resource_kind = _dispatch(
        client,
        "delete_resource",
        {
            "uuid": "ui-proj-3",
            "confirm": True,
            "asset_kind": "resource",
            "allow_prefab": True,
        },
    )
    assert resource_kind.success is False
    assert resource_kind.error.code == "INVALID_PARAMS"
    still_there = _dispatch(client, "list_resources", {"uuid": "ui-proj-3"})
    assert still_there.success is True, still_there.result
    assert still_there.result.found is True


def test_open_prefab_editor_hides_resource_bag_and_sets_callback(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        r"""
        local prefab = fixture.make_prefab("p-open-ed", "OpenEd")
        local spm = FAKE_ENGINE.instances.ScenePrefabMgr
        spm.LibDB = { lib = { ["p-open-ed"] = prefab } }
        HIDDEN = {}
        DISPATCHED = {}
        HIDEBAG = 0
        FAKE_ENGINE.instances["SceneProjectMgr"] = {
            LibDB = { lib = {} },
            curProject = nil,
            FindProject = function() return nil end,
            AddProject = function(self, libdir, p)
                self.LibDB[libdir] = self.LibDB[libdir] or {}
                self.LibDB[libdir][p.uuid] = p
            end,
            DoOpenProject = function(self, p) self.curProject = p end,
        }
        FAKE_ENGINE.instances["SceneEditorUIDataCenter"] = {
            GetGameType = function() return 1 end,
            SetToolTypeBeforeEditorPrefab = function() end,
            SetShowResourceBagAfterEditorPrefab = function() end,
            SetPrefabEditQuitCallBack = function(self, cb) QUIT_CALLBACK = cb end,
        }
        FAKE_ENGINE.instances["SceneEditorMsgHandler"] = {
            dispatcher = function(self, event, data)
                DISPATCHED[event] = data or true
            end,
        }
        FAKE_ENGINE.instances["UgcMsgHandler"] = {
            GetSceneTree = function()
                return {
                    dispatcher = function(self, event, data)
                        DISPATCHED[event] = data or true
                    end
                }
            end,
        }
        FAKE_ENGINE.instances["SceneTreeInterface"] = {
            SetWaitAddNode = function(self, value) WAIT_ADD_NODE = value end,
        }
        FAKE_ENGINE.instances["SceneEditorUIInterface"] = {
            HideBagByModel = function() HIDEBAG = HIDEBAG + 1 end,
        }
        CLOSED = {}
        FAKE_ENGINE.instances["MiniUIManager"] = {
            HideUI = function(self, name) HIDDEN[name] = true end,
            CloseUI = function(self, name) CLOSED[name] = true end,
            GetUIIsShown = function(self, name) return name == "ResourceFrameAutoGen" end,
        }
        SceneTreeDefine = { common = { show_scenetree = "show_scenetree" } }
        SceneEditorUIDef = {
            common = {
                enter_scenetree_mode = "enter_scenetree_mode",
                hide_resource_bag = "hide_resource_bag",
                Enter_AddObj_Mode = "enter_addobj",
            },
            EDIT_MODE = { SCENE_TREE = 2 },
        }
        """
    )
    opened = _dispatch(client, "open_prefab_editor", {"uuid": "p-open-ed", "libdir": "lib"})
    assert opened.success is True, opened.result
    assert opened.result.opened_editor is True
    assert client.lua.eval("HIDDEN['SceneEditorResourceMainFrameAutoGen']") is True
    assert client.lua.eval("HIDDEN['ResourceFrameAutoGen']") is True
    assert client.lua.eval("CLOSED['ResourceFrameAutoGen']") is True
    assert client.lua.eval("HIDEBAG") >= 1
    assert client.lua.eval("DISPATCHED['hide_resource_bag']") is True
    assert client.lua.eval("DISPATCHED['enter_scenetree_mode'] ~= nil") is True
    assert client.lua.eval("WAIT_ADD_NODE == nil") is True
    assert client.lua.eval("type(QUIT_CALLBACK) == 'function'") is True


def test_ui_canvas_refreshes_and_nodecount_syncs(client: SimpleNamespace) -> None:
    client.lua.execute(
        r"""
        local root = {
            id = "root", name = "Root", uiType = 1, pDevUINode = { id = "root" },
            attrs = { x = 0, y = 0, width = 100, height = 100 },
            children = {
                { id = "child1", name = "Child", uiType = 3,
                  attrs = { text = "old" }, children = {} }
            },
        }
        UI_MODEL = {
            data = { uiid = "ui-refresh", nodeCount = 1 },
            getUiid = function() return "ui-refresh" end,
            getName = function() return "Refresh" end,
            getUINodeData = function() return root end,
        }
        NEW_COMPONENT_ARGS = nil
        OLD_EXITED = false
        ClassList.UIEditorComponentNode = {
            new = function(param)
                NEW_COMPONENT_ARGS = param
                return {
                    rootNode = { removeFromParent = function() end },
                    CalGlobalRect = function() end,
                }
            end,
        }
        local oldComp = {
            baseOnExit = function() OLD_EXITED = true end,
            rootNode = { removeFromParent = function() end },
        }
        g_developerUI = {
            uiEditorNode = {
                _exited = false,
                uiid = "ui-refresh",
                uiRoot = { name = "uiRoot" },
                editCtr = { model = UI_MODEL },
                bg = { model = UI_MODEL },
                quickBtns = { model = UI_MODEL },
                setNodes = { model = UI_MODEL },
                comNodes = oldComp,
            },
        }
        UI_VIEW = g_developerUI.uiEditorNode
        UI_MODEL_DATA = root
        local fgEditor = {
            uid = "ui-editor-node", name = "UIEditorNode", children = {},
        }
        function fgEditor:getUid() return self.uid end
        function fgEditor:getName() return self.name end
        function fgEditor:isVisible() return true end
        function fgEditor:numChildren() return 0 end
        function fgEditor:getChildAt() return nil end
        local fgRoot = { uid = "fg-root", name = "root", children = { fgEditor } }
        function fgRoot:getUid() return self.uid end
        function fgRoot:getName() return self.name end
        function fgRoot:isVisible() return true end
        function fgRoot:numChildren() return #self.children end
        function fgRoot:getChildAt(index) return self.children[index + 1] end
        GRoot = { getInstance = function() return fgRoot end }
        FAKE_ENGINE.instances["UIEditorModelManager"] = {
            getEditorModel = function(self, uiid)
                if uiid == "ui-refresh" then return UI_MODEL end
            end,
        }
        package.preload["luascript.ugc.mcp.tools.UIEditorResolver"] = function()
            return {
                ResolveModel = function(uiid)
                    if uiid == "ui-refresh" then return UI_MODEL end
                    return nil, "not found"
                end,
            }
        end
        package.preload["luascript.ugc.mcp.tools.UINodeTools"] = function()
            return {
                set_ui_node_props = {
                    run = function(args)
                        UI_MODEL_DATA.children[1].attrs.text = "new"
                        return {
                            uiid = args.uiid, node_id = args.node_id,
                            applied = { "text" }, failed = {}
                        }
                    end,
                },
                get_ui_tree = {
                    run = function(args)
                        return { uiid = args.uiid, name = "Refresh", root = UI_MODEL_DATA }
                    end,
                },
            }
        end
        """
    )
    result = _dispatch(
        client,
        "set_ui_node_props",
        {"uiid": "ui-refresh", "node_id": "root", "props": {"x": 10}},
    )
    assert result.success is True, result.result
    assert result.result.editor_canvas.refreshed is True
    assert result.result.editor_canvas.node_count == 2
    assert client.lua.eval("OLD_EXITED") is True
    assert client.lua.eval("UI_VIEW.comNodes ~= nil and NEW_COMPONENT_ARGS ~= nil") is True
    assert client.lua.eval("NEW_COMPONENT_ARGS.parent == UI_VIEW.uiRoot") is True
    assert client.lua.eval("NEW_COMPONENT_ARGS.nodeData == UI_MODEL_DATA") is True
    assert client.lua.eval("UI_MODEL.data.nodeCount") == 2
    tree = _dispatch(client, "get_ui_tree", {"uiid": "ui-refresh"})
    assert tree.success is True, tree.result
    assert tree.result.nodecount == 2


def _install_fgui_world(client: SimpleNamespace) -> None:
    client.lua.execute(
        r"""
        local function make_node(uid, name, x, y, w, h, opts)
            opts = opts or {}
            local node = {
                uid = uid, name = name, text = opts.text or "", visible = opts.visible ~= false,
                children = {}, x = x, y = y, w = w, h = h, touchable = opts.touchable ~= false,
                cls = opts.cls or "GComponent", local_x = x, local_y = y,
            }
            function node:getUid() return self.uid end
            function node:getName() return self.name end
            function node:getId() return self.uid end
            function node:getText() return self.text end
            function node:isVisible() return self.visible end
            function node:isTouchable() return self.touchable end
            function node:getSize()
                return { x = self.w, y = self.h, width = self.w, height = self.h }
            end
            function node:localToGlobal(pos)
                local px, py = self.local_x, self.local_y
                local p = self.parent
                while p do
                    px = px + p.local_x
                    py = py + p.local_y
                    p = p.parent
                end
                return { x = px + (pos and pos.x or 0), y = py + (pos and pos.y or 0) }
            end
            function node:getLogicalGlobalPos() return { x = 99999, y = 99999 } end
            function node:getPosition() return { x = self.local_x, y = self.local_y } end
            function node:getParent() return self.parent end
            function node:numChildren() return #self.children end
            function node:getChildAt(index) return self.children[index + 1] end
            function node:getChildIndex(child)
                for i, c in ipairs(self.children) do
                    if c == child then return i - 1 end
                end
                return 0
            end
            function node:getObjByPos() return self.children[1] or self end
            return node
        end
        local root = make_node("root", "root", 0, 0, 1500, 850, { cls = "GRoot" })
        local watermark = make_node(
            "wm", "GameWaterMarkAutoGen", 0, 0, 1500, 850, { cls = "GRoot" })
        local mask = make_node("mask", "bg_mask", 0, 0, 1500, 850)
        mask.parent = watermark
        watermark.children[1] = mask
        local mainFrame = make_node("mainFrame", "mainFrame", 1505, 0, 608, 200)
        local mainChild = make_node("mainChild", "main", -544, 32, 512, 100)
        mainChild.parent = mainFrame
        mainFrame.children[1] = mainChild
        root.children[1] = mainFrame
        mainFrame.parent = root
        local lowBranch = make_node("lowBranch", "LowBranch", 0, 0, 1500, 850)
        local lowInner = make_node("lowInner", "LowInner", 100, 100, 200, 100)
        local hint = make_node("hint", "hint", 0, 0, 200, 100, { cls = "GButton" })
        hint.parent = lowInner
        lowInner.children[1] = hint
        lowInner.parent = lowBranch
        lowBranch.children[1] = lowInner
        local highBranch = make_node("highBranch", "HighBranch", 0, 0, 1500, 850)
        local card = make_node("card", "Card", 100, 100, 200, 100)
        local title = make_node(
            "title", "title", 10, 10, 80, 20,
            { text = "点击", cls = "GTextField", touchable = false })
        title.parent = card
        card.children[1] = title
        card.parent = highBranch
        highBranch.children[1] = card
        FGUI_ROOT = root
        FGUI_CARD = card
        FGUI_TITLE = title
        GRoot = { getInstance = function() return root end }
        local permanent = make_node("perm", "PERMANENT", 0, 0, 1500, 850, { cls = "GRoot" })
        lowBranch.parent = permanent
        permanent.children[1] = lowBranch
        highBranch.parent = permanent
        permanent.children[2] = highBranch
        local tooltip = make_node("tooltip", "FGUI_STRATA_TOOLTIP", 0, 0, 1500, 850)
        tooltip.parent = permanent
        permanent.children[3] = tooltip
        FGUI_TOOLTIP = tooltip
        local prev_get = GetInst
        GetInst = function(name)
            if name == "MiniUISceneMgr" then
                return { getCurrentSceneRootNode = function() return root end }
            end
            if name == "MiniUIManager" then
                return {
                    GetFGUIMgr = function()
                        return {
                            innerInterface = {
                                GetCurSceneRootNode = function() return permanent end
                            }
                        }
                    end,
                    OnAccelKey_Escape = function() return false end,
                }
            end
            return prev_get(name)
        end
        """
    )


def test_fgui_global_pos_hit_find_click_target(client: SimpleNamespace) -> None:
    _install_fgui_world(client)
    snap = _dispatch(client, "fgui_snapshot", {"root": "all", "max_depth": 3, "max_nodes": 50})
    assert snap.success is True, snap.result
    card = next(
        snap.result["nodes"][i]
        for i in range(1, len(snap.result["nodes"]) + 1)
        if snap.result["nodes"][i]["ref"] == "card"
    )
    assert card["rect"]["x"] == 100
    assert card["rect"]["y"] == 100
    frame = next(
        snap.result["nodes"][i]
        for i in range(1, len(snap.result["nodes"]) + 1)
        if snap.result["nodes"][i]["ref"] == "mainFrame"
    )
    assert frame["rect"]["x"] == 961
    assert frame["rect"]["w"] == 512

    hit = _dispatch(client, "fgui_hit", {"x": 110, "y": 110})
    assert hit.success is True, hit.result
    assert hit.result.hit is True
    assert hit.result.node.name == "Card"
    assert hit.result.node.click_target is not None
    empty_hit = _dispatch(client, "fgui_hit", {"x": 1490, "y": 840})
    assert empty_hit.success is True, empty_hit.result
    assert empty_hit.result.hit is True

    found = _dispatch(client, "fgui_find", {"text": "点击"})
    assert found.success is True, found.result
    match = found.result["matches"][1]
    assert match["click_ref"] == "card"
    assert match["click_target"]["ref"] == "card"


def test_fgui_act_back_closes_creator_popup(client: SimpleNamespace) -> None:
    _install_fgui_world(client)
    client.lua.execute(
        r"""
        local popup = {
            uid = "popup1", name = "labelCreator", text = "", visible = true, children = {},
            local_x = 0, local_y = 0,
        }
        function popup:getUid() return self.uid end
        function popup:getName() return self.name end
        function popup:isVisible() return true end
        function popup:isTouchable() return true end
        function popup:getSize() return { x = 10, y = 10, width = 10, height = 10 } end
        function popup:localToGlobal() return { x = 0, y = 0 } end
        function popup:getParent() return nil end
        function popup:numChildren() return 0 end
        function popup:getChildAt() return nil end
        FGUI_ROOT.children[#FGUI_ROOT.children + 1] = popup
        UIEditorMsg = { UIEDITOR_MSG = { ui_close_creator_node = 34 } }
        FAKE_UGCH = { dispatcher = function(self, event) CREATOR_CLOSED_EVENT = event end }
        local prev_get = GetInst
        GetInst = function(name)
            if name == "UgcMsgHandler" then
                return { GetUIEditor = function() return FAKE_UGCH end }
            end
            return prev_get(name)
        end
        """
    )
    back = _dispatch(client, "fgui_act", {"op": "back"})
    assert back.success is True, back.result
    assert back.result.creator_closed is True
    assert client.lua.eval("CREATOR_CLOSED_EVENT") == 34


def test_fgui_events_since_and_limit(client: SimpleNamespace) -> None:
    _install_fgui_world(client)
    client.lua.execute(
        r"""
        UIEventType_TouchBegin = 7
        DISPATCHER_LISTENER = nil
        FAKE_ENGINE.instances["MiniUIEventDispatcher"] = {
            addEventListener = function(self, node, eventType, fn)
                DISPATCHER_LISTENER = fn
                return "handle-1"
            end,
            removeEventListener = function() end,
        }
        FGUI_ROOT.getTouchTarget = function() return FGUI_CARD end
        """
    )
    sub = _dispatch(client, "fgui_events", {"op": "subscribe"})
    assert sub.success is True, sub.result
    assert sub.result.subscribed is True
    client.lua.execute(
        r"""
        DISPATCHER_LISTENER(FGUI_ROOT, { getInput = function() return nil end })
        DISPATCHER_LISTENER(FGUI_ROOT, { getInput = function() return nil end })
        DISPATCHER_LISTENER(FGUI_ROOT, { getInput = function() return nil end })
        """
    )
    first = _dispatch(client, "fgui_events", {"op": "poll", "limit": 2})
    assert first.success is True, first.result
    assert first.result.returned == 2
    assert first.result.has_more is True
    assert first.result["events"][1]["seq"] == 1
    assert first.result["events"][2]["seq"] == 2
    assert first.result.next_seq == 3
    second = _dispatch(
        client, "fgui_events", {"op": "poll", "since": first.result.next_seq, "limit": 10}
    )
    assert second.success is True, second.result
    assert second.result.returned == 1
    assert second.result["events"][1]["seq"] == 3
    assert second.result.has_more is False
    third = _dispatch(client, "fgui_events", {"op": "poll", "since": 99})
    assert third.result.returned == 0


def test_ai_catalog_description_fallback_and_accept_hint(client: SimpleNamespace) -> None:
    client.lua.execute(
        r"""
        package.preload["luascript.ugc.mcp.tools.AITreeTools"] = function()
            return {
                list_ai_node_types = {
                    run = function()
                        return {
                            node_types = {
                                {
                                    node_type_id = 100008,
                                    name = "UGCTask_EventPlayerItem", description = 0
                                },
                            },
                            total = 1,
                        }
                    end,
                },
                accept_ai_tree = {
                    run = function(args)
                        return {
                            accepted = false, reason = "project_is_dirty",
                            tree_uuid = args.tree_uuid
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
    assert entry.description != 0
    assert entry.description is not None

    accepted = _dispatch(client, "accept_ai_tree", {"tree_uuid": "tree-1"})
    assert accepted.success is True, accepted.result
    assert accepted.result.accepted is False
    assert accepted.result.next_action == "finalize"


def test_new_facade_targets_and_accept_next_action() -> None:
    facades, _ = merged_tools.build_facades(
        tool_defs.TOOL_DEFS,
        tool_defs.BRIDGED_TOOL_DEFS,
        handler_factory.native_schema,
        tool_defs._UNSET,
        tool_defs.ScriptSourceType,
    )
    by_name = {facade.name: facade for facade in facades}
    prefab_targets = dict(by_name["prefab_session"].targets)
    assert prefab_targets["refresh"].tool == "refresh_prefab_lib"
    assert prefab_targets["sync"].tool == "refresh_prefab_lib"
    assert prefab_targets["open_editor"].tool == "open_prefab_editor"
    ui_targets = dict(by_name["ui_project"].targets)
    assert ui_targets["list"].tool == "list_ui_projects"
    assert ui_targets["open_editor"].tool == "open_ui_project"
    delete_targets = dict(by_name["delete_asset"].targets)
    assert delete_targets["ui_project"].tool == "delete_resource"

    class RM:
        async def send_event(
            self, event: str, data: dict[str, Any] | None = None, **_: Any
        ) -> dict[str, Any]:
            return {
                "success": True,
                "result": {"accepted": False, "reason": "project_is_dirty"},
            }

    handler = merged_tools.make_handler(by_name["accept"], RM(), handler_factory._finish)
    result = asyncio.run(handler(target="ai_tree", tree_uuid="tree-1"))
    body = result if isinstance(result, dict) else result.structured_content
    inner = body.get("result", body)
    assert inner["next_action"] == "finalize"


def test_import_prefab_tree_creates_new_prefab_and_strips_node_uuids(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        r"""
        package.preload["luascript.ugc.mcp.tools.DependencyScanner"] = function()
            return { Scan = function() return {} end }
        end
        SAVE_CALLS = 0
        FAKE_ENGINE.instances.SceneProjectMgr = {
            uin = 10001,
            SerializeObject = function(self, obj)
                local function dump(node)
                    return {
                        __type__ = "Node", name = node.name, index = node.index,
                        children = {},
                    }
                end
                return { __type__ = "AssetPrefab", uuid = obj.uuid, root = dump(obj.root) }
            end,
            FindProject = function() return true end,
            AddProject = function() return true end,
            CommonCreateProjectByCfg = function(self, tree)
                IMPORTED_TREE = tree
                return fixture.make_prefab("p-imported", tree.root.name or "Imported")
            end,
        }
        """
    )

    imported = client.lua.eval(
        """MiniWorldMCP.dispatch('import_prefab_tree', {
            tree = {
                __type__ = 'AssetPrefab',
                uuid = 'old-prefab',
                classType = 1,
                root = {
                    __type__ = 'Node', uuid = 'old-root', name = 'Root', index = 1,
                    children = {
                        { __type__ = 'Node', uuid = 'old-child', name = 'Child',
                          index = 2, children = {} }
                    }
                }
            },
            name = 'ImportedCopy',
            libdir = 'lib'
        })"""
    )
    assert imported.success is True, imported.result
    assert imported.result.prefab.uuid == "p-imported"
    assert imported.result.prefab.name == "ImportedCopy"
    assert imported.result.created is True
    assert imported.result.saved is True
    assert client.lua.eval("IMPORTED_TREE.uuid == nil") is True
    assert client.lua.eval("IMPORTED_TREE.root.uuid == nil") is True
    assert client.lua.eval("IMPORTED_TREE.root.children[1].uuid == nil") is True
    assert client.lua.eval("IMPORTED_TREE.root.children[1].name") == "Child"
    assert client.lua.eval("SAVE_CALLS") >= 1

    invalid = client.lua.eval("MiniWorldMCP.dispatch('import_prefab_tree', { libdir = 'lib' })")
    assert invalid.success is False
    assert invalid.error.code == "INVALID_PARAMS"


def test_ai_tree_table_export_and_import_handlers(client: SimpleNamespace) -> None:
    client.lua.execute(
        r"""
        PLUGGED_LIB = nil
        RENAMED_AI = nil
        CREATED_TABLE = nil
        FAKE_ENGINE.instances.AIEditorInterface = {
            EnterWorld = function(self, uin, libdir) ENTERED_AI = true end,
            GetEnterLib = function(self) return "data/w1001/CustomAI" end,
        }
        FAKE_ENGINE.instances.AIProjectManager = {
            uin = 10001,
            PlugLib = function(self, libdir) PLUGGED_LIB = libdir end,
            LogOn = function() end,
            GetProjectByUUID = function(self, libdir, uuid)
                if uuid == "t1" then
                    return {
                        ToTable = function()
                            return { rootnode = { uuid = "r1", children = {} }, Name = "MyAI" }
                        end,
                        GetName = function() return "MyAI" end,
                    }
                end
                return nil
            end,
            CreateProjectFromTable = function(self, libdir, tableCfg)
                CREATED_TABLE = tableCfg
                return {
                    GetUUID = function() return "t-new" end,
                    GetName = function() return "ImportedAI" end,
                    SetName = function() end,
                }
            end,
            SetProjectName = function(self, libdir, uuid, name)
                RENAMED_AI = { libdir = libdir, uuid = uuid, name = name }
            end,
            SaveProject = function() end,
        }
        """
    )

    exported = client.lua.eval(
        "MiniWorldMCP.dispatch('export_ai_tree_table', { tree_uuid = 't1' })"
    )
    assert exported.success is True, exported.result
    assert exported.result.tree_uuid == "t1"
    assert exported.result.name == "MyAI"
    assert exported.result.table.rootnode.uuid == "r1"
    assert client.lua.eval("PLUGGED_LIB") == "data/w1001/CustomAI"

    imported = client.lua.eval(
        """MiniWorldMCP.dispatch('import_ai_tree_table', {
            table = { rootnode = { uuid = 'r-copy', children = {} }, Name = 'CopyAI' },
            name = 'CopyAI'
        })"""
    )
    assert imported.success is True, imported.result
    assert imported.result.tree_uuid == "t-new"
    assert imported.result.name == "ImportedAI"
    assert client.lua.eval("CREATED_TABLE.rootnode.uuid") == "r-copy"
    assert client.lua.eval("RENAMED_AI.uuid") == "t-new"
    assert client.lua.eval("RENAMED_AI.name") == "CopyAI"

    missing = _dispatch(client, "export_ai_tree_table", {"tree_uuid": "missing"})
    assert missing.success is False
    assert missing.error.code == "NOT_FOUND"
    invalid = client.lua.eval("MiniWorldMCP.dispatch('import_ai_tree_table', {})")
    assert invalid.success is False
    assert invalid.error.code == "INVALID_PARAMS"
