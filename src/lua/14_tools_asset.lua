-- 14_tools_asset.lua — asset/resource creation tools + helpers
-- Dependencies: 00_util (make_success, make_error, DeepCopy, Merge, SanitizeForJson),
--               02_session (Resolver, with_session, get_current_owid), 01_registry (MiniWorldMCP),
--               11_tools_prefab (FindResourceById)
-- Registers: create_config_asset, create_material_asset, create_effect_asset,
--            create_script_component, create_trigger_component, create_ui_project, create_ai_tree,
--            list_resources, wait_saved, delete_resource

 ---------------------------------------------------------------------------
-- Helpers: Asset/Resource creation support functions
---------------------------------------------------------------------------

local function EnsureGlobals()
    if not UgcAssetType then
        pcall(require, "luascript.ugc.resource.UGCResourceDef")
    end

    if not ComponentSourceType or not ObjType then
        pcall(require, "luascript.ugc.framework.base.ComponentDef")
    end

    if not EnvSetData then
        local mod = safe_require("miniui.module.ugc.gameBaseSetting.data.EnvSetData",
            "EnvSetData not available")
        EnvSetData = EnvSetData or mod
    end

    if not VisualCodeDef then
        pcall(require, "miniui.module.ugc.visualCode.common.VisualCodeDef")
    end
end

local function GetResourceDataMgrLocal()
    local mgr = UGCGetInst and UGCGetInst("ResourceDataMgr")
    if not mgr and GetInst then
        mgr = GetInst("ResourceDataMgr")
    end
    return mgr
end

local function GetResourceServerV3()
    local mgr = UGCGetInst and UGCGetInst("UGCResourceServerV3")
    if not mgr and UGCClassList and UGCClassList.UGCResourceServerV3 then
        mgr = UGCClassList.UGCResourceServerV3:GetInst()
    end
    if not mgr or not mgr.UploadDefaultAsset then
        return nil, "UGCResourceServerV3 not available"
    end
    return mgr
end

local function GetComponentsMgrLocal()
    local mgr = UGCGetInst and UGCGetInst("ComponentsMgr")
    if not mgr and GetInst then
        mgr = GetInst("ComponentsMgr")
    end
    if not mgr or not mgr.AddMapScriptInfo then
        return nil, "ComponentsMgr not available"
    end
    return mgr
end

local function GetUGCCommon()
    local common = GetInst and GetInst("UGCCommon")
    common = common or (UGCGetInst and UGCGetInst("UGCCommon"))
    if not common then return nil, "UGCCommon not available" end
    return common
end

local function GetCurMapLocal()
    local mapMgr = UGCGetInst and UGCGetInst("UGCMapResourceMgr")
    if not mapMgr or not mapMgr.GetCurMap then return nil end
    return mapMgr:GetCurMap()
end

local function GetVersion()
    local cfgMgr = GetInst and GetInst("SceneEditorConfigMgr")
    if cfgMgr and cfgMgr._version then return cfgMgr._version end
    if EnvSetData and EnvSetData.GetVersion then return EnvSetData:GetVersion() end
    return "2.0"
end

-- Pending creation tracking for async operations

local PendingCreations = {}

local function NewRequestId(kind)
    return string.format("mcp_%s_%d_%d", tostring(kind or "asset"), os.time(), math.random(100000, 999999))
end

local function BeginPending(kind, args, assetTypeId, assetTypeName)
    local requestId = NewRequestId(kind)
    PendingCreations[requestId] = {
        status = "pending",
        request_id = requestId,
        asset_kind = kind,
        assetType = assetTypeName,
        assetTypeId = assetTypeId,
        requested_name = args and args.name,
        folderIdx = args and args.folderIdx,
        create_time = os.time(),
    }
    return PendingCreations[requestId]
end

local function CompletePending(request, logicId, itemData)
    if not request then return end
    request.status = "completed"
    request.uuid = logicId
    request.id = logicId
    request.completed_time = os.time()
    if itemData then
        request.resource = {
            uuid = itemData.resourceID or itemData.id or itemData.resId or logicId,
            id = itemData.resourceID or itemData.id or itemData.resId or logicId,
            name = itemData.resourceName or itemData.name,
            assetTypeId = itemData.assetType,
            folderIdx = itemData.secondClassify or itemData.folderIdx,
            firstClassify = itemData.firstClassify,
            materialType = itemData.materialType,
        }
    end
end

local function FailPending(request, message)
    if not request then return end
    request.status = "failed"
    request.error = tostring(message or "unknown error")
    request.completed_time = os.time()
end

-- Asset type resolution

local function AssetTypeId(kind)
    EnsureGlobals()
    if not UgcAssetType then return nil, "UgcAssetType not available" end

    if kind == "skybox" then
        return UgcAssetType.ENVSET, "ENVSET", 150
    elseif kind == "filter" then
        return UgcAssetType.FILTERSET, "FILTERSET", 150
    elseif kind == "emitter" then
        return UgcAssetType.EMITTERSET or 22, "EMITTERSET", 109
    end

    return nil, "unknown asset_kind: " .. tostring(kind)
end

local function AsyncAssetType(kind)
    EnsureGlobals()
    if not UgcAssetType then return nil, "UgcAssetType not available" end

    if kind == "material" then
        return UgcAssetType.MATERIAL, "MATERIAL"
    elseif kind == "effect" then
        return UgcAssetType.EFFECT, "EFFECT"
    end

    return nil, "unknown async asset kind: " .. tostring(kind)
end

local function ResolveMaterialType(input)
    EnsureGlobals()
    if type(input) == "number" then return input end

    local materialType = UGCResourceDef and UGCResourceDef.MaterialType
    if not materialType then return nil, "UGCResourceDef.MaterialType not available" end

    input = input or "object"
    if materialType[input] then return materialType[input] end

    return nil, "unknown material_kind: " .. tostring(input)
end

-- Config asset data builders

local function BuildSkyboxData(args, version)
    if not EnvSetData or not EnvSetData.GetSkyTemplateDataByIdx then
        return nil, "TOOL_UNAVAILABLE: EnvSetData skybox templates are not available", "TOOL_UNAVAILABLE"
    end
    local templateIndex = args.template_index or 1
    local templateData = EnvSetData:GetSkyTemplateDataByIdx(templateIndex)
    if not templateData then return nil, "skybox template not found: " .. tostring(templateIndex) end

    local data = DeepCopy(templateData)
    data.colorId = 3
    data.Name = args.name or data.Name or "mcp_skybox_" .. tostring(os.time())
    data.copyID = templateIndex
    data.version = version
    return data
end

local function BuildFilterData(args, version)
    if not EnvSetData or not EnvSetData.GetPostProcessTemplateByIdx then
        return nil, "TOOL_UNAVAILABLE: EnvSetData filter templates are not available", "TOOL_UNAVAILABLE"
    end
    local templateIndex = args.template_index or 1
    local templateData = EnvSetData:GetPostProcessTemplateByIdx(templateIndex)
    if not templateData then return nil, "filter template not found: " .. tostring(templateIndex) end

    local data = DeepCopy(templateData)
    data.colorId = 3
    data.Name = args.name or data.Name or "mcp_filter_" .. tostring(os.time())
    data.copyID = templateIndex
    data.version = version
    return data
end

local function BuildEmitterData(args, version)
    local ok, EmitterEdit = pcall(require, "luascript.ugc.framework.mod.emmiter.EmitterEdit")
    if not ok or not EmitterEdit or not EmitterEdit.GetDefaultData then
        return nil, "EmitterEdit.GetDefaultData not available", "TOOL_UNAVAILABLE"
    end
    local data = EmitterEdit:GetDefaultData(version)
    data.colorId = 3
    data.Name = args.name or data.Name or "mcp_emitter_" .. tostring(os.time())
    data.name = data.Name
    data.version = version
    return data
end

local function BuildAssetData(kind, args)
    EnsureGlobals()
    local version = args.version or GetVersion()

    if kind == "skybox" then return BuildSkyboxData(args, version)
    elseif kind == "filter" then return BuildFilterData(args, version)
    elseif kind == "emitter" then return BuildEmitterData(args, version)
    end

    return nil, "unknown asset_kind: " .. tostring(kind)
end

-- Resource metadata helpers

local function ResourceIdFromData(data)
    if not data then return nil end
    return data.resourceID or data.id or data.resId or data.uuid
end

local function ResourceNameFromData(data)
    if not data then return nil end
    return data.resourceName or data.name or data.Name or data.id or data.resourceID
end

local function AssetTypeNameFor(assetType)
    EnsureGlobals()
    if not UgcAssetType then return tostring(assetType) end

    local map = {}
    local function add(enumName, displayName)
        local value = UgcAssetType[enumName]
        if value ~= nil then map[value] = displayName or enumName end
    end
    add("PREFAB"); add("ENVSET"); add("FILTERSET"); add("EFFECT")
    add("MATERIAL"); add("EMITTERSET"); add("SCRIPT"); add("TRIGGER")
    add("UITEPLATE"); add("UITEMPLATE"); add("AI")
    map[22] = map[22] or "EMITTERSET"

    return map[assetType] or tostring(assetType)
end

local function ToResourceMeta(data, source)
    if not data then return nil end
    local assetType = data.assetType or data.Type
    return {
        uuid = ResourceIdFromData(data),
        id = ResourceIdFromData(data),
        name = ResourceNameFromData(data),
        assetType = AssetTypeNameFor(assetType),
        assetTypeId = assetType,
        firstClassify = data.firstClassify,
        firstClassifyString = data.firstClassifyString,
        secondClassify = data.secondClassify or data.folderIdx,
        secondClassifyString = data.secondClassifyString,
        folderIdx = data.secondClassify or data.folderIdx,
        fileType = data.fileType,
        sourceId = data.sourceId,
        uniqueID = data.uniqueID,
        source = source,
    }
end

-- Alias: FindResourceByIdLocal → FindResourceById (unified in 11_tools_prefab)
local FindResourceByIdLocal = FindResourceById

local function ReloadResource(uuid)
    local dataMgr = GetResourceDataMgrLocal()
    if dataMgr and dataMgr.ReloadMapResData then
        pcall(function() dataMgr:ReloadMapResData({ uuid = uuid }) end)
    end
    local data, source = FindResourceByIdLocal(uuid)
    return ToResourceMeta(data, source), source
end

local function ApplyAsyncResourceOverrides(logicId, args)
    if not logicId or logicId == "" then return nil end
    args = args or {}

    local dataMgr = GetResourceDataMgrLocal()
    local mapMgr = UGCGetInst and UGCGetInst("UGCMapResourceMgr")
    local curMap = mapMgr and mapMgr.GetCurMap and mapMgr:GetCurMap()
    local itemData

    if curMap and curMap.GetResourceInfo then
        local resBase = curMap:GetResourceInfo(logicId)
        if resBase then
            if args.name and args.name ~= "" and resBase.SetName then
                pcall(function() resBase:SetName(args.name) end)
            end
            if args.folderIdx and resBase.SetFolderIdx then
                pcall(function() resBase:SetFolderIdx(args.folderIdx) end)
            end
            if curMap.DelaySave then
                pcall(function() curMap:DelaySave() end)
            end
        end
    end

    if dataMgr and dataMgr.GetResDataByuuid then
        itemData = dataMgr:GetResDataByuuid(logicId)
        if itemData then
            if args.name and args.name ~= "" then
                itemData.resourceName = args.name
                itemData.name = args.name
            end
            if args.folderIdx then
                itemData.secondClassify = args.folderIdx
                itemData.folderIdx = args.folderIdx
            end
            if dataMgr.UpdateResData then
                pcall(function() dataMgr:UpdateResData(itemData) end)
            end
        end
        if dataMgr.ReloadMapResData then
            pcall(function() dataMgr:ReloadMapResData({ uuid = logicId, name = args.name }) end)
            itemData = dataMgr:GetResDataByuuid(logicId) or itemData
        end
    end

    return itemData
end

-- Scope / component helpers for script/trigger creation

local function ScopeToObjType(scope, rawObjType)
    EnsureGlobals()
    if type(rawObjType) == "number" then return rawObjType, "custom" end
    if not ObjType then return nil, "ObjType not available" end

    scope = scope or "world"
    local map = {
        world = ObjType.World,
        entity = ObjType.Entity or ObjType.Actor,
        actor = ObjType.Entity or ObjType.Actor,
        object = ObjType.Entity or ObjType.Actor,
        mob = ObjType.Mob,
        monster = ObjType.Mob,
        player = ObjType.Player,
        block = ObjType.Block,
        item = ObjType.Item,
        ui = ObjType.UI,
        area = ObjType.Area,
        pos = ObjType.Pos,
        projectile = ObjType.Projectile,
        drop_item = ObjType.DropItem,
    }
    local objType = map[scope]
    if not objType then return nil, "unknown component_scope: " .. tostring(scope) end
    return objType, scope
end

local function NormalizeSelectType(args)
    local selectType = args.selectType or args.select_type
    if type(selectType) == "table" then
        local out = {}
        for i = 1, #selectType do
            local value = tonumber(selectType[i])
            if not value then return nil, nil, "selectType must be an array of numbers" end
            out[#out + 1] = value
        end
        return out, args.component_scope or args.scope or "custom"
    end

    local objType, scopeOrErr = ScopeToObjType(args.component_scope or args.scope, args.objType or args.obj_type)
    if not objType then return nil, nil, scopeOrErr end
    return { objType }, scopeOrErr, objType
end

local function ResolveScriptRunEnv(args)
    if type(args) ~= "table" then return nil, nil end
    EnsureGlobals()
    local rawRunEnv = args.run_env or args.runEnv
    if args.run_in_editor == true or rawRunEnv == "run_and_edit" or rawRunEnv == "RunAndEdit" then
        return ComponentRunEnv and ComponentRunEnv.RunAndEdit, "RunAndEdit"
    elseif rawRunEnv == "only_edit" or rawRunEnv == "OnlyEdit" then
        return ComponentRunEnv and ComponentRunEnv.OnlyEdit, "OnlyEdit"
    elseif rawRunEnv == "only_run" or rawRunEnv == "OnlyRun" then
        return ComponentRunEnv and ComponentRunEnv.OnlyRun, "OnlyRun"
    end
    return nil, nil
end

local function MakeActorType(objType)
    EnsureGlobals()
    if type(objType) ~= "number" or not VisualCodeDef or not VisualCodeDef.ActorToObjType then
        return nil
    end
    return objType + VisualCodeDef.ActorToObjType
end

--- Undo a partially created component when the editor cannot be opened.
--- Mirrors official RollbackComponentResource (componentassettools.lua:803-838):
--- ComponentsMgr first, then the map resource manager, then the current map.
---@param componentsMgr table|nil
---@param uiid string
---@param assetTypeId number
---@return boolean rolledBack
---@return string|nil err
local function RollbackComponentResource(componentsMgr, uiid, assetTypeId)
    local ok, err

    if componentsMgr and componentsMgr.RemoveComponent then
        ok, err = pcall(function()
            componentsMgr:RemoveComponent(uiid)
        end)
        if ok then return true, nil end
    end

    local mapMgr = UGCGetInst and UGCGetInst("UGCMapResourceMgr")
    if mapMgr and mapMgr.DeleteAsset then
        ok, err = pcall(function()
            mapMgr:DeleteAsset(uiid, assetTypeId)
        end)
        if ok then return true, nil end
    end

    local curMap = GetCurMapLocal()
    if curMap and curMap.RemoveResourceInfo then
        ok, err = pcall(function()
            curMap:RemoveResourceInfo({ uiid })
        end)
        if ok then return true, nil end
    end

    return false, err and tostring(err) or "no rollback API available"
end

local function OpenVisualCodeIfRequested(args, uiid, sourceType, objType)
    if args.open_editor ~= true then return false, nil end

    EnsureGlobals()
    if not VisualCodeDef or not VisualCodeDef.ActorToObjType then
        return false, "VisualCodeDef not available"
    end

    local visualCode = GetInst and GetInst("VisualCodeInterface")
    if not visualCode or not visualCode.OpenVisualCode then
        return false, "VisualCodeInterface not available"
    end

    local param = {
        fromId = args.fromId or args.from_id or 1,
        actorType = MakeActorType(objType),
        sourceType = sourceType,
        uiid = uiid,
        callback = function() ReloadResource(uiid) end,
    }
    if args.objId or args.obj_id then
        param.objId = args.objId or args.obj_id
    end

    local ok, err = pcall(function() visualCode:OpenVisualCode(param) end)
    if not ok then return false, tostring(err) end
    return true, nil
end

 ---------------------------------------------------------------------------
-- Tools: create_config_asset, create_material_asset, create_effect_asset
---------------------------------------------------------------------------

MiniWorldMCP.register('create_config_asset', with_session(function(args)
    args = args or {}

    local kind = args.asset_kind
    if not kind or kind == "" then
        return make_error("asset_kind required")
    end

    local assetTypeId, assetTypeName, defaultFolderIdx = AssetTypeId(kind)
    if not assetTypeId then
        return make_error(assetTypeName)
    end

    local data, buildErr, buildErrCode = BuildAssetData(kind, args)
    if not data then return make_error(buildErr, buildErrCode) end

    Merge(data, args.properties)

    if kind == "emitter" and data.Name and (type(args.properties) ~= "table" or args.properties.name == nil) then
        data.name = data.Name
    end

    local folderIdx = args.folderIdx or defaultFolderIdx
    local resourceDataMgr = GetResourceDataMgrLocal()
    if not resourceDataMgr or not resourceDataMgr.NewAssetFileData then
        return make_error("ResourceDataMgr not available")
    end

    local ok, itemData = pcall(function()
        return resourceDataMgr:NewAssetFileData(data, assetTypeId, folderIdx)
    end)
    if not ok then return make_error(tostring(itemData)) end
    if not itemData then return make_error("NewAssetFileData returned nil") end

    local id = itemData.resourceID or itemData.id or itemData.resId
    local reloaded = false

    if args.reload ~= false and id and resourceDataMgr.ReloadMapResData then
        local reloadOk = pcall(function()
            resourceDataMgr:ReloadMapResData({ uuid = id, name = itemData.resourceName or data.Name })
        end)
        reloaded = reloadOk == true
    end

    local result = {
        asset = {
            uuid = id,
            id = id,
            name = itemData.resourceName or itemData.name or data.Name,
            assetType = assetTypeName,
            assetTypeId = itemData.assetType or assetTypeId,
            folderIdx = itemData.secondClassify or itemData.folderIdx or folderIdx,
            firstClassify = itemData.firstClassify,
            editTypeStr = itemData.editTypeStr,
            reloaded = reloaded,
        },
    }

    if args.include_fileData == true then
        result.fileData = data
    end

    return make_success(result)
end))

MiniWorldMCP.register('create_material_asset', with_session(function(args)
    args = args or {}

    local assetTypeId, assetTypeName = AsyncAssetType("material")
    if not assetTypeId then return make_error(assetTypeName) end

    local materialType, materialErr = ResolveMaterialType(args.material_kind)
    if not materialType then return make_error(materialErr) end

    local server, serverErr = GetResourceServerV3()
    if not server then return make_error(serverErr) end

    local request = BeginPending("material", args, assetTypeId, assetTypeName)
    request.material_kind = args.material_kind or "object"
    request.materialType = materialType

    local ok, err = pcall(function()
        server:UploadDefaultAsset(assetTypeId, function(logicId)
            local itemData = ApplyAsyncResourceOverrides(logicId, args)
            CompletePending(request, logicId, itemData)
        end, materialType)
    end)

    if not ok then
        FailPending(request, err)
        return make_error(tostring(err))
    end

    return make_success({
        asset_kind = "material",
        pending = true,
        note = "Creation is asynchronous; call wait_saved with request_id.",
        request_id = request.request_id,
        assetType = assetTypeName,
        assetTypeId = assetTypeId,
        material_kind = request.material_kind,
        materialType = materialType,
    })
end))

MiniWorldMCP.register('create_effect_asset', with_session(function(args)
    args = args or {}

    local assetTypeId, assetTypeName = AsyncAssetType("effect")
    if not assetTypeId then return make_error(assetTypeName) end

    local server, serverErr = GetResourceServerV3()
    if not server then return make_error(serverErr) end

    local request = BeginPending("effect", args, assetTypeId, assetTypeName)

    local ok, err = pcall(function()
        server:UploadDefaultAsset(assetTypeId, function(logicId)
            local itemData = ApplyAsyncResourceOverrides(logicId, args)
            CompletePending(request, logicId, itemData)
        end)
    end)

    if not ok then
        FailPending(request, err)
        return make_error(tostring(err))
    end

    return make_success({
        asset_kind = "effect",
        pending = true,
        note = "Creation is asynchronous; call wait_saved with request_id.",
        request_id = request.request_id,
        assetType = assetTypeName,
        assetTypeId = assetTypeId,
    })
end))

 ---------------------------------------------------------------------------
-- Tools: create_script_component, create_trigger_component
---------------------------------------------------------------------------

MiniWorldMCP.register('create_script_component', with_session(function(args)
    args = args or {}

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
        return make_error("create_trigger_component requires open_editor=true because trigger resources need a VisualCode project/content file")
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

 ---------------------------------------------------------------------------
-- Tools: create_ui_project
---------------------------------------------------------------------------

local function GetUIModelManager()
    pcall(require, "miniui.module.ugc.uieditor.base.UIEditorDef")
    pcall(require, "miniui.module.ugc.uieditor.base.UIEditorModelManager")

    local mgr = GetInst and GetInst("UIEditorModelManager")
    if not mgr or not mgr.addEditorModel then
        return nil, "UIEditorModelManager not available"
    end

    if UIEditorDef and UIEditorDef.UIEDITOR_LIB_TYPE then
        local mapType = UIEditorDef.UIEDITOR_LIB_TYPE.MAP
        local hasMapLibrary = mgr.data and mgr.data.num and mgr.data.num[mapType] ~= nil

        if not hasMapLibrary then
            local owid = get_current_owid()
            local ok, loadErr = pcall(function()
                if mgr.LoadMapProject and owid then
                    mgr:LoadMapProject(owid)
                elseif mgr.initMapLibrary then
                    mgr:initMapLibrary()
                end
            end)
            if not ok then
                return nil, "UIEditorModelManager map library init failed: " .. tostring(loadErr)
            end
        end

        if not mgr.data or not mgr.data.num or mgr.data.num[mapType] == nil then
            return nil, "UIEditorModelManager map library not initialized"
        end
    end

    return mgr
end

MiniWorldMCP.register('create_ui_project', with_session(function(args)
    args = args or {}

    local modelMgr, mgrErr = GetUIModelManager()
    if not modelMgr then return make_error(mgrErr) end

    local ok, uiidOrErr = pcall(function()
        return modelMgr:addEditorModel()
    end)
    if not ok then return make_error(tostring(uiidOrErr)) end

    local uiid = uiidOrErr
    if not uiid or uiid == "" then
        return make_error("UIEditorModelManager:addEditorModel returned nil")
    end

    local editorModel = modelMgr:getEditorModel(uiid)

    if editorModel and args.name and args.name ~= "" and editorModel.setProjectName then
        pcall(function() editorModel:setProjectName(args.name) end)
    end

    -- Save the project
    if editorModel and editorModel.saveProject then
        pcall(function() editorModel:saveProject() end)
    elseif modelMgr.saveEditorProject then
        pcall(function() modelMgr:saveEditorProject() end)
    end

    -- Open editor if requested
    local openedEditor = false
    if args.open_editor == true then
        if g_developerUI and g_developerUI.showUiEditorNode then
            if UIEditorDef and UIEditorDef.SetResumeFlag then
                UIEditorDef:SetResumeFlag(false)
                UIEditorDef.last_open_id = uiid
            end
            g_developerUI:showUiEditorNode({ isNew = true, uiid = uiid })
            openedEditor = true

            if args.auto_add_trigger ~= false and UIEditorDef and UIEditorDef.autoAddTrigger then
                pcall(function() UIEditorDef:autoAddTrigger(uiid) end)
            end
        end
    end

    local resource, source = ReloadResource(uiid)

    -- Close after create if not opening editor
    local closedAfterCreate = false
    if args.close_after_create == true or args.open_editor ~= true then
        if modelMgr.closeEditorProject then
            local closeOk = pcall(function() modelMgr:closeEditorProject() end)
            closedAfterCreate = closeOk
        end
    end

    return make_success({
        ui_project = {
            assetType = "PREFAB",
            uiid = uiid,
            uuid = uiid,
            id = uiid,
            name = editorModel and editorModel.getName and editorModel:getName() or args.name,
            folderIdx = args.folderIdx or 150,
            opened_editor = openedEditor,
            closed_after_create = closedAfterCreate,
            resource = resource,
            resource_source = source,
        },
        resource_found = resource ~= nil,
    })
end))

 ---------------------------------------------------------------------------
-- Tools: create_ai_tree
---------------------------------------------------------------------------

local function CurrentMapAILibDir()
    local owid = get_current_owid()
    if not owid or owid == 0 then return nil end
    return "data/w" .. tostring(owid) .. "/CustomAI"
end

MiniWorldMCP.register('create_ai_tree', with_session(function(args)
    args = args or {}

    EnsureGlobals()

    pcall(require, "miniui.module.ugc.aieditor.common.AIEditorInterface")
    pcall(require, "miniui.module.ugc.aieditor.view.AIEditorUIHelper")
    pcall(require, "miniui.module.ugc.aieditor.project.AIProjectManager")

    local interface = GetInst and GetInst("AIEditorInterface")
    local helper = GetInst and GetInst("AIEditorUIHelper")
    local projectMgr = GetInst and GetInst("AIProjectManager")

    if not projectMgr or not projectMgr.CreateProject then
        return make_error("AIProjectManager not available")
    end

    -- Ensure AI world / libdir
    local libdir = args.libdir
    local uin = AccountManager and AccountManager.getUin and AccountManager:getUin()

    if interface and interface.EnterWorld then
        pcall(function() interface:EnterWorld(uin, libdir) end)
    elseif projectMgr.LogOn and uin and projectMgr.uin ~= uin then
        pcall(function() projectMgr:LogOn(uin) end)
    end

    if (not libdir or libdir == "") and interface and interface.GetEnterLib then
        libdir = interface:GetEnterLib()
    end
    if not libdir or libdir == "" then
        libdir = CurrentMapAILibDir()
    end
    if not libdir or libdir == "" then
        return make_error("AI libdir not available")
    end

    if projectMgr.PlugLib then
        pcall(function() projectMgr:PlugLib(libdir) end)
    end

    local ok, projectOrErr = pcall(function()
        return projectMgr:CreateProject(libdir, true)
    end)
    if not ok then return make_error(tostring(projectOrErr)) end

    local project = projectOrErr
    if not project or not project.GetUUID then
        return make_error("AIProjectManager:CreateProject returned nil")
    end

    local uuid = project:GetUUID()

    if args.name and args.name ~= "" then
        if projectMgr.SetProjectName then
            pcall(function() projectMgr:SetProjectName(libdir, uuid, args.name) end)
        elseif project.SetName then
            pcall(function()
                project:SetName(args.name)
                projectMgr:SaveProject(project)
            end)
        end
    end

    local openedEditor = false
    if args.open_editor == true then
        if interface and interface.EnterWorldAiTree then
            local openOk, openErr = pcall(function()
                interface:EnterWorldAiTree({ uuid = uuid, fromId = args.fromId or 1 })
            end)
            if not openOk then return make_error(tostring(openErr)) end
            openedEditor = true
        elseif helper and helper.ChooseProject then
            pcall(function() helper:ChooseProject(uuid) end)
            openedEditor = true
        else
            return make_error("AI editor open entry not available")
        end
    end

    -- Reload AI resource
    local dataMgr = GetResourceDataMgrLocal()
    if dataMgr and dataMgr.LoadAiTreeData then
        pcall(function() dataMgr:LoadAiTreeData() end)
    end
    local resource, source = FindResourceByIdLocal(uuid)

    -- Official shape (editorprojectassettools.lua:1854-1901): expose the tree
    -- revision the AI editing tools expect and the follow-up tool names.
    local revision
    local adapterOk, adapter = pcall(require, "luascript.ugc.mcp.tools.AITreeEditingAdapter")
    if adapterOk and adapter and adapter.new then
        local revisionOk, revisionValue = pcall(function()
            return adapter.new({
                project = project,
                catalog = { nodes = {} },
            }):GetRevision()
        end)
        if revisionOk then revision = revisionValue end
    end

    local nextActions = {
        "init_ai_session",
        "list_ai_node_types",
        "get_ai_tree",
    }

    return make_success({
        tree_uuid = uuid,
        revision = revision,
        next_actions = nextActions,
        ai_tree = {
            assetType = "AI",
            uuid = uuid,
            tree_uuid = uuid,
            id = uuid,
            revision = revision,
            name = project.GetName and project:GetName() or args.name,
            libdir = libdir,
            projectDir = project.GetProjectDir and project:GetProjectDir() or nil,
            assetTypeId = UgcAssetType and UgcAssetType.AI or 100,
            opened_editor = openedEditor,
            resource = ToResourceMeta(resource, source),
            resource_source = source,
            next_actions = nextActions,
        },
        resource_found = resource ~= nil,
    })
end))

 ---------------------------------------------------------------------------
-- Tools: list_resources, wait_saved, delete_resource
---------------------------------------------------------------------------

local function ResolveAssetKindFilter(kind, rawAssetType)
    EnsureGlobals()
    if rawAssetType then return rawAssetType end
    if not kind or kind == "" or kind == "all" then return nil end
    if not UgcAssetType then return nil end

    local map = {
        prefab = UgcAssetType.PREFAB,
        skybox = UgcAssetType.ENVSET,
        envset = UgcAssetType.ENVSET,
        filter = UgcAssetType.FILTERSET,
        filterset = UgcAssetType.FILTERSET,
        emitter = UgcAssetType.EMITTERSET or 22,
        material = UgcAssetType.MATERIAL,
        effect = UgcAssetType.EFFECT,
        script = UgcAssetType.SCRIPT,
        trigger = UgcAssetType.TRIGGER,
        ui = UgcAssetType.UITEPLATE or UgcAssetType.UITEMPLATE,
        ui_template = UgcAssetType.UITEPLATE or UgcAssetType.UITEMPLATE,
        ai = UgcAssetType.AI,
    }
    return map[kind]
end

local function MatchesResourceFilter(data, args)
    args = args or {}

    local assetType = ResolveAssetKindFilter(args.asset_kind, args.assetType)
    if assetType and (data.assetType or data.Type) ~= assetType then
        return false
    end

    if args.firstClassify and data.firstClassify ~= args.firstClassify then
        return false
    end

    local folderIdx = data.secondClassify or data.folderIdx
    if args.folderIdx and folderIdx ~= args.folderIdx then
        return false
    end

    if args.owner_only == true and data.isOwner == false then
        return false
    end

    local name = tostring(ResourceNameFromData(data) or "")

    if args.name and name ~= args.name then return false end
    if args.name_prefix and string.sub(name, 1, #args.name_prefix) ~= args.name_prefix then return false end
    if args.name_contains and not string.find(name, args.name_contains, 1, true) then return false end

    return true
end

MiniWorldMCP.register('list_resources', with_session(function(args)
    args = args or {}

    -- Folded get_resource_info: a uuid selects one resource.
    if args.uuid and args.uuid ~= "" then
        local data, source = FindResourceByIdLocal(args.uuid)
        if not data then
            return make_success({ found = false, uuid = args.uuid })
        end
        local out = {
            found = true,
            uuid = args.uuid,
            source = source,
            resource = ToResourceMeta(data),
        }
        if args.include_fileData == true then
            out.fileData = data.fileData
        end
        return make_success(out)
    end

    local dataMgr = GetResourceDataMgrLocal()
    if not dataMgr then
        return make_error("ResourceDataMgr not available")
    end

    local dedupe = args.dedupe ~= false
    local list = {}
    local seen = {}

    for uuid, data in pairs(dataMgr.datas or {}) do
        if type(data) == "table" and MatchesResourceFilter(data, args) then
            local meta = ToResourceMeta(data, "ResourceDataMgr")
            local id = meta and meta.uuid
            if id and dedupe then seen[id] = true end
            list[#list + 1] = meta
        end
    end

    -- Also check UGCMapResource
    local curMap = GetCurMapLocal()
    local resPoint = curMap and curMap.GetMapResPoint and curMap:GetMapResPoint()
    if resPoint and UgcAssetType then
        for _, at in pairs(UgcAssetType) do
            if type(at) == "number" and at ~= UgcAssetType.UNKOWN then
                local count = resPoint:GetResCount(at)
                for i = 0, count - 1 do
                    local resBase = resPoint:GetResBase(at, i)
                    if resBase then
                        if curMap.ResToAssetType then
                            resBase = curMap:ResToAssetType(resBase)
                        end
                        local data
                        if curMap.ConverResBaseToInfo then
                            data = curMap:ConverResBaseToInfo(resBase)
                        end
                        if type(data) == "table" and MatchesResourceFilter(data, args) then
                            local meta = ToResourceMeta(data, "UGCMapResource")
                            local id = meta and meta.uuid
                            if id == nil or not dedupe or not seen[id] then
                                if id and dedupe then seen[id] = true end
                                list[#list + 1] = meta
                            end
                        end
                    end
                end
            end
        end
    end

    table.sort(list, function(a, b)
        return tostring(a.name or a.uuid or "") < tostring(b.name or b.uuid or "")
    end)

    local total = #list
    local limit = tonumber(args.limit) or 100
    if limit < 1 then limit = 1 end
    if limit > 500 then limit = 500 end
    local offset = tonumber(args.offset) or 0
    if offset < 0 then offset = 0 end

    local out = {}
    for i = offset + 1, math.min(offset + limit, #list) do
        out[#out + 1] = list[i]
    end

    return make_success({
        resources = out,
        total = total,
        returned = #out,
        offset = offset,
        deduped = dedupe,
    })
end))

MiniWorldMCP.register('wait_saved', with_session(function(args)
    args = args or {}

    -- Check by request_id (async creation tracking)
    if args.request_id and args.request_id ~= "" then
        local creation = PendingCreations[args.request_id]
        if not creation then
            return make_success({
                found_request = false,
                ready = false,
                request_id = args.request_id,
            })
        end

        local out = {
            ready = creation.status == "completed",
            failed = creation.status == "failed",
            request = creation,
        }

        if creation.uuid then
            local data = FindResourceByIdLocal(creation.uuid)
            out.resource = ToResourceMeta(data) or creation.resource
        end

        return make_success(out)
    end

    -- Check by uuid
    if args.uuid and args.uuid ~= "" then
        local data, source = FindResourceByIdLocal(args.uuid)
        return make_success({
            ready = data ~= nil,
            found = data ~= nil,
            source = source,
            resource = ToResourceMeta(data),
        })
    end

    -- Search by filters
    local dataMgr = GetResourceDataMgrLocal()
    if not dataMgr then
        return make_error("ResourceDataMgr not available")
    end

    local list = {}
    local seen = {}
    for uuid, data in pairs(dataMgr.datas or {}) do
        if type(data) == "table" and MatchesResourceFilter(data, args) then
            local meta = ToResourceMeta(data, "ResourceDataMgr")
            if args.dedupe ~= false then
                local key = meta and meta.uuid
                if key == nil or not seen[key] then
                    if key then seen[key] = true end
                    list[#list + 1] = meta
                end
            else
                list[#list + 1] = meta
            end
        end
    end

    local limit = args.limit or 20
    if limit > 100 then limit = 100 end

    local out = {}
    for i = 1, math.min(limit, #list) do
        out[i] = list[i]
    end

    return make_success({
        ready = #list > 0,
        resources = out,
        total = #list,
        returned = #out,
    })
end))

MiniWorldMCP.register('delete_resource', with_session(function(args)
    if not args or args.confirm ~= true then
        return make_error("delete_resource requires confirm=true", "CONFIRM_REQUIRED")
    end

    if not args.uuid or args.uuid == "" then
        return make_error("uuid required")
    end

    EnsureGlobals()

    local data, source = FindResourceByIdLocal(args.uuid)
    if not data then
        return make_error("resource not found: " .. tostring(args.uuid))
    end

    local meta = ToResourceMeta(data, source)

    if UgcAssetType and meta.assetTypeId == UgcAssetType.PREFAB and args.allow_prefab ~= true then
        return make_error("PREFAB resources should be deleted with delete_prefab")
    end

    if args.safe_name_prefix and args.safe_name_prefix ~= "" then
        local name = tostring(meta.name or "")
        if string.sub(name, 1, #args.safe_name_prefix) ~= args.safe_name_prefix then
            return make_error("resource name does not match safe_name_prefix: " .. tostring(args.safe_name_prefix))
        end
    end

    local mapMgr, mapErr = safe_instance("UGCMapResourceMgr", "UGCMapResourceMgr not available")
    if not mapMgr or not mapMgr.DeleteAsset then
        return tool_unavailable(mapErr or "UGCMapResourceMgr.DeleteAsset not available")
    end

    local ok, err = pcall(function()
        mapMgr:DeleteAsset(args.uuid, meta.assetTypeId)
    end)
    if not ok then return make_error(tostring(err)) end

    local dataMgr = GetResourceDataMgrLocal()
    if dataMgr and dataMgr.DeleteResourceData and data.uniqueID then
        pcall(function()
            dataMgr:DeleteResourceData({ data }, data.libraryId)
        end)
    end

    return make_success({
        deleted = true,
        resource = meta,
    })
end))
