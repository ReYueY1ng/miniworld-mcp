-- 20_tools_visualcode.lua — 3.0 VisualCode component trigger editing
-- Dependencies: 00_util, 01_registry, 02_session.
-- 3.0 only: legacy ActorType <= 999 is rejected.

local MiniWorldMCP = M.MiniWorldMCP
local make_success = M.make_success
local make_error = M.make_error
local DeepCopy = M.DeepCopy
local JsonArray = M.JsonArray
local SanitizeForJson = M.SanitizeForJson
local with_session = M.with_session

local VC_EDITOR_UI = "VisualCodeMainViewAutoGen"
local BRANCHES = { "event", "condition", "action" }

local VC_MODULES = {
    "miniui.module.ugc.visualCode.common.VisualCodeDef",
    "miniui.module.ugc.visualCode.blockly.VCUtils",
    "miniui.module.ugc.visualCode.blockly.core.VCWorkspaceMgr",
    "miniui.module.ugc.visualCode.blockly.core.VCBlockCfgMgr",
    "miniui.module.ugc.visualCode.blockly.core.VCBlockMgr",
    "miniui.module.ugc.visualCode.blockly.core.VCTriggerMgr",
    "miniui.module.ugc.visualCode.blockly.core.VCBlockEventSys",
    "miniui.module.ugc.visualCode.blockly.core.VCFunctionMgr",
    "miniui.module.ugc.visualCode.blockly.core.VCVariableMgr",
    "miniui.module.ugc.visualCode.blockly.core.VCCustomMsgMgr",
    "miniui.module.ugc.visualCode.common.VisualCodeDataManager",
    "miniui.module.ugc.visualCode.common.VisualCodeMsgHandler",
    "miniui.module.ugc.visualCode.view.VisualCodeUIHelper",
    "miniui.module.ugc.visualCode.blockly.actor.VCActorMgr",
    "miniui.module.ugc.visualCode.blockly.generatecmp.VCGenerateCodeCmp",
    "miniui.module.ugc.visualCode.blockly.generatecmp.VCTriggerGenCodeCmp",
    "luascript.ugc.scriptsupport.visualcode.VisualCodeCmpApiCfg",
    "miniui.module.ugc.visualCode.common.VisualCodeInterface",
}

local function Trim(value)
    if value == nil then return nil end
    local text = tostring(value)
    if text == "" then return nil end
    return text
end

local function FirstString(...)
    for index = 1, select("#", ...) do
        local value = Trim(select(index, ...))
        if value then return value end
    end
    return nil
end

local function SafeRequire(path)
    if type(require) ~= "function" then return false end
    if pcall(require, path) then return true end
    local lower = path:gsub("visualCode", "visualcode")
    if lower ~= path then
        return pcall(require, lower)
    end
    return false
end

local function IsList(value)
    return type(value) == "table" and (value[1] ~= nil or next(value) == nil)
end

local function AsArray(value)
    if type(value) ~= "table" then return {} end
    if value.__mcp_empty_array then return {} end
    local out = {}
    for index = 1, #value do out[#out + 1] = value[index] end
    return out
end

local function EnsureRuntime()
    local wsLoaded = type(GetInst) == "function" and GetInst("VCWorkSpaceMgr") ~= nil
    if not VisualCodeDef or not wsLoaded then
        for _, path in ipairs(VC_MODULES) do SafeRequire(path) end
    end
    if type(GetInst) ~= "function" then
        return nil, "GetInst is unavailable"
    end

    local vc = {
        def = VisualCodeDef,
        actorMgr = GetInst("VCActorMgr"),
        wsMgr = GetInst("VCWorkSpaceMgr"),
        blockMgr = GetInst("VCBlockMgr"),
        blockCfgMgr = GetInst("VCBlockCfgMgr"),
        triggerMgr = GetInst("VCTriggerMgr"),
        dataMgr = GetInst("VisualCodeDataManager"),
        msgHandler = GetInst("VisualCodeMsgHandler"),
        uiHelper = GetInst("VisualCodeUIHelper"),
        genCmp = GetInst("VCGenerateCodeCmp"),
        interface = GetInst("VisualCodeInterface"),
        variableMgr = GetInst("VCVariableMgr"),
        msgMgr = GetInst("VCCustomMsgMgr"),
        functionMgr = GetInst("VCFunctionMgr"),
        componentsMgr = (UGCGetInst and UGCGetInst("ComponentsMgr")) or GetInst("ComponentsMgr"),
        ugcMgr = (UGCGetInst and UGCGetInst("UGCMgr")) or GetInst("UGCMgr"),
        resourceMgr = (UGCGetInst and UGCGetInst("UGCMapResourceMgr")) or GetInst("UGCMapResourceMgr"),
        cmpApi = VisualCodeCmpApiCfg,
    }
    if not vc.def or not vc.def.ActorType or not vc.def.ActorType.CmpBegin then
        return nil, "VisualCodeDef not available (open a VisualCode editor once in this world)"
    end
    if not vc.actorMgr or not vc.actorMgr.GetActorById then
        return nil, "VCActorMgr not available (open a VisualCode editor once in this world)"
    end
    if not vc.wsMgr or not vc.wsMgr.GetMainWorkspace then
        return nil, "VCWorkSpaceMgr not available (open a VisualCode editor once in this world)"
    end
    if not vc.dataMgr then
        return nil, "VisualCodeDataManager not available"
    end
    if not vc.genCmp then
        SafeRequire("miniui.module.ugc.visualCode.blockly.generatecmp.VCGenerateCodeCmp")
        vc.genCmp = GetInst("VCGenerateCodeCmp")
    end
    if not vc.cmpApi then
        SafeRequire("luascript.ugc.scriptsupport.visualcode.VisualCodeCmpApiCfg")
        vc.cmpApi = VisualCodeCmpApiCfg
    end
    return vc, nil
end

local function IsEditorOpen()
    if type(GetInst) ~= "function" then return false end
    local mgr = GetInst("MiniUIManager")
    if mgr and mgr.IsShown then
        local ok, shown = pcall(function() return mgr:IsShown(VC_EDITOR_UI) end)
        if ok then return shown == true end
    end
    local helper = GetInst("VisualCodeUIHelper")
    if helper and helper.GetVCActor then
        local ok, actor = pcall(function() return helper:GetVCActor() end)
        if ok then return actor ~= nil end
    end
    return false
end

local function OpenActor(vc)
    if not vc.uiHelper or not vc.uiHelper.GetVCActor then return nil end
    local ok, actor = pcall(function() return vc.uiHelper:GetVCActor() end)
    if ok then return actor end
    return nil
end

local function ActorPathFor(vc, uiid, actorType)
    local param = {
        actorType = actorType,
        uiid = uiid,
        packageUUID = "",
    }
    local ok, path = pcall(function() return vc.actorMgr:GetActorPath(param) end)
    if ok and type(path) == "string" and path ~= "" then return path end
    return "ugc/scene/logic/components/triggers/projects/" .. tostring(uiid)
end

local function IsComponentActor(actor)
    return type(actor) == "table" and tonumber(actor.actorType) ~= nil
        and tonumber(actor.actorType) > 999
end

local function ResolveActor(vc, args, editorOpen)
    local uiid = FirstString(args.uiid, args.component_id, args.uuid)
    local openActor = OpenActor(vc)
    local actorType = tonumber(args.actor_type or args.actorType)

    if not uiid and openActor then
        uiid = tostring(openActor.id)
    end
    if not uiid then
        return nil, "INVALID_PARAMS",
            "uiid (component id) is required when no VisualCode editor is open", false
    end

    if openActor and tostring(openActor.id) == uiid then
        local actual = tonumber(openActor.actorType)
        if actorType and actual and actorType ~= actual then
            return nil, "INVALID_PARAMS",
                "actor_type " .. tostring(actorType) .. " does not match the open component "
                .. tostring(actual), false
        end
        actorType = actorType or actual
        if not actorType or actorType <= vc.def.ActorType.CmpBegin then
            return nil, "NOT_SUPPORTED",
                "2.0 VisualCode is not supported; this tool edits 3.0 component triggers only",
                true
        end
        return openActor, nil, nil, true
    end

    if editorOpen and openActor then
        return nil, "INVALID_PARAMS",
            "another VisualCode component (" .. tostring(openActor.id)
            .. ") is open; close it or pass that component id", false
    end

    if not actorType then
        return nil, "INVALID_PARAMS",
            "actor_type is required when the VisualCode editor is closed "
            .. "(the component's actorType, ObjType + 1000)", false
    end
    if actorType <= vc.def.ActorType.CmpBegin then
        return nil, "NOT_SUPPORTED",
            "2.0 VisualCode is not supported; this tool edits 3.0 component triggers only", false
    end

    local path = ActorPathFor(vc, uiid, actorType)
    local ok, actor = pcall(function() return vc.actorMgr:GetActorById(path, uiid) end)
    if not ok then
        return nil, "EXEC_FAILED", "failed to load component project: " .. tostring(actor), false
    end
    if not actor then
        return nil, "NOT_FOUND",
            "VisualCode component project not found for " .. uiid
            .. " (create it with create_component kind=trigger open_editor=true)", false
    end

    actor.actorType = actorType
    local sstype
    if vc.actorMgr.InitSsType then
        local named, value = pcall(function()
            return vc.actorMgr:InitSsType({ actorType = actorType, uiid = uiid, packageUUID = "" })
        end)
        if named then sstype = value end
    end

    local selected
    if vc.actorMgr.SelectActor then
        local okSelect, result = pcall(function()
            return vc.actorMgr:SelectActor(path, uiid, sstype)
        end)
        if okSelect and result then selected = result end
    end
    if not selected then
        vc.actorMgr.curRootDir = path
        vc.actorMgr.curActor = actor
        pcall(function() actor:OnSelected() end)
    end
    return actor, nil, nil, false
end

local function ResolveActorContext(args)
    local vc, runtimeErr = EnsureRuntime()
    if not vc then return nil, runtimeErr, "SESSION_UNAVAILABLE" end

    local editorOpen = IsEditorOpen()
    local actor, code, err, isOpen = ResolveActor(vc, args, editorOpen)
    if not actor then return nil, err, code end
    if not IsComponentActor(actor) then
        return nil, "2.0 VisualCode is not supported; this tool edits 3.0 component triggers only",
            "NOT_SUPPORTED"
    end

    return {
        vc = vc,
        actor = actor,
        actor_type = tonumber(actor.actorType),
        uiid = tostring(actor.id),
        editor_open = editorOpen == true,
        open_actor = OpenActor(vc),
        is_open_actor = isOpen == true,
    }, nil, nil
end

local function PickWorkspace(vc, actor, args)
    local requested = FirstString(args.workspace_id)
    if requested then
        local brief = actor:GetWorkspaceById(requested)
        if not brief then
            return nil, "NOT_FOUND", "workspace not found: " .. requested
        end
        return brief, nil, nil
    end

    local main = vc.wsMgr.GetMainWorkspace and vc.wsMgr:GetMainWorkspace() or nil
    if main and actor:GetWorkspaceById(main:GetId()) then
        return actor:GetWorkspaceById(main:GetId()), nil, main
    end

    local count = actor.GetWorkspaceCount and actor:GetWorkspaceCount() or 0
    if count > 0 then
        local pick, pickTime
        for index = 1, count do
            local brief = actor:GetWorkspaceByIndex(index)
            if brief and (not pickTime or (brief.modifyTime or 0) >= pickTime) then
                pick, pickTime = brief, brief.modifyTime or 0
            end
        end
        return pick, nil, nil
    end
    return nil, nil, nil
end

local function SelectWorkspace(vc, ctx, wsId)
    local main = vc.wsMgr.GetMainWorkspace and vc.wsMgr:GetMainWorkspace() or nil
    if main and main:GetId() == wsId then return true end

    if ctx.editor_open and ctx.is_open_actor and vc.uiHelper and vc.uiHelper.ChooseActorWorkSpace then
        local ok = pcall(function() vc.uiHelper:ChooseActorWorkSpace(wsId) end)
        if ok then
            local after = vc.wsMgr.GetMainWorkspace and vc.wsMgr:GetMainWorkspace() or nil
            if after and after:GetId() == wsId then return true end
        end
    end

    local ok, selected = pcall(function() return ctx.actor:SelectWorkspace(wsId) end)
    return ok and selected == true
end

local function NewWorkspace(vc, actor)
    local ok, brief = pcall(function() return actor:CreateWorkspace(true) end)
    if not ok or not brief then
        return nil, tostring(brief or "CreateWorkspace failed")
    end

    local name
    if vc.uiHelper and vc.uiHelper.GetNewWorkSpaceName then
        local named, value = pcall(function() return vc.uiHelper:GetNewWorkSpaceName() end)
        if named then name = value end
    end
    if not name then name = string.format("visualcode_canvas_%d", os.time()) end
    pcall(function() actor:SetWorkspaceName(brief.id, name) end)
    pcall(function() actor:SetWorkspaceModifyTime(brief.id, os.time()) end)
    return brief, nil
end

local function ResolveContext(args, opts)
    args = args or {}
    opts = opts or {}

    local ctx, err, code = ResolveActorContext(args)
    if not ctx then return nil, err, code end

    local vc = ctx.vc
    local actor = ctx.actor
    local brief, wsCode, wsErr = PickWorkspace(vc, actor, args)
    if wsCode then return nil, wsErr, wsCode end
    if not brief and opts.create_workspace then
        local created, createErr = NewWorkspace(vc, actor)
        if not created then
            return nil, "failed to create VisualCode workspace: " .. tostring(createErr), "EXEC_FAILED"
        end
        brief = created
    end
    if not brief then
        ctx.workspace = nil
        ctx.workspace_name = nil
        ctx.ws_attached = false
        return ctx, nil, nil
    end

    if not SelectWorkspace(vc, ctx, brief.id) then
        return nil, "failed to open workspace " .. tostring(brief.id), "EXEC_FAILED"
    end

    local main = vc.wsMgr:GetMainWorkspace()
    ctx.workspace = main
    ctx.workspace_name = actor:GetWorkspaceName(brief.id) or brief.name
    ctx.ws_attached = main ~= nil and main:GetId() == brief.id
    return ctx, nil, nil
end

local function FirstTopBlockId(workspace)
    if not workspace or not workspace.GetTopBlockDB then return nil end
    local ok, map = pcall(function() return workspace:GetTopBlockDB() end)
    if not ok or type(map) ~= "table" then return nil end
    for id in pairs(map) do return id end
    return nil
end

local function RefreshEditor(ctx, focusId)
    if not ctx or not ctx.editor_open then
        return false, "editor not open"
    end
    if not ctx.workspace or not ctx.ws_attached then
        return false, "workspace is not attached to the editor"
    end
    local vc = ctx.vc
    if not vc.msgHandler or not vc.msgHandler.dispatcher then
        return false, "VisualCodeMsgHandler not available"
    end
    local msg = vc.def and vc.def.msg and vc.def.msg.RESET_WORKSPACE
    if not msg then return false, "VisualCodeDef.msg.RESET_WORKSPACE not available" end

    local ok, err = pcall(function()
        vc.msgHandler:dispatcher(msg, {
            forceBlockId = focusId or FirstTopBlockId(ctx.workspace) or "0",
            needReloadWorkSpace = true,
        })
    end)
    if not ok then return false, tostring(err) end
    return true, nil
end

local function SaveContext(ctx)
    local saved = { actor = false, workspace = false, code = false }
    if not ctx or not ctx.actor then return saved end
    if ctx.workspace then
        pcall(function()
            ctx.actor:SetWorkspaceModifyTime(ctx.workspace:GetId(), os.time())
        end)
    end

    -- 3.0 save: actor/function/trigger DBs, workspace, then Component codegen.
    local ok = pcall(function() ctx.actor:Save() end)
    saved.actor = ok
    saved.workspace = ok
    saved.code = ok
    return saved
end

local function MaybeSave(ctx, args)
    if args and args.save == true then return SaveContext(ctx) end
    return nil
end

local function BlockArgs(block, messageIndex)
    local message = block and block.messages and block.messages[messageIndex or 1]
    return message and message.args or nil
end

local function ArgSummary(block, messageIndex, argIndex)
    local args = BlockArgs(block, messageIndex)
    if not args then return nil end
    local arg = args[argIndex]
    if not arg then return nil end

    local out = {
        message = messageIndex,
        index = argIndex,
        id = arg.id,
        paramid = arg.paramid,
        valuetype = arg.valuetype,
        check = arg.check,
        checktype = arg.checktype,
        leftorright = arg.leftorright,
        name = arg.name,
        output = arg.output,
        refer_id = arg.referId,
    }
    local valueType = type(arg.value)
    if valueType == "number" or valueType == "string" or valueType == "boolean" then
        out.value = arg.value
    elseif arg.value ~= nil then
        out.value = SanitizeForJson(arg.value)
    end
    if type(arg.enumid) == "number" or type(arg.enumid) == "string" then
        out.enumid = arg.enumid
    end
    if arg.innerBlock then out.has_inner_block = true end
    return out
end

local function BlockSummary(block, branch, index)
    if not block then return nil end
    local out = {
        id = block.id,
        def_id = block.ID,
        block_type = block.blockType,
        type = block.type,
        name = block.name,
        action_name = block.actionName,
        output = block.output,
        check = block.check,
        refer_id = block.referId,
        enabled = block.switch ~= false,
        invalid = block.invalid == true,
        branch = branch,
        index = index,
        x = block.x,
        y = block.y,
        parent_id = block.parentId,
        has_next = block.nextBlock ~= nil,
        has_inner = block.innerBlock ~= nil,
        args = {},
    }
    if block.messages and block.messages[1] and block.messages[1].msg then
        out.message = block.messages[1].msg
    end
    local messages = block.messages or {}
    for messageIndex = 1, #messages do
        local args = messages[messageIndex].args or {}
        for argIndex = 1, #args do
            local summary = ArgSummary(block, messageIndex, argIndex)
            if summary then out.args[#out.args + 1] = summary end
        end
    end
    out.args = JsonArray(out.args)
    return out
end

local function TriggerName(block)
    local key = VisualCodeDef and VisualCodeDef.ExtraParamKey
        and VisualCodeDef.ExtraParamKey.Name or "1"
    local extra = block.extraParam
    local name = extra and extra[key]
    if not name and block.GetExtraParam then
        local ok, value = pcall(function() return block:GetExtraParam(key) end)
        if ok then name = value end
    end
    return name
end

local function TriggerSummary(trigger)
    local out = {
        id = trigger.id,
        name = TriggerName(trigger),
        enabled = trigger.switch ~= false,
        x = trigger.x,
        y = trigger.y,
        events = {},
        conditions = {},
        actions = {},
    }
    local children = trigger.children or {}
    for _, branch in ipairs(BRANCHES) do
        local list = children[branch] or {}
        for index = 1, #list do
            local entry = list[index]
            local summary = BlockSummary(entry.block, branch, index)
            if summary then
                summary.enabled = entry.activate ~= false
                out[branch .. "s"][#out[branch .. "s"] + 1] = summary
            end
        end
        out[branch .. "s"] = JsonArray(out[branch .. "s"])
    end
    return out
end

local function IsTriggerBlock(block)
    if not block then return false end
    if type(VCIsTriggerBlock) == "function" then
        local ok, value = pcall(VCIsTriggerBlock, block)
        if ok then return value == true end
    end
    return block.type == "trigger_block"
end

local function SortedTriggers(workspace)
    local triggers = {}
    local ok, map = pcall(function() return workspace:GetTopBlockDB() end)
    if not ok or type(map) ~= "table" then return triggers end
    for _, block in pairs(map) do
        if block and IsTriggerBlock(block) then
            triggers[#triggers + 1] = block
        end
    end
    table.sort(triggers, function(left, right)
        local ly, ry = tonumber(left.y) or 0, tonumber(right.y) or 0
        if ly ~= ry then return ly < ry end
        return tostring(left.id) < tostring(right.id)
    end)
    return triggers
end

local function FindBlockLocation(workspace, block)
    if not block then return nil end
    if block.parentId then
        local parent = workspace:GetBlockById(block.parentId)
        if parent and parent.children then
            for _, branch in ipairs(BRANCHES) do
                local list = parent.children[branch] or {}
                for index = 1, #list do
                    if list[index].block and list[index].block.id == block.id then
                        return parent, branch, index
                    end
                end
            end
        end
    end
    return nil
end

local function DiscardBlock(workspace, block, branch)
    if not block then return end
    local parent, actualBranch = FindBlockLocation(workspace, block)
    if parent and parent.children then
        local targetBranch = branch or actualBranch
        if targetBranch then
            pcall(function() workspace:UnPlugFromTrigger(block.id, targetBranch) end)
        end
    else
        if block.preBlock and workspace.BlockUnPlugStack then
            pcall(function() workspace:BlockUnPlugStack(block.id) end)
        elseif block.outerBlock and workspace.BlockUnPlugRow then
            pcall(function() workspace:BlockUnPlugRow(block.id) end)
        end
    end
    pcall(function() workspace:DeleteBlockById(block.id) end)
end

local function CallBool(obj, method, value)
    if not obj or type(obj[method]) ~= "function" then return nil end
    local ok, result = pcall(function() return obj[method](obj, value) end)
    if ok then return result == true end
    return nil
end

local function IsConditionCfg(vc, cfg)
    if CallBool(vc.blockMgr, "CanBeTriggerCondition", cfg) ~= true then return false end
    return type(cfg.actionName) == "string" and cfg.actionName ~= ""
end

local function BranchOfCfg(vc, cfg)
    if not cfg then return nil end
    local blockMgr = vc.blockMgr
    local event = CallBool(blockMgr, "CanBeTriggerEvent", cfg)
    if event == true then return "event" end
    local action = CallBool(blockMgr, "CanBeTriggerAction", cfg)
    if action == true then return "action" end
    if IsConditionCfg(vc, cfg) then return "condition" end

    if cfg.name == "EVENT" then return "event" end
    if cfg.name == "ACTION" then return "action" end
    if type(cfg.actionName) == "string" and cfg.actionName ~= ""
        and (cfg.output == "Boolean" or cfg.output == (VCValueType and VCValueType.Boolean)) then
        return "condition"
    end
    return nil
end

local function UsageOfCfg(vc, cfg)
    local usage = {}
    if CallBool(vc.blockMgr, "CanBeTriggerEvent", cfg) == true or cfg.name == "EVENT" then
        usage[#usage + 1] = "event"
    end
    if IsConditionCfg(vc, cfg)
        or (type(cfg.actionName) == "string" and cfg.actionName ~= ""
            and (cfg.output == "Boolean" or cfg.output == (VCValueType and VCValueType.Boolean))) then
        usage[#usage + 1] = "condition"
    end
    if CallBool(vc.blockMgr, "CanBeTriggerAction", cfg) == true or cfg.name == "ACTION" then
        usage[#usage + 1] = "action"
    end
    return usage
end

local function ParamSummary(arg, messageIndex, argIndex)
    local out = {
        message = messageIndex,
        index = argIndex,
        id = arg.id,
        paramid = arg.paramid,
        valuetype = arg.valuetype,
        check = arg.check,
        checktype = arg.checktype,
        leftorright = arg.leftorright,
        name = arg.name,
        output = arg.output,
        event_arg_name = arg.eventArgName,
        refer_id = arg.referId,
    }
    local valueType = type(arg.value)
    if valueType == "number" or valueType == "string" or valueType == "boolean" then
        out.value = arg.value
    elseif arg.value ~= nil then
        out.value = SanitizeForJson(arg.value)
    end
    if type(arg.enumid) == "number" or type(arg.enumid) == "string" then
        out.enumid = arg.enumid
    end
    if arg.innerBlock then out.has_inner_block = true end
    return out
end

local function CatalogEntry(vc, cfg, category, categoryName)
    local message = cfg.messages and cfg.messages[1] and cfg.messages[1].msg
    local params = {}
    local messages = cfg.messages or {}
    for messageIndex = 1, #messages do
        local args = messages[messageIndex].args or {}
        for argIndex = 1, #args do
            params[#params + 1] = ParamSummary(args[argIndex], messageIndex, argIndex)
        end
    end
    local usage = UsageOfCfg(vc, cfg)
    return {
        id = cfg.ID,
        type = cfg.type,
        name = cfg.cfgName or cfg.Name or cfg.name,
        block_type = cfg.BlockType,
        category = category,
        category_name = categoryName,
        branch = BranchOfCfg(vc, cfg),
        action_name = cfg.actionName,
        usage = JsonArray(usage),
        message = message,
        param_count = #params,
        params = JsonArray(params),
        output = cfg.output,
        scene_filter = cfg.SceneFilter,
    }, usage
end

local function CatalogFromDataManager(vc)
    local dm = vc.dataMgr
    if not dm or not dm.blockToolList then return nil end
    local ok = pcall(function() dm:GetToolBoxList() end)
    if not ok or type(dm.blockToolList) ~= "table" then return nil end
    local cmpType = dm.blockTypeEnum and dm.blockTypeEnum.Cmp or 2
    if dm.blockType ~= cmpType then return nil end

    local entries = {}
    for _, typeDef in ipairs(dm.blockToolList) do
        local blocklist = typeDef and typeDef.blocklist
        if type(blocklist) == "table" then
            for _, sortList in pairs(blocklist) do
                if type(sortList) == "table" then
                    for _, cfg in ipairs(sortList) do
                        if type(cfg) == "table" and cfg.ID then
                            local entry, usage = CatalogEntry(vc, cfg, typeDef.category, typeDef.name)
                            entries[#entries + 1] = { cfg = cfg, entry = entry, usage = usage }
                        end
                    end
                end
            end
        end
    end
    return entries
end

local function CatalogFromCsv(vc)
    local csv = GetInst and GetInst("CsvConfig")
    if not csv or not csv.GetLineNum or not csv.GetOneLineValues then return nil end
    local ok, lineSize = pcall(function() return csv:GetLineNum("CmpCodeBlockConfig") end)
    if not ok or not lineSize then return nil end

    local entries = {}
    for index = 1, lineSize do
        local row
        local rowOk, value = pcall(function() return csv:GetOneLineValues("CmpCodeBlockConfig", index) end)
        if rowOk then row = value end
        if type(row) == "table" and row.ID then
            local cfg
            if vc.blockCfgMgr and vc.blockCfgMgr.CsvToBlocklyDef then
                local cfgOk, valueCfg = pcall(function()
                    return vc.blockCfgMgr:CsvToBlocklyDef(row, true)
                end)
                if cfgOk then cfg = valueCfg end
            end
            if type(cfg) == "table" and cfg.ID then
                local category = tostring(row.Type or "")
                local categoryName = category
                local sorts = vc.dataMgr and vc.dataMgr.define and vc.dataMgr.define.toolSortDef
                local typeDef = sorts and sorts[tonumber(row.Type) or 0]
                if typeDef then
                    category = typeDef.category or category
                    categoryName = typeDef.name or categoryName
                end
                local entry, usage = CatalogEntry(vc, cfg, category, categoryName)
                entries[#entries + 1] = { cfg = cfg, entry = entry, usage = usage }
            end
        end
    end
    return entries
end

local function IterateCatalog(vc)
    local entries = CatalogFromDataManager(vc)
    if entries and #entries > 0 then return entries end
    entries = CatalogFromCsv(vc)
    if entries and #entries > 0 then return entries end
    return nil, "3.0 CmpCodeBlockConfig catalog is empty or unavailable"
end

local function MatchesQuery(entry, needle)
    if not needle then return true end
    local haystacks = {
        tostring(entry.id),
        entry.type,
        entry.name,
        entry.message,
        entry.category,
        entry.category_name,
    }
    for _, text in ipairs(haystacks) do
        if text and tostring(text):lower():find(needle, 1, true) then return true end
    end
    return false
end

local function FindBlockDef(vc, args, branch)
    local entries, err = IterateCatalog(vc)
    if not entries then return nil, err end

    local wantedId = tonumber(args.def_id or args.block_id)
    local wantedType = Trim(args.block_type or args.blockType or args.type)
    local wantedMessage = Trim(args.message)
    local wantedName = Trim(args.name)

    local matches = {}
    for _, item in ipairs(entries) do
        local entry = item.entry
        if (not branch or entry.branch == branch) then
            local hit = false
            if wantedId and entry.id == wantedId then
                hit = true
            elseif wantedType and entry.type == wantedType then
                hit = true
            elseif wantedName and entry.name == wantedName then
                hit = true
            elseif wantedMessage and entry.message
                and tostring(entry.message):find(wantedMessage, 1, true) then
                hit = true
            end
            if hit then matches[#matches + 1] = item end
        end
    end

    if #matches == 0 then
        return nil, "no 3.0 block definition matches "
            .. (wantedId and ("id " .. wantedId) or wantedType or wantedName or wantedMessage
                or "the reference")
            .. (branch and (" in branch " .. branch) or "")
    end
    if not wantedId and #matches > 1 then
        local preview = {}
        for index = 1, math.min(#matches, 5) do
            local entry = matches[index].entry
            preview[#preview + 1] = string.format("%s#%s", tostring(entry.type), tostring(entry.id))
        end
        return nil, "ambiguous block reference (" .. table.concat(preview, ", ")
            .. "); pass def_id"
    end

    return DeepCopy(matches[1].cfg), matches[1].entry
end

local function CloneCfg(cfg)
    if type(UgcDeepCopy) == "function" then
        local ok, copy = pcall(UgcDeepCopy, cfg)
        if ok and type(copy) == "table" then return copy end
    end
    return DeepCopy(cfg)
end

local function PreprocessCfg(vc, cfg, workspace)
    local copy = CloneCfg(cfg)
    local dm = vc.dataMgr
    if dm and dm.ChangeCfgDefBeforeCreate then
        local ok, prepared = pcall(function()
            return dm:ChangeCfgDefBeforeCreate(copy, workspace:GetId())
        end)
        if not ok then return nil, "ChangeCfgDefBeforeCreate failed: " .. tostring(prepared) end
        if not prepared then return nil, "block definition was rejected before creation" end
        copy = prepared
    end
    return copy
end

local function PrepareArgValue(vc, arg, item)
    local vt = tonumber(item.valuetype) or arg.valuetype
    local value = item.value
    local enumid = item.enumid

    if vt == 5 then
        local id = tonumber(enumid) or (type(value) == "number" and value) or nil
        if not id then
            return nil, "option arg " .. tostring(arg.id)
                .. " needs a numeric enum value (or enumid)"
        end
        local stored
        local display
        local dm = vc.dataMgr
        if dm and dm.GetParamInfo then
            local ok, info = pcall(function() return dm:GetParamInfo(arg.paramid, 5, id) end)
            if ok and info then
                stored = info.param
                display = info.desc
                if stored == nil then stored = info.desc end
            end
        end
        if stored == nil and vc.cmpApi and vc.cmpApi.GetEnumInfo then
            local ok, info = pcall(function() return vc.cmpApi:GetEnumInfo(id) end)
            if ok and info then
                stored = info.param or info.name
                display = info.desc or display
                if stored == nil then stored = info.desc end
            end
        end
        if stored == nil then
            return nil, "option enum id " .. tostring(id) .. " is not defined"
        end
        return { value = stored, enumid = id, valuetype = 5, display = display }
    end

    if value == nil and item.enumid ~= nil then value = item.enumid end
    return { value = value, enumid = enumid, valuetype = vt }
end

local function NormalizeParams(params)
    local out = {}
    if type(params) ~= "table" then return out end
    if not IsList(params) then
        if params.index ~= nil or params.arg_index ~= nil or params.value ~= nil then
            return { {
                index = tonumber(params.index or params.arg_index) or 1,
                message = tonumber(params.message or params.message_index) or 1,
                value = params.value,
                enumid = params.enumid,
                valuetype = params.valuetype,
            } }
        end
        local keys = {}
        for key in pairs(params) do
            local number = tonumber(key)
            if number then keys[#keys + 1] = number end
        end
        table.sort(keys)
        for _, key in ipairs(keys) do
            local item = params[key]
            if type(item) == "table" then
                item = DeepCopy(item)
                item.index = item.index or key
                out[#out + 1] = item
            else
                out[#out + 1] = { index = key, message = 1, value = item }
            end
        end
        return out
    end

    for index = 1, #params do
        local item = params[index]
        if type(item) == "table" then
            out[#out + 1] = {
                index = tonumber(item.index or item.arg_index) or index,
                message = tonumber(item.message or item.message_index) or 1,
                value = item.value,
                enumid = item.enumid,
                valuetype = item.valuetype,
            }
        else
            out[#out + 1] = { index = index, message = 1, value = item }
        end
    end
    return out
end

local function PrepareParams(vc, block, params)
    local items = NormalizeParams(params)
    local prepared = {}
    for _, item in ipairs(items) do
        local args = BlockArgs(block, item.message)
        local arg = args and args[item.index]
        if not arg then
            return nil, string.format(
                "params[%d] has no matching arg (message %d has %d args)",
                item.index, item.message, args and #args or 0)
        end
        local value, err = PrepareArgValue(vc, arg, item)
        if not value then return nil, err end
        prepared[#prepared + 1] = { arg = arg, value = value }
    end
    return prepared, nil, #prepared
end

local function ApplyPrepared(workspace, prepared)
    for _, item in ipairs(prepared or {}) do
        local value = item.value
        workspace:SetBlockValue(item.arg.id, value.value, value.enumid, value.valuetype)
    end
end

local function WorkspaceSummary(ctx)
    if not ctx or not ctx.workspace then return nil end
    local brief = ctx.actor:GetWorkspaceById(ctx.workspace:GetId())
    return {
        id = ctx.workspace:GetId(),
        name = ctx.workspace_name or ctx.workspace:GetName(),
        attached = ctx.ws_attached == true,
        activate = brief and brief.activate,
        visible = brief and brief.visible,
        modify_time = brief and brief.modifyTime or ctx.workspace:GetModifyTime(),
    }
end

local function ActorSummary(ctx)
    local actor = ctx.actor
    return {
        uiid = ctx.uiid,
        name = actor.GetName and actor:GetName() or actor.name,
        actor_type = ctx.actor_type,
        path = actor.GetFilePath and actor:GetFilePath() or actor.root,
        workspace_count = actor.GetWorkspaceCount and actor:GetWorkspaceCount() or 0,
    }
end

local function TriggerList(ctx)
    if not ctx.workspace then return {} end
    local out = {}
    for _, trigger in ipairs(SortedTriggers(ctx.workspace)) do
        out[#out + 1] = TriggerSummary(trigger)
    end
    return out
end

local function FlatBlocks(ctx, limit)
    local out = {}
    if not ctx.workspace or not ctx.workspace.GetBlockDB then return out end
    local map = ctx.workspace:GetBlockDB() or {}
    local ids = {}
    for id in pairs(map) do ids[#ids + 1] = id end
    table.sort(ids, function(left, right) return tostring(left) < tostring(right) end)
    local max = math.max(1, math.min(tonumber(limit) or 1000, 5000))
    for index = 1, math.min(#ids, max) do
        out[#out + 1] = BlockSummary(map[ids[index]], nil, 0)
    end
    return out, #ids > max
end

local function TreeBlocks(ctx, limit)
    local roots = {}
    if not ctx.workspace or not ctx.workspace.GetTopBlockDB then return roots, false end
    local seen = {}
    local count = 0
    local max = math.max(1, math.min(tonumber(limit) or 500, 2000))
    local truncated = false

    local function node(block, depth, path)
        if not block or seen[block.id] or count >= max then
            if block and count >= max then truncated = true end
            return nil
        end
        seen[block.id] = true
        count = count + 1
        local out = BlockSummary(block, nil, 0)
        out.depth = depth
        out.path = path
        out.next = nil
        out.inner = nil
        out.children = nil
        if block.nextBlock then
            out.next = node(block.nextBlock, depth + 1, path .. "/next")
        end
        if block.innerBlock then
            out.inner = node(block.innerBlock, depth + 1, path .. "/inner")
        end
        if block.messages then
            for mi, message in ipairs(block.messages) do
                for ai, arg in ipairs(message.args or {}) do
                    if arg.innerBlock then
                        out.arg_children = out.arg_children or {}
                        out.arg_children[#out.arg_children + 1] = {
                            message = mi,
                            index = ai,
                            id = arg.id,
                            inner = node(arg.innerBlock, depth + 1,
                                path .. "/args/" .. mi .. "/" .. ai),
                        }
                    end
                end
            end
        end
        if block.children then
            out.children = {}
            for _, branch in ipairs(BRANCHES) do
                out.children[branch] = {}
                local list = block.children[branch] or {}
                for index = 1, #list do
                    local entry = list[index]
                    out.children[branch][#out.children[branch] + 1] = {
                        activate = entry.activate ~= false,
                        block = node(entry.block, depth + 1,
                            path .. "/" .. branch .. "/" .. index),
                    }
                end
                out.children[branch] = JsonArray(out.children[branch])
            end
        end
        return out
    end

    local top = ctx.workspace:GetTopBlockDB() or {}
    local ids = {}
    for id in pairs(top) do ids[#ids + 1] = id end
    table.sort(ids, function(left, right) return tostring(left) < tostring(right) end)
    for index, id in ipairs(ids) do
        roots[#roots + 1] = node(top[id], 0, tostring(index - 1))
    end
    return roots, truncated
end

local function CodePreview(ctx)
    local ok, code = pcall(function() return ctx.workspace:ToComponentCode() end)
    if not ok then return nil, tostring(code) end
    return code or "", nil
end

local function ValidateWorkspace(ctx)
    local issues = {}
    local seen = {}
    local function add(issue)
        if issue and not seen[issue.block_id .. ":" .. issue.kind] then
            seen[issue.block_id .. ":" .. issue.kind] = true
            issues[#issues + 1] = issue
        end
    end

    local invalidRefs = {}
    if ctx.workspace.GetInvalidReferList then
        local ok, list = pcall(function() return ctx.workspace:GetInvalidReferList() end)
        if ok and type(list) == "table" then
            for _, id in ipairs(list) do
                invalidRefs[#invalidRefs + 1] = id
                add({ kind = "invalid_reference", block_id = id,
                    message = "block references a missing or out-of-root block" })
            end
        end
    end

    local map = ctx.workspace.GetBlockDB and ctx.workspace:GetBlockDB() or {}
    for id, block in pairs(map) do
        if block and block.invalid == true then
            add({ kind = "invalid_block", block_id = id, message = "block is marked invalid" })
        end
        if block and block.referId and not map[block.referId] then
            add({ kind = "missing_referent", block_id = id,
                message = "referId " .. tostring(block.referId) .. " does not exist" })
        end
    end

    for _, trigger in ipairs(SortedTriggers(ctx.workspace)) do
        local children = trigger.children or {}
        for _, branch in ipairs(BRANCHES) do
            for index, entry in ipairs(children[branch] or {}) do
                local child = entry.block
                if not child then
                    add({ kind = "empty_branch_slot", block_id = trigger.id,
                        branch = branch, index = index, message = "branch slot has no block" })
                else
                    local expected = branch
                    local actual = BranchOfCfg(ctx.vc, child)
                    if actual and actual ~= expected then
                        add({ kind = "branch_mismatch", block_id = child.id,
                            branch = branch, index = index,
                            message = "block is a " .. tostring(actual) .. " but is plugged into "
                                .. tostring(expected) })
                    end
                end
            end
        end
    end

    return {
        valid = #issues == 0,
        issues = JsonArray(issues),
        invalid_refs = JsonArray(invalidRefs),
        block_count = (function()
            local count = 0
            for _ in pairs(map) do count = count + 1 end
            return count
        end)(),
    }
end

MiniWorldMCP.register('visualcode_list_projects', with_session(function(args)
    args = args or {}
    local vc, err = EnsureRuntime()
    if not vc then return make_error(err, "SESSION_UNAVAILABLE") end

    local out = {}
    local seen = {}
    local triggerDev = (ComponentSourceType and ComponentSourceType.TriggerDev) or 102
    local triggerSource = (ComponentSourceType and ComponentSourceType.Trigger) or 1
    local triggerType = UgcAssetType and UgcAssetType.TRIGGER

    local infos
    local mgr = vc.componentsMgr
    if mgr and mgr.GetAllComponentInfo then
        local ok, value = pcall(function() return mgr:GetAllComponentInfo() end)
        if ok then infos = value end
    end
    if type(infos) ~= "table" and mgr then infos = mgr.scriptInfo end

    for name, info in pairs(infos or {}) do
        if type(info) == "table" then
            local source = tonumber(info.sourceType)
            local kind = tonumber(info.type)
            if source == triggerDev or source == triggerSource or (triggerType and kind == triggerType) then
                local id = tostring(info.name or name)
                if not seen[id] then
                    seen[id] = true
                    local actor = vc.actorMgr.actorDB and vc.actorMgr.actorDB[id]
                    out[#out + 1] = {
                        uiid = id,
                        name = info.displayName or info.name or id,
                        source_type = info.sourceType,
                        select_type = SanitizeForJson(info.selectType or info.users or {}),
                        path = info.path,
                        actor_type = actor and actor.actorType,
                        workspace_count = actor and actor.GetWorkspaceCount
                            and actor:GetWorkspaceCount() or nil,
                        loaded = actor ~= nil,
                    }
                end
            end
        end
    end

    if vc.actorMgr.actorDB then
        for id, actor in pairs(vc.actorMgr.actorDB) do
            if actor and IsComponentActor(actor) and not seen[tostring(id)] then
                seen[tostring(id)] = true
                out[#out + 1] = {
                    uiid = tostring(id),
                    name = actor:GetName(),
                    actor_type = actor.actorType,
                    path = actor.GetFilePath and actor:GetFilePath() or actor.root,
                    workspace_count = actor.GetWorkspaceCount and actor:GetWorkspaceCount() or 0,
                    loaded = true,
                }
            end
        end
    end

    table.sort(out, function(left, right) return tostring(left.uiid) < tostring(right.uiid) end)
    return make_success({
        projects = JsonArray(out),
        total = #out,
        lane = "3.0",
    })
end))

MiniWorldMCP.register('visualcode_get_workspace', with_session(function(args)
    args = args or {}
    local detail = Trim(args.detail) or "triggers"
    if detail ~= "triggers" and detail ~= "tree" and detail ~= "flat"
        and detail ~= "code" and detail ~= "all" then
        return make_error("detail must be triggers|tree|flat|code|all", "INVALID_PARAMS")
    end

    local ctx, err, code = ResolveContext(args, {})
    if not ctx then return make_error(err, code) end
    if not ctx.workspace then
        return make_success({ uiid = ctx.uiid, actor = ActorSummary(ctx),
            workspace = nil, triggers = JsonArray({}), total = 0,
            editor_open = ctx.editor_open, lane = "3.0" })
    end

    local result = {
        uiid = ctx.uiid,
        actor = ActorSummary(ctx),
        workspace = WorkspaceSummary(ctx),
        editor_open = ctx.editor_open == true,
        lane = "3.0",
    }
    if detail == "triggers" or detail == "all" then
        local triggers = TriggerList(ctx)
        result.triggers = JsonArray(triggers)
        result.total = #triggers
    end
    if detail == "tree" or detail == "all" then
        local tree, truncated = TreeBlocks(ctx, args.max_nodes)
        result.tree = JsonArray(tree)
        result.tree_truncated = truncated == true
    end
    if detail == "flat" or detail == "all" then
        local flat, truncated = FlatBlocks(ctx, args.max_blocks)
        result.blocks = JsonArray(flat)
        result.blocks_truncated = truncated == true
    end
    if detail == "code" or detail == "all" then
        local code, codeErr = CodePreview(ctx)
        result.code = code
        result.code_error = codeErr
        result.code_lines = code and select(2, code:gsub("\n", "\n")) or 0
    end
    result.component_script_path = ctx.actor.GetComponentScritpPath
        and ctx.actor:GetComponentScritpPath() or nil
    return make_success(result)
end))

MiniWorldMCP.register('visualcode_list_blocks', with_session(function(args)
    args = args or {}
    local vc, err = EnsureRuntime()
    if not vc then return make_error(err, "SESSION_UNAVAILABLE") end

    local branch = Trim(args.branch)
    if branch and branch ~= "all" then
        local known = false
        for _, name in ipairs(BRANCHES) do if name == branch then known = true end end
        if not known then return make_error("branch must be event|condition|action|all", "INVALID_PARAMS") end
    else
        branch = nil
    end

    local entries, catErr = IterateCatalog(vc)
    if not entries then return make_error(catErr, "TOOL_UNAVAILABLE") end
    local query = Trim(args.query)
    if query then query = query:lower() end

    local matched = {}
    for _, item in ipairs(entries) do
        local entry = item.entry
        if (not branch or entry.branch == branch) and MatchesQuery(entry, query) then
            matched[#matched + 1] = entry
        end
    end
    table.sort(matched, function(left, right)
        local lb, rb = tostring(left.branch), tostring(right.branch)
        if lb ~= rb then return lb < rb end
        return (left.id or 0) < (right.id or 0)
    end)

    local total = #matched
    local offset = math.max(tonumber(args.offset) or 0, 0)
    local limit = math.max(1, math.min(tonumber(args.limit) or 50, 200))
    local page = {}
    for index = offset + 1, math.min(total, offset + limit) do page[#page + 1] = matched[index] end

    return make_success({
        lane = "3.0",
        blocks = JsonArray(page),
        total = total,
        offset = offset,
        limit = limit,
        truncated = offset + #page < total,
    })
end))

MiniWorldMCP.register('visualcode_describe', with_session(function(args)
    args = args or {}
    local kind = Trim(args.kind) or "block"
    if kind == "block" then
        local vc, err = EnsureRuntime()
        if not vc then return make_error(err, "SESSION_UNAVAILABLE") end
        local entries, catErr = IterateCatalog(vc)
        if not entries then return make_error(catErr, "TOOL_UNAVAILABLE") end
        local query = Trim(args.query)
        if query then query = query:lower() end
        local wanted = tonumber(args.def_id or args.id)
        local out = {}
        for _, item in ipairs(entries) do
            local hit = wanted and item.entry.id == wanted
            if not wanted then hit = MatchesQuery(item.entry, query) end
            if hit then
                out[#out + 1] = item.entry
                if #out >= 50 then break end
            end
        end
        return make_success({ lane = "3.0", kind = "block", blocks = JsonArray(out), total = #out })
    end

    if kind == "event" or kind == "factor" then
        local api = VisualCodeCmpApiCfg
        if not api then
            SafeRequire("luascript.ugc.scriptsupport.visualcode.VisualCodeCmpApiCfg")
            api = VisualCodeCmpApiCfg
        end
        if not api then return make_error("VisualCodeCmpApiCfg not available", "TOOL_UNAVAILABLE") end
        local id = tonumber(args.event_id or args.id)
        local info
        if id and api.GetEventInfo then
            local ok, value = pcall(function() return api:GetEventInfo(id) end)
            if ok then info = value end
        end
        if id and not info and api.GetCmpEventInfo then
            local ok, value = pcall(function() return api:GetCmpEventInfo(id) end)
            if ok then info = value end
        end
        return make_success({ lane = "3.0", kind = kind, event_id = id,
            info = SanitizeForJson(info or {}), found = info ~= nil })
    end

    if kind == "enum" then
        local api = VisualCodeCmpApiCfg
        if not api then
            SafeRequire("luascript.ugc.scriptsupport.visualcode.VisualCodeCmpApiCfg")
            api = VisualCodeCmpApiCfg
        end
        if not api then return make_error("VisualCodeCmpApiCfg not available", "TOOL_UNAVAILABLE") end
        local id = tonumber(args.enum_id or args.id)
        local info
        if id and api.GetEnumInfo then
            local ok, value = pcall(function() return api:GetEnumInfo(id) end)
            if ok then info = value end
        end
        return make_success({ lane = "3.0", kind = "enum", enum_id = id,
            info = SanitizeForJson(info or {}), found = info ~= nil })
    end

    if kind == "param" then
        local vc, err = EnsureRuntime()
        if not vc then return make_error(err, "SESSION_UNAVAILABLE") end
        local paramid = tonumber(args.param_id or args.id)
        local valtype = tonumber(args.valuetype) or 5
        local value = args.value
        local info
        if paramid and vc.dataMgr and vc.dataMgr.GetParamInfo then
            local ok, result = pcall(function()
                return vc.dataMgr:GetParamInfo(paramid, valtype, value)
            end)
            if ok then info = result end
        end
        return make_success({ lane = "3.0", kind = "param", param_id = paramid,
            info = SanitizeForJson(info or {}), found = info ~= nil })
    end

    return make_error("kind must be block|event|enum|param", "INVALID_PARAMS")
end))

MiniWorldMCP.register('visualcode_create_trigger', with_session(function(args)
    args = args or {}
    local ctx, err, code = ResolveContext(args, { create_workspace = true })
    if not ctx then return make_error(err, code) end
    if not ctx.workspace or not ctx.ws_attached then
        return make_error("workspace is not attached to the editor", "EXEC_FAILED")
    end

    local name = Trim(args.name)
    if not name then
        local helper = ctx.vc.uiHelper
        if helper and helper.GetNewBlockName then
            local ok, value = pcall(function() return helper:GetNewBlockName(8) end)
            if ok and type(value) == "string" and value ~= "" then name = value end
        end
    end
    if not name then name = string.format("visualcode_trigger_%d", os.time()) end

    local count = #SortedTriggers(ctx.workspace)
    local cfg = {
        type = "trigger_block",
        blockType = 8,
        children = { event = {}, condition = {}, action = {} },
    }
    local ok, trigger = pcall(function()
        return ctx.workspace:CreateTriggerBlock(CloneCfg(cfg), nil, name)
    end)
    if not ok then return make_error("CreateTriggerBlock failed: " .. tostring(trigger), "EXEC_FAILED") end
    if not trigger then return make_error("CreateTriggerBlock returned nil", "EXEC_FAILED") end
    pcall(function()
        trigger:SetPos(tonumber(args.x) or 0, tonumber(args.y) or (40 + count * 8))
    end)

    local refreshed, refreshErr = RefreshEditor(ctx, trigger.id)
    local saved = MaybeSave(ctx, args)
    return make_success({
        lane = "3.0",
        uiid = ctx.uiid,
        workspace = WorkspaceSummary(ctx),
        trigger = TriggerSummary(trigger),
        refreshed = refreshed,
        refresh_error = refreshErr,
        saved = saved,
        editor_open = ctx.editor_open == true,
        note = "in-memory until visualcode action=save; the editor page was rebuilt",
    })
end))

MiniWorldMCP.register('visualcode_add_block', with_session(function(args)
    args = args or {}
    local branch = Trim(args.branch)
    if not branch then return make_error("branch required (event|condition|action)", "INVALID_PARAMS") end
    local known = false
    for _, name in ipairs(BRANCHES) do if name == branch then known = true end end
    if not known then return make_error("branch must be event|condition|action", "INVALID_PARAMS") end

    local ctx, err, code = ResolveContext(args, { create_workspace = true })
    if not ctx then return make_error(err, code) end
    if not ctx.workspace then return make_error("no VisualCode workspace in this project", "NOT_FOUND") end

    local triggerId = FirstString(args.trigger_id)
    if not triggerId then return make_error("trigger_id required", "INVALID_PARAMS") end
    local trigger = ctx.workspace:GetBlockById(triggerId)
    if not trigger or not IsTriggerBlock(trigger) then
        return make_error("trigger not found: " .. triggerId, "NOT_FOUND")
    end

    local cfg, defErr = FindBlockDef(ctx.vc, args, branch)
    if not cfg then return make_error(defErr, "INVALID_PARAMS") end
    local prepared, prepErr = PreprocessCfg(ctx.vc, cfg, ctx.workspace)
    if not prepared then return make_error(prepErr, "INVALID_PARAMS") end

    local ok, block = pcall(function() return ctx.workspace:CreateTopBlock(prepared) end)
    if not ok then return make_error("CreateTopBlock failed: " .. tostring(block), "EXEC_FAILED") end
    if not block then return make_error("CreateTopBlock returned nil", "EXEC_FAILED") end

    local children = trigger.children[branch] or {}
    local index = tonumber(args.index) or (#children + 1)
    index = math.max(1, math.min(index, #children + 1))

    local plugOk, plugged = pcall(function()
        return ctx.workspace:PlugToTrigger(trigger.id, block.id, branch, index)
    end)
    if not plugOk or plugged ~= true then
        DiscardBlock(ctx.workspace, block, branch)
        return make_error("PlugToTrigger failed: " .. tostring(plugged), "EXEC_FAILED")
    end

    local enabled = args.enabled ~= false
    pcall(function() block:SetSwitch(enabled) end)
    pcall(function()
        ctx.workspace:SetTriggerBlockChildActivate(trigger.id, branch, index, enabled)
    end)

    local preparedArgs, paramErr, applied = PrepareParams(ctx.vc, block, args.params)
    if not preparedArgs then
        DiscardBlock(ctx.workspace, block, branch)
        return make_error(paramErr, "INVALID_PARAMS")
    end
    ApplyPrepared(ctx.workspace, preparedArgs)

    local refreshed, refreshErr = RefreshEditor(ctx, block.id)
    local saved = MaybeSave(ctx, args)
    return make_success({
        lane = "3.0",
        uiid = ctx.uiid,
        workspace = WorkspaceSummary(ctx),
        trigger_id = trigger.id,
        block = BlockSummary(block, branch, index),
        params_applied = applied or 0,
        refreshed = refreshed,
        refresh_error = refreshErr,
        saved = saved,
        editor_open = ctx.editor_open == true,
    })
end))

MiniWorldMCP.register('visualcode_set_block_param', with_session(function(args)
    args = args or {}
    local blockId = FirstString(args.block_id)
    if not blockId then return make_error("block_id required", "INVALID_PARAMS") end

    local ctx, err, code = ResolveContext(args, {})
    if not ctx then return make_error(err, code) end
    if not ctx.workspace then return make_error("no VisualCode workspace in this project", "NOT_FOUND") end

    local workspace = ctx.workspace
    local block = workspace:GetBlockById(blockId)
    if not block then return make_error("block not found: " .. blockId, "NOT_FOUND") end

    local changed = {}

    local name = Trim(args.name)
    if name then
        local key = VisualCodeDef and VisualCodeDef.ExtraParamKey
            and VisualCodeDef.ExtraParamKey.Name or "1"
        pcall(function() block:SetExtraParam(key, name) end)
        pcall(function() workspace:SetBlockExtraParam(block.id, key, name) end)
        changed.name = name
    end

    if args.enabled ~= nil then
        local enabled = args.enabled == true
        pcall(function() block:SetSwitch(enabled) end)
        local parent, branch, index = FindBlockLocation(workspace, block)
        if parent and branch and index then
            pcall(function()
                workspace:SetTriggerBlockChildActivate(parent.id, branch, index, enabled)
            end)
        end
        changed.enabled = enabled
    end

    if args.x ~= nil or args.y ~= nil then
        local x = tonumber(args.x) or block.x or 0
        local y = tonumber(args.y) or block.y or 0
        pcall(function() block:SetPos(x, y) end)
        changed.x, changed.y = x, y
    end

    local params = args.params
    if params == nil and args.arg_index ~= nil then
        params = {
            {
                message = args.message_index or 1,
                index = args.arg_index,
                value = args.value,
                enumid = args.enumid,
                valuetype = args.valuetype,
            },
        }
    end

    local prepared
    if params ~= nil then
        local paramErr
        prepared, paramErr = PrepareParams(ctx.vc, block, params)
        if not prepared then return make_error(paramErr, "INVALID_PARAMS") end
        ApplyPrepared(workspace, prepared)
        changed.args = {}
        for _, item in ipairs(prepared) do
            changed.args[#changed.args + 1] = {
                id = item.arg.id,
                value = item.value.value,
                enumid = item.value.enumid,
                valuetype = item.value.valuetype,
            }
        end
        changed.args = JsonArray(changed.args)
    end

    if next(changed) == nil then
        return make_error("nothing to set: pass name, enabled, x/y or params/value", "INVALID_PARAMS")
    end

    local refreshed, refreshErr = RefreshEditor(ctx, block.id)
    local saved = MaybeSave(ctx, args)
    local parent, branch, index = FindBlockLocation(workspace, block)
    return make_success({
        lane = "3.0",
        uiid = ctx.uiid,
        workspace = WorkspaceSummary(ctx),
        block = BlockSummary(block, branch or "trigger", index or 0),
        changed = changed,
        refreshed = refreshed,
        refresh_error = refreshErr,
        saved = saved,
        editor_open = ctx.editor_open == true,
    })
end))

MiniWorldMCP.register('visualcode_remove_block', with_session(function(args)
    args = args or {}
    local blockId = FirstString(args.block_id)
    if not blockId then return make_error("block_id required", "INVALID_PARAMS") end
    if args.confirm ~= true then
        return make_error("confirm=true is required to delete a VisualCode block", "CONFIRM_REQUIRED")
    end

    local ctx, err, code = ResolveContext(args, {})
    if not ctx then return make_error(err, code) end
    if not ctx.workspace then return make_error("no VisualCode workspace in this project", "NOT_FOUND") end

    local workspace = ctx.workspace
    local block = workspace:GetBlockById(blockId)
    if not block then return make_error("block not found: " .. blockId, "NOT_FOUND") end

    local parent, branch, index = FindBlockLocation(workspace, block)
    local removed = {
        block_id = blockId,
        trigger = IsTriggerBlock(block),
        branch = branch,
        index = index,
        blocks = {},
    }
    if removed.trigger then
        for _, childBranch in ipairs(BRANCHES) do
            for _, entry in ipairs(block.children and block.children[childBranch] or {}) do
                if entry.block then removed.blocks[#removed.blocks + 1] = entry.block.id end
            end
        end
    end
    removed.blocks = JsonArray(removed.blocks)

    if not removed.trigger and parent and branch then
        local unplugOk = pcall(function() workspace:UnPlugFromTrigger(block.id, branch) end)
        if not unplugOk then
            return make_error("failed to unplug block from trigger", "EXEC_FAILED")
        end
    elseif not removed.trigger then
        if block.preBlock and workspace.BlockUnPlugStack then
            pcall(function() workspace:BlockUnPlugStack(block.id) end)
        elseif block.outerBlock and workspace.BlockUnPlugRow then
            pcall(function() workspace:BlockUnPlugRow(block.id) end)
        end
    end

    local ok, deleted = pcall(function() return workspace:DeleteBlockById(block.id) end)
    if not ok then return make_error("DeleteBlockById failed: " .. tostring(deleted), "EXEC_FAILED") end
    if deleted == false then return make_error("block not found: " .. blockId, "NOT_FOUND") end

    local refreshed, refreshErr = RefreshEditor(ctx, FirstTopBlockId(workspace))
    local saved = MaybeSave(ctx, args)
    return make_success({
        lane = "3.0",
        uiid = ctx.uiid,
        workspace = WorkspaceSummary(ctx),
        removed = removed,
        refreshed = refreshed,
        refresh_error = refreshErr,
        saved = saved,
        editor_open = ctx.editor_open == true,
    })
end))

MiniWorldMCP.register('visualcode_generate_code', with_session(function(args)
    args = args or {}
    local ctx, err, code = ResolveContext(args, {})
    if not ctx then return make_error(err, code) end
    if not ctx.workspace then return make_error("no VisualCode workspace in this project", "NOT_FOUND") end

    local generated, codeErr = CodePreview(ctx)
    if generated == nil then
        return make_error("ToComponentCode failed: " .. tostring(codeErr), "EXEC_FAILED")
    end
    return make_success({
        lane = "3.0",
        uiid = ctx.uiid,
        workspace = WorkspaceSummary(ctx),
        code = generated,
        lines = select(2, generated:gsub("\n", "\n")),
        empty = generated == "",
        component_script_path = ctx.actor.GetComponentScritpPath
            and ctx.actor:GetComponentScritpPath() or nil,
        saved = false,
    })
end))

MiniWorldMCP.register('visualcode_save_workspace', with_session(function(args)
    args = args or {}
    local ctx, err, code = ResolveContext(args, {})
    if not ctx then return make_error(err, code) end
    if not ctx.workspace then return make_error("no VisualCode workspace in this project", "NOT_FOUND") end

    local before = CodePreview(ctx)
    local saved = SaveContext(ctx)
    local after, afterErr = CodePreview(ctx)
    local refreshed, refreshErr = RefreshEditor(ctx, args.focus_block_id)
    return make_success({
        lane = "3.0",
        uiid = ctx.uiid,
        workspace = WorkspaceSummary(ctx),
        saved = saved,
        code = after,
        code_error = afterErr,
        code_before = before,
        refreshed = refreshed,
        refresh_error = refreshErr,
        component_script_path = ctx.actor.GetComponentScritpPath
            and ctx.actor:GetComponentScritpPath() or nil,
        editor_open = ctx.editor_open == true,
    })
end))

MiniWorldMCP.register('visualcode_validate', with_session(function(args)
    args = args or {}
    local ctx, err, code = ResolveContext(args, {})
    if not ctx then return make_error(err, code) end
    if not ctx.workspace then return make_error("no VisualCode workspace in this project", "NOT_FOUND") end
    local result = ValidateWorkspace(ctx)
    result.lane = "3.0"
    result.uiid = ctx.uiid
    result.workspace = WorkspaceSummary(ctx)
    result.editor_open = ctx.editor_open == true
    return make_success(result)
end))

MiniWorldMCP.register('visualcode_workspace', with_session(function(args)
    args = args or {}
    local op = Trim(args.op) or "list"
    if op ~= "list" and op ~= "create" and op ~= "copy" and op ~= "rename"
        and op ~= "delete" and op ~= "activate" and op ~= "select" then
        return make_error("op must be list|create|copy|rename|delete|activate|select", "INVALID_PARAMS")
    end

    local ctx, err, code = ResolveActorContext(args)
    if not ctx then return make_error(err, code) end
    local vc = ctx.vc
    local actor = ctx.actor

    local function list()
        local out = {}
        for index = 1, actor:GetWorkspaceCount() do
            local brief = actor:GetWorkspaceByIndex(index)
            out[#out + 1] = {
                id = brief.id,
                name = brief.name,
                activate = brief.activate,
                visible = brief.visible,
                modify_time = brief.modifyTime,
                create_time = brief.createTime,
                index = index,
            }
        end
        return out
    end

    if op == "list" then
        local workspaces = list()
        return make_success({ lane = "3.0", uiid = ctx.uiid, workspaces = JsonArray(workspaces),
            total = #workspaces, editor_open = ctx.editor_open })
    end

    if op == "create" then
        local brief, createErr = NewWorkspace(vc, actor)
        if not brief then return make_error("CreateWorkspace failed: " .. tostring(createErr), "EXEC_FAILED") end
        if Trim(args.name) then actor:SetWorkspaceName(brief.id, Trim(args.name)) end
        local selected = true
        if args.select == false then selected = false else selected = SelectWorkspace(vc, ctx, brief.id) end
        local refreshed, refreshErr = RefreshEditor(ctx, nil)
        local saved = MaybeSave(ctx, args)
        return make_success({ lane = "3.0", uiid = ctx.uiid, workspace = {
            id = brief.id, name = actor:GetWorkspaceName(brief.id), selected = selected },
            workspaces = JsonArray(list()), refreshed = refreshed, refresh_error = refreshErr,
            saved = saved, editor_open = ctx.editor_open })
    end

    local workspaceId = FirstString(args.workspace_id, args.src_id)
    if not workspaceId then return make_error("workspace_id required for op=" .. op, "INVALID_PARAMS") end
    local brief = actor:GetWorkspaceById(workspaceId)
    if not brief then return make_error("workspace not found: " .. workspaceId, "NOT_FOUND") end

    if op == "copy" then
        local copied, copyErr = pcall(function() return actor:CopyWorkspace(workspaceId) end)
        if not copied or not copyErr then
            return make_error("CopyWorkspace failed: " .. tostring(copyErr), "EXEC_FAILED")
        end
        local newBrief = copyErr
        if Trim(args.name) and newBrief and newBrief.id then
            actor:SetWorkspaceName(newBrief.id, Trim(args.name))
        end
        local refreshed, refreshErr = RefreshEditor(ctx, nil)
        local saved = MaybeSave(ctx, args)
        return make_success({ lane = "3.0", uiid = ctx.uiid,
            workspace = newBrief and { id = newBrief.id, name = newBrief.name } or nil,
            workspaces = JsonArray(list()), refreshed = refreshed, refresh_error = refreshErr,
            saved = saved, editor_open = ctx.editor_open })
    end

    if op == "rename" then
        local name = Trim(args.name)
        if not name then return make_error("name required for op=rename", "INVALID_PARAMS") end
        local ok, changed = pcall(function() return actor:SetWorkspaceName(workspaceId, name) end)
        if not ok or changed == false then
            return make_error("SetWorkspaceName failed", "EXEC_FAILED")
        end
        local main = vc.wsMgr.GetMainWorkspace and vc.wsMgr:GetMainWorkspace() or nil
        if main and main:GetId() == workspaceId then pcall(function() main:SetName(name) end) end
        if vc.uiHelper and vc.uiHelper.GetInst then
            pcall(function()
                local codeActor = GetInst("CodeActorMgr")
                if codeActor and codeActor.ModifyWorkSpaceName then
                    codeActor:ModifyWorkSpaceName(workspaceId, name)
                end
            end)
        end
        local refreshed, refreshErr = RefreshEditor(ctx, nil)
        local saved = MaybeSave(ctx, args)
        return make_success({ lane = "3.0", uiid = ctx.uiid,
            workspace = { id = workspaceId, name = name }, workspaces = JsonArray(list()),
            refreshed = refreshed, refresh_error = refreshErr, saved = saved,
            editor_open = ctx.editor_open })
    end

    if op == "delete" then
        if args.confirm ~= true then
            return make_error("confirm=true is required to delete a workspace", "CONFIRM_REQUIRED")
        end
        local isCurrent = actor.curWorkspaceId == workspaceId
        local ok, deleted = pcall(function() return actor:DeleteWorkspace(workspaceId, true) end)
        if not ok or deleted == false then
            return make_error("DeleteWorkspace failed", "EXEC_FAILED")
        end
        if isCurrent then
            actor.curWorkspaceId = nil
            local remaining = list()
            if remaining[1] then SelectWorkspace(vc, ctx, remaining[1].id) end
        end
        local refreshed, refreshErr = RefreshEditor(ctx, nil)
        local saved = MaybeSave(ctx, args)
        return make_success({ lane = "3.0", uiid = ctx.uiid, deleted = workspaceId,
            workspaces = JsonArray(list()), refreshed = refreshed, refresh_error = refreshErr,
            saved = saved, editor_open = ctx.editor_open })
    end

    if op == "activate" then
        local enabled = args.enabled ~= false
        local ok, changed = pcall(function() return actor:SetWorkspaceActivate(workspaceId, enabled) end)
        if not ok or changed == false then
            return make_error("SetWorkspaceActivate failed", "EXEC_FAILED")
        end
        local refreshed, refreshErr = RefreshEditor(ctx, nil)
        local saved = MaybeSave(ctx, args)
        return make_success({ lane = "3.0", uiid = ctx.uiid,
            workspace = { id = workspaceId, activate = enabled }, workspaces = JsonArray(list()),
            refreshed = refreshed, refresh_error = refreshErr, saved = saved,
            editor_open = ctx.editor_open })
    end

    if op == "select" then
        local selected = SelectWorkspace(vc, ctx, workspaceId)
        local refreshed, refreshErr = RefreshEditor(ctx, nil)
        return make_success({ lane = "3.0", uiid = ctx.uiid,
            workspace = { id = workspaceId, name = actor:GetWorkspaceName(workspaceId),
                selected = selected },
            workspaces = JsonArray(list()), refreshed = refreshed, refresh_error = refreshErr,
            editor_open = ctx.editor_open })
    end

    return make_error("unsupported workspace op: " .. op, "INVALID_PARAMS")
end))

MiniWorldMCP.register('visualcode_comments', with_session(function(args)
    args = args or {}
    local op = Trim(args.op) or "list"
    if op ~= "list" and op ~= "add" and op ~= "update" and op ~= "delete" then
        return make_error("op must be list|add|update|delete", "INVALID_PARAMS")
    end

    local ctx, err, code = ResolveContext(args, {})
    if not ctx then return make_error(err, code) end
    if not ctx.workspace then return make_error("no VisualCode workspace in this project", "NOT_FOUND") end
    local workspace = ctx.workspace

    if op == "list" then
        local comments = workspace.GetAllComments and workspace:GetAllComments() or {}
        return make_success({ lane = "3.0", uiid = ctx.uiid,
            comments = JsonArray(SanitizeForJson(comments)), total = #comments })
    end

    if op == "add" then
        local text = Trim(args.text)
        if not text then return make_error("text required for op=add", "INVALID_PARAMS") end
        local id = Trim(args.comment_id)
        if not id then
            if type(VCGenUUIDString) == "function" then
                id = VCGenUUIDString()
            else
                id = string.format("comment_%d_%d", os.time(), math.random(10000, 99999))
            end
        end
        local comment = {
            id = id,
            text = text,
            x = tonumber(args.x) or 40,
            y = tonumber(args.y) or 40,
            width = tonumber(args.width) or 240,
            height = tonumber(args.height) or 120,
            status = tonumber(args.status) or 1,
            createComments = true,
        }
        pcall(function() workspace:AddGlobalComments(comment) end)
        local refreshed, refreshErr = RefreshEditor(ctx, nil)
        local saved = MaybeSave(ctx, args)
        return make_success({ lane = "3.0", uiid = ctx.uiid, comment = SanitizeForJson(comment),
            refreshed = refreshed, refresh_error = refreshErr, saved = saved,
            editor_open = ctx.editor_open })
    end

    local commentId = Trim(args.comment_id)
    if not commentId then return make_error("comment_id required for op=" .. op, "INVALID_PARAMS") end
    local existing = workspace.GetOneComments and workspace:GetOneComments(commentId)
    if not existing then return make_error("comment not found: " .. commentId, "NOT_FOUND") end

    if op == "update" then
        local text = Trim(args.text)
        if text then workspace:SetGlobalComments(commentId, text) end
        if args.x ~= nil or args.y ~= nil then
            workspace:SetCommentsPosition(commentId, tonumber(args.x) or existing.x,
                tonumber(args.y) or existing.y)
        end
        if args.width ~= nil or args.height ~= nil then
            workspace:SetCommentsSize(commentId, tonumber(args.width) or existing.width,
                tonumber(args.height) or existing.height)
        end
        if args.status ~= nil then workspace:SetCommentsStatus(commentId, tonumber(args.status)) end
        local refreshed, refreshErr = RefreshEditor(ctx, nil)
        local saved = MaybeSave(ctx, args)
        return make_success({ lane = "3.0", uiid = ctx.uiid,
            comment = SanitizeForJson(workspace:GetOneComments(commentId)),
            refreshed = refreshed, refresh_error = refreshErr, saved = saved,
            editor_open = ctx.editor_open })
    end

    if args.confirm ~= true then
        return make_error("confirm=true is required to delete a comment", "CONFIRM_REQUIRED")
    end
    pcall(function() workspace:RemoveGlobalComments(commentId) end)
    local refreshed, refreshErr = RefreshEditor(ctx, nil)
    local saved = MaybeSave(ctx, args)
    return make_success({ lane = "3.0", uiid = ctx.uiid, deleted = commentId,
        refreshed = refreshed, refresh_error = refreshErr, saved = saved,
        editor_open = ctx.editor_open })
end))

MiniWorldMCP.register('visualcode_symbols', with_session(function(args)
    args = args or {}
    local ctx, err, code = ResolveContext(args, {})
    if not ctx then return make_error(err, code) end
    local vc = ctx.vc
    local actorId = ctx.actor.id

    local variables = {}
    local function addVar(list, scope)
        for _, variable in ipairs(list or {}) do
            variables[#variables + 1] = {
                id = variable.id,
                name = variable.name,
                scope = scope,
                block_type = variable.blockType,
                output = variable.output,
            }
        end
    end
    if vc.variableMgr then
        addVar(vc.variableMgr.globalVariableList, "global")
        addVar(vc.variableMgr:GetActorVarList(actorId), "local")
    end

    local messages = {}
    if vc.msgMgr and vc.msgMgr.GetMsgList then
        for _, message in ipairs(vc.msgMgr:GetMsgList() or {}) do
            messages[#messages + 1] = {
                id = message.id,
                name = message.name,
                arg_count = #(message.argList or {}),
            }
        end
    end

    local functions = {}
    if vc.functionMgr and vc.functionMgr.GetFuncDeclareList then
        for _, fn in ipairs(vc.functionMgr:GetFuncDeclareList() or {}) do
            functions[#functions + 1] = {
                id = fn.referId,
                name = fn.name or fn.referId,
                switch = fn.switch,
                workspace_id = fn.workspaceId,
                arg_count = #(fn.argList or {}),
            }
        end
    end

    return make_success({
        lane = "3.0",
        uiid = ctx.uiid,
        workspace = WorkspaceSummary(ctx),
        variables = JsonArray(variables),
        messages = JsonArray(messages),
        functions = JsonArray(functions),
        note = "read-only symbol inventory; block params are set through visualcode action=set",
    })
end))

MiniWorldMCP.register('visualcode_open_editor', with_session(function(args)
    args = args or {}
    local ctx, err, code = ResolveActorContext(args)
    if not ctx then return make_error(err, code) end
    if ctx.editor_open and ctx.is_open_actor then
        return make_success({ lane = "3.0", uiid = ctx.uiid, opened = true,
            already_open = true, actor_type = ctx.actor_type })
    end
    local vc = ctx.vc
    if not vc.interface or not vc.interface.OpenVisualCode then
        return make_error("VisualCodeInterface not available", "TOOL_UNAVAILABLE")
    end
    local sourceType = (ComponentSourceType and ComponentSourceType.TriggerDev) or 102
    local param = {
        fromId = tonumber(args.from_id) or 1,
        actorType = ctx.actor_type,
        sourceType = sourceType,
        uiid = ctx.uiid,
    }
    local ok, openErr = pcall(function() vc.interface:OpenVisualCode(param) end)
    if not ok then return make_error("OpenVisualCode failed: " .. tostring(openErr), "EXEC_FAILED") end
    return make_success({ lane = "3.0", uiid = ctx.uiid, opened = true,
        already_open = false, actor_type = ctx.actor_type })
end))
