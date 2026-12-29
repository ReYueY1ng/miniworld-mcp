-- 20_tools_trigger.lua — VisualCode trigger (event/condition/action) editing
-- Dependencies: 00_util (make_success, make_error, DeepCopy, SanitizeForJson),
--               02_session (with_session), 01_registry (MiniWorldMCP)
-- Registers: list_triggers, list_trigger_blocks, create_trigger,
--            add_trigger_block, set_trigger_block, remove_trigger, save_trigger
--
-- The trigger editor stores its graph in the VisualCode workspace model:
--   workspace.topBlockDB[id] = VCTriggerBlock {children = {event/condition/action}}
-- Every edit here writes that model, then asks the open editor page to rebuild
-- from it (VisualCodeMsgHandler RESET_WORKSPACE, which the main view turns into
-- a full stage re-render + event-list refresh).  Mutations stay in memory until
-- save_trigger runs, mirroring "type in the editor, save when done".

local MiniWorldMCP = M.MiniWorldMCP
local make_success = M.make_success
local make_error = M.make_error
local DeepCopy = M.DeepCopy
local JsonArray = M.JsonArray
local SanitizeForJson = M.SanitizeForJson
local with_session = M.with_session

local VC_EDITOR_UI = "VisualCodeMainViewAutoGen"

-- Module paths use the casing the game itself uses in its chunknames; both the
-- camel-case directory ("visualCode") and the flat dump casing are attempted
-- because older builds load the tree through package.loaded only.
local VC_MODULES = {
    "miniui.module.ugc.visualCode.common.VisualCodeDef",
    "miniui.module.ugc.visualCode.blockly.VCUtils",
    "miniui.module.ugc.visualCode.blockly.core.VCWorkspaceMgr",
    "miniui.module.ugc.visualCode.blockly.core.VCBlockCfgMgr",
    "miniui.module.ugc.visualCode.blockly.core.VCBlockMgr",
    "miniui.module.ugc.visualCode.blockly.core.VCTriggerMgr",
    "miniui.module.ugc.visualCode.blockly.core.VCBlockEventSys",
    "miniui.module.ugc.visualCode.common.VisualCodeDataManager",
    "miniui.module.ugc.visualCode.common.VisualCodeMsgHandler",
    "miniui.module.ugc.visualCode.view.VisualCodeUIHelper",
    "miniui.module.ugc.visualCode.blockly.actor.VCActorMgr",
}

local BRANCHES = { "event", "condition", "action" }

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
    local ok = pcall(require, path)
    if ok then return true end
    local lower = path:gsub("visualCode", "visualcode")
    if lower ~= path then
        return pcall(require, lower)
    end
    return false
end

--- Load the VisualCode runtime and confirm the core singletons are reachable.
---@return table|nil vc
---@return string|nil err
local function EnsureRuntime()
    local wsMgrLoaded = type(GetInst) == "function" and GetInst("VCWorkSpaceMgr") ~= nil
    if not VisualCodeDef or not wsMgrLoaded then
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
        triggerMgr = GetInst("VCTriggerMgr"),
        dataMgr = GetInst("VisualCodeDataManager"),
        msgHandler = GetInst("VisualCodeMsgHandler"),
        uiHelper = GetInst("VisualCodeUIHelper"),
    }
    if not vc.def or not vc.def.ActorType then
        return nil, "VisualCodeDef not available (open the trigger editor once in this world)"
    end
    if not vc.actorMgr or not vc.actorMgr.GetActorById then
        return nil, "VCActorMgr not available (open the trigger editor once in this world)"
    end
    if not vc.wsMgr or not vc.wsMgr.GetMainWorkspace then
        return nil, "VCWorkSpaceMgr not available (open the trigger editor once in this world)"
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

local function ActorPathFor(vc, uiid)
    local param = {
        actorType = vc.def.ActorType.WorldCmp,
        uiid = uiid,
        packageUUID = "",
    }
    local ok, path = pcall(function() return vc.actorMgr:GetActorPath(param) end)
    if ok then return path end
    return "ugc/scene/logic/components/triggers/projects/" .. tostring(uiid)
end

local function ResolveActor(vc, args, editorOpen)
    local uiid = FirstString(args.uiid, args.component_id, args.uuid)
    local openActor = OpenActor(vc)

    if not uiid then
        if openActor then
            return openActor, nil, nil, true
        end
        return nil, "INVALID_PARAMS",
            "uiid (trigger component id) is required when no trigger editor is open", false
    end

    if openActor and tostring(openActor.id) == uiid then
        return openActor, nil, nil, true
    end
    if editorOpen and openActor then
        return nil, "INVALID_PARAMS",
            "another trigger component (" .. tostring(openActor.id)
            .. ") is open in VisualCode; close it or pass that uiid", false
    end

    local path = ActorPathFor(vc, uiid)
    local ok, actor = pcall(function() return vc.actorMgr:GetActorById(path, uiid) end)
    if not ok then
        return nil, "EXEC_FAILED", "failed to load trigger project: " .. tostring(actor), false
    end
    if not actor then
        return nil, "NOT_FOUND",
            "trigger project not found for " .. uiid
            .. " (create it with create_component kind=trigger open_editor=true)", false
    end

    -- Headless codegen recomputes the component selectType from actorType
    -- (VCWorkSpaceMgr:MainWorkspaceGenCode -> RuleMgr:GetSelectType), so a
    -- guessed value would rewrite the component's scope. Require the caller
    -- to pass the ObjType+1000 value returned by create_component.
    local actorType = tonumber(args.actor_type) or tonumber(actor.actorType)
    if not actorType then
        return nil, "INVALID_PARAMS",
            "actor_type is required when the trigger editor is closed "
            .. "(ObjType + 1000, e.g. 1003 for world scope)", false
    end
    actor.actorType = actorType

    -- Attach the actor the same way entering VisualCode does, so trigger.db
    -- bookkeeping and actor:Save() go to this component's directory.
    vc.actorMgr.curRootDir = path
    vc.actorMgr.curActor = actor
    pcall(function() actor:OnSelected() end)

    return actor, nil, nil, false
end

local function PickWorkspace(vc, actor, args)
    local requested = FirstString(args.workspace_id, args.workspaceId, args.canvas_id)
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
    if vc.wsMgr:GetMainWorkspace() and vc.wsMgr:GetMainWorkspace():GetId() == wsId then
        return true
    end
    if ctx.editor_open and ctx.open_actor and tostring(ctx.open_actor.id) == tostring(ctx.actor.id)
        and vc.uiHelper and vc.uiHelper.ChooseActorWorkSpace then
        local ok = pcall(function() vc.uiHelper:ChooseActorWorkSpace(wsId) end)
        if ok and vc.wsMgr:GetMainWorkspace() and vc.wsMgr:GetMainWorkspace():GetId() == wsId then
            return true
        end
    end
    local ok, selected = pcall(function() return ctx.actor:SelectWorkspace(wsId) end)
    return ok and selected == true
end

local function NewWorkspace(vc, actor)
    local ok, brief = pcall(function() return actor:CreateWorkspace(true) end)
    if not ok or not brief then return nil, tostring(brief or "CreateWorkspace failed") end

    local name
    if vc.uiHelper and vc.uiHelper.GetNewWorkSpaceName then
        local named, value = pcall(function() return vc.uiHelper:GetNewWorkSpaceName() end)
        if named then name = value end
    end
    if not name then name = string.format("trigger_canvas_%d", os.time()) end
    pcall(function() actor:SetWorkspaceName(brief.id, name) end)
    return brief, nil
end

--- Resolve actor + workspace for one tool call.
--- opts.create_workspace makes mutating tools create a canvas when none exists.
---@return table|nil ctx
---@return string|nil err
---@return string|nil code
local function ResolveContext(args, opts)
    args = args or {}
    opts = opts or {}

    local vc, runtimeErr = EnsureRuntime()
    if not vc then return nil, runtimeErr, "SESSION_UNAVAILABLE" end

    local editorOpen = IsEditorOpen()
    local actor, code, err, isOpenActor = ResolveActor(vc, args, editorOpen)
    if not actor then return nil, err, code end

    local brief, wsCode, wsErr = PickWorkspace(vc, actor, args)
    if wsCode then return nil, wsErr, wsCode end
    if not brief and opts.create_workspace then
        local created, createErr = NewWorkspace(vc, actor)
        if not created then return nil, "failed to create trigger canvas: " .. createErr, "EXEC_FAILED" end
        brief = created
    end
    if not brief then
        return {
            vc = vc,
            actor = actor,
            uiid = tostring(actor.id),
            workspace = nil,
            workspace_name = nil,
            ws_attached = false,
            editor_open = editorOpen,
            open_actor = OpenActor(vc),
        }
    end

    if not SelectWorkspace(vc, {
        actor = actor,
        editor_open = editorOpen,
        open_actor = OpenActor(vc),
    }, brief.id) then
        return nil, "failed to open workspace " .. tostring(brief.id), "EXEC_FAILED"
    end

    local main = vc.wsMgr:GetMainWorkspace()
    return {
        vc = vc,
        actor = actor,
        uiid = tostring(actor.id),
        workspace = main,
        workspace_name = actor:GetWorkspaceName(brief.id) or brief.name,
        ws_attached = main ~= nil and main:GetId() == brief.id,
        editor_open = editorOpen,
        open_actor = OpenActor(vc),
    }
end

local function FirstTopBlockId(workspace)
    if not workspace or not workspace.GetTopBlockDB then return nil end
    local ok, map = pcall(function() return workspace:GetTopBlockDB() end)
    if not ok or type(map) ~= "table" then return nil end
    for id in pairs(map) do return id end
    return nil
end

--- Rebuild the open editor page from the (already mutated) model.
---@return boolean refreshed
---@return string|nil err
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

    local focus = focusId or FirstTopBlockId(ctx.workspace) or "0"
    local ok, err = pcall(function()
        vc.msgHandler:dispatcher(msg, { forceBlockId = focus })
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
    if ctx.workspace and ctx.ws_attached then
        saved.workspace = pcall(function() ctx.vc.wsMgr:SaveMainWorkspace() end) and true or false
        saved.code = pcall(function() ctx.vc.wsMgr:MainWorkspaceGenCode() end) and true or false
    end
    saved.actor = pcall(function() ctx.actor:Save() end) and true or false
    return saved
end

local function MaybeSave(ctx, args)
    if args and args.save == true then
        return SaveContext(ctx)
    end
    return nil
end

-- Argument / catalog helpers -------------------------------------------------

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
    return out
end

local function BlockSummary(block, branch, index)
    local out = {
        id = block.id,
        def_id = block.ID,
        block_type = block.blockType,
        type = block.type,
        name = block.name,
        action_name = block.actionName,
        enabled = block.switch ~= false,
        branch = branch,
        index = index,
        x = block.x,
        y = block.y,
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
    local key = VisualCodeDef and VisualCodeDef.ExtraParamKey and VisualCodeDef.ExtraParamKey.Name or "1"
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
            local block = entry.block
            local summary = BlockSummary(block, branch, index)
            summary.enabled = entry.activate ~= false
            out[branch .. "s"][#out[branch .. "s"] + 1] = summary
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

--- Classify a block definition by the trigger branch it can fill.
local function BranchOfCfg(cfg)
    local vcDef = VisualCodeDef
    if not cfg or not vcDef then return nil end
    if cfg.BlockType == 1 then return "event" end
    if cfg.output == "Boolean" then return "condition" end
    if cfg.name == "ACTION" then return "action" end
    return nil
end

local function CatalogEntry(cfg, typeDef)
    local message = cfg.messages and cfg.messages[1] and cfg.messages[1].msg
    local params = cfg.messages and cfg.messages[1] and cfg.messages[1].args
    return {
        id = cfg.ID,
        type = cfg.type,
        name = cfg.cfgName or cfg.Name or cfg.name,
        branch = BranchOfCfg(cfg),
        category = typeDef and typeDef.category,
        category_name = typeDef and typeDef.name,
        message = message,
        param_count = params and #params or 0,
    }
end

local function IterateCatalog(vc)
    local dm = vc.dataMgr
    if not dm then return nil, "VisualCodeDataManager not available" end
    local ok, err = pcall(function() dm:GetToolBoxList() end)
    if not ok then return nil, "failed to load block catalog: " .. tostring(err) end

    local list = dm.blockToolList
    if type(list) ~= "table" then return nil, "block catalog is empty" end

    local entries = {}
    for _, typeDef in ipairs(list) do
        local blocklist = typeDef and typeDef.blocklist
        if type(blocklist) == "table" then
            for _, sortList in pairs(blocklist) do
                if type(sortList) == "table" then
                    for _, cfg in ipairs(sortList) do
                        if type(cfg) == "table" and cfg.ID then
                            entries[#entries + 1] = CatalogEntry(cfg, typeDef)
                        end
                    end
                end
            end
        end
    end
    return entries, nil
end

local function MatchesQuery(entry, needle)
    if not needle then return true end
    local haystacks = {
        tostring(entry.id),
        entry.type,
        entry.name,
        entry.message,
        entry.category,
    }
    for _, text in ipairs(haystacks) do
        if text and tostring(text):lower():find(needle, 1, true) then
            return true
        end
    end
    return false
end

local function FindBlockDef(vc, ref, branch)
    local entries, err = IterateCatalog(vc)
    if not entries then return nil, err end

    local wantedId = tonumber(ref.block_id or ref.blockId or ref.def_id)
    local wantedType = Trim(ref.block_type or ref.blockType or ref.type)
    local wantedMessage = Trim(ref.message)
    local wantedName = Trim(ref.name)

    local matches = {}
    for _, entry in ipairs(entries) do
        if not branch or entry.branch == branch then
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
            if hit then matches[#matches + 1] = entry end
        end
    end

    if #matches == 0 then
        return nil, "no block definition matches "
            .. (wantedId and ("id " .. wantedId) or wantedType
                or wantedName or wantedMessage or "the reference")
            .. (branch and (" in branch " .. branch) or "")
    end

    if not wantedId and #matches > 1 then
        local preview = {}
        for index = 1, math.min(#matches, 5) do
            local entry = matches[index]
            preview[#preview + 1] = string.format("%s#%s", tostring(entry.type), tostring(entry.id))
        end
        return nil, "ambiguous block reference (" .. table.concat(preview, ", ")
            .. "); pass block_id"
    end

    local entry = matches[1]
    local cfg = vc.dataMgr:GetBlockDef(entry.id)
    return cfg, nil, entry
end

local function CloneCfg(cfg)
    if type(UgcDeepCopy) == "function" then
        local ok, copy = pcall(UgcDeepCopy, cfg)
        if ok and type(copy) == "table" then return copy end
    end
    return DeepCopy(cfg)
end

--- Write one argument value with the same encoding the editor uses.
local function SetArgValue(vc, workspace, arg, value, valuetype)
    local vt = tonumber(valuetype)
    if vt == nil then vt = arg.valuetype end

    if vt == 5 then
        -- Option arg: the UI stores value = enum string, enumid = numeric id.
        local dm = vc.dataMgr
        local info
        if dm and dm.GetParamInfo then
            local ok, result = pcall(function() return dm:GetParamInfo(arg.paramid, 5, value) end)
            if ok then info = result end
        end
        local enumString = info and info.param or nil
        if enumString ~= nil then
            workspace:SetBlockValue(arg.id, enumString, value, 5)
        else
            workspace:SetBlockValue(arg.id, value, nil, 5)
        end
        return true
    end

    workspace:SetBlockValue(arg.id, value, nil, vt)
    return true
end

local function NormalizeParams(params)
    local out = {}
    if type(params) ~= "table" then return out end
    for index = 1, #params do
        local item = params[index]
        if type(item) == "table" then
            out[#out + 1] = {
                index = tonumber(item.index or item.arg_index) or index,
                message = tonumber(item.message or item.message_index) or 1,
                value = item.value,
                valuetype = item.valuetype,
            }
        else
            out[#out + 1] = { index = index, message = 1, value = item }
        end
    end
    return out
end

local function ApplyParams(vc, workspace, block, params)
    local items = NormalizeParams(params)
    local applied = 0
    for _, item in ipairs(items) do
        local args = BlockArgs(block, item.message)
        local arg = args and args[item.index]
        if not arg then
            return false, string.format(
                "params[%d] has no matching arg (message %d has %d args)",
                item.index, item.message, args and #args or 0)
        end
        SetArgValue(vc, workspace, arg, item.value, item.valuetype)
        applied = applied + 1
    end
    return true, applied
end

local function TriggerLabel(vc, workspace)
    if vc.uiHelper and vc.uiHelper.GetNewBlockName then
        local ok, name = pcall(function()
            return vc.uiHelper:GetNewBlockName(8, nil) -- VSBlockType.TriggerBlock
        end)
        if ok and type(name) == "string" and name ~= "" then return name end
    end
    return string.format("trigger_%d", os.time())
end

local function FindBlockLocation(workspace, block)
    if not block or not block.parentId then return nil end
    local parent = workspace:GetBlockById(block.parentId)
    if not parent or not parent.children then return nil end
    for _, branch in ipairs(BRANCHES) do
        local list = parent.children[branch] or {}
        for index = 1, #list do
            if list[index].block and list[index].block.id == block.id then
                return parent, branch, index
            end
        end
    end
    return nil
end

local function WorkspaceSummary(ctx)
    if not ctx or not ctx.workspace then
        return nil
    end
    return {
        id = ctx.workspace:GetId(),
        name = ctx.workspace_name,
        attached = ctx.ws_attached == true,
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

local function EditorState(ctx)
    return {
        editor_open = ctx.editor_open == true,
        attached = ctx.ws_attached == true,
    }
end

-- Tools ---------------------------------------------------------------------

MiniWorldMCP.register('list_triggers', with_session(function(args)
    args = args or {}
    local ctx, err, code = ResolveContext(args, {})
    if not ctx then return make_error(err, code) end

    local triggers = TriggerList(ctx)
    local result = {
        uiid = ctx.uiid,
        workspace = WorkspaceSummary(ctx),
        triggers = JsonArray(triggers),
        total = #triggers,
    }
    for key, value in pairs(EditorState(ctx)) do result[key] = value end
    return make_success(result)
end))

MiniWorldMCP.register('list_trigger_blocks', with_session(function(args)
    args = args or {}
    local vc, err = EnsureRuntime()
    if not vc then return make_error(err, "SESSION_UNAVAILABLE") end

    local branch = Trim(args.branch)
    if branch and branch ~= "all" then
        local known = false
        for _, name in ipairs(BRANCHES) do
            if name == branch then known = true end
        end
        if not known then
            return make_error("branch must be event|condition|action|all", "INVALID_PARAMS")
        end
    else
        branch = nil
    end

    local entries, catErr = IterateCatalog(vc)
    if not entries then return make_error(catErr, "TOOL_UNAVAILABLE") end

    local query = Trim(args.query)
    if query then query = query:lower() end

    local matched = {}
    for _, entry in ipairs(entries) do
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
    local limit = tonumber(args.limit) or 50
    limit = math.max(1, math.min(limit, 200))

    local page = {}
    for index = offset + 1, math.min(total, offset + limit) do
        page[#page + 1] = matched[index]
    end

    return make_success({
        blocks = JsonArray(page),
        total = total,
        offset = offset,
        limit = limit,
        truncated = offset + #page < total,
    })
end))

MiniWorldMCP.register('create_trigger', with_session(function(args)
    args = args or {}
    local ctx, err, code = ResolveContext(args, { create_workspace = true })
    if not ctx then return make_error(err, code) end
    if not ctx.workspace or not ctx.ws_attached then
        return make_error("workspace is not attached to the editor", "EXEC_FAILED")
    end

    local vc = ctx.vc
    local workspace = ctx.workspace
    local name = Trim(args.name) or TriggerLabel(vc, workspace)

    local count = #SortedTriggers(workspace)
    local cfg = {
        type = "trigger_block",
        blockType = 8,
        children = { event = {}, condition = {}, action = {} },
    }
    local ok, trigger = pcall(function()
        return workspace:CreateTriggerBlock(CloneCfg(cfg), nil, name)
    end)
    if not ok then return make_error("CreateTriggerBlock failed: " .. tostring(trigger), "EXEC_FAILED") end
    if not trigger then return make_error("CreateTriggerBlock returned nil", "EXEC_FAILED") end

    local x = tonumber(args.x) or 0
    local y = tonumber(args.y) or (40 + count * 8)
    pcall(function() trigger:SetPos(x, y) end)

    local refreshed, refreshErr = RefreshEditor(ctx, trigger.id)
    local saved = MaybeSave(ctx, args)

    return make_success({
        uiid = ctx.uiid,
        workspace = WorkspaceSummary(ctx),
        trigger = TriggerSummary(trigger),
        refreshed = refreshed,
        refresh_error = refreshErr,
        saved = saved,
        editor_open = ctx.editor_open == true,
        note = "in-memory until save_trigger; the open editor page was rebuilt",
    })
end))

MiniWorldMCP.register('add_trigger_block', with_session(function(args)
    args = args or {}
    local branch = Trim(args.branch)
    if not branch then return make_error("branch required (event|condition|action)", "INVALID_PARAMS") end
    local known = false
    for _, name in ipairs(BRANCHES) do
        if name == branch then known = true end
    end
    if not known then return make_error("branch must be event|condition|action", "INVALID_PARAMS") end

    local ctx, err, code = ResolveContext(args, { create_workspace = true })
    if not ctx then return make_error(err, code) end
    if not ctx.workspace then return make_error("no trigger canvas in this project", "NOT_FOUND") end

    local vc = ctx.vc
    local workspace = ctx.workspace
    local triggerId = FirstString(args.trigger_id)
    if not triggerId then return make_error("trigger_id required", "INVALID_PARAMS") end

    local trigger = workspace:GetBlockById(triggerId)
    if not trigger or not IsTriggerBlock(trigger) then
        return make_error("trigger not found: " .. triggerId, "NOT_FOUND")
    end

    local cfg, defErr = FindBlockDef(vc, args, branch)
    if not cfg then return make_error(defErr, "INVALID_PARAMS") end

    local ok, block = pcall(function()
        return workspace:CreateTopBlock(CloneCfg(cfg))
    end)
    if not ok then return make_error("CreateTopBlock failed: " .. tostring(block), "EXEC_FAILED") end
    if not block then return make_error("CreateTopBlock returned nil", "EXEC_FAILED") end

    local children = trigger.children[branch]
    local index = tonumber(args.index) or (#children + 1)
    index = math.max(1, math.min(index, #children + 1))

    local plugOk, plugged = pcall(function()
        return workspace:PlugToTrigger(trigger.id, block.id, branch, index)
    end)
    if not plugOk or plugged ~= true then
        pcall(function() workspace:DeleteBlockById(block.id) end)
        return make_error("PlugToTrigger failed: " .. tostring(plugged), "EXEC_FAILED")
    end

    local enabled = args.enabled ~= false
    pcall(function() block:SetSwitch(enabled) end)
    pcall(function() workspace:SetTriggerBlockChildActivate(trigger.id, branch, index, enabled) end)

    local applied, paramErr = ApplyParams(vc, workspace, block, args.params)
    if not applied then
        pcall(function() workspace:DeleteBlockById(block.id) end)
        return make_error(paramErr, "INVALID_PARAMS")
    end

    local refreshed, refreshErr = RefreshEditor(ctx, block.id)
    local saved = MaybeSave(ctx, args)

    return make_success({
        uiid = ctx.uiid,
        workspace = WorkspaceSummary(ctx),
        trigger_id = trigger.id,
        block = BlockSummary(block, branch, index),
        params_applied = paramErr or 0,
        refreshed = refreshed,
        refresh_error = refreshErr,
        saved = saved,
        editor_open = ctx.editor_open == true,
    })
end))

MiniWorldMCP.register('set_trigger_block', with_session(function(args)
    args = args or {}
    local blockId = FirstString(args.block_id)
    if not blockId then return make_error("block_id required", "INVALID_PARAMS") end

    local ctx, err, code = ResolveContext(args, {})
    if not ctx then return make_error(err, code) end
    if not ctx.workspace then return make_error("no trigger canvas in this project", "NOT_FOUND") end

    local vc = ctx.vc
    local workspace = ctx.workspace
    local block = workspace:GetBlockById(blockId)
    if not block then return make_error("block not found: " .. blockId, "NOT_FOUND") end

    local changed = {}
    local name = Trim(args.name)
    if name then
        local key = VisualCodeDef and VisualCodeDef.ExtraParamKey and VisualCodeDef.ExtraParamKey.Name or "1"
        pcall(function() block:SetExtraParam(key, name) end)
        pcall(function() workspace:SetBlockExtraParam(block.id, key, name) end)
        changed.name = name
    end

    if args.enabled ~= nil then
        local enabled = args.enabled == true
        pcall(function() block:SetSwitch(enabled) end)
        local parent, branch, index = FindBlockLocation(workspace, block)
        if parent then
            pcall(function()
                workspace:SetTriggerBlockChildActivate(parent.id, branch, index, enabled)
            end)
        end
        changed.enabled = enabled
    end

    if args.value ~= nil or args.arg_index ~= nil then
        local messageIndex = math.max(tonumber(args.message_index) or 1, 1)
        local argIndex = math.max(tonumber(args.arg_index) or 1, 1)
        local args_list = BlockArgs(block, messageIndex)
        local arg = args_list and args_list[argIndex]
        if not arg then
            return make_error(string.format(
                "block %s has no arg %d in message %d (arg count %d)",
                blockId, argIndex, messageIndex, args_list and #args_list or 0), "INVALID_PARAMS")
        end
        SetArgValue(vc, workspace, arg, args.value, args.valuetype)
        changed.arg = { message = messageIndex, index = argIndex, value = args.value }
    end

    if next(changed) == nil then
        return make_error("nothing to set: pass name, enabled or value/arg_index", "INVALID_PARAMS")
    end

    local refreshed, refreshErr = RefreshEditor(ctx, block.id)
    local saved = MaybeSave(ctx, args)

    local parent, branch, index = FindBlockLocation(workspace, block)
    return make_success({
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

MiniWorldMCP.register('remove_trigger', with_session(function(args)
    args = args or {}
    local blockId = FirstString(args.block_id)
    if not blockId then return make_error("block_id required (a trigger id or any block id)", "INVALID_PARAMS") end

    local ctx, err, code = ResolveContext(args, {})
    if not ctx then return make_error(err, code) end
    if not ctx.workspace then return make_error("no trigger canvas in this project", "NOT_FOUND") end

    local workspace = ctx.workspace
    local block = workspace:GetBlockById(blockId)
    if not block then return make_error("block not found: " .. blockId, "NOT_FOUND") end

    local removed = { trigger = IsTriggerBlock(block), block_id = blockId, blocks = {} }
    if removed.trigger then
        for _, branch in ipairs(BRANCHES) do
            local list = block.children and block.children[branch] or {}
            for index = 1, #list do
                if list[index].block then removed.blocks[#removed.blocks + 1] = list[index].block.id end
            end
        end
    end
    removed.blocks = JsonArray(removed.blocks)

    local ok, deleted = pcall(function() return workspace:DeleteBlockById(blockId) end)
    if not ok then return make_error("DeleteBlockById failed: " .. tostring(deleted), "EXEC_FAILED") end
    if deleted == false then return make_error("block not found: " .. blockId, "NOT_FOUND") end

    local refreshed, refreshErr = RefreshEditor(ctx, FirstTopBlockId(workspace))
    local saved = MaybeSave(ctx, args)

    return make_success({
        uiid = ctx.uiid,
        workspace = WorkspaceSummary(ctx),
        removed = removed,
        refreshed = refreshed,
        refresh_error = refreshErr,
        saved = saved,
        editor_open = ctx.editor_open == true,
    })
end))

MiniWorldMCP.register('save_trigger', with_session(function(args)
    args = args or {}
    local ctx, err, code = ResolveContext(args, {})
    if not ctx then return make_error(err, code) end

    local saved = SaveContext(ctx)
    local refreshed, refreshErr = RefreshEditor(ctx, args.focus_block_id)

    return make_success({
        uiid = ctx.uiid,
        workspace = WorkspaceSummary(ctx),
        saved = saved,
        refreshed = refreshed,
        refresh_error = refreshErr,
        editor_open = ctx.editor_open == true,
    })
end))
