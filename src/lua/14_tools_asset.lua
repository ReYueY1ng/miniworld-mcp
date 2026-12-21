-- 14_tools_asset.lua — config/material/effect asset creation + shared helpers
-- Dependencies: 00_util (make_success, make_error, DeepCopy, Merge, SanitizeForJson),
--               02_session (Resolver, with_session, get_current_owid), 01_registry (MiniWorldMCP),
--               11_tools_prefab (FindResourceById)
-- Registers: create_config_asset, create_material_asset, create_effect_asset
-- Exports via M: shared helpers consumed by the sibling 14_tools_* modules

 ---------------------------------------------------------------------------
-- Helpers: Asset/Resource creation support functions
---------------------------------------------------------------------------

local MiniWorldMCP = M.MiniWorldMCP
local make_success = M.make_success
local make_error = M.make_error
local DeepCopy = M.DeepCopy
local Merge = M.Merge
local safe_require = M.safe_require
local with_session = M.with_session
local FindResourceById = M.FindResourceById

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
        return nil, "EnvSetData skybox templates are not available", "TOOL_UNAVAILABLE"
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
        return nil, "EnvSetData filter templates are not available", "TOOL_UNAVAILABLE"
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
    -- pcall returns true on success; when the module itself is a boolean or
    -- another non-table value, checking only `not EmitterEdit` crashes on the
    -- field access below.
    if not ok or type(EmitterEdit) ~= "table"
        or type(EmitterEdit.GetDefaultData) ~= "function" then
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

local function LogicUuidFromData(data)
    if not data then return nil end
    local value = data.uuid
    if type(value) == "table" then value = value.uuid end
    if type(value) == "string" and value ~= "" then return value end
    return nil
end

local function CfgIdFromData(data)
    if not data then return nil end
    local raw = data.resourceID or data.id or data.resId
    if type(raw) == "number" then return raw end
    if type(raw) == "string" and raw:match("^%d+$") then return tonumber(raw) end
    return data.cfgId
end

local function ResourceIdFromData(data)
    if not data then return nil end
    local logic = LogicUuidFromData(data)
    local raw = data.resourceID or data.id or data.resId or data.uuid
    if logic and raw ~= nil and tostring(logic) ~= tostring(raw) then
        return logic
    end
    return logic or raw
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
    local primary = ResourceIdFromData(data)
    local aliases = {}
    local function addAlias(value)
        if value == nil or value == "" then return end
        local text = tostring(value)
        for i = 1, #aliases do
            if tostring(aliases[i]) == text then return end
        end
        aliases[#aliases + 1] = value
    end
    addAlias(primary)
    addAlias(LogicUuidFromData(data))
    addAlias(data.resourceID)
    addAlias(data.id)
    addAlias(data.resId)
    if type(data.uuid) == "table" then addAlias(data.uuid.uuid) else addAlias(data.uuid) end

    return {
        uuid = primary,
        id = primary,
        resourceID = data.resourceID or data.id or data.resId,
        cfgId = CfgIdFromData(data),
        aliasIds = aliases,
        name = ResourceNameFromData(data),
        assetType = AssetTypeNameFor(assetType),
        assetTypeId = assetType,
        resType = data.resType,
        firstClassify = data.firstClassify,
        firstClassifyString = data.firstClassifyString,
        secondClassify = data.secondClassify or data.folderIdx,
        secondClassifyString = data.secondClassifyString,
        folderIdx = data.secondClassify or data.folderIdx,
        fileName = data.fileName,
        fileType = data.fileType,
        firstClassId = data.firstClassId,
        materialType = data.materialType,
        prefabType = data.prefabType or data.pType,
        editTypeStr = data.editTypeStr,
        colorId = data.colorId,
        isOwner = data.isOwner,
        canEditor = data.canEditor,
        noDelete = data.noDelete,
        resourceStatus = data.resourceStatus or data.Status,
        serverId = data.serverId,
        uploadVersion = data.uploadVersion,
        resourceIcon = data.resourceIcon,
        urlIcon = data.urlIcon,
        sourceId = data.sourceId,
        uniqueID = data.uniqueID,
        source = source,
    }
end

local function IsUiResource(data)
    if type(data) ~= "table" then return false end
    local firstClassify = data.firstClassify
    local assetType = data.assetType or data.Type
    local prefabType = data.prefabType or data.pType
    if SceneEditorResourceDef and SceneEditorResourceDef.firstClassType
        and firstClassify == SceneEditorResourceDef.firstClassType.UI then
        return true
    end
    if firstClassify == 5 then return true end
    if Mod_UI ~= nil and prefabType == Mod_UI then return true end
    if UgcAssetType then
        if UgcAssetType.UITEPLATE and assetType == UgcAssetType.UITEPLATE then return true end
        if UgcAssetType.UITEMPLATE and assetType == UgcAssetType.UITEMPLATE then return true end
    end
    return false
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
        return make_error("asset_kind required", "INVALID_PARAMS")
    end

    local assetTypeId, assetTypeName, defaultFolderIdx = AssetTypeId(kind)
    if not assetTypeId then
        return make_error(assetTypeName, "INVALID_PARAMS")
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
    if not materialType then return make_error(materialErr, "INVALID_PARAMS") end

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

-- Shared helpers consumed by the sibling asset modules in build order.
M.EnsureGlobals = EnsureGlobals
M.GetResourceDataMgrLocal = GetResourceDataMgrLocal
M.GetComponentsMgrLocal = GetComponentsMgrLocal
M.GetUGCCommon = GetUGCCommon
M.GetCurMapLocal = GetCurMapLocal
M.AssetTypeNameFor = AssetTypeNameFor
M.ToResourceMeta = ToResourceMeta
M.IsUiResource = IsUiResource
M.LogicUuidFromData = LogicUuidFromData
M.CfgIdFromData = CfgIdFromData
M.FindResourceByIdLocal = FindResourceByIdLocal
M.ReloadResource = ReloadResource
M.NormalizeSelectType = NormalizeSelectType
M.ResolveScriptRunEnv = ResolveScriptRunEnv
M.MakeActorType = MakeActorType
M.RollbackComponentResource = RollbackComponentResource
M.OpenVisualCodeIfRequested = OpenVisualCodeIfRequested
M.PendingCreations = PendingCreations
M.ResourceNameFromData = ResourceNameFromData
