-- 14_tools_resources.lua — resource listing, async save polling and deletion
-- Dependencies: 00_util (make_success, make_error, safe_instance,
--               tool_unavailable), 02_session (with_session),
--               14_tools_asset (helpers via M), 01_registry (MiniWorldMCP)
-- Registers: list_resources, wait_saved, delete_resource

local MiniWorldMCP = M.MiniWorldMCP
local make_success = M.make_success
local make_error = M.make_error
local with_session = M.with_session
local safe_instance = M.safe_instance
local tool_unavailable = M.tool_unavailable
local EnsureGlobals = M.EnsureGlobals
local GetResourceDataMgrLocal = M.GetResourceDataMgrLocal
local GetCurMapLocal = M.GetCurMapLocal
local PendingCreations = M.PendingCreations
local ResourceNameFromData = M.ResourceNameFromData
local ToResourceMeta = M.ToResourceMeta
local FindResourceByIdLocal = M.FindResourceByIdLocal
local FindAllResourceRows = M.FindAllResourceRows
local JsonArray = M.JsonArray

local function IsUiResource(data)
    if type(M.IsUiResource) == "function" then return M.IsUiResource(data) end
    return false
end

local function ResolveAssetKindFilter(kind, rawAssetType)
    EnsureGlobals()
    if rawAssetType then return rawAssetType end
    if not kind or kind == "" or kind == "all" then return nil end
    if kind == "ui" or kind == "ui_project" or kind == "ui_template" or kind == "uitemplate" then
        return nil
    end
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
        ai = UgcAssetType.AI,
    }
    return map[kind]
end

local function MatchesResourceFilter(data, args)
    args = args or {}

    local rawKind = args.asset_kind
    if rawKind == "ui" or rawKind == "ui_project" or rawKind == "ui_template" or rawKind == "uitemplate" then
        if not IsUiResource(data) then return false end
    end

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

local function AddUnique(list, value)
    if value == nil or value == "" then return end
    local text = tostring(value)
    for i = 1, #list do
        if tostring(list[i]) == text then return end
    end
    list[#list + 1] = value
end

local function PreferUuid(current, incoming)
    if current == nil or current == "" then return incoming end
    if incoming == nil or incoming == "" then return current end
    local cur = tostring(current)
    local inc = tostring(incoming)
    if cur:match("^%d+$") and not inc:match("^%d+$") then return incoming end
    if inc:match("^%d+$") and not cur:match("^%d+$") then return current end
    return current
end

local function AddSourceEntries(current, meta, fallbackUuid)
    if type(meta.sources) == "table" then
        for _, sourceName in ipairs(meta.sources) do
            if sourceName ~= nil and sourceName ~= "" then
                AddUnique(current.sources, sourceName)
                if current.sourceIds[sourceName] == nil then
                    current.sourceIds[sourceName] = fallbackUuid
                end
            end
        end
        return
    end
    if meta.source ~= nil and meta.source ~= "" then
        local text = tostring(meta.source)
        if not string.find(text, ",", 1, true) then
            AddUnique(current.sources, text)
            if current.sourceIds[text] == nil then
                current.sourceIds[text] = fallbackUuid
            end
        end
    end
end

local function MergeResourceMeta(current, incoming)
    if not current then return incoming end
    if not incoming then return current end

    current.sources = current.sources or {}
    current.sourceIds = current.sourceIds or {}
    current.aliasIds = current.aliasIds or {}

    -- current.sources is authoritative; never feed the joined `source`
    -- display string back into it (that duplicated "A,B" entries on every merge).
    AddSourceEntries(current, incoming, incoming.uuid)

    for _, value in ipairs(incoming.aliasIds or {}) do AddUnique(current.aliasIds, value) end
    AddUnique(current.aliasIds, current.uuid)
    AddUnique(current.aliasIds, current.id)
    AddUnique(current.aliasIds, current.cfgId)
    AddUnique(current.aliasIds, incoming.uuid)
    AddUnique(current.aliasIds, incoming.id)
    AddUnique(current.aliasIds, incoming.cfgId)

    local preferred = incoming.source == "UGCMapResource" and incoming.uuid or PreferUuid(current.uuid, incoming.uuid)
    current.uuid = preferred
    current.id = preferred
    if current.cfgId == nil then current.cfgId = incoming.cfgId end
    if current.resourceID == nil then current.resourceID = incoming.resourceID end

    local fields = {
        "uniqueID", "name", "assetType", "assetTypeId", "resType",
        "firstClassify", "firstClassifyString", "secondClassify", "secondClassifyString",
        "folderIdx", "fileType", "fileName", "firstClassId", "prefabType",
        "materialType", "editTypeStr", "isOwner", "resourceStatus", "sourceId",
    }
    for _, field in ipairs(fields) do
        if (current[field] == nil or current[field] == "") and incoming[field] ~= nil then
            current[field] = incoming[field]
        end
    end
    current.source = table.concat(current.sources, ",")
    return current
end

local function IsWeakIdentity(meta)
    local uuid = meta.uuid
    if uuid == nil then return true end
    local text = tostring(uuid)
    return text == "" or text:match("^%d+$") ~= nil
end

local function CandidateKeys(meta)
    local keys = {}
    local nameKeys = {}
    local function add(prefix, value)
        if value == nil then return end
        local text = tostring(value)
        if text == "" then return end
        keys[#keys + 1] = prefix .. text
    end
    for _, alias in ipairs(meta.aliasIds or {}) do add("id|", alias) end
    add("id|", meta.uuid)
    add("id|", meta.id)
    if meta.cfgId ~= nil then add("cfg|", meta.cfgId) end

    local name = meta.name and tostring(meta.name) or ""
    if name ~= "" and meta.assetTypeId ~= nil then
        nameKeys[#nameKeys + 1] = table.concat({
            "name", name, tostring(meta.assetTypeId), tostring(meta.firstClassify or ""),
        }, "|")
        nameKeys[#nameKeys + 1] = table.concat({
            "name_type", name, tostring(meta.assetTypeId),
        }, "|")
    end
    return keys, nameKeys
end

local function DedupeMetas(candidates)
    local groups = {}
    local byKey = {}
    local byName = {}
    local weakGroup = {}
    for _, meta in ipairs(candidates) do
        if meta.assetTypeId ~= nil and (meta.uuid ~= nil or meta.name ~= nil) then
            local keys, nameKeys = CandidateKeys(meta)
            local weak = IsWeakIdentity(meta)
            local targetIndex
            for _, key in ipairs(keys) do
                local found = byKey[key]
                if found and not targetIndex then targetIndex = found end
            end
            if not targetIndex then
                for _, key in ipairs(nameKeys) do
                    local found = byName[key]
                    if found and (weak or weakGroup[found]) and not targetIndex then
                        targetIndex = found
                    end
                end
            end
            local group
            if targetIndex then
                group = groups[targetIndex]
                MergeResourceMeta(group, meta)
                if not weak then weakGroup[targetIndex] = false end
            else
                meta.sources = {}
                meta.sourceIds = meta.sourceIds or {}
                meta.aliasIds = meta.aliasIds or {}
                if meta.source then
                    AddUnique(meta.sources, meta.source)
                    meta.sourceIds[meta.source] = meta.uuid
                end
                if meta.uuid ~= nil and #meta.aliasIds == 0 then AddUnique(meta.aliasIds, meta.uuid) end
                groups[#groups + 1] = meta
                targetIndex = #groups
                group = meta
                weakGroup[targetIndex] = weak
            end
            for _, key in ipairs(keys) do
                if byKey[key] == nil then byKey[key] = targetIndex end
            end
            for _, key in ipairs(nameKeys) do
                if byName[key] == nil then byName[key] = targetIndex end
            end
            if group.source and #group.sources <= 1 then
                group.source = table.concat(group.sources, ",")
            end
        end
    end
    return groups
end

local function CollectAliases(data, meta)
    local aliases = {}
    local function add(value)
        if value == nil or value == "" then return end
        AddUnique(aliases, value)
    end
    if meta then
        add(meta.uuid)
        add(meta.id)
        add(meta.resourceID)
        add(meta.cfgId)
        for _, value in ipairs(meta.aliasIds or {}) do add(value) end
    end
    if type(data) == "table" then
        add(data.resourceID)
        add(data.id)
        add(data.resId)
        if type(data.uuid) == "table" then add(data.uuid.uuid) else add(data.uuid) end
    end
    return aliases
end

local function AliasLookupSet(aliases)
    local set = {}
    for _, value in ipairs(aliases) do
        if value ~= nil and value ~= "" then set[tostring(value)] = true end
    end
    return set
end

local function RowMatchesAliasSet(row, set)
    if type(row) ~= "table" then return false end
    local candidates = { row.resourceID, row.id, row.resId, row.uniqueID }
    if type(row.uuid) == "table" then
        candidates[#candidates + 1] = row.uuid.uuid
    else
        candidates[#candidates + 1] = row.uuid
    end
    for _, value in pairs(candidates) do
        if value ~= nil and set[tostring(value)] then return true end
    end
    return false
end

local function GetCurrentOwidSafe(args)
    if args and args.owid then return args.owid end
    if type(M.get_current_owid) == "function" then
        local ok, value = pcall(M.get_current_owid)
        if ok and value then return value end
    end
    if WorldMgr and WorldMgr.getFromWorldID then
        local ok, value = pcall(WorldMgr.getFromWorldID, WorldMgr)
        if ok and value then return value end
    end
    return nil
end

local function DeletePrefabCascade(uuid, aliases, args, prefabHint)
    local result = {
        prefab_deleted = false,
        prefab_memory_deleted = false,
        libdir = args and args.libdir or nil,
        disk_cleaned = false,
        editor_detached = false,
        project_lib_cleaned = false,
        async_save_cancelled = false,
    }
    if type(M.DetachPrefabEditor) == "function" then
        local detachOk, detach = pcall(M.DetachPrefabEditor, uuid, args and args.libdir or nil)
        if detachOk and type(detach) == "table" then
            result.editor_detached = detach.editor_detached == true
            result.project_lib_cleaned = detach.project_lib_cleaned == true
            result.async_save_cancelled = detach.async_save_cancelled == true
        end
    end
    local mgr = safe_instance("ScenePrefabMgr", "ScenePrefabMgr not available")
    local target = uuid ~= nil and tostring(uuid) or ""
    if mgr and type(mgr.LibDB) == "table" then
        for libdir, bucket in pairs(mgr.LibDB) do
            if type(bucket) == "table" then
                for key, prefab in pairs(bucket) do
                    local candidate = type(prefab) == "table" and prefab.uuid or key
                    if candidate ~= nil and tostring(candidate) == target then
                        local ok, deleted = pcall(function()
                            return mgr:DeletePrefab(libdir, candidate)
                        end)
                        result.libdir = result.libdir or libdir
                        result.prefab_memory_deleted = ok
                        result.prefab_deleted = ok and deleted ~= false
                        break
                    end
                end
            end
        end
    end
    if mgr and mgr.curPrefab and tostring(mgr.curPrefab.uuid) == target then
        pcall(function() mgr.curPrefab = nil end)
    end
    if not result.prefab_deleted then
        local fileMgr = safe_instance("SceneTreeFileMgr", "SceneTreeFileMgr not available")
        if fileMgr and fileMgr.DeleteFile then
            local ok = pcall(function()
                return fileMgr:DeleteFile(uuid, UgcAssetType and UgcAssetType.PREFAB or 1)
            end)
            result.prefab_deleted = ok
            result.disk_cleaned = ok
        end
    end
    if prefabHint and prefabHint.libdir and not result.libdir then
        result.libdir = prefabHint.libdir
    end
    return result
end

local function DeleteUiProjectCascade(uuid, args)
    local result = {
        ui_project_cleaned = false,
        disk_cleaned = false,
        deleted_paths = {},
        editor_detached = false,
    }
    if uuid == nil then return result end
    local uiid = tostring(uuid)

    local modelMgr = safe_instance("UIEditorModelManager", "UIEditorModelManager not available")
    if modelMgr then
        local dev = rawget(_G, "g_developerUI")
        local view = type(dev) == "table" and dev.uiEditorNode or nil
        local openUiid = type(modelMgr.data) == "table" and modelMgr.data.currentOpenUiid or nil
        local viewMatches = type(view) == "table" and view._exited ~= true
            and tostring(view.uiid or "") == uiid
        if viewMatches or (openUiid ~= nil and tostring(openUiid) == uiid) then
            if type(modelMgr.data) == "table" then modelMgr.data.currentOpenUiid = nil end
            if type(modelMgr.data) == "table" and type(modelMgr.data.record) == "table"
                and UIEditorDef and UIEditorDef.UIEDITOR_LIB_TYPE then
                local editorType = UIEditorDef.UIEDITOR_LIB_TYPE.EDITOR
                local editorRecord = modelMgr.data.record[editorType]
                if type(editorRecord) == "table" then
                    local kept = {}
                    for _, model in ipairs(editorRecord) do
                        local mid = type(model) == "table" and model.getUiid
                            and model:getUiid() or nil
                        if tostring(mid) ~= uiid then kept[#kept + 1] = model end
                    end
                    modelMgr.data.record[editorType] = kept
                end
            end
            if type(view) == "table" and viewMatches then
                pcall(function()
                    if type(view.cancelSaveWait) == "function" then view:cancelSaveWait() end
                end)
                pcall(function()
                    if type(view.OnExit) == "function" then view:OnExit() end
                end)
                pcall(function()
                    if type(view.removeFromParent) == "function" then view:removeFromParent() end
                end)
                result.editor_detached = true
            end
            pcall(function()
                if type(dev) == "table" and type(dev.uiEditorNode) == "table"
                    and tostring(dev.uiEditorNode.uiid or "") == uiid then
                    dev.uiEditorNode = nil
                end
            end)
            pcall(function()
                local uiEditorMgr = rawget(_G, "UIEditorMgr")
                if uiEditorMgr and type(uiEditorMgr.CloseProject) == "function" then
                    uiEditorMgr:CloseProject()
                end
            end)
        end
        local ok1 = pcall(function()
            if modelMgr.delModOrMapModel then modelMgr:delModOrMapModel(uiid) end
        end)
        local ok2 = pcall(function()
            if modelMgr.delTotalModel then modelMgr:delTotalModel(uiid) end
        end)
        result.ui_project_cleaned = ok1 or ok2
    end

    local uiObjectMgr = safe_instance("UIObjectMgr", "UIObjectMgr not available")
    if uiObjectMgr and uiObjectMgr.DeleteUIProject then
        local ok = pcall(function() uiObjectMgr:DeleteUIProject(uiid) end)
        if ok then result.ui_project_cleaned = true end
    end

    local owid = GetCurrentOwidSafe(args)
    local paths = {}
    if owid then
        paths[#paths + 1] = string.format("data/w%s/customui/userdefault/%s", tostring(owid), uiid)
        paths[#paths + 1] = string.format("w%s/customui/userdefault/%s", tostring(owid), uiid)
    end
    paths[#paths + 1] = "data/customui/userdefault/" .. uiid
    paths[#paths + 1] = "customui/userdefault/" .. uiid

    local fs = safe_instance("UgcFileSystem", "UgcFileSystem not available")
    for _, path in ipairs(paths) do
        local ok = false
        if fs and fs.DeleteDir then
            ok = pcall(function() fs:DeleteDir(path) end)
        elseif gFunc_deleteStdioDir then
            ok = pcall(gFunc_deleteStdioDir, path)
        end
        if ok then
            result.disk_cleaned = true
            result.deleted_paths[#result.deleted_paths + 1] = path
        end
    end
    return result
end

local function DeleteAiProjectCascade(uuid, args)
    local result = { ai_project_cleaned = false, disk_cleaned = false, libdir = nil }
    if uuid == nil then return result end
    local treeid = tostring(uuid)
    local mgr = safe_instance("AIProjectManager", "AIProjectManager not available")
    if mgr then
        if type(mgr.LibDB) == "table" then
            for libdir, libs in pairs(mgr.LibDB) do
                if type(libs) == "table" then
                    for _, project in pairs(libs) do
                        local pid = type(project) == "table"
                            and (project.uuid or (project.GetUUID and project:GetUUID())) or nil
                        if pid ~= nil and tostring(pid) == treeid then
                            result.libdir = libdir
                            break
                        end
                    end
                end
            end
        end
        local libdir = result.libdir or (args and args.libdir)
            or (type(mgr.GetProjectDirByTreeid) == "function"
                and select(2, pcall(function() return mgr:GetProjectDirByTreeid(treeid) end)) or nil)
        if libdir and mgr.DeleteProject then
            local ok = pcall(function() return mgr:DeleteProject(libdir, treeid) end)
            result.ai_project_cleaned = ok
            result.disk_cleaned = ok
        end
    end

    local owid = GetCurrentOwidSafe(args)
    local paths = {}
    if result.libdir then paths[#paths + 1] = tostring(result.libdir) .. "/" .. treeid end
    if owid then
        paths[#paths + 1] = string.format("data/w%s/CustomAI/%s", tostring(owid), treeid)
        paths[#paths + 1] = string.format("w%s/CustomAI/%s", tostring(owid), treeid)
    end
    paths[#paths + 1] = "data/CustomAI/" .. treeid
    paths[#paths + 1] = "CustomAI/" .. treeid

    local fs = safe_instance("UgcFileSystem", "UgcFileSystem not available")
    for _, path in ipairs(paths) do
        if fs and fs.DeleteDir then pcall(function() fs:DeleteDir(path) end) end
    end

    local dataMgr = GetResourceDataMgrLocal()
    if dataMgr and dataMgr.LoadAiTreeData then pcall(function() dataMgr:LoadAiTreeData() end) end
    return result
end

local function NormalizeAssetKind(raw)
    if raw == nil or raw == "" then return nil end
    local key = string.lower(string.gsub(tostring(raw), "[%s_%-]", ""))
    if key == "aitree" or key == "ai" or key == "aiproject" then return "ai_tree" end
    if key == "uiproject" then return "ui_project" end
    if key == "uitemplate" or key == "template" or key == "usertemplate" then return "ui_template" end
    if key == "tablevar" or key == "var" or key == "variable" then return "table_var" end
    if key == "resource" or key == "auto" then return "resource" end
    return nil
end

local function FindAiProjectInfo(uuid)
    if uuid == nil then return nil end
    local treeid = tostring(uuid)
    local mgr = safe_instance("AIProjectManager", "AIProjectManager not available")
    if not mgr then return nil end
    if type(mgr.LibDB) == "table" then
        for libdir, projects in pairs(mgr.LibDB) do
            if type(projects) == "table" then
                for _, project in pairs(projects) do
                    local pid = type(project) == "table"
                        and (project.uuid
                            or (type(project.GetUUID) == "function" and project:GetUUID()))
                        or nil
                    if pid ~= nil and tostring(pid) == treeid then
                        local name = type(project) == "table" and (project.name or project.Name) or nil
                        return { mgr = mgr, libdir = libdir, project = project, name = name }
                    end
                end
            end
        end
    end
    if type(mgr.GetProjectDirByTreeid) == "function" then
        local ok, libdir = pcall(function() return mgr:GetProjectDirByTreeid(treeid) end)
        if ok and libdir ~= nil and libdir ~= "" then
            return { mgr = mgr, libdir = libdir, project = nil, name = nil }
        end
    end
    return nil
end

local function FindUiTemplateInfo(uuid)
    if uuid == nil then return nil end
    local uiid = tostring(uuid)
    local modelMgr = safe_instance("UIEditorModelManager", "UIEditorModelManager not available")
    if modelMgr and type(modelMgr.getTemplateModel) == "function" then
        local ok, model = pcall(function() return modelMgr:getTemplateModel(uiid) end)
        if ok and model ~= nil then
            local name = type(model) == "table"
                and ((model.data and model.data.name)
                    or (type(model.getName) == "function" and model:getName()))
                or nil
            return { model = model, name = name, modelMgr = modelMgr }
        end
    end
    if UIProjectLibMgr and type(UIProjectLibMgr.GetProjcet) == "function" then
        local tempType = rawget(_G, "UILIBTYPE_TEMP_USER") or 4
        local ok, project = pcall(function() return UIProjectLibMgr:GetProjcet(tempType, uiid) end)
        if ok and project ~= nil then
            local name = type(project.GetName) == "function" and project:GetName() or project.name
            return { model = project, name = name, modelMgr = modelMgr }
        end
    end
    local paths = { "data/customui/template_user/" .. uiid, "customui/template_user/" .. uiid }
    if type(gFunc_isStdioFileExist) == "function" then
        for _, path in ipairs(paths) do
            local ok, exists = pcall(gFunc_isStdioFileExist, path)
            if ok and exists then
                return { model = nil, name = nil, modelMgr = modelMgr }
            end
        end
    end
    return nil
end

local function DeleteUiTemplateCascade(uuid, args)
    local result = { ui_template_cleaned = false, disk_cleaned = false, deleted_paths = {} }
    if uuid == nil then return result end
    local uiid = tostring(uuid)
    local modelMgr = safe_instance("UIEditorModelManager", "UIEditorModelManager not available")
    if modelMgr and type(modelMgr.delTemplateModel) == "function" then
        local ok = pcall(function() modelMgr:delTemplateModel(uiid) end)
        result.ui_template_cleaned = ok
    end
    if not result.ui_template_cleaned and UIProjectLibMgr
        and type(UIProjectLibMgr.DeleteProject) == "function" then
        local tempType = rawget(_G, "UILIBTYPE_TEMP_USER") or 4
        local ok = pcall(function() UIProjectLibMgr:DeleteProject(tempType, uiid) end)
        if ok then result.ui_template_cleaned = true end
    end
    local paths = { "data/customui/template_user/" .. uiid, "customui/template_user/" .. uiid }
    local fs = safe_instance("UgcFileSystem", "UgcFileSystem not available")
    for _, path in ipairs(paths) do
        local ok = false
        if fs and fs.DeleteDir then
            ok = pcall(function() fs:DeleteDir(path) end)
        elseif type(gFunc_deleteStdioDir) == "function" then
            ok = pcall(gFunc_deleteStdioDir, path)
        end
        if ok then
            result.disk_cleaned = true
            result.deleted_paths[#result.deleted_paths + 1] = path
        end
    end
    local _ = args
    return result
end

local function FindTableVarInfo(uuid)
    if uuid == nil then return nil end
    local varid = tostring(uuid)
    local vm = safe_instance("VarMgr", "VarMgr not available")
    if not vm then return nil end
    local def = nil
    if type(vm.GetDef) == "function" then
        local ok, value = pcall(function() return vm:GetDef(varid) end)
        if ok then def = value end
    end
    if def == nil and type(vm.defDatas) == "table" then def = vm.defDatas[varid] end
    if def == nil then return nil end
    local name = type(def) == "table" and (def.name or def.Name) or nil
    return { mgr = vm, def = def, name = name }
end

local function DeleteTableVarCascade(uuid, args)
    local result = { table_var_deleted = false, name = nil }
    local info = FindTableVarInfo(uuid)
    if not info then return result end
    result.name = info.name
    local vm = info.mgr
    if type(vm.DelVar) ~= "function" then return result end
    local ok, deleted = pcall(function() return vm:DelVar(tostring(uuid)) end)
    local stillThere = FindTableVarInfo(uuid) ~= nil
    result.table_var_deleted = ok and deleted ~= false and not stillThere
    local _ = args
    return result
end

local function DeleteResourceCascade(args, data, meta, extra)
    args = args or {}
    extra = extra or {}
    EnsureGlobals()
    meta = meta or ToResourceMeta(data, nil) or {}
    local uuid = args.uuid or meta.uuid or meta.id or (data and (data.resourceID or data.id or data.resId))
    local aliases = CollectAliases(data, meta)
    local aliasSet = AliasLookupSet(aliases)
    if uuid ~= nil then aliasSet[tostring(uuid)] = true end

    local assetTypeId = meta.assetTypeId or (data and (data.assetType or data.Type)) or nil
    local requestedKind = extra.kind or "resource"
    local isUiTemplate = requestedKind == "ui_template"
    local isUi = not isUiTemplate and (requestedKind == "ui_project"
        or IsUiResource(meta) or IsUiResource(data or {}))
    local isPrefab = not isUi
        and (extra.prefab ~= nil or (UgcAssetType and assetTypeId == UgcAssetType.PREFAB))
    local isAi = requestedKind == "ai_tree"
        or (UgcAssetType and assetTypeId == UgcAssetType.AI)

    local result = {
        uuid = uuid,
        aliases = aliases,
        resource_cleaned = false,
        map_cleaned = false,
        prefab_deleted = false,
        prefab_memory_deleted = false,
        editor_detached = false,
        project_lib_cleaned = false,
        async_save_cancelled = false,
        ui_project_cleaned = false,
        ui_template_cleaned = false,
        ai_project_cleaned = false,
        disk_cleaned = false,
        resource_rows_deleted = 0,
        libdir = args.libdir or extra.libdir,
    }

    if isPrefab then
        local prefabResult = DeletePrefabCascade(uuid, aliases, args, extra)
        result.prefab_deleted = prefabResult.prefab_deleted
        result.prefab_memory_deleted = prefabResult.prefab_memory_deleted
        result.editor_detached = prefabResult.editor_detached == true
        result.project_lib_cleaned = prefabResult.project_lib_cleaned == true
        result.async_save_cancelled = prefabResult.async_save_cancelled == true
        result.disk_cleaned = result.disk_cleaned or prefabResult.disk_cleaned
        result.libdir = result.libdir or prefabResult.libdir
        if prefabResult.prefab_deleted then result.resource_cleaned = true end
    end

    if isUiTemplate then
        local templateResult = DeleteUiTemplateCascade(uuid, args)
        result.ui_template_cleaned = templateResult.ui_template_cleaned
        result.disk_cleaned = result.disk_cleaned or templateResult.disk_cleaned
        result.deleted_paths = templateResult.deleted_paths
        if templateResult.ui_template_cleaned then result.resource_cleaned = true end
    elseif isUi then
        local uiResult = DeleteUiProjectCascade(uuid, args)
        result.ui_project_cleaned = uiResult.ui_project_cleaned
        result.editor_detached = uiResult.editor_detached == true
        result.disk_cleaned = result.disk_cleaned or uiResult.disk_cleaned
        result.deleted_paths = uiResult.deleted_paths
    end

    if isAi then
        local aiResult = DeleteAiProjectCascade(uuid, args)
        result.ai_project_cleaned = aiResult.ai_project_cleaned
        result.disk_cleaned = result.disk_cleaned or aiResult.disk_cleaned
    end

    local mapMgr = safe_instance("UGCMapResourceMgr", "UGCMapResourceMgr not available")
    if mapMgr and mapMgr.DeleteAsset then
        local mapOk = false
        for _, alias in ipairs(aliases) do
            local ok = pcall(function()
                mapMgr:DeleteAsset(alias, assetTypeId or (UgcAssetType and UgcAssetType.PREFAB) or 1)
            end)
            if ok then mapOk = true end
        end
        if uuid ~= nil then
            local ok = pcall(function()
                mapMgr:DeleteAsset(uuid, assetTypeId or (UgcAssetType and UgcAssetType.PREFAB) or 1)
            end)
            if ok then mapOk = true end
        end
        result.map_cleaned = mapOk
        result.resource_cleaned = result.resource_cleaned or mapOk
    end

    local dataMgr = GetResourceDataMgrLocal()
    if dataMgr then
        local rows = {}
        local seen = {}
        local function addRow(row)
            if type(row) == "table" and not seen[row] then
                seen[row] = true
                rows[#rows + 1] = row
            end
        end
        if type(dataMgr.datas) == "table" then
            for _, row in pairs(dataMgr.datas) do
                if RowMatchesAliasSet(row, aliasSet) then addRow(row) end
            end
        end
        local found = FindAllResourceRows(uuid)
        for _, row in ipairs(found or {}) do addRow(row) end
        if type(data) == "table" then addRow(data) end

        for _, row in ipairs(rows) do
            local libraryId = row.libraryId or dataMgr.curLibrary
            local removed = false
            if dataMgr.DeleteResourceData and row.uniqueID and row.resourceID then
                local ok = pcall(function()
                    dataMgr:DeleteResourceData({ row }, libraryId)
                end)
                removed = ok
            end
            if not removed and dataMgr.DeleteResDataByuniqueID and row.uniqueID then
                local ok = pcall(function()
                    dataMgr:DeleteResDataByuniqueID(
                        row.uniqueID, libraryId, row.firstClassify, row.secondClassify)
                end)
                removed = ok
            end
            if type(dataMgr.datas) == "table" then
                local stillThere = false
                for _, current in pairs(dataMgr.datas) do
                    if current == row then stillThere = true break end
                end
                if stillThere then
                    for key, current in pairs(dataMgr.datas) do
                        if current == row then
                            dataMgr.datas[key] = nil
                            removed = true
                            break
                        end
                    end
                end
            end
            if removed then
                result.resource_rows_deleted = result.resource_rows_deleted + 1
                result.resource_cleaned = true
            end
        end
    end

    if not result.resource_cleaned then
        result.resource_cleaned = result.prefab_deleted == true
            or result.prefab_memory_deleted == true
            or result.ui_project_cleaned == true
            or result.ui_template_cleaned == true
            or result.ai_project_cleaned == true
    end
    return result
end

M.DeleteResourceCascade = DeleteResourceCascade
M.IsUiResource = M.IsUiResource or IsUiResource

MiniWorldMCP.register('list_resources', with_session(function(args)
    args = args or {}

    if args.uuid and args.uuid ~= "" then
        local data, source = FindResourceByIdLocal(args.uuid)
        if not data then
            return make_success({ found = false, uuid = args.uuid })
        end
        local out = {
            found = true,
            uuid = args.uuid,
            source = source,
            resource = ToResourceMeta(data, source),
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
    local candidates = {}

    for uuid, data in pairs(dataMgr.datas or {}) do
        if type(data) == "table" and MatchesResourceFilter(data, args) then
            local meta = ToResourceMeta(data, "ResourceDataMgr")
            if meta then
                if dedupe then
                    local assetType = meta.assetTypeId
                    if assetType ~= nil then
                        candidates[#candidates + 1] = meta
                    end
                else
                    candidates[#candidates + 1] = meta
                end
            end
            local _ = uuid
        end
    end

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
                            if meta then candidates[#candidates + 1] = meta end
                        end
                    end
                end
            end
        end
    end

    local rawTotal = #candidates
    local list = dedupe and DedupeMetas(candidates) or candidates

    local function ResourceSortKey(meta)
        return {
            tostring(meta.name or ""),
            tostring(meta.uuid or meta.id or ""),
            tostring(meta.assetTypeId or meta.assetType or ""),
            tostring(meta.source or ""),
            tostring(meta.uniqueID or meta.resourceID or ""),
        }
    end
    table.sort(list, function(a, b)
        local ak = ResourceSortKey(a)
        local bk = ResourceSortKey(b)
        for i = 1, #ak do
            if ak[i] ~= bk[i] then return ak[i] < bk[i] end
        end
        return false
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
        resources = JsonArray(out),
        total = total,
        raw_total = rawTotal,
        returned = #out,
        offset = offset,
        deduped = dedupe,
    })
end))

MiniWorldMCP.register('wait_saved', with_session(function(args)
    args = args or {}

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

    if args.uuid and args.uuid ~= "" then
        local data, source = FindResourceByIdLocal(args.uuid)
        return make_success({
            ready = data ~= nil,
            found = data ~= nil,
            source = source,
            resource = ToResourceMeta(data, source),
        })
    end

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
                local key = meta and tostring(meta.uuid)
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
        resources = JsonArray(out),
        total = #list,
        returned = #out,
    })
end))

MiniWorldMCP.register('delete_resource', with_session(function(args)
    if not args or args.confirm ~= true then
        return make_error("delete_resource requires confirm=true", "CONFIRM_REQUIRED")
    end

    if not args.uuid or args.uuid == "" then
        return make_error("uuid required", "INVALID_PARAMS")
    end

    EnsureGlobals()
    local uuid = args.uuid
    local requested_kind = "resource"
    if args.asset_kind ~= nil and args.asset_kind ~= "" then
        local parsed = NormalizeAssetKind(args.asset_kind)
        if not parsed then
            return make_error("unknown asset_kind: " .. tostring(args.asset_kind), "INVALID_PARAMS")
        end
        requested_kind = parsed
    end

    local data, source = FindResourceByIdLocal(uuid)
    local meta = data and ToResourceMeta(data, source) or nil
    local is_prefab = meta ~= nil and UgcAssetType ~= nil and meta.assetTypeId == UgcAssetType.PREFAB
    local is_ui_project = data ~= nil
        and (IsUiResource(meta or {}) or IsUiResource(data))
    -- Internal guard for the delete_asset kind=prefab fallback: that path may
    -- only ever touch a real PREFAB resource, never another resource type that
    -- happens to share the uuid argument (including UI projects backed by a
    -- PREFAB asset row).
    if args._prefab_only == true then
        if not meta or not is_prefab or is_ui_project then
            return make_error("resource is not a PREFAB: " .. tostring(uuid), "NOT_FOUND")
        end
    end
    if requested_kind == "resource" and is_ui_project then
        return make_error(
            "UI projects should be deleted with delete_asset kind=ui_project",
            "INVALID_PARAMS")
    end
    if requested_kind == "resource" and is_prefab and args.allow_prefab ~= true then
        return make_error("PREFAB resources should be deleted with delete_prefab", "INVALID_PARAMS")
    end

    local resolved_kind = requested_kind
    local ai_info, template_info, var_info
    if resolved_kind == "resource" and not data then
        ai_info = FindAiProjectInfo(uuid)
        if ai_info then
            resolved_kind = "ai_tree"
        else
            template_info = FindUiTemplateInfo(uuid)
            if template_info then
                resolved_kind = "ui_template"
            else
                var_info = FindTableVarInfo(uuid)
                if var_info then resolved_kind = "table_var" end
            end
        end
    elseif resolved_kind == "ai_tree" then
        ai_info = FindAiProjectInfo(uuid)
    elseif resolved_kind == "ui_template" then
        template_info = FindUiTemplateInfo(uuid)
        if not template_info and is_ui_project then
            resolved_kind = "ui_project"
        end
    elseif resolved_kind == "ui_project" then
        if not is_ui_project then
            return make_error("UI project not found: " .. tostring(uuid), "NOT_FOUND")
        end
    elseif resolved_kind == "table_var" then
        var_info = FindTableVarInfo(uuid)
    end

    if resolved_kind == "ai_tree" and not ai_info then
        return make_error("AI tree not found: " .. tostring(uuid), "NOT_FOUND")
    end
    if resolved_kind == "ui_template" and not template_info then
        return make_error("UI template not found: " .. tostring(uuid)
            .. " (for a UI project use delete_asset kind=ui_project)", "NOT_FOUND")
    end
    if resolved_kind == "table_var" and not var_info then
        return make_error("table variable not found: " .. tostring(uuid), "NOT_FOUND")
    end
    if resolved_kind == "resource" and not data then
        return make_error("resource not found: " .. tostring(uuid), "NOT_FOUND")
    end

    local name = meta and meta.name or nil
    if not name and ai_info then name = ai_info.name end
    if not name and template_info then name = template_info.name end
    if not name and var_info then name = var_info.name end
    if args.safe_name_prefix and args.safe_name_prefix ~= "" then
        local name_text = tostring(name or "")
        if string.sub(name_text, 1, #args.safe_name_prefix) ~= args.safe_name_prefix then
            return make_error("resource name does not match safe_name_prefix: "
                .. tostring(args.safe_name_prefix), "INVALID_PARAMS")
        end
    end

    if resolved_kind == "table_var" then
        local var_result = DeleteTableVarCascade(uuid, args)
        if not var_result.table_var_deleted then
            return make_error("failed to delete table variable: " .. tostring(uuid), "EXEC_FAILED")
        end
        return make_success({
            deleted = true,
            kind = "table_var",
            id = tostring(uuid),
            uuid = tostring(uuid),
            name = var_result.name,
            table_var_deleted = true,
        })
    end

    local cascade
    if data then
        cascade = DeleteResourceCascade(args, data, meta, { kind = resolved_kind })
    else
        cascade = {
            uuid = uuid,
            aliases = { uuid },
            resource_cleaned = false,
            map_cleaned = false,
            prefab_deleted = false,
            prefab_memory_deleted = false,
            editor_detached = false,
            project_lib_cleaned = false,
            async_save_cancelled = false,
            ui_project_cleaned = false,
            ui_template_cleaned = false,
            ai_project_cleaned = false,
            disk_cleaned = false,
            resource_rows_deleted = 0,
            libdir = args.libdir,
        }
        if resolved_kind == "ai_tree" then
            local ai_args = {
                libdir = (ai_info and ai_info.libdir) or args.libdir,
                owid = args.owid,
            }
            local ai_result = DeleteAiProjectCascade(uuid, ai_args)
            cascade.ai_project_cleaned = ai_result.ai_project_cleaned
            cascade.disk_cleaned = cascade.disk_cleaned or ai_result.disk_cleaned
            cascade.libdir = cascade.libdir or ai_result.libdir
            cascade.resource_cleaned = cascade.ai_project_cleaned or cascade.disk_cleaned
        elseif resolved_kind == "ui_template" then
            local template_result = DeleteUiTemplateCascade(uuid, args)
            cascade.ui_template_cleaned = template_result.ui_template_cleaned
            cascade.disk_cleaned = cascade.disk_cleaned or template_result.disk_cleaned
            cascade.deleted_paths = template_result.deleted_paths
            cascade.resource_cleaned = cascade.ui_template_cleaned or cascade.disk_cleaned
        end
    end

    return make_success({
        deleted = true,
        kind = resolved_kind,
        resource = meta,
        prefab_deleted = cascade.prefab_deleted,
        prefab_memory_deleted = cascade.prefab_memory_deleted,
        editor_detached = cascade.editor_detached == true,
        project_lib_cleaned = cascade.project_lib_cleaned == true,
        async_save_cancelled = cascade.async_save_cancelled == true,
        map_cleaned = cascade.map_cleaned,
        resource_cleaned = cascade.resource_cleaned,
        resource_rows_deleted = cascade.resource_rows_deleted or 0,
        ui_project_cleaned = cascade.ui_project_cleaned,
        ui_template_cleaned = cascade.ui_template_cleaned == true,
        ai_project_cleaned = cascade.ai_project_cleaned,
        disk_cleaned = cascade.disk_cleaned,
        libdir = cascade.libdir,
    })
end))
