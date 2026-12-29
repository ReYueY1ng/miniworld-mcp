"""Offline behaviour tests for the trigger editing tool surface.

The bundle is executed as one chunk (the way MWRC loads it) against a fake
VisualCode runtime that models the workspace/block/trigger objects the editing
code drives: trigger blocks own event/condition/action child lists, block
arguments are addressable blocks, deleting a trigger deletes its children, and
plugging a child removes it from the top-block set.

No real game client is involved: the refresh assertion is the
``RESET_WORKSPACE`` message the editor page listens to.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import harness
import pytest

import merged_tools
import tool_defs
from handler_factory import _finish, native_schema

CLIENT_LUA = harness.PLUGIN_ROOT / "client.lua"
TOOL_DEFS_PATH = harness.PLUGIN_ROOT / "tool_defs.py"

FIXTURE_LUA = r"""
local F = {}
local seq = 0

local function uid(prefix)
    seq = seq + 1
    return string.format("%s-%03d", prefix, seq)
end

local function copy(value)
    if type(value) ~= "table" then return value end
    local out = {}
    for key, item in pairs(value) do out[key] = copy(item) end
    return out
end

F.calls = { actor_save = 0, actor_selected = 0, workspace_save = 0, code_gen = 0 }
F.dispatched = {}
F.actors = {}
F.shown = {}

local Block = {}
Block.__index = Block

local function newBlock(workspace, cfg)
    local block = setmetatable({}, Block)
    for key, value in pairs(cfg) do
        if key ~= "messages" and key ~= "children" then block[key] = copy(value) end
    end
    block.id = cfg.id or uid("blk")
    block.workspace = workspace
    block.messages = {}
    for mi, message in ipairs(cfg.messages or {}) do
        local out = { msg = message.msg, args = {} }
        for ai, arg in ipairs(message.args or {}) do
            local copyArg = copy(arg)
            copyArg.id = arg.id or uid("arg")
            copyArg.checktype = copyArg.checktype or copyArg.check
            out.args[ai] = copyArg
            if workspace and workspace.blockDB then workspace.blockDB[copyArg.id] = copyArg end
        end
        block.messages[mi] = out
    end
    if block.switch == nil then block.switch = true end
    return block
end

function Block:GetId() return self.id end
function Block:GetType() return self.blockType end
function Block:SetSwitch(value) self.switch = value end
function Block:GetSwitch() return self.switch end
function Block:SetPos(x, y) self.x, self.y = x, y end
function Block:SetExtraParam(key, value)
    self.extraParam = self.extraParam or {}
    self.extraParam[key] = value
end
function Block:GetExtraParam(key) return self.extraParam and self.extraParam[key] end

local WS = {}
WS.__index = WS

function F.new_workspace(id)
    return setmetatable({ id = id, topBlockDB = {}, blockDB = {}, name = "canvas" }, WS)
end

function WS:GetId() return self.id end
function WS:GetTopBlockDB() return self.topBlockDB end
function WS:GetBlockById(id) return self.blockDB[id] end

function WS:CreateTopBlock(cfg)
    local block = newBlock(self, cfg)
    self.topBlockDB[block.id] = block
    self.blockDB[block.id] = block
    return block
end

function WS:CreateTriggerBlock(cfg, optId, name)
    local block = newBlock(self, cfg)
    block.children = { event = {}, condition = {}, action = {} }
    block.extraParam = { ["1"] = name }
    if optId then block.id = optId end
    self.topBlockDB[block.id] = block
    self.blockDB[block.id] = block
    return block
end

function WS:PlugToTrigger(triggerId, childId, branch, index)
    local trigger, child = self.blockDB[triggerId], self.blockDB[childId]
    if not trigger or not child or not trigger.children then return false end
    child.parentId = triggerId
    self.topBlockDB[childId] = nil
    table.insert(trigger.children[branch], index, { activate = true, block = child })
    return true
end

function WS:SetBlockValue(id, value, enumid, valuetype)
    local block = self.blockDB[id]
    if not block then return end
    block.value, block.enumid, block.valuetype = value, enumid, valuetype
end

function WS:SetBlockExtraParam(id, key, value)
    local block = self.blockDB[id]
    if block then block:SetExtraParam(key, value) end
end

function WS:SetTriggerBlockChildActivate(triggerId, branch, index, activate)
    local trigger = self.blockDB[triggerId]
    if trigger and trigger.children[branch][index] then
        trigger.children[branch][index].activate = activate
    end
end

function WS:DeleteBlockById(id)
    local block = self.blockDB[id]
    if not block then return false end
    if block.children then
        for _, branch in ipairs({ "event", "condition", "action" }) do
            for _, entry in ipairs(block.children[branch]) do
                self:DeleteBlockById(entry.block.id)
            end
            block.children[branch] = {}
        end
    end
    for _, message in ipairs(block.messages or {}) do
        for _, arg in ipairs(message.args or {}) do
            self.blockDB[arg.id] = nil
        end
    end
    if block.parentId then
        local parent = self.blockDB[block.parentId]
        if parent and parent.children then
            for _, branch in ipairs({ "event", "condition", "action" }) do
                local list = parent.children[branch]
                for index = #list, 1, -1 do
                    if list[index].block.id == id then table.remove(list, index) end
                end
            end
        end
    end
    self.blockDB[id] = nil
    self.topBlockDB[id] = nil
    return true
end

local Actor = {}
Actor.__index = Actor

local function newActor(id)
    return setmetatable({
        id = id,
        workspaces = {},
        objects = {},
        name = "actor",
        curWorkspaceId = nil,
    }, Actor)
end

function Actor:GetWorkspaceCount() return #self.workspaces end
function Actor:GetWorkspaceByIndex(index) return self.workspaces[index] end
function Actor:GetWorkspaceById(id)
    for _, brief in ipairs(self.workspaces) do
        if brief.id == id then return brief end
    end
    return nil
end
function Actor:GetWorkspaceName(id)
    local brief = self:GetWorkspaceById(id)
    return brief and brief.name
end
function Actor:SetWorkspaceName(id, name)
    local brief = self:GetWorkspaceById(id)
    if brief then brief.name = name end
end
function Actor:SetWorkspaceModifyTime(id, value)
    local brief = self:GetWorkspaceById(id)
    if brief then brief.modifyTime = value end
end
function Actor:SelectWorkspace(id)
    local brief = self:GetWorkspaceById(id)
    if not brief then return false end
    if self.curWorkspaceId and self.curWorkspaceId ~= id then
        F.calls.workspace_save = F.calls.workspace_save + 1
    end
    self.curWorkspaceId = id
    F.wsMgr.MainWorkspace = self.objects[id]
    return true
end
function Actor:CreateWorkspace(bchange)
    local brief = { id = uid("ws"), name = "new", modifyTime = 0, index = #self.workspaces + 1 }
    table.insert(self.workspaces, brief)
    self.objects[brief.id] = F.new_workspace(brief.id)
    return brief
end
function Actor:Save()
    F.calls.actor_save = F.calls.actor_save + 1
    F.calls.saved_workspace = self.curWorkspaceId
end
function Actor:OnSelected()
    F.calls.actor_selected = F.calls.actor_selected + 1
    self.selected = true
end

local WSManager = { MainWorkspace = nil }
function WSManager:GetMainWorkspace() return self.MainWorkspace end
function WSManager:SaveMainWorkspace()
    F.calls.workspace_save = F.calls.workspace_save + 1
    return true
end
function WSManager:MainWorkspaceGenCode()
    F.calls.code_gen = F.calls.code_gen + 1
end

local ActorManager = { actors = F.actors, curActor = nil, curRootDir = "" }
function ActorManager:GetActorPath(param)
    return "ugc/scene/logic/components/triggers/projects/" .. tostring(param.uiid)
end
function ActorManager:GetActorById(path, id) return self.actors[id] end

local Catalog = {
    event = {
        ID = 1001, BlockType = 1, type = "EventGameCreate", name = "EVENT",
        cfgName = "当游戏创建", messages = { { msg = "当游戏创建", args = {} } },
    },
    log = {
        ID = 2001, BlockType = 2, type = "action_output_log", name = "ACTION",
        cfgName = "输出日志",
        messages = { { msg = "输出日志 %1", args = {
            { paramid = 1010, valuetype = 1, check = "String", checktype = "String", value = "hi" },
        } } },
    },
    daytime = {
        ID = 2002, BlockType = 2, type = "action_set_daytime", name = "ACTION",
        cfgName = "设置时间",
        messages = { { msg = "设置时间 %1", args = {
            { paramid = 1080, valuetype = 5, check = "Enum", checktype = "Enum", value = 0 },
        } } },
    },
    equal = {
        ID = 3001, BlockType = 4, type = "math_equal", name = "math_equal",
        output = "Boolean", cfgName = "等于",
        messages = { { msg = "%1 等于 %2", args = {
            { paramid = 1001, valuetype = 1, check = "Number", checktype = "Number", value = 0 },
            { paramid = 1001, valuetype = 1, check = "Number", checktype = "Number", value = 0 },
        } } },
    },
}
F.catalog = Catalog

local DataManager = {}
DataManager.blockToolList = {
    { category = "Event", name = "事件", blocklist = { [1] = { Catalog.event } } },
    { category = "Action", name = "动作", blocklist = { [1] = { Catalog.log, Catalog.daytime } } },
    { category = "Math", name = "数学", blocklist = { [1] = { Catalog.equal } } },
}
function DataManager:GetToolBoxList() return self.blockToolList end
function DataManager:GetBlockDef(id)
    for _, typeDef in ipairs(self.blockToolList) do
        for _, sortList in pairs(typeDef.blocklist) do
            for _, cfg in ipairs(sortList) do
                if cfg.ID == id then return cfg end
            end
        end
    end
    return nil
end
function DataManager:GetParamInfo(paramid, valuetype, value)
    if valuetype == 5 then
        return { param = "Trigger.Option." .. tostring(value), desc = tostring(value) }
    end
    return { desc = value }
end

local MsgHandler = {}
function MsgHandler:dispatcher(eventName, param)
    F.dispatched[#F.dispatched + 1] = { event = eventName, param = param }
end

local Helper = { actor = nil }
function Helper:GetVCActor() return self.actor end
function Helper:GetNewBlockName(kind)
    seq = seq + 1
    if kind == 8 then return "触发器" .. tostring(seq) end
    return "块" .. tostring(seq)
end
function Helper:GetNewWorkSpaceName()
    seq = seq + 1
    return "画布" .. tostring(seq)
end
function Helper:ChooseActorWorkSpace(id)
    if self.actor then self.actor:SelectWorkspace(id) end
end

local UIManager = {}
function UIManager:IsShown(name) return F.shown[name] == true end

F.wsMgr = WSManager
F.actorMgr = ActorManager

function F.seed(actorId)
    local actor = newActor(actorId)
    F.actors[actorId] = actor
    local brief = actor:CreateWorkspace(true)
    brief.name = "画布1"
    actor:SetWorkspaceName(brief.id, brief.name)
    F.actor = actor
    F.workspace = actor.objects[brief.id]
    return actor
end

function F.set_editor(open, actorId)
    F.shown["VisualCodeMainViewAutoGen"] = open == true
    Helper.actor = open and (F.actors[actorId or "trig-1"]) or nil
    if Helper.actor then
        local actor = Helper.actor
        actor:SelectWorkspace(actor.curWorkspaceId or actor.workspaces[1].id)
    end
end

function F.install(engine)
    engine.ScenePrefabMgr.PlugMapDefaultLib = function(self, owid) return true end
    engine.ScenePrefabMgr.GenMapDefaultLibDir = function(self, owid) return "lib" end

    engine.classes["VCActorMgr"] = { GetInst = function() return ActorManager end }
    engine.classes["VCWorkSpaceMgr"] = { GetInst = function() return WSManager end }
    engine.classes["VisualCodeDataManager"] = { GetInst = function() return DataManager end }
    engine.classes["VisualCodeMsgHandler"] = { GetInst = function() return MsgHandler end }
    engine.classes["VisualCodeUIHelper"] = { GetInst = function() return Helper end }
    engine.classes["MiniUIManager"] = { GetInst = function() return UIManager end }

    _G.VisualCodeDef = {
        ActorType = { WorldCmp = 1003, CmpBegin = 999 },
        ActorToObjType = 1000,
        msg = { RESET_WORKSPACE = "resetWorkSpace" },
        ExtraParamKey = { Name = "1" },
    }
    _G.VSBlockType = { Event = 1, Action = 2, Condition = 5, TriggerBlock = 8 }
    _G.VCValueType = { Boolean = "Boolean" }
    _G.VCBlockName = { Action = "ACTION", Event = "EVENT" }
    _G.VCIsTriggerBlock = function(block)
        return type(block) == "table" and block.type == "trigger_block"
    end
    _G.UgcDeepCopy = copy

    F.seed("trig-1")
    return F
end

function F.count(name) return F.calls[name] or 0 end
function F.last_dispatch()
    return F.dispatched[#F.dispatched]
end
function F.block_count()
    local count = 0
    local workspace = F.wsMgr.MainWorkspace
    if workspace then
        for _ in pairs(workspace.blockDB) do count = count + 1 end
    end
    return count
end
function F.top_block_count()
    local count = 0
    local workspace = F.wsMgr.MainWorkspace
    if workspace then
        for _ in pairs(workspace.topBlockDB) do count = count + 1 end
    end
    return count
end
function F.child_count(triggerId, branch)
    local workspace = F.wsMgr.MainWorkspace
    local trigger = workspace and workspace.blockDB[triggerId]
    if not trigger then return -1 end
    return #trigger.children[branch]
end

return F
"""


def _load_tool_defs():
    spec = importlib.util.spec_from_file_location("tool_defs_trigger", TOOL_DEFS_PATH)
    assert spec is not None and spec.loader is not None, f"missing {TOOL_DEFS_PATH}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def to_py(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    items = getattr(value, "items", None)
    if items is not None:
        return {key: to_py(item) for key, item in items()}
    return value


def as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    items = getattr(value, "items", None)
    if items is None:
        return []
    data = dict(items())
    if data.get("__mcp_empty_array"):
        return []
    keys = sorted(key for key in data if isinstance(key, int))
    return [to_py(data[key]) for key in keys]


@pytest.fixture
def client(lua_runtime, fake_engine):
    fake_engine.install(lua_runtime.globals())
    fixture = lua_runtime.execute(FIXTURE_LUA)
    fixture.install(fake_engine)
    lua_runtime.execute(
        "package.loaded['cjson'] = {"
        " encode = function() return '{}' end,"
        " decode = function() return {} end }"
    )
    mw = lua_runtime.execute(Path(CLIENT_LUA).read_text(encoding="utf-8"), name="client.lua")
    return SimpleNamespace(lua=lua_runtime, mw=mw, fix=fixture, engine=fake_engine)


def _tbl(lua, value):
    if isinstance(value, list):
        table = lua.table()
        for index, item in enumerate(value, 1):
            table[index] = _tbl(lua, item)
        return table
    if isinstance(value, dict):
        table = lua.table()
        for key, item in value.items():
            table[key] = _tbl(lua, item)
        return table
    return value


def _dispatch(client: SimpleNamespace, tool: str, args: dict[str, Any]):
    return client.mw.dispatch(tool, _tbl(client.lua, args))


def _call(client, tool, args):
    result = _dispatch(client, tool, args)
    assert result["success"] is True, f"{tool} failed: {result['result']}"
    return to_py(result["result"])


def _error(client, tool, args) -> tuple[str, str]:
    result = _dispatch(client, tool, args)
    assert result["success"] is False, f"{tool} unexpectedly succeeded"
    error = to_py(result["error"])
    return error["code"], error["message"]


def _create(client, **overrides):
    args = {"name": "T1"}
    args.update(overrides)
    if args.get("name") is None:
        args.pop("name")
    return _call(client, "create_trigger", args)


def test_trigger_tool_set_is_registered(client) -> None:
    names = [
        "list_triggers",
        "list_trigger_blocks",
        "create_trigger",
        "add_trigger_block",
        "set_trigger_block",
        "remove_trigger",
        "save_trigger",
    ]
    missing = [name for name in names if client.mw.tools[name] is None]
    assert not missing, f"trigger handlers missing from the bundle: {missing}"

    defs = {td.name for td in _load_tool_defs().TOOL_DEFS}
    assert set(names) <= defs


def test_catalog_lists_definitions_by_branch_and_query(client) -> None:
    payload = _call(client, "list_trigger_blocks", {"branch": "action", "limit": 10})
    entries = as_list(payload["blocks"])
    assert {entry["type"] for entry in entries} == {"action_output_log", "action_set_daytime"}
    assert payload["total"] == 2
    assert all(entry["branch"] == "action" for entry in entries)

    filtered = _call(client, "list_trigger_blocks", {"query": "当游戏创建"})
    assert [entry["id"] for entry in as_list(filtered["blocks"])] == [1001]

    paged = _call(client, "list_trigger_blocks", {"limit": 1, "offset": 1})
    assert paged["total"] == 4
    assert len(as_list(paged["blocks"])) == 1
    assert paged["truncated"] is True


def test_create_add_and_list_rebuild_the_open_editor(client) -> None:
    client.fix.set_editor(True)
    trigger = _create(client)["trigger"]
    trigger_id = trigger["id"]
    assert trigger["name"] == "T1"
    assert client.fix.count("actor_save") == 0

    last = to_py(client.fix.last_dispatch()["param"])
    assert to_py(client.fix.last_dispatch()["event"]) == "resetWorkSpace"
    assert last["forceBlockId"] == trigger_id

    event = _call(
        client,
        "add_trigger_block",
        {"trigger_id": trigger_id, "branch": "event", "block_type": "EventGameCreate"},
    )
    assert event["block"]["type"] == "EventGameCreate"
    assert event["block"]["branch"] == "event"

    text = 'line "one"\nline two'
    action = _call(
        client,
        "add_trigger_block",
        {
            "trigger_id": trigger_id,
            "branch": "action",
            "block_type": "action_output_log",
            "params": [text],
        },
    )
    action_id = action["block"]["id"]
    assert action["params_applied"] == 1
    assert as_list(action["block"]["args"])[0]["value"] == text
    assert action["refreshed"] is True
    assert to_py(client.fix.last_dispatch()["param"])["forceBlockId"] == action_id

    listed = _call(client, "list_triggers", {})
    assert listed["total"] == 1
    trigger_view = as_list(listed["triggers"])[0]
    assert trigger_view["id"] == trigger_id
    assert as_list(trigger_view["events"])[0]["type"] == "EventGameCreate"
    actions = as_list(trigger_view["actions"])
    assert actions[0]["id"] == action_id
    assert as_list(actions[0]["args"])[0]["value"] == text
    assert as_list(trigger_view["conditions"]) == []
    assert listed["editor_open"] is True


def test_create_auto_names_the_trigger(client) -> None:
    client.fix.set_editor(True)
    auto = _create(client, name=None)["trigger"]
    assert auto["name"].startswith("触发器")


def test_option_argument_stores_enum_text_and_numeric_id(client) -> None:
    client.fix.set_editor(True)
    trigger_id = _create(client)["trigger"]["id"]
    added = _call(
        client,
        "add_trigger_block",
        {
            "trigger_id": trigger_id,
            "branch": "action",
            "block_type": "action_set_daytime",
            "params": [7],
        },
    )
    arg = as_list(added["block"]["args"])[0]
    assert arg["value"] == "Trigger.Option.7"
    assert arg["enumid"] == 7
    assert arg["valuetype"] == 5


def test_headless_edit_by_component_id(client) -> None:
    client.fix.set_editor(False)
    trigger_id = _create(client, uiid="trig-1", actor_type=1003)["trigger"]["id"]
    assert client.fix.count("actor_selected") == 1

    added = _call(
        client,
        "add_trigger_block",
        {
            "uiid": "trig-1",
            "actor_type": 1003,
            "trigger_id": trigger_id,
            "branch": "condition",
            "block_type": "math_equal",
        },
    )
    assert added["refreshed"] is False
    listed = _call(client, "list_triggers", {"uiid": "trig-1", "actor_type": 1003})
    assert as_list(as_list(listed["triggers"])[0]["conditions"])[0]["type"] == "math_equal"


def test_headless_edit_requires_actor_type(client) -> None:
    client.fix.set_editor(False)
    code, message = _error(client, "list_triggers", {"uiid": "trig-1"})
    assert code == "INVALID_PARAMS"
    assert "actor_type is required" in message


def test_edits_stay_in_memory_until_save(client) -> None:
    client.fix.set_editor(True)
    trigger_id = _create(client)["trigger"]["id"]
    assert client.fix.count("actor_save") == 0

    saved = _call(client, "save_trigger", {"focus_block_id": trigger_id})
    assert saved["saved"]["actor"] is True
    assert saved["saved"]["workspace"] is True
    assert saved["saved"]["code"] is True
    assert client.fix.count("actor_save") == 1
    assert client.fix.count("code_gen") == 1
    assert saved["refreshed"] is True


def test_add_refuses_unknown_and_mismatched_definitions(client) -> None:
    client.fix.set_editor(True)
    trigger_id = _create(client)["trigger"]["id"]

    code, message = _error(
        client,
        "add_trigger_block",
        {"trigger_id": trigger_id, "branch": "event", "block_type": "does_not_exist"},
    )
    assert code == "INVALID_PARAMS"
    assert "no block definition" in message

    code, message = _error(
        client,
        "add_trigger_block",
        {"trigger_id": trigger_id, "branch": "event", "block_type": "action_output_log"},
    )
    assert code == "INVALID_PARAMS"
    assert "no block definition" in message

    assert client.fix.child_count(trigger_id, "event") == 0


def test_add_rejects_extra_params_and_rolls_back(client) -> None:
    client.fix.set_editor(True)
    trigger_id = _create(client)["trigger"]["id"]

    code, message = _error(
        client,
        "add_trigger_block",
        {
            "trigger_id": trigger_id,
            "branch": "action",
            "block_type": "action_output_log",
            "params": ["a", "b"],
        },
    )
    assert code == "INVALID_PARAMS"
    assert "no matching arg" in message
    assert client.fix.child_count(trigger_id, "action") == 0


def test_set_and_remove_report_missing_blocks(client) -> None:
    client.fix.set_editor(True)
    code, _ = _error(client, "set_trigger_block", {"block_id": "nope", "enabled": False})
    assert code == "NOT_FOUND"
    code, _ = _error(client, "remove_trigger", {"block_id": "nope"})
    assert code == "NOT_FOUND"

    trigger_id = _create(client)["trigger"]["id"]
    code, message = _error(client, "set_trigger_block", {"block_id": trigger_id})
    assert code == "INVALID_PARAMS"
    assert "nothing to set" in message


def test_set_rename_toggle_and_argument(client) -> None:
    client.fix.set_editor(True)
    trigger_id = _create(client)["trigger"]["id"]
    added = _call(
        client,
        "add_trigger_block",
        {
            "trigger_id": trigger_id,
            "branch": "action",
            "block_type": "action_output_log",
            "params": ["first"],
        },
    )
    block_id = added["block"]["id"]

    renamed = _call(client, "set_trigger_block", {"block_id": trigger_id, "name": "改名"})
    assert renamed["changed"]["name"] == "改名"
    assert _call(client, "list_triggers", {})["triggers"][1]["name"] == "改名"

    updated = _call(
        client,
        "set_trigger_block",
        {"block_id": block_id, "arg_index": 1, "value": "second"},
    )
    assert updated["changed"]["arg"]["index"] == 1
    assert as_list(updated["block"]["args"])[0]["value"] == "second"

    disabled = _call(client, "set_trigger_block", {"block_id": block_id, "enabled": False})
    assert disabled["changed"]["enabled"] is False
    listed = _call(client, "list_triggers", {})
    assert as_list(as_list(listed["triggers"])[0]["actions"])[0]["enabled"] is False


def test_remove_trigger_deletes_children_and_empties_list(client) -> None:
    client.fix.set_editor(True)
    trigger_id = _create(client)["trigger"]["id"]
    _call(
        client,
        "add_trigger_block",
        {"trigger_id": trigger_id, "branch": "event", "block_type": "EventGameCreate"},
    )
    _call(
        client,
        "add_trigger_block",
        {
            "trigger_id": trigger_id,
            "branch": "action",
            "block_type": "action_output_log",
            "params": ["x"],
        },
    )
    assert client.fix.block_count() > 3

    removed = _call(client, "remove_trigger", {"block_id": trigger_id})
    assert removed["removed"]["trigger"] is True
    assert len(removed["removed"]["blocks"]) == 2
    assert removed["refreshed"] is True

    listed = _call(client, "list_triggers", {})
    assert listed["total"] == 0
    assert as_list(listed["triggers"]) == []
    assert client.fix.block_count() == 0


def test_empty_workspace_lists_no_triggers(client) -> None:
    listed = _call(client, "list_triggers", {"uiid": "trig-1", "actor_type": 1003})
    assert listed["total"] == 0
    assert as_list(listed["triggers"]) == []
    assert listed["workspace"]["attached"] is True


def test_open_editor_on_another_component_is_refused(client) -> None:
    client.fix.seed("trig-2")
    client.fix.set_editor(True, "trig-2")

    code, message = _error(client, "list_triggers", {"uiid": "trig-1"})
    assert code == "INVALID_PARAMS"
    assert "another trigger component" in message


def test_unknown_component_is_not_found(client) -> None:
    client.fix.set_editor(False)
    code, message = _error(client, "list_triggers", {"uiid": "missing"})
    assert code == "NOT_FOUND"
    assert "trigger project not found" in message


class _RecordingRM:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def send_event(self, event, data=None, timeout=30.0, **_):  # noqa: ASYNC109 - mirrors RequestManager
        self.calls.append((event, dict(data or {})))
        return {"success": True, "result": {"ok": True}}


def _trigger_facade():
    facades, _ = merged_tools.build_facades(
        tool_defs.TOOL_DEFS,
        tool_defs.BRIDGED_TOOL_DEFS,
        native_schema,
        tool_defs._UNSET,
        tool_defs.ScriptSourceType,
    )
    return next(facade for facade in facades if facade.name == "trigger")


def test_trigger_facade_routes_every_action() -> None:
    import asyncio

    facade = _trigger_facade()
    assert [selector for selector, _ in facade.targets] == [
        "list",
        "catalog",
        "create",
        "add",
        "set",
        "remove",
        "save",
    ]

    expected = {
        "list": ("list_triggers", {"uiid": "trig-1"}),
        "catalog": ("list_trigger_blocks", {"branch": "event"}),
        "create": ("create_trigger", {"name": "T"}),
        "add": (
            "add_trigger_block",
            {"trigger_id": "t", "branch": "event", "block_type": "EventGameCreate"},
        ),
        "set": ("set_trigger_block", {"block_id": "b", "enabled": False}),
        "remove": ("remove_trigger", {"block_id": "b"}),
        "save": ("save_trigger", {"uiid": "trig-1"}),
    }
    for action, (event, kwargs) in expected.items():
        rm = _RecordingRM()
        handler = merged_tools.make_handler(facade, rm, _finish)
        asyncio.run(handler(action=action, **kwargs))
        assert rm.calls[0][0] == event
        payload = rm.calls[0][1]
        assert {key: payload[key] for key in kwargs} == kwargs


def test_trigger_facade_refuses_unknown_action_and_undeclared_param() -> None:
    import asyncio

    facade = _trigger_facade()
    rm = _RecordingRM()
    result = asyncio.run(merged_tools.make_handler(facade, rm, _finish)(action="explode"))
    envelope = result if isinstance(result, dict) else result.structured_content
    assert envelope["success"] is False
    assert envelope["error"]["code"] == "INVALID_PARAMS"
    assert not rm.calls

    rm = _RecordingRM()
    result = asyncio.run(
        merged_tools.make_handler(facade, rm, _finish)(
            action="add", trigger_id="t", branch="event", nope=1
        )
    )
    envelope = result if isinstance(result, dict) else result.structured_content
    assert envelope["success"] is False
    assert envelope["error"]["code"] == "INVALID_PARAMS"
    assert not rm.calls


def test_trigger_facade_documents_per_action_requirements() -> None:
    description = _trigger_facade().description
    assert "- add: trigger_id, branch" in description
    assert "- set: block_id" in description
    assert "- remove: block_id" in description
