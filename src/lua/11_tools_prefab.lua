-- 11_tools_prefab.lua — prefab CRUD + refer operations
-- Dependencies: 00_util (make_success, make_error), 02_session (Resolver, with_session, get_current_owid), 01_registry (MiniWorldMCP)
-- Registers: list_prefabs, create_prefab, save_prefab, delete_prefab, get_prefab_tree, get_prefab_dependencies,
--            add_prefab_refer, remove_prefab_refer, get_prefab_refer, find_prefab_refers

 ---------------------------------------------------------------------------
-- Helpers: Prefab CRUD support functions
---------------------------------------------------------------------------

local MiniWorldMCP = M.MiniWorldMCP
local make_success = M.make_success
local make_error = M.make_error
local error_code_for = M.error_code_for
local safe_instance = M.safe_instance
local safe_require = M.safe_require
local tool_unavailable = M.tool_unavailable
local with_session = M.with_session
local Resolver = M.Resolver
local JsonArray = M.JsonArray

local function GetProjectMgr()
    local mgr = GetInst("SceneProjectMgr")
    if not mgr then
        return nil, "SceneProjectMgr not available"
    end
    return mgr
end

local function ReloadPrefabLib(mgr, libdir, owid)
    if not mgr or not libdir then return 0 end
    if type(M.EnsureGlobals) == "function" then pcall(M.EnsureGlobals) end
    mgr.LibDB = mgr.LibDB or {}
    local bucket = mgr.LibDB[libdir]
    if type(bucket) == "table" and next(bucket) ~= nil then
        local count = 0
        for _ in pairs(bucket) do count = count + 1 end
        return count
    end

    local fileMgr = safe_instance("SceneTreeFileMgr", "SceneTreeFileMgr not available")
    if not fileMgr or type(fileMgr.GetResListByType) ~= "function" then return 0 end
    local assetType = UgcAssetType and UgcAssetType.PREFAB or 1
    local ok, resList = pcall(function() return fileMgr:GetResListByType(assetType) end)
    if not ok or type(resList) ~= "table" then return 0 end

    local projectMgr = safe_instance("SceneProjectMgr", "SceneProjectMgr not available")
    local canParse = type(fileMgr.UnSerializeFileToTable) == "function"
        and projectMgr ~= nil and type(projectMgr.UnSerializeObject) == "function"

    bucket = {}
    mgr.LibDB[libdir] = bucket
    local loaded = 0
    for i = 1, #resList do
        local entry = resList[i]
        local id = type(entry) == "table"
            and (entry.id or entry.resourceID or entry.uuid or entry.resId) or entry
        if id ~= nil and id ~= "" then
            local prefab
            -- Client ScenePrefabMgr lacks the editor's UnSerializeObject/SetLibDir
            -- helpers after a fresh start, so LoadPrefab/AddPrefab fail there.
            -- Parse the file and build the runtime object with SceneProjectMgr,
            -- then register it in LibDB directly.
            if canParse then
                local okRaw, raw = pcall(function()
                    return fileMgr:UnSerializeFileToTable(id, assetType)
                end)
                if okRaw and type(raw) == "table" then
                    local okObj, obj = pcall(function()
                        return projectMgr:UnSerializeObject(raw)
                    end)
                    if okObj and type(obj) == "table" and obj.uuid ~= nil then
                        prefab = obj
                    elseif raw.uuid ~= nil then
                        prefab = raw
                    end
                end
            end
            if prefab == nil and type(mgr.LoadPrefab) == "function" then
                local okLoad, value = pcall(function() return mgr:LoadPrefab(id) end)
                if okLoad then prefab = value end
            end
            if prefab ~= nil and prefab.uuid ~= nil then
                if canParse then
                    bucket[prefab.uuid] = prefab
                    loaded = loaded + 1
                elseif type(mgr.AddPrefab) == "function" then
                    local okAdd, result = pcall(function() return mgr:AddPrefab(libdir, prefab) end)
                    if okAdd and result ~= false then loaded = loaded + 1 end
                else
                    bucket[prefab.uuid] = prefab
                    loaded = loaded + 1
                end
                if type(mgr.OnPrefabLoaded) == "function" then
                    pcall(function() mgr:OnPrefabLoaded(prefab) end)
                end
            end
        end
    end
    local _ = owid
    return loaded
end

M.ReloadPrefabLib = ReloadPrefabLib

local function ResolveClassType(input)
    if input == nil then
        return ObjType and ObjType.Entity
    end
    if type(input) == "number" then
        return input
    end
    if type(input) == "string" and ObjType then
        local v = ObjType[input]
        if v then return v end
    end
    return ObjType and ObjType.Entity
end

local function ResolveModType(input)
    if input == nil then return nil end
    if type(input) == "number" then return input end
    if type(input) ~= "string" then return nil end

    local normalized = string.lower(input)
    local map = {
        block = Mod_Block,
        item = Mod_Item,
        monster = Mod_Monster,
        mob = Mod_Monster,
        status = Mod_Status,
        buff = Mod_Status,
        actor = Mod_Actor,
        object = Mod_Actor,
    }
    local mapped = map[normalized]
    if mapped then return mapped end

    local globalName = input
    if not string.find(globalName, "^Mod_") then
        globalName = "Mod_" .. input
    end
    local value = _G and _G[globalName]
    if type(value) == "number" then return value end
    return nil
end

local function ApplyPrefabName(prefab, name)
    if not prefab or not name or name == "" then return end
    prefab.name = name
    local root = prefab.GetRoot and prefab:GetRoot()
    if root then
        if root.SetName then
            pcall(function() root:SetName(name) end)
        else
            root.name = name
        end
        local blockedit = root.GetComponentByName and root:GetComponentByName("BlockEdit")
        if blockedit and blockedit.SetPropertyByName then
            pcall(function() blockedit:SetPropertyByName("name", name) end)
            pcall(function() blockedit:SetPropertyByName("placeDir", 3) end)
        end
    end
end

--- Unified FindResourceById (merged from FindResourceById + FindResourceByIdLocal).
--- Returns (data, source) or (nil, nil).
---@param uuid string
---@return table|nil data
---@return string|nil source
local function DataMatchesResourceId(data, uuid)
    if type(data) ~= "table" or uuid == nil then return false end
    local target = tostring(uuid)
    if target == "" then return false end
    local candidates = {
        data.resourceID, data.id, data.resId, data.uniqueID,
    }
    if type(data.uuid) == "table" then
        candidates[#candidates + 1] = data.uuid.uuid
    else
        candidates[#candidates + 1] = data.uuid
    end
    for _, candidate in pairs(candidates) do
        if candidate ~= nil and tostring(candidate) == target then
            return true
        end
    end
    return false
end

local function FindAllResourceRows(uuid)
    local rows = {}
    local seen = {}
    local dataMgr = UGCGetInst and UGCGetInst("ResourceDataMgr")
    if not dataMgr and GetInst then
        dataMgr = GetInst("ResourceDataMgr")
    end
    if not dataMgr then return rows end

    local function add(data)
        if type(data) == "table" and not seen[data] then
            seen[data] = true
            rows[#rows + 1] = data
        end
    end

    if dataMgr.GetResDataByuuid then
        local ok, direct = pcall(function() return dataMgr:GetResDataByuuid(uuid) end)
        if ok and direct then add(direct) end
    end
    for _, data in pairs(dataMgr.datas or {}) do
        if DataMatchesResourceId(data, uuid) then add(data) end
    end
    return rows
end

local function FindResourceById(uuid)
    local rows = FindAllResourceRows(uuid)
    local data
    for _, row in ipairs(rows) do
        if not data or ((data.assetType or data.Type) == nil and (row.assetType or row.Type) ~= nil) then
            data = row
        end
    end
    if data then return data, "ResourceDataMgr" end

    local mapMgr = UGCGetInst and UGCGetInst("UGCMapResourceMgr")
    local curMap = mapMgr and mapMgr.GetCurMap and mapMgr:GetCurMap()
    if curMap and curMap.GetResourceBaseInfo then
        local found = curMap:GetResourceBaseInfo(uuid)
        if found then
            found.resourceID = found.resourceID or found.id
            found.resourceName = found.resourceName or found.name
            return found, "UGCMapResource"
        end
    end

    return nil, nil
end

local function PrefabSaveStatus(mgr, libdir, uuid)
    local prefab
    if mgr and libdir and uuid then
        prefab = mgr:GetPrefabByUUID(libdir, uuid)
    end
    local resourceData, resourceSource = FindResourceById(uuid)
    local cfgId
    if ModPackEditorMgr and ModPackEditorMgr.GetInstancePtr then
        local editorMgr = ModPackEditorMgr:GetInstancePtr()
        if editorMgr and editorMgr.GetAllocatedId then
            local ok, value = pcall(function()
                return editorMgr:GetAllocatedId(uuid)
            end)
            if ok then cfgId = tonumber(value) or 0 end
        end
    end
    return {
        uuid = uuid,
        memory_ready = prefab ~= nil,
        resource_data_ready = resourceData ~= nil,
        resource_source = resourceSource,
        mod_def_ready = cfgId ~= nil and cfgId > 0,
        cfgId = cfgId,
        ready = prefab ~= nil and resourceData ~= nil,
        prefab = prefab and Resolver.PrefabMeta(prefab) or nil,
        resource = resourceData and {
            uuid = resourceData.resourceID or resourceData.id or resourceData.resId or resourceData.uuid,
            name = resourceData.resourceName or resourceData.name or resourceData.Name,
            assetType = resourceData.assetType or resourceData.Type,
            prefabType = resourceData.prefabType or resourceData.pType,
            folderIdx = resourceData.secondClassify or resourceData.folderIdx,
            firstClassId = resourceData.firstClassId,
        } or nil,
    }
end

local function ShouldRegisterModDef(prefab)
    if not prefab or not ObjType or not prefab.classType then return false end
    if prefab.classType == ObjType.Player or prefab.classType == ObjType.Entity
        or prefab.classType == ObjType.Projectile then
        return false
    end
    return ObjType2ModType and ObjType2ModType[prefab.classType] ~= nil
end

local function RegisterResourceBackpackCallback(prefab, prefabType)
    if not prefab or not prefab.uuid then return nil end
    local resourceUIHelp = GetInst and GetInst("ResourceUIHelp") or nil
    if not resourceUIHelp or not resourceUIHelp.SetNewPrefabCallBack then
        return "ResourceUIHelp not available"
    end
    local logicId = prefab.uuid
    local previousCallback
    if resourceUIHelp.GetNewPrefabCallBack then
        previousCallback = resourceUIHelp:GetNewPrefabCallBack(logicId)
    end
    resourceUIHelp:SetNewPrefabCallBack(logicId, function()
        if previousCallback then
            local prevOk, prevErr = pcall(previousCallback)
            if not prevOk and MiniLog then
                MiniLog("[MCP] previous prefab callback failed", logicId, tostring(prevErr))
            end
        end
        local ok, err = pcall(function()
            local sceneProjectMgr = GetInst and GetInst("SceneProjectMgr")
            local project = sceneProjectMgr and sceneProjectMgr.FindProject
                and sceneProjectMgr:FindProject(logicId) or prefab
            local modType = prefabType
            if project and project.classType and ObjType2ModType then
                modType = ObjType2ModType[project.classType]
            end
            local cfgId = 0
            if project and ShouldRegisterModDef(project) and ModPackEditorMgr
                and ModPackEditorMgr.GetInstancePtr and modType then
                local editorMgr = ModPackEditorMgr:GetInstancePtr()
                if editorMgr then
                    if editorMgr.GetAllocatedId then
                        local allocatedId = editorMgr:GetAllocatedId(logicId)
                        cfgId = tonumber(allocatedId) or 0
                    end
                    if (not cfgId or cfgId <= 0) and editorMgr.AddModDefByResId then
                        local newCfgId = editorMgr:AddModDefByResId(modType, logicId)
                        cfgId = tonumber(newCfgId) or 0
                    end
                    if cfgId <= 0 and project.AddModDef then
                        local fallbackCfgId = project:AddModDef()
                        cfgId = tonumber(fallbackCfgId) or 0
                        if cfgId > 0 and MiniLog then
                            MiniLog("[MCP] register prefab mod def fallback", logicId,
                                tostring(modType), tostring(cfgId))
                        end
                    end
                    if cfgId > 0 and editorMgr.SaveWorldIds then
                        local ugcMgr = UGCGetInst and UGCGetInst("UGCMgr")
                        local owid = ugcMgr and ugcMgr.GetCurOwid and ugcMgr:GetCurOwid()
                        if owid then
                            pcall(function() editorMgr:SaveWorldIds(owid) end)
                        end
                    end
                    if cfgId <= 0 and MiniLog then
                        MiniLog("[MCP] register prefab mod def failed", logicId, tostring(modType))
                    end
                end
            end
            local resourceDataMgr = UGCGetInst and UGCGetInst("ResourceDataMgr")
            if resourceDataMgr and resourceDataMgr.ReloadMapResData then
                resourceDataMgr:ReloadMapResData({
                    uuid = logicId,
                    name = project and project.name or prefab.name,
                })
            end
        end)
        if not ok and MiniLog then
            MiniLog("[MCP] resource backpack callback failed", logicId, tostring(err))
        end
    end)
    local function restore()
        if not resourceUIHelp.newPrefabCallBack then return end
        resourceUIHelp.newPrefabCallBack[logicId] = previousCallback
    end
    return nil, restore
end

local function _forceSavePrefab(mgr, prefab)
    if not prefab then return false, "no prefab", "EXEC_FAILED" end
    if mgr.uin ~= prefab.uin then
        return false, string.format("uin mismatch: server=%s prefab=%s",
            tostring(mgr.uin), tostring(prefab.uin)), "VALIDATION_FAILED"
    end
    local projMgr = GetInst("SceneProjectMgr")
    if not projMgr then return false, "SceneProjectMgr not available", "TOOL_UNAVAILABLE" end

    local desc = projMgr:SerializeObject(prefab, SceneTreeDefine.SerializeType.NormalSerialize)
    if not desc then return false, "SerializeObject returned nil", "EXEC_FAILED" end

    local fileMgr = GetInst("SceneTreeFileMgr")
    local json = fileMgr:table2json(desc)
    local prefabType
    if ObjType2ModType and prefab.classType then
        prefabType = ObjType2ModType[prefab.classType]
    end

    local extendData = {
        needReloadRes = false,
        name = prefab.name or "",
        displayName = prefab.name or "",
        firstClassId = prefab.firstClassId,
        folderIdx = prefab.folderIdx,
        createTime = prefab.createtime or os.time(),
    }

    local resMgr, resErr = safe_instance("UGCMapResourceMgr", "UGCMapResourceMgr not available")
    if not resMgr then return false, tostring(resErr), "TOOL_UNAVAILABLE" end

    local DependencyScanner, scanErr = safe_require(
        "luascript.ugc.mcp.tools.DependencyScanner", "DependencyScanner not available")
    if not DependencyScanner then return false, tostring(scanErr), "TOOL_UNAVAILABLE" end
    local dependIds = DependencyScanner.Scan(prefab)
    local registerWarning, restoreRegisterCallback =
        RegisterResourceBackpackCallback(prefab, prefabType)
    local ok, saveErr = pcall(function()
        resMgr:SaveContent(prefab.uuid, UgcAssetType.PREFAB, json, false,
            dependIds, prefabType, extendData)
    end)
    if not ok then
        if restoreRegisterCallback then restoreRegisterCallback() end
        return false, tostring(saveErr), "EXEC_FAILED"
    end

    return true, {
        bytes = #json,
        resource_callback_warning = registerWarning,
    }
end

 ---------------------------------------------------------------------------
-- Tools: Prefab CRUD (list_prefabs, create_prefab, save_prefab,
--           delete_prefab, get_prefab_tree, get_prefab_dependencies)
---------------------------------------------------------------------------

MiniWorldMCP.register('list_prefabs', with_session(function(args)
    local mgr, err = Resolver.GetPrefabMgr()
    if not mgr then return make_error(err, error_code_for(err)) end

    local libdir = Resolver.ResolveLibDir(mgr, args)
    if not libdir then
        return make_error("owid or libdir required", "INVALID_PARAMS")
    end

    local bucket = mgr.LibDB and mgr.LibDB[libdir]
    if not bucket then
        return make_success({
            libdir = libdir,
            prefabs = JsonArray({}),
            total = 0,
            truncated = false
        })
    end

    local list = {}
    for _, prefab in pairs(bucket) do
        list[#list + 1] = Resolver.PrefabMeta(prefab)
    end

    table.sort(list, function(a, b)
        return (a.uuid or "") < (b.uuid or "")
    end)

    local total = #list
    local limit = tonumber(args.limit) or 200
    if limit < 1 then limit = 1 end
    if limit > 1000 then limit = 1000 end

    local page = {}
    for i = 1, math.min(limit, total) do
        page[#page + 1] = list[i]
    end

    return make_success({
        libdir = libdir,
        prefabs = JsonArray(page),
        total = total,
        truncated = total > #page
    })
end))

MiniWorldMCP.register('create_prefab', with_session(function(args)
    args = args or {}

    local mgr, err = Resolver.GetPrefabMgr()
    if not mgr then return make_error(err, error_code_for(err)) end

    local libdir = Resolver.ResolveLibDir(mgr, args)
    if not libdir then
        return make_error("owid or libdir required", "INVALID_PARAMS")
    end

    local projMgr, perr = GetProjectMgr()
    if not projMgr then return make_error(perr, "TOOL_UNAVAILABLE") end

    local prefab
    local createdFromTemplate = false
    local createdFromOfficial = false
    local usedOfficialFallback = false

    if args.official_cfgid and projMgr.CreateProjectByOfficialTemplate then
        local modType = ResolveModType(args.official_mod_type)
        if not modType then
            return make_error("official_mod_type required when official_cfgid is used", "INVALID_PARAMS")
        end
        prefab = projMgr:CreateProjectByOfficialTemplate(modType, args.official_cfgid)
        createdFromOfficial = prefab ~= nil

        if not prefab then
            usedOfficialFallback = true
            if args.official_fallback_template_id and args.official_fallback_template_id ~= ""
                and projMgr.CreateProjectByTemplate then
                prefab = projMgr:CreateProjectByTemplate(args.official_fallback_template_id)
                createdFromTemplate = prefab ~= nil
            else
                local classType = ResolveClassType(args.official_fallback_classType or args.classType)
                prefab = projMgr:NewPrefab(true, classType)
            end
        end

        if prefab and prefab.SetCopyId then
            prefab:SetCopyId(args.official_cfgid)
        end
        if prefab and prefab.SetCfgid then
            prefab:SetCfgid(nil)
        end
    elseif args.template_id and args.template_id ~= "" and projMgr.CreateProjectByTemplate then
        prefab = projMgr:CreateProjectByTemplate(args.template_id)
        createdFromTemplate = prefab ~= nil
    else
        local classType = ResolveClassType(args.classType)
        prefab = projMgr:NewPrefab(true, classType)
    end

    if not prefab then
        return make_error("create prefab returned nil", "EXEC_FAILED")
    end

    if not prefab.root and prefab.CreateNode then
        local okRoot, root = pcall(function() return prefab:CreateNode("emptynode", nil) end)
        if okRoot and root then
            prefab.root = prefab.root or root
        end
    end

    ApplyPrefabName(prefab, args.name)

    if not mgr:AddPrefab(libdir, prefab) then
        return make_error("AddPrefab failed; uuid may already exist: " .. tostring(prefab.uuid), "EXEC_FAILED")
    end

    if prefab.SetCfgid then
        prefab:SetCfgid(nil)
    end

    if projMgr.FindProject and not projMgr:FindProject(prefab.uuid) and projMgr.AddProject then
        projMgr:AddProject(libdir, prefab)
    end

    if mgr.OnPrefabCreated then
        pcall(function() mgr:OnPrefabCreated(prefab) end)
    end

    local saved = false
    local saveError = nil
    if type(_forceSavePrefab) == "function" then
        local saveCalled, saveOk, saveInfoOrErr = pcall(_forceSavePrefab, mgr, prefab)
        saved = saveCalled and saveOk == true
        if not saved then
            saveError = tostring(saveCalled and saveInfoOrErr or saveOk)
        end
    end
    local savedResource = nil
    if saved then
        savedResource, _ = FindResourceById(prefab.uuid)
    end

    return make_success({
        prefab = Resolver.PrefabMeta(prefab),
        created_from_template = createdFromTemplate,
        created_from_official = createdFromOfficial,
        used_official_fallback = usedOfficialFallback,
        official_mod_type = args.official_mod_type,
        official_cfgid = args.official_cfgid,
        official_fallback_template_id = args.official_fallback_template_id,
        saved = saved,
        save_error = saveError,
        resource_created = savedResource ~= nil,
    })
end))

MiniWorldMCP.register('save_prefab', with_session(function(args)
    local mgr, err = Resolver.GetPrefabMgr()
    if not mgr then return make_error(err, error_code_for(err)) end

    local prefab, perr, libdir = Resolver.ResolvePrefab(args)
    if not prefab then return make_error(perr, error_code_for(perr)) end

    local ok, info, code = _forceSavePrefab(mgr, prefab)
    if not ok then return make_error(info, code) end

    local statusLibdir = libdir or Resolver.ResolveLibDir(mgr, args)

    return make_success({
        saved = true,
        uuid = prefab.uuid,
        bytes = type(info) == "table" and info.bytes or info,
        resource_callback_warning = type(info) == "table"
            and info.resource_callback_warning or nil,
        save_status = PrefabSaveStatus(mgr, statusLibdir, prefab.uuid),
    })
end))

MiniWorldMCP.register('delete_prefab', with_session(function(args)
    if not args or args.confirm ~= true then
        return make_error("delete_prefab requires confirm=true", "CONFIRM_REQUIRED")
    end

    local uuid = args.uuid or args.prefab_uuid
    if not uuid or uuid == "" then
        return make_error("Missing uuid", "INVALID_PARAMS")
    end

    local mgr, err = Resolver.GetPrefabMgr()
    if not mgr then return make_error(err, error_code_for(err)) end

    local prefab, perr, libdir = Resolver.ResolvePrefab(args)
    local data, dataSource = FindResourceById(uuid)
    local prefabAssetType = UgcAssetType and UgcAssetType.PREFAB
    local dataAssetType = data and (data.assetType or data.Type) or nil
    local isPrefabResource = data ~= nil
        and (dataAssetType == prefabAssetType or dataAssetType == nil)

    if not prefab and not isPrefabResource then
        local message = perr or ("prefab not found: " .. tostring(uuid))
        return make_error(message, error_code_for(message))
    end

    if prefab and prefab.uin and mgr.uin and prefab.uin ~= mgr.uin then
        return make_error(string.format("ownership mismatch: prefab.uin=%s mgr.uin=%s",
            tostring(prefab.uin), tostring(mgr.uin)), "VALIDATION_FAILED")
    end

    local cascade
    if type(M.DeleteResourceCascade) == "function" then
        cascade = M.DeleteResourceCascade(args, data, {
            uuid = uuid,
            id = uuid,
            name = prefab and prefab.name
                or (data and (data.resourceName or data.name or data.Name)) or uuid,
            assetType = "PREFAB",
            assetTypeId = prefabAssetType or dataAssetType,
            firstClassify = data and data.firstClassify or nil,
            prefabType = data and (data.prefabType or data.pType) or nil,
            source = dataSource,
        }, { prefab = prefab, libdir = libdir })
    else
        mgr:DeletePrefab(libdir, uuid)
        if mgr.curPrefab and tostring(mgr.curPrefab.uuid) == tostring(uuid) then
            mgr.curPrefab = nil
        end
        cascade = { prefab_deleted = true, resource_cleaned = data ~= nil }
        if data then
            local mapMgr = UGCGetInst and UGCGetInst("UGCMapResourceMgr")
            if mapMgr and mapMgr.DeleteAsset and dataAssetType ~= nil then
                pcall(function() mapMgr:DeleteAsset(uuid, dataAssetType) end)
            end
            local dataMgr = UGCGetInst and UGCGetInst("ResourceDataMgr")
            if dataMgr and dataMgr.DeleteResourceData and data.uniqueID then
                pcall(function() dataMgr:DeleteResourceData({ data }, data.libraryId) end)
            end
        end
    end

    local resourceCleaned = cascade.resource_cleaned == true or cascade.map_cleaned == true
        or cascade.prefab_deleted == true
    return make_success({
        deleted = true,
        uuid = uuid,
        libdir = libdir or cascade.libdir,
        resource_cleaned = resourceCleaned,
        prefab_deleted = cascade.prefab_deleted == true,
        prefab_memory_deleted = cascade.prefab_memory_deleted == true,
        map_cleaned = cascade.map_cleaned == true,
        resource_rows_deleted = cascade.resource_rows_deleted or 0,
        ui_project_cleaned = cascade.ui_project_cleaned == true,
        ai_project_cleaned = cascade.ai_project_cleaned == true,
    })
end))

local function attach_tree_uuids(descNode, prefabNode)
    if type(descNode) ~= "table" or type(prefabNode) ~= "table" then return end
    if prefabNode.uuid ~= nil then descNode.uuid = prefabNode.uuid end
    local children = prefabNode.children or {}
    local byIndex, byName = {}, {}
    for index, child in ipairs(children) do
        if child.index ~= nil then byIndex[child.index] = child end
        byName[index] = child
        if child.name ~= nil and byName[child.name] == nil then byName[child.name] = child end
    end
    for index, childDesc in ipairs(descNode.children or {}) do
        local childNode = nil
        if childDesc.index ~= nil then childNode = byIndex[childDesc.index] end
        childNode = childNode or byName[index] or (childDesc.name and byName[childDesc.name])
        if childNode then attach_tree_uuids(childDesc, childNode) end
    end
end

MiniWorldMCP.register('get_prefab_tree', with_session(function(args)
    local mgr, err = Resolver.GetPrefabMgr()
    if not mgr then return make_error(err, error_code_for(err)) end

    local prefab, perr = Resolver.ResolvePrefab(args)
    if not prefab then return make_error(perr, error_code_for(perr)) end

    local projMgr, projErr = GetProjectMgr()
    if not projMgr then return make_error(projErr, "TOOL_UNAVAILABLE") end

    local desc = projMgr:SerializeObject(prefab, SceneTreeDefine.SerializeType.NormalSerialize)
    if not desc then
        return make_error("SerializeObject returned nil", "EXEC_FAILED")
    end

    attach_tree_uuids(desc.root, prefab.root)

    local nodes, components = 0, 0
    local function walk(node)
        if type(node) ~= "table" or node.__type__ ~= "Node" then return end
        nodes = nodes + 1
        components = components + #(node.components or {})
        for _, child in pairs(node.children or {}) do
            walk(child)
        end
    end
    walk(desc.root)
    desc.nodecount = nodes
    desc.componentcount = components

    return make_success({ uuid = prefab.uuid, tree = desc })
end))

MiniWorldMCP.register('get_prefab_dependencies', with_session(function(args)
    local mgr, err = Resolver.GetPrefabMgr()
    if not mgr then return make_error(err, error_code_for(err)) end

    local prefab, perr = Resolver.ResolvePrefab(args)
    if not prefab then return make_error(perr, error_code_for(perr)) end

    local DependencyScanner, scanErr = safe_require(
        "luascript.ugc.mcp.tools.DependencyScanner", "DependencyScanner not available")
    if not DependencyScanner then return tool_unavailable(scanErr) end
    local list = DependencyScanner.Scan(prefab)

    return make_success({
        uuid = prefab.uuid,
        dependIds = JsonArray(list),
        total = #list,
    })
end))

 ---------------------------------------------------------------------------
-- Tools: Prefab Refer Operations (add/remove/get/find_prefab_refer)
---------------------------------------------------------------------------

local function ResolveTargetPrefab(args)
    local mgr, err = Resolver.GetPrefabMgr()
    if not mgr then return nil, err end

    local libdir = Resolver.ResolveLibDir(mgr, args)
    if not libdir then return nil, "Could not determine lib directory" end

    if not args.target_prefab_uuid or args.target_prefab_uuid == "" then
        return nil, "Missing target_prefab_uuid"
    end

    local target = mgr:GetPrefabByUUID(libdir, args.target_prefab_uuid)
    if not target then
        return nil, string.format("Target prefab not found: uuid=%s libdir=%s",
            args.target_prefab_uuid, libdir)
    end

    return target
end

MiniWorldMCP.register('add_prefab_refer', with_session(function(args)
    local prefab, node, err = Resolver.ResolveNode(args)
    if err then return make_error(err, error_code_for(err)) end

    local target, terr = ResolveTargetPrefab(args)
    if not target then return make_error(terr, error_code_for(terr)) end

    if target.uuid == prefab.uuid then
        return make_error("Cannot refer to self: target == current prefab", "VALIDATION_FAILED")
    end

    if target.IsReferPrefab and target:IsReferPrefab(prefab.uuid) then
        return make_error(string.format(
            "Cycle detected: target prefab '%s' already references current prefab '%s'",
            target.uuid, prefab.uuid), "VALIDATION_FAILED")
    end

    if node.prefabrefer then
        return make_error("Node already has a PrefabRefer; call remove_prefab_refer first", "VALIDATION_FAILED")
    end

    local targetRoot = target.root
    local rootIndex = targetRoot and targetRoot.index or 0

    node:CreatePrefabRefer(target.uuid, rootIndex)

    return make_success({
        attached = true,
        node_uuid = args.node_uuid,
        target_prefab_uuid = target.uuid,
        target_root_index = rootIndex,
    })
end))

MiniWorldMCP.register('remove_prefab_refer', with_session(function(args)
    local prefab, node, err = Resolver.ResolveNode(args)
    if err then return make_error(err, error_code_for(err)) end

    if not node.prefabrefer then
        return make_success({ removed = false, reason = "Node has no PrefabRefer" })
    end

    local prevUUID = node.prefabrefer.PrefabUUID
    node:DisconnectFromPrefab()

    return make_success({
        removed = true,
        node_uuid = args.node_uuid,
        prev_target_uuid = prevUUID,
    })
end))

MiniWorldMCP.register('get_prefab_refer', with_session(function(args)
    local prefab, node, err = Resolver.ResolveNode(args)
    if err then return make_error(err, error_code_for(err)) end

    local r = node.prefabrefer
    if not r then
        return make_success({ has_refer = false })
    end

    local mgr = Resolver.GetPrefabMgr()
    local libdir = mgr and Resolver.ResolveLibDir(mgr, args)
    local exists = false
    if libdir and mgr:GetPrefabByUUID(libdir, r.PrefabUUID) then
        exists = true
    end

    return make_success({
        has_refer = true,
        target_prefab_uuid = r.PrefabUUID,
        target_root_index = r.PrefabRootIndex,
        target_node_index = r.PrefabNodeIndex,
        target_exists_in_lib = exists,
    })
end))

MiniWorldMCP.register('find_prefab_refers', with_session(function(args)
    local prefab, err = Resolver.ResolvePrefab(args)
    if not prefab then return make_error(err, error_code_for(err)) end

    local mgr = Resolver.GetPrefabMgr()
    local libdir = mgr and Resolver.ResolveLibDir(mgr, args)
    local out = {}

    local function walk(node)
        if not node then return end

        if node.prefabrefer then
            local r = node.prefabrefer
            local exists = false
            if libdir and mgr:GetPrefabByUUID(libdir, r.PrefabUUID) then
                exists = true
            end
            out[#out + 1] = {
                node_uuid = node.uuid,
                node_name = node.name,
                target_prefab_uuid = r.PrefabUUID,
                target_root_index = r.PrefabRootIndex,
                dangling = not exists,
            }
        end

        if node.children then
            for i = 1, #node.children do
                walk(node.children[i])
            end
        end
    end

    walk(prefab.root)

    return make_success({
        refers = JsonArray(out),
        total = #out,
    })
end))
M.FindResourceById = FindResourceById
M.FindAllResourceRows = FindAllResourceRows
M.ReloadPrefabLib = ReloadPrefabLib
