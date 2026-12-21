"""Smoke-test the built client against the fake engine.

The bundle is executed as one chunk (that is how MWRC loads it), then every
advertised tool must resolve to a Lua handler.  A representative subset is
dispatched with one valid and one invalid call; invalid calls must come back
as structured ``{success=false, result=<message>}`` tables, never as a Lua
traceback escaping into Python.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import harness
import pytest

CLIENT_LUA = harness.PLUGIN_ROOT / "client.lua"
TOOL_DEFS_PATH = harness.PLUGIN_ROOT / "tool_defs.py"

# A tiny object model for the six representative handlers.  Everything is
# built on the shared fake_engine fixture; nothing here touches a real engine.
FIXTURE_LUA = r"""
local F = {}

local function make_property(name, value, typ)
    local p = { name = name, value = value, __type__ = typ or "Int" }
    function p:GetValue() return self.value end
    function p:SetValue(v) self.value = v end
    return p
end

local function make_component(name, properties)
    local c = { __name__ = name, name = name, displayName = name, properties = properties or {} }
    function c:GetProperty(property_name)
        for _, p in ipairs(self.properties) do
            if p.name == property_name then return p end
        end
        return nil
    end
    return c
end

local Node = {}
Node.__index = Node
function Node:SetName(name) self.name = name end
function Node:GetComponentByName(name)
    for _, c in ipairs(self.components) do
        if c.__name__ == name then return c end
    end
    return nil
end
function Node:CreateComponent(name)
    local c = make_component(name, {})
    self.components[#self.components + 1] = c
    return c
end

local Prefab = {}
Prefab.__index = Prefab
function Prefab:CreateNode(node_type, parent)
    local node = setmetatable({
        uuid = self.uuid .. "-node-" .. tostring(#self._order + 1),
        name = node_type or "Node",
        node_type = node_type or "Node",
        children = {},
        components = {},
        parent = parent,
    }, Node)
    self._order[#self._order + 1] = node
    if parent then
        parent.children[#parent.children + 1] = node
    elseif not self.root then
        self.root = node
    end
    return node
end

function F.install(engine)
    engine.ScenePrefabMgr.PlugMapDefaultLib = function(self, owid) return true end
    engine.ScenePrefabMgr.GenMapDefaultLibDir = function(self, owid) return "lib" end
    engine.ScenePrefabMgr.GetPrefabByUUID = function(self, libdir, uuid)
        return engine.prefabs[uuid]
    end

    engine.UGCMapResourceMgr.ReadDataAsString = function(self, component_id, mod_id)
        if component_id == "cmp-ok" then
            return "print('hi')", { component_id = component_id, sourceType = "ScriptDev" }
        end
        return nil, nil
    end

    local ScriptLog = { open = true, cache = {} }
    function ScriptLog:IsOpenDebug() return self.open end
    function ScriptLog:GetDebugCache() return self.cache end
    function ScriptLog:ClearRunData() self.cache = {} end
    engine.instances["ScriptLog"] = ScriptLog
    engine.classes["ScriptLog"] = { GetInst = function() return ScriptLog end }
    engine.ScriptLog = ScriptLog

    function F.new_prefab(uuid)
        local prefab = setmetatable({
            uuid = uuid,
            name = "P",
            nodes = {},
            node_order = {},
            root = nil,
            _order = {},
        }, Prefab)
        engine.prefabs[uuid] = prefab
        return prefab
    end

    return engine
end

function F.add_prefab_node(prefab, name, component_name, properties)
    local node = prefab:CreateNode("emptynode", nil)
    node:SetName(name)
    if component_name then
        local component = node:CreateComponent(component_name)
        component.properties = properties or {}
    end
    return node
end

function F.make_property(name, value, typ) return make_property(name, value, typ) end

return F
"""


def _load_tool_defs():
    spec = importlib.util.spec_from_file_location("tool_defs_smoke", TOOL_DEFS_PATH)
    assert spec is not None and spec.loader is not None, f"missing {TOOL_DEFS_PATH}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def client(lua_runtime, fake_engine):
    # The shared fixture installs the engine on itself; the client bundle needs
    # the same stubs in the Lua globals.
    fake_engine.install(lua_runtime.globals())
    fixture = lua_runtime.execute(FIXTURE_LUA)
    fixture.install(fake_engine)
    lua_runtime.execute(
        "package.loaded['cjson'] = {"
        " encode = function() return '{}' end,"
        " decode = function() return {} end }"
    )
    mw = lua_runtime.execute(
        Path(CLIENT_LUA).read_text(encoding="utf-8"),
        name="client.lua",
    )

    fixture.new_prefab("p-add")
    prop_prefab = fixture.new_prefab("p-prop")
    prop_node = fixture.add_prefab_node(
        prop_prefab,
        "N",
        "Script",
        lua_runtime.table_from([fixture.make_property("speed", 0, "Int")]),
    )
    array_prefab = fixture.new_prefab("p-arr")
    array_node = fixture.add_prefab_node(
        array_prefab,
        "N",
        "Script",
        lua_runtime.table_from([fixture.make_property("items", {}, "Array")]),
    )

    return SimpleNamespace(
        lua=lua_runtime,
        mw=mw,
        fixture=fixture,
        engine=fake_engine,
        prop_node=prop_node,
        array_node=array_node,
    )


def _dispatch(client, tool: str, args: dict):
    return client.mw.dispatch(tool, client.lua.table_from(args))


def _proplike_args(client) -> dict:
    return {
        "prefab_uuid": "p-prop",
        "node_uuid": client.prop_node.uuid,
        "component_name": "Script",
    }


def _arraylike_args(client) -> dict:
    return {
        "prefab_uuid": "p-arr",
        "node_uuid": client.array_node.uuid,
        "component_name": "Script",
        "property_name": "items",
    }


def test_every_advertised_native_tool_resolves(client) -> None:
    tool_defs = _load_tool_defs().TOOL_DEFS
    missing = [td.name for td in tool_defs if client.mw.tools[td.name] is None]
    assert not missing, f"tools advertised in Python but not registered in built client: {missing}"


CASES = [
    pytest.param(
        "get_component_info",
        {"component_id": "cmp-ok"},
        {"component_id": "missing"},
        "failed to read component info",
        id="get_component_info",
    ),
    pytest.param(
        "add_node",
        {"prefab_uuid": "p-add", "name": "Root"},
        {"prefab_uuid": "does-not-exist"},
        "Prefab not found",
        id="add_node",
    ),
    pytest.param("set_property", "prop", None, "property_name required", id="set_property"),
    pytest.param("array_op", "array", None, "unknown action", id="array_op"),
    pytest.param(
        "wait_saved",
        {"uuid": "res-1"},
        {},
        "ResourceDataMgr not available",
        id="wait_saved",
    ),
    pytest.param(
        "read_debug_log",
        {},
        {},
        "Debug logging is not enabled",
        id="read_debug_log",
    ),
]


@pytest.mark.parametrize(("tool", "valid_args", "invalid_args", "expected_error"), CASES)
def test_dispatch_valid_and_invalid(client, tool, valid_args, invalid_args, expected_error) -> None:
    if valid_args == "prop":
        valid_args = {**_proplike_args(client), "property_name": "speed", "value": 5}
        invalid_args = _proplike_args(client)  # missing property_name
    elif valid_args == "array":
        valid_args = {**_arraylike_args(client), "action": "list"}
        invalid_args = {**_arraylike_args(client), "action": "bogus"}

    valid = _dispatch(client, tool, valid_args)
    assert valid["success"] is True, f"{tool}: valid call failed with {valid['result']!r}"

    if tool == "read_debug_log":
        # The tool has no argument-validation branch; its documented failure
        # path is debug logging being disabled.
        client.engine.ScriptLog.open = False

    invalid = _dispatch(client, tool, invalid_args)
    assert invalid["success"] is False, f"{tool}: invalid call unexpectedly succeeded"
    message = invalid["result"]
    assert isinstance(message, str), f"{tool}: error must be a string, got {message!r}"
    assert expected_error in message, f"{tool}: expected {expected_error!r} in {message!r}"


def test_invalid_add_node_is_a_structured_error_not_a_traceback(client) -> None:
    result = _dispatch(client, "add_node", {"prefab_uuid": "does-not-exist"})
    assert result["success"] is False
    assert result["result"].startswith("NOT_FOUND: Prefab not found:")
    assert "stack traceback" not in result["result"]


def test_get_state_reports_the_current_owid(client) -> None:
    result = _dispatch(client, "get_state", {})

    assert result["success"] is True
    payload = result["result"]
    assert payload["owid"] == client.engine.WorldMgr.world_id
    assert payload["uin"] == client.engine.AccountManager.uin


def test_set_property_on_an_array_property_is_refused_with_the_array_op_hint(client) -> None:
    result = _dispatch(client, "set_property", {**_arraylike_args(client), "value": [1, 2]})

    assert result["success"] is False
    assert result["error"]["code"] == "INVALID_PARAMS"
    assert "array_op" in result["result"]


def test_removals_without_confirm_are_coded_confirm_required(client) -> None:
    removed = _dispatch(
        client, "remove_component", {**_proplike_args(client), "component_name": "Script"}
    )
    deleted = _dispatch(client, "delete_resource", {"uuid": "res-1"})

    assert removed["success"] is False
    assert removed["error"]["code"] == "CONFIRM_REQUIRED"
    assert deleted["success"] is False
    assert deleted["error"]["code"] == "CONFIRM_REQUIRED"


def test_delete_resource_prefab_only_guard_refuses_non_prefab(client) -> None:
    client.lua.globals().FAKE_ENGINE = client.engine
    client.lua.execute(
        "UgcAssetType = { PREFAB = 7, SCRIPT = 11 } "
        "local rdm = { datas = { "
        "  ['res-1'] = { resourceID = 'res-1', resourceName = 'Script', "
        "    assetType = 11, uniqueID = 'RES_1', libraryId = 1 }, "
        "  ['res-prefab'] = { resourceID = 'res-prefab', resourceName = 'Prefab', "
        "    assetType = 7, uniqueID = 'RES_2', libraryId = 1 } } } "
        "function rdm:GetResDataByuuid(uuid) return self.datas[uuid] end "
        "FAKE_ENGINE.instances.ResourceDataMgr = rdm "
        "FAKE_ENGINE.UGCMapResourceMgr.DeleteAsset = function() DELETED_RESOURCE = true end"
    )
    result = _dispatch(
        client,
        "delete_resource",
        {"uuid": "res-1", "confirm": True, "allow_prefab": True, "_prefab_only": True},
    )

    assert result["success"] is False
    assert result["error"]["code"] == "NOT_FOUND"
    assert client.lua.globals().DELETED_RESOURCE is None

    prefab_guard = _dispatch(client, "delete_resource", {"uuid": "res-prefab", "confirm": True})
    assert prefab_guard["success"] is False
    assert prefab_guard["error"]["code"] == "INVALID_PARAMS"


def test_set_property_syncs_copyid_for_edit_components(client) -> None:
    prefab = client.fixture.new_prefab("p-copy")
    node = client.fixture.add_prefab_node(
        prefab,
        "Block",
        "BlockEdit",
        client.lua.table_from([client.fixture.make_property("copyid", 0, "Number")]),
    )
    client.lua.globals().FAKE_ENGINE = client.engine
    client.lua.execute(
        "local p = FAKE_ENGINE.prefabs['p-copy'] function p:SetCopyId(id) COPYID_SET = id end"
    )

    result = _dispatch(
        client,
        "set_property",
        {
            "prefab_uuid": "p-copy",
            "node_uuid": node.uuid,
            "component_name": "BlockEdit",
            "property_name": "copyid",
            "value": 42,
        },
    )

    assert result["success"] is True, result
    assert result["result"]["applied"]["copyid_synced"] is True
    assert client.lua.globals().COPYID_SET == 42


def test_list_resources_keeps_official_metadata_fields(client) -> None:
    client.lua.globals().FAKE_ENGINE = client.engine
    client.lua.execute(
        "UgcAssetType = { PREFAB = 7, SCRIPT = 11 } "
        "local rdm = { datas = { ['res-meta'] = { "
        "  resourceID = 'res-meta', resourceName = 'Meta', assetType = 11, "
        "  uniqueID = 'RES_M', libraryId = 1, resType = 3, fileName = 'meta.lua', "
        "  materialType = 2, editTypeStr = 'edit', colorId = 9, isOwner = true, "
        "  canEditor = true, noDelete = false, resourceStatus = 1, serverId = 's1', "
        "  uploadVersion = 7, resourceIcon = 'icon.png', urlIcon = 'url.png' } } } "
        "function rdm:GetResDataByuuid(uuid) return self.datas[uuid] end "
        "FAKE_ENGINE.instances.ResourceDataMgr = rdm"
    )

    result = _dispatch(client, "list_resources", {"limit": 10})

    assert result["success"] is True, result
    resource = result["result"]["resources"][1]
    assert resource["fileName"] == "meta.lua"
    assert resource["isOwner"] is True
    assert resource["resourceIcon"] == "icon.png"
    assert resource["uploadVersion"] == 7


def test_get_prefab_tree_attaches_node_uuids(client) -> None:
    prefab = client.fixture.new_prefab("p-tree")
    root = client.fixture.add_prefab_node(prefab, "Root")
    client.lua.globals().P = prefab
    client.lua.globals().FAKE_ENGINE = client.engine
    client.lua.execute(
        "SceneTreeDefine = { SerializeType = { NormalSerialize = 1 } } "
        "CHILD = P:CreateNode('emptynode', P.root) "
        "CHILD:SetName('Child') "
        "FAKE_ENGINE.instances.SceneProjectMgr = { SerializeObject = function() "
        "  return { __type__ = 'AssetPrefab', root = { __type__ = 'Node', "
        "    name = 'Root', index = 1, children = { { __type__ = 'Node', "
        "      name = 'Child', index = 2, children = {} } } } } "
        "end }"
    )

    result = _dispatch(client, "get_prefab_tree", {"uuid": "p-tree"})

    assert result["success"] is True, result
    tree = result["result"]["tree"]
    assert tree["root"]["uuid"] == root.uuid
    assert tree["root"]["children"][1]["uuid"] == client.lua.globals().CHILD.uuid


def test_list_prefabs_honors_limit_and_reports_the_library_size(client) -> None:
    bucket = {}
    for index in range(3):
        prefab = client.fixture.new_prefab(f"lp-{index}")
        bucket[prefab.uuid] = prefab
    manager = client.lua.globals().GetInst("ScenePrefabMgr")
    manager.LibDB = client.lua.table_from({"lib": client.lua.table_from(bucket)})

    page = _dispatch(client, "list_prefabs", {"libdir": "lib", "limit": 2, "include_unsaved": True})
    complete = _dispatch(
        client, "list_prefabs", {"libdir": "lib", "limit": 3, "include_unsaved": True}
    )

    assert page["success"] is True
    assert page["result"]["total"] == 3
    assert page["result"]["truncated"] is True
    assert len(page["result"]["prefabs"]) == 2
    assert complete["result"]["truncated"] is False
    assert len(complete["result"]["prefabs"]) == 3


def test_exec_ugc_code_returns_the_chunk_values_without_the_pcall_flag(client) -> None:
    client.lua.execute(
        """
        ModScriptSourceType = { Official = 1, DevTrigger = 2, DevScript = 3 }
        CmpLogType = { System = 1 }
        CmpEnvEnum = { LogLevel = { Error = 1 } }
        Service = { Log = { PrintDevLog = function() end } }
        UGCGetInst = (function(original)
            return function(name)
                if name == "ScriptEnvMgr" then
                    return { GetScriptFenv = function() return {} end }
                end
                return original(name)
            end
        end)(UGCGetInst)
        """
    )

    result = _dispatch(client, "exec_ugc_code", {"code": "return 1, 'two'"})

    assert result["success"] is True
    returns = result["result"]["returns"]
    assert returns[1] == 1
    assert returns[2] == "two"
