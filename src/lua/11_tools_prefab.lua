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

-- Per-world bookkeeping for prefab provenance and node UUID continuity.
local NodeUuidCache = {}
local PrefabSourceInfo = {}
local LastResIds = {}
local DeletedPrefabs = {}
local PrefabDirtyFlags = {}
local PrefabSavedAt = {}

local function PrefabKey(prefab)
    if type(prefab) ~= "table" or prefab.uuid == nil then return nil end
    return tostring(prefab.uuid)
end

local function MarkPrefabDirty(prefab)
    local key = PrefabKey(prefab)
    if key ~= nil then PrefabDirtyFlags[key] = true end
end

local function PrefabIsDirty(prefab)
    if type(prefab) ~= "table" then return false end
    local key = PrefabKey(prefab)
    return prefab.dirty == true or prefab.forcesave == true
        or (key ~= nil and PrefabDirtyFlags[key] == true)
end

local function PrefabLastSavedAt(prefab)
    if type(prefab) ~= "table" then return nil end
    local key = PrefabKey(prefab)
    if key ~= nil and PrefabSavedAt[key] ~= nil then return PrefabSavedAt[key] end
    return prefab.modifytime
end

M.MarkPrefabDirty = MarkPrefabDirty

local function IsPrefabObject(obj)
    return type(obj) == "table" and obj.uuid ~= nil and obj.root ~= nil
end

local function NodeCache(prefabUuid)
    local key = tostring(prefabUuid or "")
    local cache = NodeUuidCache[key]
    if not cache then
        cache = { byPath = {}, byName = {} }
        NodeUuidCache[key] = cache
    end
    return cache
end

local function CollectNodeUuids(prefabUuid, root)
    if prefabUuid == nil or type(root) ~= "table" then return end
    local cache = NodeCache(prefabUuid)
    local function walk(node)
        if type(node) ~= "table" then return end
        local path = Resolver.NodePath(node)
        if node.uuid ~= nil and path ~= nil then cache.byPath[path] = node.uuid end
        local name = node.name
        if type(name) == "string" and name ~= "" and node.uuid ~= nil
            and cache.byName[name] == nil then
            cache.byName[name] = node.uuid
        end
        for _, child in ipairs(node.children or {}) do walk(child) end
    end
    walk(root)
end

local function RestoreNodeUuids(prefabUuid, objRoot, rawRoot)
    if type(objRoot) ~= "table" then return end
    local cache = NodeCache(prefabUuid)
    local function walk(objNode, rawNode)
        if type(objNode) ~= "table" then return end
        if type(rawNode) == "table" and rawNode.uuid ~= nil then
            local rawUuid = tostring(rawNode.uuid)
            if rawUuid ~= "" and rawUuid ~= "0" then objNode.uuid = rawUuid end
        end
        local path = Resolver.NodePath(objNode)
        if objNode.uuid == nil or objNode.uuid == "" or objNode.uuid == 0 then
            local cached = path and cache.byPath[path] or nil
            if cached == nil and type(objNode.name) == "string" then
                cached = cache.byName[objNode.name]
            end
            if cached ~= nil then objNode.uuid = cached end
        end
        if objNode.uuid ~= nil and path ~= nil then cache.byPath[path] = objNode.uuid end
        if objNode.uuid ~= nil and type(objNode.name) == "string" and objNode.name ~= ""
            and cache.byName[objNode.name] == nil then
            cache.byName[objNode.name] = objNode.uuid
        end
        local rawChildren = type(rawNode) == "table" and rawNode.children or nil
        for index, child in ipairs(objNode.children or {}) do
            local rawChild = type(rawChildren) == "table" and rawChildren[index] or nil
            if rawChild == nil and type(rawChildren) == "table" then
                for _, candidate in ipairs(rawChildren) do
                    if type(candidate) == "table" and candidate.index ~= nil
                        and child.index ~= nil and candidate.index == child.index then
                        rawChild = candidate
                        break
                    end
                end
            end
            walk(child, rawChild)
        end
    end
    walk(objRoot, rawRoot)
end

local attach_tree_uuids
attach_tree_uuids = function(descNode, prefabNode)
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

local function CollectLiveProjectPrefabs()
    local live = {}
    local projectMgr = safe_instance("SceneProjectMgr", "SceneProjectMgr not available")
    if projectMgr then
        if type(projectMgr.LibDB) == "table" then
            for _, lib in pairs(projectMgr.LibDB) do
                if type(lib) == "table" then
                    for uuid, obj in pairs(lib) do
                        if IsPrefabObject(obj) then
                            live[tostring(obj.uuid or uuid)] = obj
                        end
                    end
                end
            end
        end
        local current = projectMgr.curProject
        if IsPrefabObject(current) then
            live[tostring(current.uuid)] = current
        end
    end
    return live, projectMgr
end

local function EnsureProjectMgrHasPrefab(projectMgr, libdir, prefab)
    if not projectMgr or not prefab or not prefab.uuid or not libdir then return end
    if type(projectMgr.LibDB) ~= "table" then projectMgr.LibDB = {} end
    if type(projectMgr.LibDB[libdir]) ~= "table" then projectMgr.LibDB[libdir] = {} end
    local bucket = projectMgr.LibDB[libdir]
    if bucket[prefab.uuid] == nil then
        local added = false
        if type(projectMgr.AddProject) == "function" then
            local ok = pcall(function() return projectMgr:AddProject(libdir, prefab) end)
            added = ok and bucket[prefab.uuid] ~= nil
        end
        if not added then
            bucket[prefab.uuid] = prefab
        end
        if type(prefab.SetLibDir) == "function" then
            pcall(function() prefab:SetLibDir(libdir) end)
        end
    end
end

local function ReloadPrefabLib(mgr, libdir, owid)
    if not mgr or not libdir then return 0 end
    if type(M.EnsureGlobals) == "function" then pcall(M.EnsureGlobals) end
    mgr.LibDB = mgr.LibDB or {}
    local bucket = mgr.LibDB[libdir]
    if type(bucket) ~= "table" then
        bucket = {}
        mgr.LibDB[libdir] = bucket
    end

    local sourceMap = PrefabSourceInfo[libdir] or {}
    PrefabSourceInfo[libdir] = sourceMap
    local live, projectMgr = CollectLiveProjectPrefabs()

    -- Live SceneProjectMgr objects are what the in-game prefab editor edits.
    -- Share the same table so both directions see edits immediately.
    for id, obj in pairs(live) do
        bucket[id] = obj
        local info = sourceMap[id] or {}
        if info.source == nil or info.source == "memory" then
            info.source = "project"
        end
        info.live = true
        sourceMap[id] = info
        if type(obj.SetLibDir) == "function" then
            local current = obj.libdir
            if current == nil or current == "" then
                pcall(function() obj:SetLibDir(libdir) end)
            end
        end
        if obj.root then CollectNodeUuids(tostring(obj.uuid or id), obj.root) end
    end

    local fileMgr = safe_instance("SceneTreeFileMgr", "SceneTreeFileMgr not available")
    local resIds = {}
    local resList = nil
    local assetType = UgcAssetType and UgcAssetType.PREFAB or 1
    if fileMgr and type(fileMgr.GetResListByType) == "function" then
        local ok, value = pcall(function() return fileMgr:GetResListByType(assetType) end)
        if ok and type(value) == "table" then resList = value end
    end

    local previousResIds = LastResIds[libdir] or {}
    if resList then
        for i = 1, #resList do
            local entry = resList[i]
            local id = type(entry) == "table"
                and (entry.id or entry.resourceID or entry.uuid or entry.resId) or entry
            if id ~= nil and id ~= "" then
                local key = tostring(id)
                resIds[key] = true
                if live[key] ~= nil then
                    bucket[key] = live[key]
                    local info = sourceMap[key] or {}
                    if info.source == nil or info.source == "memory" then
                        info.source = "project"
                    end
                    info.live = true
                    sourceMap[key] = info
                elseif bucket[key] == nil then
                    local prefab, raw = nil, nil
                    local canParse = type(fileMgr.UnSerializeFileToTable) == "function"
                        and projectMgr ~= nil
                        and type(projectMgr.UnSerializeObject) == "function"
                    if canParse then
                        local okRaw, valueRaw = pcall(function()
                            return fileMgr:UnSerializeFileToTable(id, assetType)
                        end)
                        if okRaw and type(valueRaw) == "table" then
                            raw = valueRaw
                            local okObj, obj = pcall(function()
                                return projectMgr:UnSerializeObject(raw)
                            end)
                            if okObj and type(obj) == "table" and obj.uuid ~= nil then
                                prefab = obj
                            elseif valueRaw.uuid ~= nil then
                                prefab = valueRaw
                            end
                        end
                    end
                    if prefab == nil and type(mgr.LoadPrefab) == "function" then
                        local okLoad, value = pcall(function() return mgr:LoadPrefab(id) end)
                        if okLoad then prefab = value end
                    end
                    if prefab ~= nil and prefab.uuid ~= nil then
                        if type(prefab.SetLibDir) == "function" then
                            pcall(function() prefab:SetLibDir(libdir) end)
                        end
                        if prefab.root then
                            if raw and raw.root and type(projectMgr) == "table" then
                                RestoreNodeUuids(tostring(prefab.uuid), prefab.root, raw.root)
                            else
                                CollectNodeUuids(tostring(prefab.uuid), prefab.root)
                            end
                        end
                        bucket[prefab.uuid] = prefab
                        sourceMap[tostring(prefab.uuid)] = sourceMap[tostring(prefab.uuid)]
                            or { source = "disk" }
                        if type(mgr.OnPrefabLoaded) == "function" then
                            pcall(function() mgr:OnPrefabLoaded(prefab) end)
                        end
                    end
                end
            end
        end
    end

    -- Files that disappeared from disk and have no live editor object are stale.
    for key in pairs(previousResIds) do
        if not resIds[key] and live[key] == nil then
            local prefab = bucket[key]
            if prefab ~= nil and not (prefab.dirty or prefab.forcesave) then
                bucket[key] = nil
                sourceMap[key] = nil
            end
        end
    end
    LastResIds[libdir] = resIds

    local loaded = 0
    for id, prefab in pairs(bucket) do
        if type(prefab) == "table" and prefab.uuid ~= nil then
            loaded = loaded + 1
            local key = tostring(prefab.uuid)
            if type(prefab.SetLibDir) == "function" then
                pcall(function() prefab:SetLibDir(libdir) end)
            end
            local info = sourceMap[key]
            if info == nil then
                info = { source = "memory" }
                sourceMap[key] = info
            end
            if prefab.root then CollectNodeUuids(key, prefab.root) end
            if projectMgr and live[key] == nil and IsPrefabObject(prefab) then
                EnsureProjectMgrHasPrefab(projectMgr, libdir, prefab)
                live[key] = prefab
            end
            local _ = id
        end
    end
    local _ = owid
    return loaded
end

M.ReloadPrefabLib = ReloadPrefabLib
M.PrefabSourceInfo = PrefabSourceInfo
M.LastPrefabResIds = LastResIds
M.NodeUuidCache = NodeUuidCache
M.IsPrefabObject = IsPrefabObject
M.EnsureProjectMgrHasPrefab = EnsureProjectMgrHasPrefab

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

local function PrefabIsOpenedInUi(prefab)
    if not prefab or prefab.uuid == nil then return false end
    local projectMgr = safe_instance("SceneProjectMgr", "SceneProjectMgr not available")
    if not projectMgr then return false end
    local current = projectMgr.curProject
    return type(current) == "table" and tostring(current.uuid) == tostring(prefab.uuid)
end

local function DetachPrefabEditor(uuid, libdir)
    local result = {
        editor_detached = false,
        async_save_cancelled = false,
        project_lib_cleaned = false,
    }
    local key = tostring(uuid or "")
    if key == "" then return result end
    local projectMgr = safe_instance("SceneProjectMgr", "SceneProjectMgr not available")
    if projectMgr then
        if type(projectMgr.LibDB) == "table" then
            for _, lib in pairs(projectMgr.LibDB) do
                if type(lib) == "table" then
                    for existingKey, obj in pairs(lib) do
                        local objId = type(obj) == "table" and obj.uuid or existingKey
                        if tostring(existingKey) == key or tostring(objId) == key then
                            result.project_lib_cleaned = true
                            break
                        end
                    end
                end
            end
        end
        local current = projectMgr.curProject
        if type(current) == "table" and tostring(current.uuid) == key then
            pcall(function()
                if type(current.SetForceSave) == "function" then current:SetForceSave(false) end
            end)
            pcall(function()
                if type(current.SetDirty) == "function" then current:SetDirty(false) end
            end)
            projectMgr.curProject = nil
            result.editor_detached = true
        end
        if type(projectMgr._asyncSaveAutoSuspended) == "table" then
            projectMgr._asyncSaveAutoSuspended[key] = true
        end
        if type(projectMgr.DeleteProject) == "function" then
            local dirs, seen = {}, {}
            local function addDir(dir)
                if dir ~= nil and not seen[dir] then
                    seen[dir] = true
                    dirs[#dirs + 1] = dir
                end
            end
            addDir(libdir)
            if type(projectMgr.LibDB) == "table" then
                for dir in pairs(projectMgr.LibDB) do addDir(dir) end
            end
            for _, dir in ipairs(dirs) do
                pcall(function() return projectMgr:DeleteProject(dir, key) end)
            end
        end
        if type(projectMgr.LibDB) == "table" then
            for _, lib in pairs(projectMgr.LibDB) do
                if type(lib) == "table" then
                    for existingKey, obj in pairs(lib) do
                        local objId = type(obj) == "table" and obj.uuid or existingKey
                        if tostring(existingKey) == key or tostring(objId) == key then
                            lib[existingKey] = nil
                            result.project_lib_cleaned = true
                        end
                    end
                end
            end
        end
    end
    local mapMgr = safe_instance("UGCMapResourceMgr", "UGCMapResourceMgr not available")
    if mapMgr and type(mapMgr.CancelSaveContent) == "function" then
        local ok = pcall(function() mapMgr:CancelSaveContent(key) end)
        result.async_save_cancelled = ok == true
    end
    DeletedPrefabs[key] = true
    PrefabDirtyFlags[key] = nil
    PrefabSavedAt[key] = nil
    return result
end

M.DetachPrefabEditor = DetachPrefabEditor
M.PrefabIsOpenedInUi = PrefabIsOpenedInUi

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
        opened_in_ui = PrefabIsOpenedInUi(prefab),
        dirty = PrefabIsDirty(prefab),
        last_saved_at = PrefabLastSavedAt(prefab),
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
    if prefab.uuid ~= nil and DeletedPrefabs[tostring(prefab.uuid)] then
        return false, "prefab was deleted: " .. tostring(prefab.uuid), "NOT_FOUND"
    end
    if mgr.uin ~= prefab.uin then
        return false, string.format("uin mismatch: server=%s prefab=%s",
            tostring(mgr.uin), tostring(prefab.uin)), "VALIDATION_FAILED"
    end
    local projMgr = GetInst("SceneProjectMgr")
    if not projMgr then return false, "SceneProjectMgr not available", "TOOL_UNAVAILABLE" end

    local desc = projMgr:SerializeObject(prefab, SceneTreeDefine.SerializeType.NormalSerialize)
    if not desc then return false, "SerializeObject returned nil", "EXEC_FAILED" end
    -- Persist node UUIDs alongside the serialized tree so reloads can reuse
    -- them instead of generating fresh identifiers on every UnSerialize.
    if type(desc) == "table" and desc.root ~= nil and prefab.root ~= nil then
        attach_tree_uuids(desc.root, prefab.root)
    end
    if prefab.root ~= nil then CollectNodeUuids(tostring(prefab.uuid), prefab.root) end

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

    local savedKey = PrefabKey(prefab)
    if savedKey ~= nil then
        PrefabDirtyFlags[savedKey] = nil
        local savedAt = os.time()
        PrefabSavedAt[savedKey] = savedAt
        pcall(function() prefab.modifytime = savedAt end)
        pcall(function()
            if type(prefab.SetDirty) == "function" then prefab:SetDirty(false) end
        end)
        pcall(function()
            if type(prefab.SetForceSave) == "function" then prefab:SetForceSave(false) end
        end)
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

local function PrefabListMeta(libdir, prefab, sourceMap, resIds)
    local meta = Resolver.PrefabMeta(prefab) or {}
    local key = tostring(meta.uuid or "")
    local info = sourceMap and sourceMap[key] or nil
    local saved = (resIds and resIds[key] == true)
        or FindResourceById(meta.uuid) ~= nil
    meta.libdir = libdir
    meta.saved = saved
    if info and info.source ~= nil then
        meta.source = info.source
    else
        meta.source = saved and "disk" or "memory"
    end
    meta.dirty = PrefabIsDirty(prefab)
    meta.opened_in_ui = PrefabIsOpenedInUi(prefab)
    meta.last_saved_at = PrefabLastSavedAt(prefab)
    return meta
end

MiniWorldMCP.register('list_prefabs', with_session(function(args)
    args = args or {}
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
            all_total = 0,
            saved_count = 0,
            unsaved_count = 0,
            include_unsaved = args.include_unsaved == true,
            truncated = false
        })
    end

    local sourceMap = PrefabSourceInfo[libdir] or {}
    local resIds = LastResIds[libdir] or {}
    local includeUnsaved = args.include_unsaved == true
    local list = {}
    local savedCount, unsavedCount = 0, 0
    for _, prefab in pairs(bucket) do
        if type(prefab) == "table" then
            local meta = PrefabListMeta(libdir, prefab, sourceMap, resIds)
            if meta.saved then savedCount = savedCount + 1 else unsavedCount = unsavedCount + 1 end
            if includeUnsaved or meta.saved then
                list[#list + 1] = meta
            end
        end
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
        all_total = savedCount + unsavedCount,
        saved_count = savedCount,
        unsaved_count = unsavedCount,
        include_unsaved = includeUnsaved,
        truncated = total > #page
    })
end))

local function PrefabLibSummary(mgr, libdir)
    local bucket = mgr and mgr.LibDB and mgr.LibDB[libdir] or nil
    local sourceMap = PrefabSourceInfo[libdir] or {}
    local resIds = LastResIds[libdir] or {}
    local saved, unsaved, total = 0, 0, 0
    for _, prefab in pairs(bucket or {}) do
        if type(prefab) == "table" then
            total = total + 1
            local meta = PrefabListMeta(libdir, prefab, sourceMap, resIds)
            if meta.saved then saved = saved + 1 else unsaved = unsaved + 1 end
        end
    end
    return total, saved, unsaved
end

MiniWorldMCP.register('refresh_prefab_lib', with_session(function(args)
    args = args or {}
    local mgr, err = Resolver.GetPrefabMgr()
    if not mgr then return make_error(err, error_code_for(err)) end
    local libdir = Resolver.ResolveLibDir(mgr, args)
    if not libdir then
        return make_error("owid or libdir required", "INVALID_PARAMS")
    end
    local before = PrefabLibSummary(mgr, libdir)
    local owid = args.owid
    if owid == nil and type(M.get_current_owid) == "function" then
        owid = M.get_current_owid()
    end
    local ok, loadedOrErr = pcall(ReloadPrefabLib, mgr, libdir, owid)
    if not ok then
        return make_error("reload prefab lib failed: " .. tostring(loadedOrErr), "EXEC_FAILED")
    end
    local after, saved, unsaved = PrefabLibSummary(mgr, libdir)
    return make_success({
        libdir = libdir,
        refreshed = true,
        prefab_count = after,
        loaded = tonumber(loadedOrErr) or after,
        added = math.max(0, after - before),
        saved_count = saved,
        unsaved_count = unsaved,
        total = after,
    })
end))

MiniWorldMCP.register('open_prefab_editor', with_session(function(args)
    args = args or {}
    local mgr, err = Resolver.GetPrefabMgr()
    if not mgr then return make_error(err, error_code_for(err)) end
    local prefab, perr, libdir = Resolver.ResolvePrefab(args)
    if not prefab then return make_error(perr, error_code_for(perr)) end
    local projectMgr, projErr = GetProjectMgr()
    if not projectMgr then return make_error(projErr, "TOOL_UNAVAILABLE") end

    local getInst = rawget(_G, "GetInst")
    if type(getInst) ~= "function" then
        return make_error("GetInst unavailable", "TOOL_UNAVAILABLE")
    end
    local okDC, dataCenter = pcall(getInst, "SceneEditorUIDataCenter")
    local okMsg, msgHandler = pcall(getInst, "SceneEditorMsgHandler")
    local okUgc, ugcMsg = pcall(getInst, "UgcMsgHandler")
    local sceneMsg = nil
    if okUgc and type(ugcMsg) == "table" and type(ugcMsg.GetSceneTree) == "function" then
        local okScene, value = pcall(ugcMsg.GetSceneTree, ugcMsg)
        if okScene then sceneMsg = value end
    end
    if not okDC or type(dataCenter) ~= "table" or not okMsg or type(msgHandler) ~= "table"
        or sceneMsg == nil then
        return make_error("prefab editor entry not available", "TOOL_UNAVAILABLE")
    end

    EnsureProjectMgrHasPrefab(projectMgr, libdir, prefab)
    if type(dataCenter.SetToolTypeBeforeEditorPrefab) == "function"
        and type(dataCenter.GetGameType) == "function" then
        pcall(function()
            dataCenter:SetToolTypeBeforeEditorPrefab(dataCenter:GetGameType())
        end)
    end
    if type(dataCenter.SetShowResourceBagAfterEditorPrefab) == "function" then
        pcall(function() dataCenter:SetShowResourceBagAfterEditorPrefab(false) end)
    end
    local openOk, openErr = pcall(function()
        if type(projectMgr.DoOpenProject) == "function" then
            projectMgr:DoOpenProject(prefab)
        else
            projectMgr.curProject = prefab
        end
    end)
    if not openOk then
        return make_error("open prefab editor failed: " .. tostring(openErr), "EXEC_FAILED")
    end
    if type(prefab.CreateInstances) == "function" then
        pcall(function() prefab:CreateInstances() end)
    end

    local sceneTreeDef = rawget(_G, "SceneTreeDefine")
    local seDef = rawget(_G, "SceneEditorUIDef")
    if sceneTreeDef and sceneTreeDef.common
        and type(sceneMsg.dispatcher) == "function" then
        pcall(function()
            sceneMsg:dispatcher(sceneTreeDef.common.show_scenetree, { uuid = 0 })
        end)
    end
    local okSceneIface, sceneIface = pcall(getInst, "SceneTreeInterface")
    if okSceneIface and type(sceneIface) == "table"
        and type(sceneIface.SetWaitAddNode) == "function" then
        pcall(function() sceneIface:SetWaitAddNode(nil) end)
    end
    if type(dataCenter.SetPrefabEditQuitCallBack) == "function" then
        pcall(function()
            dataCenter:SetPrefabEditQuitCallBack(function()
                local sem = rawget(_G, "GetInst") and GetInst("SceneEditorMsgHandler")
                local sed = rawget(_G, "SceneEditorUIDef")
                local sei = rawget(_G, "SceneEditorUIInterface")
                if type(sei) ~= "table" and rawget(_G, "GetInst") then
                    local okSei, value = pcall(GetInst, "SceneEditorUIInterface")
                    if okSei then sei = value end
                end
                if sem and sed and sed.common and sed.Enter_AddObj_Mode
                    and type(sem.dispatcher) == "function" then
                    pcall(function() sem:dispatcher(sed.common.Enter_AddObj_Mode) end)
                end
                if sei and type(sei.HideBagByModel) == "function" then
                    pcall(function() sei:HideBagByModel() end)
                end
            end)
        end)
    end
    if seDef and seDef.common and type(msgHandler.dispatcher) == "function" then
        local mode = seDef.EDIT_MODE and seDef.EDIT_MODE.SCENE_TREE
        pcall(function()
            msgHandler:dispatcher(seDef.common.enter_scenetree_mode, { mode = mode })
        end)
        if seDef.common.hide_resource_bag then
            pcall(function() msgHandler:dispatcher(seDef.common.hide_resource_bag) end)
        end
    end
    local seUI = rawget(_G, "SceneEditorUIInterface")
    if type(seUI) ~= "table" then
        local okSeUI, value = pcall(getInst, "SceneEditorUIInterface")
        if okSeUI then seUI = value end
    end
    if type(seUI) == "table" and type(seUI.HideBagByModel) == "function" then
        pcall(function() seUI:HideBagByModel() end)
    end
    local okUIMgr, uiMgr = pcall(getInst, "MiniUIManager")
    if okUIMgr and type(uiMgr) == "table" then
        for _, frameName in ipairs({
            "SceneEditorResourceMainFrameAutoGen",
            "ResourceFrameAutoGen",
            "ResourceSidebarAutoGen",
        }) do
            if type(uiMgr.HideUI) == "function" then
                pcall(function() uiMgr:HideUI(frameName) end)
            end
            if type(uiMgr.CloseUI) == "function" then
                local shown = true
                if type(uiMgr.GetUIIsShown) == "function" then
                    local okShown, value = pcall(function() return uiMgr:GetUIIsShown(frameName) end)
                    if okShown then shown = value == true end
                end
                if shown then
                    pcall(function() uiMgr:CloseUI(frameName) end)
                end
            end
        end
    end
    pcall(function()
        if ClientGameMgr and ClientGameMgr.getCurGame then
            local game = ClientGameMgr:getCurGame()
            if game and game.SetCurSelectTriggerObj then
                game:SetCurSelectTriggerObj(-1, 0)
            end
        end
    end)

    local current = projectMgr.curProject
    if current == nil and type(projectMgr.GetCurProject) == "function" then
        local okCur, value = pcall(projectMgr.GetCurProject, projectMgr)
        if okCur then current = value end
    end
    local opened = current == prefab
    return make_success({
        opened_editor = opened,
        open_in_ui = opened,
        uuid = prefab.uuid,
        name = prefab.name,
        libdir = libdir,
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
    if prefab.uuid ~= nil then DeletedPrefabs[tostring(prefab.uuid)] = nil end

    MarkPrefabDirty(prefab)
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

local function StripImportedTreeUuids(node)
    if type(node) ~= "table" then return end
    node.uuid = nil
    for _, child in ipairs(node.children or {}) do
        StripImportedTreeUuids(child)
    end
end

local function CreateImportedPrefab(projMgr, tree, libdir)
    if type(projMgr.CommonCreateProjectByCfg) == "function" then
        local ok, created = pcall(function()
            return projMgr:CommonCreateProjectByCfg(tree)
        end)
        if ok and created then return created end
    end
    local classType = ResolveClassType(tree.classType)
    local okNew, prefab = pcall(function() return projMgr:NewPrefab(true, classType) end)
    if not okNew or not prefab then return nil, tostring(prefab) end
    local newuuid, newcreatetime, newmodifytime = prefab.uuid, prefab.createtime, prefab.modifytime
    if type(prefab.UnSerialize) == "function" then
        local okUn, unErr = pcall(function() prefab:UnSerialize(tree) end)
        if not okUn then return nil, tostring(unErr) end
    end
    prefab.uin = projMgr.uin or prefab.uin
    prefab.uuid = newuuid or prefab.uuid
    prefab.createtime = newcreatetime or prefab.createtime
    prefab.modifytime = newmodifytime or prefab.modifytime
    if type(prefab.UpdateVersion) == "function" then
        pcall(function() prefab:UpdateVersion() end)
    end
    if type(projMgr.AddProject) == "function" then
        pcall(function() projMgr:AddProject(libdir, prefab) end)
    end
    if type(projMgr.OnProjectCreated) == "function" then
        pcall(function() projMgr:OnProjectCreated(prefab) end)
    end
    return prefab
end

MiniWorldMCP.register('import_prefab_tree', with_session(function(args)
    args = args or {}
    local tree = args.tree
    if type(tree) ~= "table" or type(tree.root) ~= "table" then
        return make_error("tree with root required", "INVALID_PARAMS")
    end
    local mgr, err = Resolver.GetPrefabMgr()
    if not mgr then return make_error(err, error_code_for(err)) end
    local libdir = Resolver.ResolveLibDir(mgr, args)
    if not libdir then
        return make_error("owid or libdir required", "INVALID_PARAMS")
    end
    local projMgr, perr = GetProjectMgr()
    if not projMgr then return make_error(perr, "TOOL_UNAVAILABLE") end

    tree.uuid = nil
    tree.nodecount = nil
    tree.componentcount = nil
    StripImportedTreeUuids(tree.root)

    local prefab, createErr = CreateImportedPrefab(projMgr, tree, libdir)
    if not prefab then
        return make_error("import prefab failed: " .. tostring(createErr or "nil"), "EXEC_FAILED")
    end
    if prefab.uuid ~= nil then DeletedPrefabs[tostring(prefab.uuid)] = nil end

    ApplyPrefabName(prefab, args.name)
    if type(mgr.AddPrefab) == "function" then
        local added = mgr:AddPrefab(libdir, prefab)
        if added == false then
            return make_error(
                "AddPrefab failed; uuid may already exist: " .. tostring(prefab.uuid),
                "EXEC_FAILED")
        end
    end
    if prefab.SetCfgid then prefab:SetCfgid(nil) end
    if projMgr.FindProject and not projMgr:FindProject(prefab.uuid) and projMgr.AddProject then
        projMgr:AddProject(libdir, prefab)
    end
    if mgr.OnPrefabCreated then
        pcall(function() mgr:OnPrefabCreated(prefab) end)
    end

    local saved, saveError = false, nil
    if type(_forceSavePrefab) == "function" then
        local saveCalled, saveOk, saveInfoOrErr = pcall(_forceSavePrefab, mgr, prefab)
        saved = saveCalled and saveOk == true
        if not saved then saveError = tostring(saveCalled and saveInfoOrErr or saveOk) end
    end

    return make_success({
        prefab = Resolver.PrefabMeta(prefab),
        created = true,
        saved = saved,
        save_error = saveError,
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
    local saveStatus = PrefabSaveStatus(mgr, statusLibdir, prefab.uuid)

    return make_success({
        saved = true,
        uuid = prefab.uuid,
        bytes = type(info) == "table" and info.bytes or info,
        resource_callback_warning = type(info) == "table"
            and info.resource_callback_warning or nil,
        opened_in_ui = saveStatus.opened_in_ui,
        dirty = saveStatus.dirty,
        last_saved_at = saveStatus.last_saved_at,
        save_status = saveStatus,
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
    local isUiProjectResource = data ~= nil
        and ((data.firstClassify == 5)
            or (type(M.IsUiResource) == "function" and M.IsUiResource(data)))
    if isUiProjectResource then
        return make_error("resource is a UI project: " .. tostring(uuid)
            .. " (use delete_asset kind=ui_project)", "NOT_FOUND")
    end

    if not prefab and not isPrefabResource then
        local message = perr or ("prefab not found: " .. tostring(uuid))
        return make_error(message, error_code_for(message))
    end

    if prefab and prefab.uin and mgr.uin and prefab.uin ~= mgr.uin then
        return make_error(string.format("ownership mismatch: prefab.uin=%s mgr.uin=%s",
            tostring(prefab.uin), tostring(mgr.uin)), "VALIDATION_FAILED")
    end

    local detach = DetachPrefabEditor(uuid, libdir or Resolver.ResolveLibDir(mgr, args))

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
        editor_detached = detach.editor_detached == true,
        project_lib_cleaned = detach.project_lib_cleaned == true,
        async_save_cancelled = detach.async_save_cancelled == true,
    })
end))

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
    MarkPrefabDirty(prefab)

    return make_success({
        attached = true,
        node_uuid = node.uuid or args.node_uuid,
        node_path = Resolver.NodePath(node),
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
    MarkPrefabDirty(prefab)

    return make_success({
        removed = true,
        node_uuid = node.uuid or args.node_uuid,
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
