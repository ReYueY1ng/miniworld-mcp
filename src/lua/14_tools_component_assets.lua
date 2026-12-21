-- 14_tools_component_assets.lua — script/trigger component creation
-- Dependencies: 00_util (make_success, make_error), 02_session (with_session),
--               14_tools_asset (helpers via M), 01_registry (MiniWorldMCP)
-- Registers: create_script_component, create_trigger_component

local MiniWorldMCP = M.MiniWorldMCP
local make_success = M.make_success
local make_error = M.make_error
local with_session = M.with_session
local EnsureGlobals = M.EnsureGlobals
local GetComponentsMgrLocal = M.GetComponentsMgrLocal
local GetUGCCommon = M.GetUGCCommon
local AssetTypeNameFor = M.AssetTypeNameFor
local ReloadResource = M.ReloadResource
local NormalizeSelectType = M.NormalizeSelectType
local ResolveScriptRunEnv = M.ResolveScriptRunEnv
local MakeActorType = M.MakeActorType
local RollbackComponentResource = M.RollbackComponentResource
local OpenVisualCodeIfRequested = M.OpenVisualCodeIfRequested

-- Tools: create_script_component, create_trigger_component
---------------------------------------------------------------------------

MiniWorldMCP.register('create_script_component', with_session(function(args)
    args = args or {}

    -- attach_to_world mounts the script on the world node and persists world
    -- rule data; only the official module implements that path, so the call is
    -- delegated rather than re-implemented here.
    if args.attach_to_world == true then
        return M.official_tool(
            "luascript.ugc.mcp.tools.ComponentAssetTools",
            "create_script_component",
            args
        )
    end

    EnsureGlobals()
    if not UgcAssetType or not ComponentSourceType then
        return make_error("component globals not available")
    end

    local componentsMgr, mgrErr = GetComponentsMgrLocal()
    if not componentsMgr then return make_error(mgrErr) end

    local ugcCommon, commonErr = GetUGCCommon()
    if not ugcCommon then return make_error(commonErr) end

    local selectType, scope, objTypeOrErr = NormalizeSelectType(args)
    if not selectType then return make_error(objTypeOrErr or scope) end

    local objType = objTypeOrErr
    if not objType and selectType[1] then objType = selectType[1] end

    local sourceType = ComponentSourceType.ScriptDev
    local assetTypeId = UgcAssetType.SCRIPT

    local uiid = args.uiid or args.uuid
    if not uiid or uiid == "" then
        uiid = ugcCommon:CreateTriggerScriptID()
    end
    if not uiid or uiid == "" then
        return make_error("failed to allocate component id")
    end

    local displayName = args.display_name or args.displayName or args.name
    if not displayName or displayName == "" then
        if componentsMgr.CreateDisplayName then
            local ok, value = pcall(function()
                return componentsMgr:CreateDisplayName(args.name, objType)
            end)
            if ok and value and value ~= "" then displayName = value end
        end
        if not displayName or displayName == "" then
            displayName = string.format("mcp_script_%d", os.time())
        end
    end

    local ok, err = pcall(function()
        componentsMgr:AddMapScriptInfo(uiid, sourceType, selectType, displayName)
    end)
    if not ok then return make_error(tostring(err)) end

    local defaultFileCreated = false
    local runEnv = ResolveScriptRunEnv(args)
    local info = componentsMgr.scriptInfo and componentsMgr.scriptInfo[uiid]
    if info and runEnv then info.runEnv = runEnv end

    ok, err = pcall(function()
        if args.code and args.code ~= "" and componentsMgr.SaveScript then
            componentsMgr:SaveScript(uiid, args.code, selectType, displayName)
        else
            componentsMgr:CreateScriptDefalutFile(uiid, selectType, displayName)
        end
    end)
    if not ok then return make_error(tostring(err)) end
    defaultFileCreated = args.code == nil or args.code == ""

    local openedEditor, openErr = OpenVisualCodeIfRequested(args, uiid, sourceType, objType)
    if args.open_editor == true and not openedEditor then
        local rolledBack, rollbackErr = RollbackComponentResource(componentsMgr, uiid, assetTypeId)
        if not rolledBack then
            return make_error((openErr or "failed to open VisualCode") .. "; rollback failed: " .. tostring(rollbackErr))
        end
        return make_error(openErr or "failed to open VisualCode")
    end

    local resource, source = ReloadResource(uiid)

    return make_success({
        component = {
            uiid = uiid,
            uuid = uiid,
            id = uiid,
            name = displayName,
            displayName = displayName,
            component_kind = "script",
            assetType = AssetTypeNameFor(assetTypeId),
            assetTypeId = assetTypeId,
            sourceType = sourceType,
            selectType = selectType,
            component_scope = scope,
            objType = objType,
            actorType = MakeActorType(objType),
            opened_editor = openedEditor == true,
            resource_source = source,
            resource = resource,
        },
        resource_found = resource ~= nil,
        default_file_created = defaultFileCreated,
        custom_code_saved = args.code ~= nil and args.code ~= "",
        run_env = runEnv and { runEnv = runEnv } or nil,
    })
end))

MiniWorldMCP.register('create_trigger_component', with_session(function(args)
    args = args or {}
    if args.open_editor ~= true then
        return make_error("create_trigger_component requires open_editor=true because trigger resources need a VisualCode project/content file", "INVALID_PARAMS")
    end

    EnsureGlobals()
    if not UgcAssetType or not ComponentSourceType then
        return make_error("component globals not available")
    end

    local componentsMgr, mgrErr = GetComponentsMgrLocal()
    if not componentsMgr then return make_error(mgrErr) end

    local ugcCommon, commonErr = GetUGCCommon()
    if not ugcCommon then return make_error(commonErr) end

    local selectType, scope, objTypeOrErr = NormalizeSelectType(args)
    if not selectType then return make_error(objTypeOrErr or scope) end

    local objType = objTypeOrErr
    if not objType and selectType[1] then objType = selectType[1] end

    local sourceType = ComponentSourceType.TriggerDev
    local assetTypeId = UgcAssetType.TRIGGER

    local uiid = args.uiid or args.uuid
    if not uiid or uiid == "" then
        uiid = ugcCommon:CreateTriggerActorID()
    end
    if not uiid or uiid == "" then
        return make_error("failed to allocate component id")
    end

    local displayName = args.display_name or args.displayName or args.name
    if not displayName or displayName == "" then
        if componentsMgr.CreateDisplayName then
            local ok, value = pcall(function()
                return componentsMgr:CreateDisplayName(args.name, objType)
            end)
            if ok and value and value ~= "" then displayName = value end
        end
        if not displayName or displayName == "" then
            displayName = string.format("mcp_trigger_%d", os.time())
        end
    end

    local ok, err = pcall(function()
        componentsMgr:AddMapScriptInfo(uiid, sourceType, selectType, displayName)
    end)
    if not ok then return make_error(tostring(err)) end

    local openedEditor, openErr = OpenVisualCodeIfRequested(args, uiid, sourceType, objType)
    if not openedEditor then
        local rolledBack, rollbackErr = RollbackComponentResource(componentsMgr, uiid, assetTypeId)
        if not rolledBack then
            return make_error((openErr or "failed to open VisualCode") .. "; rollback failed: " .. tostring(rollbackErr))
        end
        return make_error(openErr or "failed to open VisualCode")
    end

    local resource, source = ReloadResource(uiid)

    return make_success({
        component = {
            uiid = uiid,
            uuid = uiid,
            id = uiid,
            name = displayName,
            displayName = displayName,
            component_kind = "trigger",
            assetType = AssetTypeNameFor(assetTypeId),
            assetTypeId = assetTypeId,
            sourceType = sourceType,
            selectType = selectType,
            component_scope = scope,
            objType = objType,
            actorType = MakeActorType(objType),
            opened_editor = openedEditor == true,
            resource_source = source,
            resource = resource,
        },
        resource_found = resource ~= nil,
        requires_editor_save_for_visual_project = true,
    })
end))
