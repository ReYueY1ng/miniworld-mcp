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

F.calls = {
    actor_save = 0, actor_selected = 0, workspace_save = 0,
    code_gen = 0, change_cfg = 0, open_editor = 0,
}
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
            if workspace then workspace.blockDB[copyArg.id] = copyArg end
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
function Block:GetRootBlock()
    if self.workspace:IsTopBlock(self.id) then return self end
    local parent = self.parentId and self.workspace:GetBlockById(self.parentId)
    return parent and parent:GetRootBlock() or self
end

local WS = {}
WS.__index = WS
function F.new_workspace(id)
    return setmetatable({
        id = id, topBlockDB = {}, blockDB = {}, name = "canvas",
        commentsArray = {}, modifyTime = 0,
    }, WS)
end
function WS:GetId() return self.id end
function WS:GetName() return self.name end
function WS:SetName(name) self.name = name end
function WS:GetTopBlockDB() return self.topBlockDB end
function WS:GetBlockDB() return self.blockDB end
function WS:GetBlockById(id) return self.blockDB[id] end
function WS:IsTopBlock(id) return self.topBlockDB[id] ~= nil end
function WS:GetModifyTime() return self.modifyTime end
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
function WS:UnPlugFromTrigger(childId, branch)
    local child = self.blockDB[childId]
    if not child or not child.parentId then return false end
    local trigger = self.blockDB[child.parentId]
    if not trigger or not trigger.children then return false end
    for index, entry in ipairs(trigger.children[branch] or {}) do
        if entry.block and entry.block.id == childId then
            table.remove(trigger.children[branch], index)
            child.parentId = nil
            self.topBlockDB[childId] = child
            return true
        end
    end
    return false
end
function WS:DeleteBlockById(id)
    local block = self.blockDB[id]
    if not block then return false end
    if block.children then
        for _, branch in ipairs({ "event", "condition", "action" }) do
            for _, entry in ipairs(block.children[branch]) do
                if entry.block then self:DeleteBlockById(entry.block.id) end
            end
            block.children[branch] = {}
        end
    end
    for _, message in ipairs(block.messages or {}) do
        for _, arg in ipairs(message.args or {}) do
            self.blockDB[arg.id] = nil
        end
    end
    self.blockDB[id] = nil
    self.topBlockDB[id] = nil
    return true
end
function WS:SetBlockValue(id, value, enumid, valuetype)
    local block = self.blockDB[id]
    if block then
        block.value, block.enumid, block.valuetype = value, enumid, valuetype
    end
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
function WS:GetInvalidReferList()
    local out = {}
    for id, block in pairs(self.blockDB) do
        if block.referId and not self.blockDB[block.referId] then out[#out + 1] = id end
    end
    return out
end
function WS:AddGlobalComments(content) table.insert(self.commentsArray, content) end
function WS:GetAllComments() return self.commentsArray end
function WS:GetOneComments(id)
    for _, comment in ipairs(self.commentsArray) do
        if comment.id == id then return comment end
    end
end
function WS:SetGlobalComments(id, text)
    local comment = self:GetOneComments(id)
    if comment then comment.text = text end
end
function WS:SetCommentsPosition(id, x, y)
    local comment = self:GetOneComments(id)
    if comment then comment.x, comment.y = x, y end
end
function WS:SetCommentsSize(id, width, height)
    local comment = self:GetOneComments(id)
    if comment then comment.width, comment.height = width, height end
end
function WS:SetCommentsStatus(id, status)
    local comment = self:GetOneComments(id)
    if comment then comment.status = status end
end
function WS:RemoveGlobalComments(id)
    for index, comment in ipairs(self.commentsArray) do
        if comment.id == id then table.remove(self.commentsArray, index); return end
    end
end
function WS:ToComponentCode()
    local lines = { "local Component = {}", "Component.displayName = [=[fake]=]" }
    local events = {}
    for _, block in pairs(self.topBlockDB) do
        if block.children then
            for _, entry in ipairs(block.children.event or {}) do
                events[#events + 1] = entry.block
                lines[#lines + 1] = "function Component:Event" .. entry.block.id .. "(param) end"
            end
        end
    end
    lines[#lines + 1] = "function Component:OnStart()"
    for _, event in ipairs(events) do
        lines[#lines + 1] = "    self:AddTriggerEvent(TriggerEvent."
            .. tostring(event.type) .. ", self.Event" .. event.id .. ")"
    end
    lines[#lines + 1] = "end"
    lines[#lines + 1] = ""
    lines[#lines + 1] = "return Component"
    return table.concat(lines, "\n") .. "\n"
end

local Actor = {}
Actor.__index = Actor
local function newActor(id, actorType)
    return setmetatable({
        id = id, name = "actor", actorType = actorType or 1003,
        workspaces = {}, objects = {}, curWorkspaceId = nil,
        root = "ugc/scene/logic/components/triggers/projects/" .. id .. "/",
    }, Actor)
end
function Actor:GetId() return self.id end
function Actor:GetName() return self.name end
function Actor:SetName(name) self.name = name end
function Actor:GetFilePath() return self.root .. "actor.db" end
function Actor:GetComponentScritpPath() return "projects/" .. self.id .. ".lua" end
function Actor:GetWorkspaceCount() return #self.workspaces end
function Actor:GetWorkspaceByIndex(index) return self.workspaces[index] end
function Actor:GetWorkspaceById(id)
    for _, brief in ipairs(self.workspaces) do
        if brief.id == id then return brief end
    end
end
function Actor:GetWorkspaceName(id)
    local brief = self:GetWorkspaceById(id)
    return brief and brief.name
end
function Actor:SetWorkspaceName(id, name)
    local brief = self:GetWorkspaceById(id)
    if brief then brief.name = name end
    return brief ~= nil
end
function Actor:SetWorkspaceModifyTime(id, value)
    local brief = self:GetWorkspaceById(id)
    if brief then brief.modifyTime = value end
end
function Actor:SetWorkspaceActivate(id, value)
    local brief = self:GetWorkspaceById(id)
    if brief then brief.activate = value end
    return brief ~= nil
end
function Actor:GetWorkspaceActivate(id)
    local brief = self:GetWorkspaceById(id)
    return brief and brief.activate
end
function Actor:CreateWorkspace()
    local brief = { id = uid("ws"), name = "new", modifyTime = 0, activate = true }
    table.insert(self.workspaces, brief)
    self.objects[brief.id] = F.new_workspace(brief.id)
    return brief
end
function Actor:CopyWorkspace(srcId)
    local src = self:GetWorkspaceById(srcId)
    if not src then return nil end
    local brief = self:CreateWorkspace()
    brief.name = src.name .. "copy"
    return brief
end
function Actor:DeleteWorkspace(id)
    for index, brief in ipairs(self.workspaces) do
        if brief.id == id then
            table.remove(self.workspaces, index)
            self.objects[id] = nil
            if self.curWorkspaceId == id then self.curWorkspaceId = nil end
            return true
        end
    end
    return false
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
function Actor:Save()
    F.calls.actor_save = F.calls.actor_save + 1
    if self.curWorkspaceId then
        F.calls.workspace_save = F.calls.workspace_save + 1
        F.calls.code_gen = F.calls.code_gen + 1
        F.last_code = self.objects[self.curWorkspaceId]:ToComponentCode()
    end
end
function Actor:OnSelected()
    F.calls.actor_selected = F.calls.actor_selected + 1
end

local WSManager = { MainWorkspace = nil }
function WSManager:GetMainWorkspace() return self.MainWorkspace end
function WSManager:SaveMainWorkspace()
    F.calls.workspace_save = F.calls.workspace_save + 1
    return true
end
function WSManager:MainWorkspaceGenCode()
    F.calls.code_gen = F.calls.code_gen + 1
    return true
end

local ActorManager = { actors = F.actors, curActor = nil, curRootDir = "" }
function ActorManager:GetActorPath(param)
    return "ugc/scene/logic/components/triggers/projects/" .. tostring(param.uiid)
end
function ActorManager:GetActorById(_, id) return self.actors[id] end
function ActorManager:InitSsType() return { name = "component" } end
function ActorManager:SelectActor(_, id, sstype)
    local actor = self.actors[id]
    if not actor then return nil end
    self.curActor = actor
    actor.sstype = sstype
    actor:OnSelected()
    return actor
end

local Catalog = {
    event = { ID = 1001, BlockType = 1, type = "EventGameCreate", name = "EVENT",
        cfgName = "当游戏创建", messages = { { msg = "当游戏创建", args = {} } } },
    log = { ID = 2001, BlockType = 2, type = "action_output_log", name = "ACTION",
        cfgName = "输出日志", messages = { { msg = "输出日志 %1", args = {
            { paramid = 1010, valuetype = 1, check = "String", checktype = "String", value = "hi" },
        } } } },
    daytime = { ID = 2002, BlockType = 2, type = "action_set_daytime", name = "ACTION",
        cfgName = "设置时间", messages = { { msg = "设置时间 %1", args = {
            { paramid = 1080, valuetype = 5, check = "Enum", checktype = "Enum", value = 0 },
        } } } },
    equal = { ID = 3001, BlockType = 4, type = "math_equal", name = "math_equal",
        output = "Boolean", actionName = "math_equal", cfgName = "等于",
        messages = { { msg = "%1 等于 %2", args = {
            { paramid = 1001, valuetype = 1, check = "Number", checktype = "Number", value = 0 },
            { paramid = 1001, valuetype = 1, check = "Number", checktype = "Number", value = 0 },
        } } } },
}
F.catalog = Catalog
local DataManager = {
    blockType = 2,
    blockTypeEnum = { Cmp = 2, Block = 1 },
    blockToolList = {
        { category = "Event", name = "事件", blocklist = { [1] = { Catalog.event } } },
        { category = "Action", name = "动作", blocklist = {
            [1] = { Catalog.log, Catalog.daytime },
        } },
        { category = "Math", name = "数学", blocklist = { [1] = { Catalog.equal } } },
    },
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
end
function DataManager:ChangeCfgDefBeforeCreate(cfg)
    F.calls.change_cfg = F.calls.change_cfg + 1
    return cfg
end
function DataManager:GetParamInfo(_, valuetype, value)
    if valuetype == 5 then
        return { param = value, desc = "enum_" .. tostring(value) }
    end
    return { desc = value }
end

local BlockMgr = {}
function BlockMgr:CanBeTriggerEvent(cfg) return cfg and cfg.name == "EVENT" end
function BlockMgr:CanBeTriggerCondition(cfg) return cfg and cfg.output == "Boolean" end
function BlockMgr:CanBeTriggerAction(cfg) return cfg and cfg.name == "ACTION" end
function BlockMgr:GetBlockType(cfg) return cfg and cfg.blockType end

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

local Interface = {}
function Interface:OpenVisualCode(param)
    F.calls.open_editor = F.calls.open_editor + 1
    F.open_param = copy(param)
    local actor = F.actors[param.uiid]
    if actor then
        actor.actorType = param.actorType
        F.shown["VisualCodeMainViewAutoGen"] = true
        Helper.actor = actor
        actor:SelectWorkspace(actor.curWorkspaceId or actor.workspaces[1].id)
    end
end

local Components = {
    scriptInfo = {
        ["trig-1"] = {
            name = "trig-1", displayName = "世界组件1", sourceType = 102,
            type = 12, selectType = { 3 }, users = { [3] = true },
        },
        ["script-1"] = { name = "script-1", displayName = "普通脚本", sourceType = 101, type = 11 },
    },
}
function Components:GetAllComponentInfo() return self.scriptInfo end
function Components:GetProjectPath(name) return "projects/" .. tostring(name) end

local VariableMgr = {
    globalVariableList = { { id = "g1", name = "全局变量", blockType = 6 } },
}
function VariableMgr:GetActorVarList()
    return { { id = "l1", name = "局部变量", blockType = 6 } }
end
local MsgMgr = {}
function MsgMgr:GetMsgList() return { { id = "m1", name = "广播", argList = {} } } end
local FunctionMgr = {}
function FunctionMgr:GetFuncDeclareList()
    return { { referId = "f1", name = "函数1", switch = true,
        workspaceId = "ws-001", argList = {} } }
end

function F.seed(actorId, actorType)
    local actor = newActor(actorId or "trig-1", actorType or 1003)
    actor.actorType = actorType or 1003
    F.actors[actor.id] = actor
    local brief = actor:CreateWorkspace(true)
    brief.name = "画布1"
    actor:SetWorkspaceName(brief.id, brief.name)
    actor:SelectWorkspace(brief.id)
    F.actor = actor
    F.workspace = actor.objects[brief.id]
    return actor, brief
end
function F.set_editor(open, actorId, actorType)
    F.shown["VisualCodeMainViewAutoGen"] = open == true
    if open then
        local actor = F.actors[actorId or "trig-1"]
        if not actor then actor = F.seed(actorId or "trig-1", actorType) end
        actor.actorType = actorType or actor.actorType
        Helper.actor = actor
        actor:SelectWorkspace(actor.curWorkspaceId or actor.workspaces[1].id)
    else
        Helper.actor = nil
    end
end
function F.install(engine)
    engine.ScenePrefabMgr.PlugMapDefaultLib = function() return true end
    engine.ScenePrefabMgr.GenMapDefaultLibDir = function() return "lib" end
    engine.classes["VCActorMgr"] = { GetInst = function() return ActorManager end }
    engine.classes["VCWorkSpaceMgr"] = { GetInst = function() return WSManager end }
    engine.classes["VCBlockMgr"] = { GetInst = function() return BlockMgr end }
    engine.classes["VCBlockCfgMgr"] = { GetInst = function() return {} end }
    engine.classes["VisualCodeDataManager"] = { GetInst = function() return DataManager end }
    engine.classes["VisualCodeMsgHandler"] = { GetInst = function() return MsgHandler end }
    engine.classes["VisualCodeUIHelper"] = { GetInst = function() return Helper end }
    engine.classes["VisualCodeInterface"] = { GetInst = function() return Interface end }
    engine.classes["VCGenerateCodeCmp"] = { GetInst = function() return {} end }
    engine.classes["ComponentsMgr"] = { GetInst = function() return Components end }
    engine.classes["VCVariableMgr"] = { GetInst = function() return VariableMgr end }
    engine.classes["VCCustomMsgMgr"] = { GetInst = function() return MsgMgr end }
    engine.classes["VCFunctionMgr"] = { GetInst = function() return FunctionMgr end }
    engine.classes["MiniUIManager"] = { GetInst = function() return UIManager end }

    _G.VisualCodeDef = {
        ActorType = { WorldCmp = 1003, CmpBegin = 999, Global = 8, UICmp = 1006 },
        ActorToObjType = 1000,
        msg = { RESET_WORKSPACE = "resetWorkSpace" },
        ExtraParamKey = { Name = "1" },
        CommentsStatus = { packup = 1, unfold = 2 },
    }
    _G.VSBlockType = { TriggerBlock = 8, Event = 1, Action = 2, Condition = 5, Boolean = 3 }
    _G.VCValueType = { Boolean = "Boolean" }
    _G.VCBlockName = { Action = "ACTION", Event = "EVENT" }
    _G.UgcAssetType = { TRIGGER = 12 }
    _G.ComponentSourceType = { TriggerDev = 102, Trigger = 1 }
    _G.VisualCodeCmpApiCfg = {
        VCFactorToEvent = { [1001] = "TriggerEvent.GameStart" },
        GetEventInfo = function(self, id) return self.VCFactorToEvent[id] end,
        GetEnumInfo = function(_, id) return { param = "enum_" .. tostring(id) } end,
    }
    _G.VCIsTriggerBlock = function(block)
        return type(block) == "table" and block.type == "trigger_block"
    end
    _G.UgcDeepCopy = copy
    _G.VCGenUUIDString = function() seq = seq + 1; return "vc-" .. seq end
    F.seed("trig-1", 1003)
    return F
end
function F.count(name) return F.calls[name] or 0 end
function F.last_dispatch() return F.dispatched[#F.dispatched] end
function F.block_count()
    local count = 0
    if F.wsMgr and F.wsMgr.MainWorkspace then
        for _ in pairs(F.wsMgr.MainWorkspace.blockDB) do count = count + 1 end
    end
    return count
end
function F.child_count(triggerId, branch)
    local ws = F.wsMgr.MainWorkspace
    local trigger = ws and ws.blockDB[triggerId]
    if not trigger then return -1 end
    return #trigger.children[branch]
end
function F.ghost_count()
    local count = 0
    local ws = F.wsMgr.MainWorkspace
    if not ws then return 0 end
    for _, trigger in pairs(ws.blockDB) do
        if trigger.children then
            for _, branch in ipairs({ "event", "condition", "action" }) do
                for _, entry in ipairs(trigger.children[branch] or {}) do
                    if not entry.block or not ws.blockDB[entry.block.id] then count = count + 1 end
                end
            end
        end
    end
    return count
end
F.wsMgr = WSManager
F.actorMgr = ActorManager
return F
"""


def _load_tool_defs():
    spec = importlib.util.spec_from_file_location("tool_defs_visualcode", TOOL_DEFS_PATH)
    assert spec is not None and spec.loader is not None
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
    return [to_py(data[key]) for key in sorted(key for key in data if isinstance(key, int))]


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


def _dispatch(client, tool, args):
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


def test_visualcode_handlers_and_facade_are_registered(client) -> None:
    names = [
        "visualcode_list_projects",
        "visualcode_get_workspace",
        "visualcode_list_blocks",
        "visualcode_describe",
        "visualcode_create_trigger",
        "visualcode_add_block",
        "visualcode_set_block_param",
        "visualcode_remove_block",
        "visualcode_generate_code",
        "visualcode_save_workspace",
        "visualcode_validate",
        "visualcode_workspace",
        "visualcode_comments",
        "visualcode_symbols",
        "visualcode_open_editor",
    ]
    assert all(client.mw.tools[name] is not None for name in names)
    defs = {td.name for td in _load_tool_defs().TOOL_DEFS}
    assert set(names) <= defs
    facades, _ = merged_tools.build_facades(
        tool_defs.TOOL_DEFS,
        tool_defs.BRIDGED_TOOL_DEFS,
        native_schema,
        tool_defs._UNSET,
        tool_defs.ScriptSourceType,
    )
    visualcode = next(facade for facade in facades if facade.name == "visualcode")
    assert [selector for selector, _ in visualcode.targets] == [
        "projects",
        "list",
        "get",
        "catalog",
        "describe",
        "create",
        "add",
        "set",
        "remove",
        "generate",
        "save",
        "validate",
        "workspaces",
        "workspace",
        "comments",
        "open",
        "symbols",
    ]


def test_projects_and_catalog_are_3_0_only(client) -> None:
    projects = _call(client, "visualcode_list_projects", {})
    assert projects["lane"] == "3.0"
    assert [row["uiid"] for row in as_list(projects["projects"])] == ["trig-1"]

    events = _call(client, "visualcode_list_blocks", {"branch": "event"})
    assert [entry["type"] for entry in as_list(events["blocks"])] == ["EventGameCreate"]
    assert as_list(events["blocks"])[0]["branch"] == "event"

    actions = _call(client, "visualcode_list_blocks", {"branch": "action"})
    assert {entry["type"] for entry in as_list(actions["blocks"])} == {
        "action_output_log",
        "action_set_daytime",
    }
    daytime = next(row for row in as_list(actions["blocks"]) if row["type"] == "action_set_daytime")
    assert as_list(daytime["params"])[0]["valuetype"] == 5

    conditions = _call(client, "visualcode_list_blocks", {"branch": "condition"})
    assert [entry["type"] for entry in as_list(conditions["blocks"])] == ["math_equal"]


def test_3_0_guard_and_headless_addressing(client) -> None:
    code, message = _error(client, "visualcode_get_workspace", {"uiid": "trig-1", "actor_type": 8})
    assert code == "NOT_SUPPORTED"
    assert "2.0" in message

    code, message = _error(client, "visualcode_get_workspace", {"uiid": "trig-1"})
    assert code == "INVALID_PARAMS"
    assert "actor_type" in message

    client.fix.seed("legacy", 8)
    client.fix.set_editor(True, "legacy", 8)
    code, message = _error(client, "visualcode_get_workspace", {})
    assert code == "NOT_SUPPORTED"
    assert "2.0" in message


def test_create_add_generate_save_happy_path(client) -> None:
    client.fix.set_editor(True)
    trigger = _call(client, "visualcode_create_trigger", {"name": "T1"})["trigger"]
    trigger_id = trigger["id"]
    assert trigger["name"] == "T1"
    assert client.fix.count("actor_save") == 0

    _call(
        client,
        "visualcode_add_block",
        {
            "trigger_id": trigger_id,
            "branch": "event",
            "def_id": 1001,
        },
    )
    text = 'line "one"\nline two'
    action = _call(
        client,
        "visualcode_add_block",
        {
            "trigger_id": trigger_id,
            "branch": "action",
            "def_id": 2001,
            "params": [text],
        },
    )
    action_id = action["block"]["id"]
    assert action["params_applied"] == 1
    assert as_list(action["block"]["args"])[0]["value"] == text

    condition = _call(
        client,
        "visualcode_add_block",
        {
            "trigger_id": trigger_id,
            "branch": "condition",
            "def_id": 3001,
            "params": [1, 2],
        },
    )
    assert condition["block"]["branch"] == "condition"

    enum_action = _call(
        client,
        "visualcode_add_block",
        {
            "trigger_id": trigger_id,
            "branch": "action",
            "def_id": 2002,
            "params": [7],
        },
    )
    enum_arg = as_list(enum_action["block"]["args"])[0]
    assert enum_arg["value"] == 7
    assert enum_arg["enumid"] == 7
    assert enum_arg["valuetype"] == 5

    tree = _call(client, "visualcode_get_workspace", {"detail": "all"})
    assert tree["total"] == 1
    trigger_view = as_list(tree["triggers"])[0]
    assert [row["type"] for row in as_list(trigger_view["events"])] == ["EventGameCreate"]
    assert [row["type"] for row in as_list(trigger_view["conditions"])] == ["math_equal"]
    assert len(as_list(trigger_view["actions"])) == 2
    assert client.fix.count("change_cfg") >= 4
    assert client.fix.ghost_count() == 0

    generated = _call(client, "visualcode_generate_code", {})
    assert generated["code"].startswith("local Component = {}")
    assert "self:AddTriggerEvent" in generated["code"]
    assert generated["saved"] is False

    saved = _call(client, "visualcode_save_workspace", {"focus_block_id": trigger_id})
    assert saved["saved"]["actor"] is True
    assert saved["saved"]["workspace"] is True
    assert saved["saved"]["code"] is True
    assert saved["code"].startswith("local Component = {}")
    assert client.fix.count("actor_save") == 1
    assert client.fix.count("code_gen") == 1
    assert saved["component_script_path"].endswith("trig-1.lua")
    assert client.fix.ghost_count() == 0
    assert action_id != enum_arg["id"]


def test_set_block_updates_name_switch_and_values(client) -> None:
    client.fix.set_editor(True)
    trigger_id = _call(client, "visualcode_create_trigger", {})["trigger"]["id"]
    action = _call(
        client,
        "visualcode_add_block",
        {
            "trigger_id": trigger_id,
            "branch": "action",
            "def_id": 2001,
            "params": ["old"],
        },
    )
    action_id = action["block"]["id"]

    renamed = _call(
        client,
        "visualcode_set_block_param",
        {
            "block_id": trigger_id,
            "name": "改名触发器",
        },
    )
    assert renamed["changed"]["name"] == "改名触发器"

    updated = _call(
        client,
        "visualcode_set_block_param",
        {
            "block_id": action_id,
            "params": [{"index": 1, "message": 1, "value": "new"}],
        },
    )
    assert as_list(updated["block"]["args"])[0]["value"] == "new"

    enum_block = _call(
        client,
        "visualcode_add_block",
        {
            "trigger_id": trigger_id,
            "branch": "action",
            "def_id": 2002,
            "params": [2],
        },
    )
    enum_id = enum_block["block"]["id"]
    enum_updated = _call(
        client,
        "visualcode_set_block_param",
        {
            "block_id": enum_id,
            "params": [{"index": 1, "message": 1, "value": 9}],
        },
    )
    enum_arg = as_list(enum_updated["block"]["args"])[0]
    assert enum_arg["value"] == 9
    assert enum_arg["enumid"] == 9

    disabled = _call(
        client,
        "visualcode_set_block_param",
        {
            "block_id": action_id,
            "enabled": False,
        },
    )
    assert disabled["changed"]["enabled"] is False
    listed = _call(client, "visualcode_get_workspace", {"detail": "triggers"})
    actions = as_list(as_list(listed["triggers"])[0]["actions"])
    assert next(row for row in actions if row["id"] == action_id)["enabled"] is False


def test_add_extra_params_rolls_back_without_ghost(client) -> None:
    client.fix.set_editor(True)
    trigger_id = _call(client, "visualcode_create_trigger", {})["trigger"]["id"]
    code, message = _error(
        client,
        "visualcode_add_block",
        {
            "trigger_id": trigger_id,
            "branch": "action",
            "def_id": 2001,
            "params": ["a", "b"],
        },
    )
    assert code == "INVALID_PARAMS"
    assert "no matching arg" in message
    assert client.fix.child_count(trigger_id, "action") == 0
    assert client.fix.ghost_count() == 0


def test_remove_child_unplugs_before_delete(client) -> None:
    client.fix.set_editor(True)
    trigger_id = _call(client, "visualcode_create_trigger", {})["trigger"]["id"]
    action = _call(
        client,
        "visualcode_add_block",
        {
            "trigger_id": trigger_id,
            "branch": "action",
            "def_id": 2001,
            "params": ["x"],
        },
    )
    action_id = action["block"]["id"]
    assert client.fix.child_count(trigger_id, "action") == 1

    removed = _call(
        client,
        "visualcode_remove_block",
        {
            "block_id": action_id,
            "confirm": True,
        },
    )
    assert removed["removed"]["trigger"] is False
    assert removed["removed"]["branch"] == "action"
    assert client.fix.child_count(trigger_id, "action") == 0
    assert client.fix.ghost_count() == 0
    assert as_list(removed["removed"]["blocks"]) == []


def test_remove_requires_confirm_and_validation_detects_reference(client) -> None:
    client.fix.set_editor(True)
    trigger_id = _call(client, "visualcode_create_trigger", {})["trigger"]["id"]
    code, _message = _error(client, "visualcode_remove_block", {"block_id": trigger_id})
    assert code == "CONFIRM_REQUIRED"

    clean = _call(client, "visualcode_validate", {})
    assert clean["valid"] is True
    assert as_list(clean["issues"]) == []

    client.fix.wsMgr.MainWorkspace.blockDB[trigger_id].referId = "missing-block"
    invalid = _call(client, "visualcode_validate", {})
    assert invalid["valid"] is False
    assert "missing-block" in str(as_list(invalid["issues"]))


def test_workspaces_comments_and_symbols(client) -> None:
    client.fix.set_editor(True)
    listed = _call(client, "visualcode_workspace", {"op": "list"})
    assert listed["total"] == 1

    created = _call(client, "visualcode_workspace", {"op": "create", "name": "第二画布"})
    new_id = created["workspace"]["id"]
    assert created["workspace"]["name"] == "第二画布"
    assert len(as_list(created["workspaces"])) == 2

    renamed = _call(
        client,
        "visualcode_workspace",
        {
            "op": "rename",
            "workspace_id": new_id,
            "name": "改名画布",
        },
    )
    assert renamed["workspace"]["name"] == "改名画布"

    selected = _call(client, "visualcode_workspace", {"op": "select", "workspace_id": new_id})
    assert selected["workspace"]["selected"] is True

    added = _call(
        client,
        "visualcode_comments",
        {
            "op": "add",
            "text": "说明",
            "comment_id": "c1",
        },
    )
    assert added["comment"]["text"] == "说明"
    comments = _call(client, "visualcode_comments", {"op": "list"})
    assert [row["id"] for row in as_list(comments["comments"])] == ["c1"]
    updated = _call(
        client,
        "visualcode_comments",
        {
            "op": "update",
            "comment_id": "c1",
            "text": "新说明",
        },
    )
    assert updated["comment"]["text"] == "新说明"
    _call(client, "visualcode_comments", {"op": "delete", "comment_id": "c1", "confirm": True})
    assert as_list(_call(client, "visualcode_comments", {"op": "list"})["comments"]) == []

    symbols = _call(client, "visualcode_symbols", {})
    assert [row["name"] for row in as_list(symbols["variables"])] == ["全局变量", "局部变量"]
    assert [row["name"] for row in as_list(symbols["messages"])] == ["广播"]
    assert [row["name"] for row in as_list(symbols["functions"])] == ["函数1"]


def test_open_editor_headless_and_describe(client) -> None:
    client.fix.set_editor(False)
    opened = _call(
        client,
        "visualcode_open_editor",
        {
            "uiid": "trig-1",
            "actor_type": 1003,
        },
    )
    assert opened["opened"] is True
    assert client.fix.count("open_editor") == 1
    assert client.fix.open_param["uiid"] == "trig-1"

    described = _call(client, "visualcode_describe", {"kind": "event", "event_id": 1001})
    assert described["found"] is True
    assert described["info"] == "TriggerEvent.GameStart"

    described = _call(client, "visualcode_describe", {"kind": "block", "def_id": 2001})
    assert as_list(described["blocks"])[0]["type"] == "action_output_log"


def test_visualcode_facade_routes_and_rejects_unknown_action(client) -> None:
    import asyncio

    facades, _ = merged_tools.build_facades(
        tool_defs.TOOL_DEFS,
        tool_defs.BRIDGED_TOOL_DEFS,
        native_schema,
        tool_defs._UNSET,
        tool_defs.ScriptSourceType,
    )
    facade = next(f for f in facades if f.name == "visualcode")
    calls: list[tuple[str, dict[str, Any]]] = []

    class RM:
        async def send_event(self, event, data=None, **_):
            calls.append((event, dict(data or {})))
            return {"success": True, "result": {"ok": True}}

    handler = merged_tools.make_handler(facade, RM(), _finish)
    asyncio.run(handler(action="add", trigger_id="t", branch="event", def_id=1001))
    assert calls[0][0] == "visualcode_add_block"
    assert calls[0][1]["def_id"] == 1001

    result = asyncio.run(handler(action="explode"))
    envelope = result if isinstance(result, dict) else result.structured_content
    assert envelope["success"] is False
    assert envelope["error"]["code"] == "INVALID_PARAMS"
    assert len(calls) == 1
