-- 24_tools_resource_io.lua — resource import (local/other map/cloud) and cloud upload.
--
-- Registers: list_resource_sources, list_resource_source_items, list_cloud_resources,
--            import_local_resource, import_resource_from_map, import_resource_from_cloud,
--            upload_resource_to_cloud, resource_job_status, resource_transfer_chunk.
--
-- The game already owns every step of these flows in the 3.0 resource library:
-- ResourceImportV3/UGCResourceServerV3:UploadFile for local files,
-- ResourceFunction:ImportFromMapV3/UGCMapResourceMgr:ImportFromMap for other maps,
-- ResourceCloudData:ImportResToMap for cloud resources and
-- UGCMapResourceUpload:UpdateResouceListV3/UGCResourceServer:UploadResource for
-- uploading back to the cloud.  This module only resolves arguments, stages host
-- files, tracks the async callbacks as jobs and reports structured results.

local MiniWorldMCP = M.MiniWorldMCP
local make_success = M.make_success
local make_error = M.make_error
local JsonArray = M.JsonArray

local MAX_JOBS = 16
local MAX_UPLOADS = 20
local MAX_TRANSFER_CHUNKS = 256

local jobs = {}
local job_order = {}
local job_seq = 0
local transfers = {}

local B64_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
local B64_LOOKUP = {}
for index = 1, #B64_CHARS do
    B64_LOOKUP[B64_CHARS:sub(index, index)] = index - 1
end

local function ensure_globals()
    if type(M.EnsureGlobals) == "function" then
        pcall(M.EnsureGlobals)
    end
    if not UgcAssetType then
        pcall(require, "luascript.ugc.resource.UGCResourceDef")
    end
    if not SceneEditorResourceDef then
        pcall(require, "miniui.module.ugc.resourcelib.ui.common.sceneeditordef")
    end
    if not ResourceDef then
        pcall(require, "miniui.module.ugc.resource.common.resourcedef")
    end
end

local function get_inst(name)
    local inst
    if type(UGCGetInst) == "function" then
        local ok, value = pcall(UGCGetInst, name)
        if ok and value ~= nil then inst = value end
    end
    if inst == nil and type(GetInst) == "function" then
        local ok, value = pcall(GetInst, name)
        if ok then inst = value end
    end
    return inst
end

local function call_method(obj, name, ...)
    if obj == nil then return false, nil end
    local fn = obj[name]
    if type(fn) ~= "function" then return false, nil end
    local args = { ... }
    return pcall(function()
        return fn(obj, unpack(args))
    end)
end

local function safe_bool(obj, name)
    local ok, value = call_method(obj, name)
    return ok and value == true
end

local function safe_number(obj, name)
    local ok, value = call_method(obj, name)
    if ok and type(value) == "number" then return value end
    return nil
end

local function safe_string(obj, name)
    local ok, value = call_method(obj, name)
    if ok and value ~= nil then return tostring(value) end
    return nil
end

local function get_map_mgr()
    return get_inst("UGCMapResourceMgr")
end

local function get_cur_map(mgr)
    local map_mgr = mgr or get_map_mgr()
    if not map_mgr or type(map_mgr.GetCurMap) ~= "function" then return nil end
    local ok, value = pcall(function() return map_mgr:GetCurMap() end)
    if ok then return value end
    return nil
end

local function get_cur_owid(mgr)
    local cur_map = get_cur_map(mgr)
    if cur_map and cur_map.owid and tostring(cur_map.owid) ~= "" then
        return tostring(cur_map.owid)
    end
    local ugc_mgr = get_inst("UGCMgr")
    if ugc_mgr and type(ugc_mgr.GetCurOwid) == "function" then
        local ok, value = pcall(function() return ugc_mgr:GetCurOwid() end)
        if ok and value ~= nil then return tostring(value) end
    end
    if type(WorldMgr) == "table" and type(WorldMgr.getFromWorldID) == "function" then
        local ok, value = pcall(function() return WorldMgr:getFromWorldID() end)
        if ok and value ~= nil then return tostring(value) end
    end
    return "0"
end

local KIND_ALIASES = {
    image = "image",
    pic = "image",
    picture = "image",
    texture = "image",
    audio = "audio",
    music = "audio",
    sound = "audio",
    model = "model",
    gameobject = "model",
    fbx = "model",
    obj = "model",
    glb = "model",
    gltf = "model",
    bbmodel = "model",
    spine = "spine",
    material = "material",
    effect = "effect",
    prefab = "prefab",
    object = "object",
    actor = "actor",
    entity = "actor",
    block = "block",
    item = "item",
    ui = "ui",
    ui_project = "ui",
    ai = "ai",
    ai_tree = "ai",
    aitree = "ai",
    blueprint = "blueprint",
    skybox = "skybox",
    envset = "skybox",
    filter = "filter",
    filterset = "filter",
    emitter = "emitter",
    script = "script",
    trigger = "trigger",
    timeline = "timeline",
    all = "all",
}

local KIND_DEFS = {
    image = { assetType = "TEXTURE", firstClassify = "pic" },
    audio = { assetType = "AUDIO", firstClassify = "music" },
    model = { assetType = "GAMEOBJECT", firstClassify = "model" },
    spine = { assetType = "SPINE", firstClassify = "spine" },
    material = { assetType = "MATERIAL", firstClassify = "material" },
    effect = { assetType = "EFFECT", firstClassify = "effect" },
    prefab = { assetType = "PREFAB", firstClassify = "object" },
    object = { assetType = "PREFAB", firstClassify = "object" },
    actor = { assetType = "PREFAB", firstClassify = "actor" },
    block = { assetType = "PREFAB", firstClassify = "block" },
    item = { assetType = "PREFAB", firstClassify = "item" },
    ui = { assetType = "PREFAB", firstClassify = "UI" },
    ai = { assetType = "AI", firstClassify = "aitree" },
    blueprint = { assetType = "BLUEPRINT", firstClassify = "blueprint" },
    skybox = { assetType = "ENVSET", firstClassify = "skybox" },
    filter = { assetType = "FILTERSET", firstClassify = "skyboxfilter" },
    emitter = { assetType = "EMITTERSET", firstClassify = "emitter" },
    script = { assetType = "SCRIPT", firstClassify = "common" },
    trigger = { assetType = "TRIGGER", firstClassify = "common" },
    timeline = { assetType = "SANDBOX_TIMELINE", firstClassify = "sandboxTimeline" },
}

local ASSET_TYPE_KINDS = {
    TEXTURE = "image",
    AUDIO = "audio",
    MIDI = "audio",
    GAMEOBJECT = "model",
    OMOD = "model",
    OBJ = "model",
    FCM = "model",
    CM = "model",
    ENGINE_PREFAB = "model",
    SPINE = "spine",
    MATERIAL = "material",
    EFFECT = "effect",
    PREFAB = "prefab",
    AI = "ai",
    BLUEPRINT = "blueprint",
    ENVSET = "skybox",
    FILTERSET = "filter",
    EMITTERSET = "emitter",
    SCRIPT = "script",
    TRIGGER = "trigger",
    SANDBOX_TIMELINE = "timeline",
    UITEPLATE = "ui",
    UITEMPLATE = "ui",
}

local function normalize_kind(raw)
    if raw == nil then return "all" end
    local text = tostring(raw):lower()
    if text == "" then return "all" end
    return KIND_ALIASES[text]
end

local function asset_type_name(assetType)
    if assetType == nil then return nil end
    if UgcAssetType then
        for name, value in pairs(UgcAssetType) do
            if value == assetType then return name end
        end
    end
    return tostring(assetType)
end

local function asset_kind_for_asset_type(assetType)
    local name = asset_type_name(assetType)
    if name and ASSET_TYPE_KINDS[name] then return ASSET_TYPE_KINDS[name] end
    return "other"
end

local function asset_type_for_kind(kind)
    if not kind or not UgcAssetType then return nil end
    local def = KIND_DEFS[kind]
    if not def then return nil end
    return UgcAssetType[def.assetType]
end

local function first_classify_for_kind(kind)
    if not kind then return nil end
    local def = KIND_DEFS[kind]
    if not def then return nil end
    if SceneEditorResourceDef and SceneEditorResourceDef.firstClassType then
        return SceneEditorResourceDef.firstClassType[def.firstClassify]
    end
    return nil
end

local function first_classify_for_asset_type(assetType)
    if UGCResourceDef and UGCResourceDef.AssetTypeToResType then
        return UGCResourceDef.AssetTypeToResType[assetType]
    end
    return nil
end

local function ext_of(fileName)
    local text = tostring(fileName or "")
    local ext = text:match("%.([^%.]+)$")
    if ext then return ext:lower() end
    return ""
end

local function base_name(fileName)
    local text = tostring(fileName or ""):gsub("\\", "/")
    local name = text:match("([^/]+)$") or text
    return name
end

local function strip_ext(fileName)
    local name = base_name(fileName)
    local stem = name:match("^(.*)%.[^%.]+$")
    return stem or name, ext_of(name)
end

local function ext_kind(fileName)
    local ext = ext_of(fileName)
    if ext == "png" or ext == "jpg" or ext == "jpeg" or ext == "gif" or ext == "bmp" or ext == "tga" or ext == "webp" then
        return "image"
    end
    if ext == "fbx" or ext == "obj" or ext == "glb" or ext == "gltf" or ext == "bbmodel" then
        return "model"
    end
    if ext == "mp3" or ext == "ogg" or ext == "wav" or ext == "m4a" or ext == "aac" or ext == "flac" or ext == "mid" or ext == "midi" then
        return "audio"
    end
    if ext == "skel" or ext == "atlas" then
        return "spine"
    end
    return nil
end

local function contains_text(haystack, needle)
    if needle == nil or needle == "" then return true end
    return string.find(tostring(haystack or ""):lower(), tostring(needle):lower(), 1, true) ~= nil
end

local function starts_with(text, prefix)
    if prefix == nil or prefix == "" then return true end
    local value = tostring(text or "")
    local want = tostring(prefix)
    return value:sub(1, #want) == want
end

local function default_second_classify(firstClassify, libraryId)
    local data_mgr = get_inst("ResourceDataMgr")
    if data_mgr and type(data_mgr.GetDefaultSecondClassifyId) == "function" then
        local ok, value = pcall(function()
            return data_mgr:GetDefaultSecondClassifyId(firstClassify, libraryId or 1)
        end)
        if ok and value ~= nil then return tonumber(value) or value end
    end
    return nil
end

local function sanitize_name(name)
    local text = base_name(name or "file")
    text = text:gsub("[^%w%._%-]", "_")
    if text == "" then text = "file" end
    return text
end

local function stdio_root()
    local interface = rawget(_G, "LuaInterface")
    if interface ~= nil and type(interface.getStdioRoot) == "function" then
        local ok, root = pcall(function() return interface:getStdioRoot() end)
        if ok and type(root) == "string" then return root end
    end
    return ""
end

local function write_binary_file(relPath, bytes)
    local io_lib = rawget(_G, "io")
    if io_lib == nil or type(io_lib.open) ~= "function" then
        return false, "io.open is not available"
    end
    local full = stdio_root() .. relPath
    local ok, handle, err = pcall(function() return io_lib.open(full, "wb") end)
    if not ok or handle == nil then
        return false, tostring(err or handle or "cannot open file")
    end
    local wroteOk, writeErr = pcall(function()
        handle:write(bytes)
        handle:close()
    end)
    if not wroteOk then
        pcall(function() handle:close() end)
        return false, tostring(writeErr)
    end
    return true, nil
end

local function base64_decode(data)
    local cleaned = tostring(data or ""):gsub("[^" .. B64_CHARS .. "=]", "")
    local out = {}
    local length = #cleaned
    local index = 1
    while index <= length do
        local c1 = B64_LOOKUP[cleaned:sub(index, index)] or 0
        local c2 = B64_LOOKUP[cleaned:sub(index + 1, index + 1)] or 0
        local c3 = B64_LOOKUP[cleaned:sub(index + 2, index + 2)]
        local c4 = B64_LOOKUP[cleaned:sub(index + 3, index + 3)]
        local value = c1 * 262144 + c2 * 4096 + (c3 or 0) * 64 + (c4 or 0)
        out[#out + 1] = string.char(math.floor(value / 65536) % 256)
        if c3 ~= nil and cleaned:sub(index + 2, index + 2) ~= "=" then
            out[#out + 1] = string.char(math.floor(value / 256) % 256)
        end
        if c4 ~= nil and cleaned:sub(index + 3, index + 3) ~= "=" then
            out[#out + 1] = string.char(value % 256)
        end
        index = index + 4
    end
    return table.concat(out)
end

local function new_job(action, total, meta)
    job_seq = job_seq + 1
    local job = {
        id = "res-" .. job_seq,
        action = action,
        state = "running",
        total = total or 0,
        completed = 0,
        succeeded = 0,
        failed = 0,
        items = {},
        errors = {},
        meta = meta or {},
        started_at = os.time(),
        finished_at = nil,
    }
    jobs[job.id] = job
    job_order[#job_order + 1] = job.id
    while #job_order > MAX_JOBS do
        local oldest = table.remove(job_order, 1)
        jobs[oldest] = nil
    end
    return job
end

local function finish_item(job, index, item)
    job.items[index] = item
    job.completed = job.completed + 1
    if item.success then
        job.succeeded = job.succeeded + 1
    else
        job.failed = job.failed + 1
        job.errors[#job.errors + 1] = {
            index = index,
            id = item.id,
            name = item.name,
            error = item.error or "failed",
            error_code = item.error_code,
        }
    end
    if job.completed >= job.total then
        if job.failed == 0 then
            job.state = "completed"
        elseif job.succeeded > 0 then
            job.state = "partial"
        else
            job.state = "failed"
        end
        job.finished_at = os.time()
    end
end

local function job_view(job)
    local items = {}
    for index = 1, job.total do
        if job.items[index] ~= nil then items[#items + 1] = job.items[index] end
    end
    return {
        job_id = job.id,
        action = job.action,
        state = job.state,
        pending = job.state == "running",
        total = job.total,
        completed = job.completed,
        succeeded = job.succeeded,
        failed = job.failed,
        items = JsonArray(items),
        errors = JsonArray(job.errors),
        meta = job.meta,
        started_at = job.started_at,
        finished_at = job.finished_at,
    }
end

local function respond_when_done(job, seconds, build_result)
    local wait = tonumber(seconds) or 0
    if job.state ~= "running" or wait <= 0 then
        return make_success(build_result(job))
    end
    local pool = rawget(_G, "threadpool")
    local has_worker = type(pool) == "table" and type(pool.work) == "function"
        and type(pool.wait) == "function"
    if not has_worker then
        return make_success(build_result(job))
    end
    return {
        __deferred = function(reply)
            local ok_start, started, start_error = pcall(pool.work, pool, function()
                local deadline = os.time() + math.max(1, wait)
                while job.state == "running" and os.time() < deadline do
                    pool.wait(pool, 0.05)
                end
                reply(make_success(build_result(job)))
            end)
            if not ok_start or started == false then
                reply(make_success(build_result(job)))
            end
        end,
    }
end

local function entry_from_libdef(info, extra)
    if type(info) ~= "table" then return nil end
    local asset_type = info.assetType or info.Type
    local resource_id = info.resourceID or info.resId or info.id
    if resource_id == nil or resource_id == "" then return nil end
    local kind = asset_kind_for_asset_type(asset_type)
    local first_classify = info.firstClassify or info.resType or first_classify_for_asset_type(asset_type)
    local entry = {
        resource_id = tostring(resource_id),
        id = tostring(info.resId or resource_id),
        name = info.resourceName or info.name or info.Name,
        asset_kind = kind,
        asset_type = asset_type_name(asset_type),
        asset_type_id = asset_type,
        first_classify = first_classify,
        folder_idx = info.secondClassify or info.folderIdx,
        is_owner = info.isOwner ~= false,
        modified = info.modify == true,
        prefab_type = info.pType or info.prefabType,
        file_path = info.filePath,
        server_id = info.serverId,
        upload_version = info.uploadVersion,
        size = info.resourceSize,
        raw = info,
    }
    if type(extra) == "table" then
        for key, value in pairs(extra) do
            if entry[key] == nil then entry[key] = value end
        end
    end
    return entry
end

local function entry_from_resbase(map_res, res_base)
    if not res_base then return nil end
    local mod_mgr = get_inst("ModPacksDataManager")
    local mod_owner_list = nil
    if mod_mgr and type(mod_mgr.GetModOwnerList) == "function" then
        local ok, value = pcall(function()
            return mod_mgr:GetModOwnerList(map_res and (map_res.fromOwid or map_res.owid) or nil)
        end)
        if ok and type(value) == "table" then mod_owner_list = value end
    end
    local info
    if map_res and type(map_res.ConverResBaseToLibdef) == "function" then
        local ok, value = pcall(function()
            return map_res:ConverResBaseToLibdef(res_base, mod_owner_list)
        end)
        if ok and type(value) == "table" then info = value end
    end
    if not info then
        local asset_type = safe_number(res_base, "GetAssetType")
        local id = safe_string(res_base, "GetLogicId") or safe_string(res_base, "GetResId")
        info = {
            resId = id,
            resourceID = id,
            resourceName = safe_string(res_base, "GetName"),
            assetType = asset_type,
            resType = first_classify_for_asset_type(asset_type),
            secondClassify = safe_number(res_base, "GetFolderIdx"),
            isOwner = true,
            modify = safe_bool(res_base, "HasOpFlags"),
            serverId = safe_string(res_base, "GetServerId"),
            uploadVersion = safe_number(res_base, "GetUploadVersion"),
            filePath = safe_string(res_base, "GetFilePath"),
            resourceStatus = safe_number(res_base, "GetStatus"),
        }
    end
    return entry_from_libdef(info, {
        owid = map_res and (map_res.owid or map_res.fromOwid) or nil,
        server_id = safe_string(res_base, "GetServerId"),
        upload_version = safe_number(res_base, "GetUploadVersion"),
    })
end

local function collect_map_entries(map_res, kind)
    local entries = {}
    local seen = {}
    if not map_res then return entries end
    local target_kind = normalize_kind(kind)
    local target_asset_type = (target_kind and target_kind ~= "all") and asset_type_for_kind(target_kind) or nil
    local p_map = nil
    if type(map_res.GetMapResPoint) == "function" then
        local ok, value = pcall(function() return map_res:GetMapResPoint() end)
        if ok then p_map = value end
    end
    local function add_entry(entry)
        if not entry or entry.resource_id == nil then return end
        if seen[entry.resource_id] then return end
        if target_kind and target_kind ~= "all" and entry.asset_kind ~= target_kind then
            if target_asset_type == nil or entry.asset_type_id ~= target_asset_type then
                return
            end
        end
        seen[entry.resource_id] = true
        entries[#entries + 1] = entry
    end
    if p_map ~= nil then
        local asset_types = {}
        if target_asset_type ~= nil then
            asset_types[1] = target_asset_type
        else
            local seen_types = {}
            if UgcAssetType then
                for _, value in pairs(UgcAssetType) do
                    if type(value) == "number" and value ~= 0 and not seen_types[value] then
                        seen_types[value] = true
                        asset_types[#asset_types + 1] = value
                    end
                end
            end
        end
        for _, asset_type in ipairs(asset_types) do
            local ok_count, count = pcall(function() return p_map:GetResCount(asset_type) end)
            if ok_count and type(count) == "number" then
                for index = 0, count - 1 do
                    local ok_base, res_base = pcall(function() return p_map:GetResBase(asset_type, index) end)
                    if ok_base and res_base then
                        if type(map_res.ResToAssetType) == "function" then
                            local ok_res, converted = pcall(function() return map_res:ResToAssetType(res_base) end)
                            if ok_res and converted then res_base = converted end
                        end
                        if not safe_bool(res_base, "GetIsHideResource") then
                            local entry = entry_from_resbase(map_res, res_base)
                            if entry then
                                if target_kind and target_kind ~= "all" then entry.asset_kind = target_kind end
                                add_entry(entry)
                            end
                        end
                    end
                end
            end
        end
    end
    if #entries == 0 then
        local first_classify = (target_kind and target_kind ~= "all") and first_classify_for_kind(target_kind) or nil
        local ok_list, list = pcall(function()
            if type(map_res.GetResInfoFormatLibDefByResTypeEx) == "function" then
                return map_res:GetResInfoFormatLibDefByResTypeEx(first_classify or 0)
            end
            if type(map_res.GetResInfoFormatLibDefByResType) == "function" then
                return map_res:GetResInfoFormatLibDefByResType(first_classify or 0)
            end
            return nil
        end)
        if ok_list and type(list) == "table" then
            for _, info in ipairs(list) do
                local entry = entry_from_libdef(info, { owid = map_res.owid or map_res.fromOwid })
                if entry then
                    if target_kind and target_kind ~= "all" then entry.asset_kind = target_kind end
                    add_entry(entry)
                end
            end
        end
    end
    return entries
end

local function find_source_map(mgr, owid, cur_owid)
    if not mgr or owid == nil then return nil end
    local key = tonumber(owid) or owid
    if type(mgr.GetMapResourceList) == "function" then
        local ok, value = pcall(function() return mgr:GetMapResourceList(key) end)
        if ok and value then return value end
    end
    if type(mgr.LoadTool3Map) == "function" then
        local ok, maps = pcall(function() return mgr:LoadTool3Map(tonumber(cur_owid) or cur_owid) end)
        if ok and type(maps) == "table" then
            local value = maps[key] or maps[owid] or maps[tostring(owid)]
            if value then return value end
        end
    end
    if type(mgr.LoadMapResource) == "function" then
        local ok, value = pcall(function() return mgr:LoadMapResource(key) end)
        if ok and value then return value end
    end
    if type(mgr.GetMapList) == "function" then
        local ok, maps = pcall(function() return mgr:GetMapList() end)
        if ok and type(maps) == "table" then
            local value = maps[key] or maps[owid] or maps[tostring(owid)]
            if value then return value end
        end
    end
    return nil
end

local function map_display_name(map_res, owid)
    if map_res then
        local name = map_res.mapName or map_res.name
        if type(name) == "string" and name ~= "" then return name end
    end
    if AccountManager and type(AccountManager.findWorldDesc) == "function" then
        local ok, desc = pcall(function() return AccountManager:findWorldDesc(tonumber(owid) or owid) end)
        if ok and desc and desc.worldname then return desc.worldname end
    end
    return ""
end

local function count_map_kinds(map_res)
    local counts = {}
    if not map_res or type(map_res.GetMapResPoint) ~= "function" then return counts end
    local ok, p_map = pcall(function() return map_res:GetMapResPoint() end)
    if not ok or p_map == nil then return counts end
    local kinds = { "image", "audio", "model", "spine", "material", "effect", "prefab", "skybox", "filter", "emitter", "ai", "blueprint", "timeline" }
    for _, kind in ipairs(kinds) do
        local asset_type = asset_type_for_kind(kind)
        if asset_type ~= nil then
            local ok_count, count = pcall(function() return p_map:GetResCount(asset_type) end)
            if ok_count and type(count) == "number" and count > 0 then
                counts[kind] = count
            end
        end
    end
    return counts
end

local function normalize_cloud_id(raw)
    local text = tostring(raw or ""):gsub("%s+", "")
    local id = text:match("AssetId://([%d]+)") or text:match("^c_([%d]+)") or text:match("^s_([%d]+)") or text:match("([%d]+)")
    if not id then return nil end
    return "c_" .. id
end

local function lookup_cloud_base(logic_id)
    local server = rawget(_G, "UgcResServerMgr")
    if server == nil or type(server.GetResBase) ~= "function" then return nil end
    local ok, base = pcall(function() return server:GetResBase(logic_id) end)
    if ok then return base end
    return nil
end

local function entry_from_cloud_base(base, folder_path)
    if not base then return nil end
    local cloud = get_inst("ResourceCloudData")
    local item
    if cloud and type(cloud.ConverResBaseToResourceItem) == "function" then
        local ok, converted = pcall(function() return cloud:ConverResBaseToResourceItem(base, 2) end)
        if ok and type(converted) == "table" then item = converted end
    end
    if not item then
        local asset_type = safe_number(base, "GetAssetType")
        item = {
            resourceID = safe_string(base, "GetLogicId"),
            resourceName = safe_string(base, "GetName"),
            assetType = asset_type,
            serverId = safe_string(base, "GetServerId"),
            uploadVersion = safe_number(base, "GetUploadVersion"),
            resourceStatus = safe_number(base, "GetStatus"),
            firstClassify = first_classify_for_asset_type(asset_type),
        }
    end
    local resource_id = item.resourceID or item.id
    if not resource_id or tostring(resource_id) == "" then return nil end
    local asset_type = item.assetType or item.Type
    return {
        resource_id = tostring(resource_id),
        name = item.resourceName or item.name,
        asset_kind = asset_kind_for_asset_type(asset_type),
        asset_type = asset_type_name(asset_type),
        asset_type_id = asset_type,
        first_classify = item.firstClassify or first_classify_for_asset_type(asset_type),
        folder_path = folder_path,
        server_id = item.serverId,
        upload_version = item.uploadVersion,
        status = item.resourceStatus or item.Status,
        size = item.resourceSize,
    }
end

local function collect_cloud_entries(cloud)
    local entries = {}
    local seen = {}
    local function add(entry)
        if not entry or seen[entry.resource_id] then return end
        seen[entry.resource_id] = true
        entries[#entries + 1] = entry
    end
    local server = rawget(_G, "UgcResServerMgr")
    local roots = {}
    if cloud and type(cloud.GetFolderRootByFirstClassifyID) == "function" then
        local classify = {}
        local first = SceneEditorResourceDef and SceneEditorResourceDef.firstClassType or {}
        local names = {
            "pic", "model", "music", "effect", "material", "spine",
            "textureResPackage", "audioResPackage", "modelResPackage", "resPackage",
            "mixResPackage", "blueprint", "modPackage",
        }
        for _, name in ipairs(names) do
            local value = first[name]
            if value ~= nil then classify[#classify + 1] = value end
        end
        for _, value in pairs(first) do
            local duplicate = false
            for _, existing in ipairs(classify) do
                if existing == value then duplicate = true; break end
            end
            if not duplicate then classify[#classify + 1] = value end
        end
        local seen_roots = {}
        for _, fc in ipairs(classify) do
            local ok, root = pcall(function() return cloud:GetFolderRootByFirstClassifyID(fc) end)
            if ok and type(root) == "string" and root ~= "" and not seen_roots[root] then
                seen_roots[root] = true
                roots[#roots + 1] = root
            end
        end
    end
    if server ~= nil and type(server.GetResListSize) == "function" then
        local function walk(folder_path, depth)
            if depth > 8 then return end
            local ok_count, count = pcall(function() return server:GetResListSize(folder_path) end)
            if ok_count and type(count) == "number" then
                for index = 0, count - 1 do
                    local ok_base, base = pcall(function() return server:GetResBase(folder_path, index) end)
                    if ok_base and base then
                        add(entry_from_cloud_base(base, folder_path))
                    end
                end
            end
            if type(server.GetSubFolderCount) == "function" and type(server.GetResParentFolder) == "function" then
                local ok_sub, sub_count = pcall(function() return server:GetSubFolderCount(folder_path) end)
                if ok_sub and type(sub_count) == "number" then
                    for index = 0, sub_count - 1 do
                        local ok_folder, folder = pcall(function() return server:GetResParentFolder(folder_path, index) end)
                        if ok_folder and folder then
                            local folder_name = folder.folderName or folder.name or folder
                            if type(folder_name) == "string" and folder_name ~= "" then
                                local child = folder_path
                                if child:sub(-1) ~= "/" then child = child .. "/" end
                                child = child .. folder_name
                                if child:sub(-1) ~= "/" then child = child .. "/" end
                                walk(child, depth + 1)
                            end
                        end
                    end
                end
            end
        end
        for _, root in ipairs(roots) do walk(root, 0) end
    end
    if #entries == 0 and cloud and type(cloud._cloudFolderCache) == "table" then
        local cache = cloud._cloudFolderCache
        if type(cache.retTable) == "table" then
            for folder_path, files in pairs(cache.retTable) do
                if type(files) == "table" then
                    for _, file in pairs(files) do
                        if type(file) == "table" and (file.serverId or file.name) then
                            local resource_id = "c_" .. tostring(file.serverId or file.id or file.name)
                            local asset_type = file.assetType
                            add({
                                resource_id = resource_id,
                                name = file.name,
                                asset_kind = asset_kind_for_asset_type(asset_type),
                                asset_type = asset_type_name(asset_type),
                                asset_type_id = asset_type,
                                first_classify = first_classify_for_asset_type(asset_type),
                                folder_path = folder_path,
                                server_id = file.serverId,
                                upload_version = file.version,
                                status = file.Status or file.status,
                                size = file.size,
                            })
                        end
                    end
                end
            end
        end
    end
    return entries
end

local function run_after_cloud_pull(cloud, refresh, wait_seconds, build_fn)
    local uin = AccountManager and AccountManager:getUin() or 0
    local function is_pulling()
        return cloud._pullCloudDataRequestingUin == uin and uin ~= 0
    end
    local pulled = cloud._hasPulledUin == uin and cloud._hasPulledUin ~= 0
    if not pulled or refresh then
        local ok, err = pcall(function() cloud:PullCloudData(refresh == true, false) end)
        if not ok then
            return make_error("cloud pull failed: " .. tostring(err), "EXEC_FAILED")
        end
        pulled = (not is_pulling()) and cloud._hasPulledUin == uin and cloud._hasPulledUin ~= 0
    end
    if pulled then
        return build_fn()
    end
    local pool = rawget(_G, "threadpool")
    local has_worker = type(pool) == "table" and type(pool.work) == "function"
        and type(pool.wait) == "function"
    if not has_worker then
        return build_fn()
    end
    return {
        __deferred = function(reply)
            local ok_start, started = pcall(pool.work, pool, function()
                local wait = tonumber(wait_seconds) or 15
                local deadline = os.time() + math.max(1, wait)
                local want_uin = AccountManager and AccountManager:getUin() or 0
                while os.time() < deadline and (cloud._pullCloudDataRequestingUin == want_uin
                    or cloud._hasPulledUin ~= want_uin) do
                    pool.wait(pool, 0.05)
                end
                for _ = 1, 6 do pool.wait(pool, 0.05) end
                local ok_build, result = pcall(build_fn)
                if ok_build then
                    reply(result)
                else
                    reply(make_error("cloud list failed: " .. tostring(result), "EXEC_FAILED"))
                end
            end)
            if not ok_start or started == false then
                local ok_build, result = pcall(build_fn)
                if ok_build then reply(result) else reply(make_error(tostring(result), "EXEC_FAILED")) end
            end
        end,
    }
end

local function allowed_cloud_first_classifies()
    local first = SceneEditorResourceDef and SceneEditorResourceDef.firstClassType or {}
    local allowed = {}
    for _, name in ipairs({ "pic", "model", "music", "common", "effect", "material", "spine" }) do
        if first[name] ~= nil then allowed[first[name]] = true end
    end
    return allowed
end

MiniWorldMCP.register('list_resource_sources', function(args)
    args = args or {}
    ensure_globals()
    local mgr = get_map_mgr()
    if not mgr then return make_error("UGCMapResourceMgr not available", "TOOL_UNAVAILABLE") end
    local cur_owid = get_cur_owid(mgr)
    local maps = nil
    local source = "tool3"
    if type(mgr.LoadTool3Map) == "function" then
        local ok, result = pcall(function() return mgr:LoadTool3Map(tonumber(cur_owid) or cur_owid) end)
        if ok and type(result) == "table" then maps = result end
    end
    if maps == nil or next(maps) == nil then
        source = "map_list"
        if type(mgr.GetMapList) == "function" then
            local ok, result = pcall(function() return mgr:GetMapList() end)
            if ok and type(result) == "table" then maps = result end
        end
    end
    maps = maps or {}
    local kind = normalize_kind(args.asset_kind)
    local name_contains = args.name_contains
    local include_counts = args.include_counts ~= false
    local rows = {}
    for owid, map_res in pairs(maps) do
        if tostring(owid) ~= cur_owid then
            local name = map_display_name(map_res, owid)
            if contains_text(name, name_contains) then
                local counts = include_counts and count_map_kinds(map_res) or {}
                local matched = nil
                if kind and kind ~= "all" then
                    matched = counts[kind] or 0
                end
                if matched == nil or matched > 0 or not include_counts then
                    rows[#rows + 1] = {
                        owid = tonumber(owid) or owid,
                        name = name,
                        counts = counts,
                        matched_count = matched,
                    }
                end
            end
        end
    end
    table.sort(rows, function(a, b)
        if tostring(a.name) ~= tostring(b.name) then return tostring(a.name) < tostring(b.name) end
        return tostring(a.owid) < tostring(b.owid)
    end)
    local total = #rows
    local limit = tonumber(args.limit) or 100
    if limit < 1 then limit = 1 end
    if limit > 500 then limit = 500 end
    local offset = tonumber(args.offset) or 0
    if offset < 0 then offset = 0 end
    local out = {}
    for index = offset + 1, math.min(offset + limit, #rows) do
        out[#out + 1] = rows[index]
    end
    return make_success({
        maps = JsonArray(out),
        total = total,
        returned = #out,
        offset = offset,
        limit = limit,
        current_owid = tonumber(cur_owid) or cur_owid,
        source = source,
    })
end)

MiniWorldMCP.register('list_resource_source_items', function(args)
    args = args or {}
    ensure_globals()
    if args.owid == nil or args.owid == "" then
        return make_error("owid required", "INVALID_PARAMS")
    end
    local mgr = get_map_mgr()
    if not mgr then return make_error("UGCMapResourceMgr not available", "TOOL_UNAVAILABLE") end
    local cur_owid = get_cur_owid(mgr)
    local source_map = find_source_map(mgr, args.owid, cur_owid)
    if not source_map then
        return make_error("source map not found: " .. tostring(args.owid), "NOT_FOUND")
    end
    local kind = normalize_kind(args.asset_kind)
    local entries = collect_map_entries(source_map, kind)
    local include_non_owner = args.include_non_owner == true
    local include_modified = args.include_modified == true
    local filtered = {}
    for _, entry in ipairs(entries) do
        local ok_owner = include_non_owner or entry.is_owner ~= false
        local ok_modified = include_modified or entry.modified ~= true
        if ok_owner and ok_modified and contains_text(entry.name, args.name_contains) then
            filtered[#filtered + 1] = entry
        end
    end
    table.sort(filtered, function(a, b)
        if tostring(a.name) ~= tostring(b.name) then return tostring(a.name) < tostring(b.name) end
        return tostring(a.resource_id) < tostring(b.resource_id)
    end)
    local total = #filtered
    local limit = tonumber(args.limit) or 100
    if limit < 1 then limit = 1 end
    if limit > 500 then limit = 500 end
    local offset = tonumber(args.offset) or 0
    if offset < 0 then offset = 0 end
    local out = {}
    for index = offset + 1, math.min(offset + limit, #filtered) do
        local entry = filtered[index]
        out[#out + 1] = {
            resource_id = entry.resource_id,
            id = entry.id,
            name = entry.name,
            asset_kind = entry.asset_kind,
            asset_type = entry.asset_type,
            asset_type_id = entry.asset_type_id,
            first_classify = entry.first_classify,
            folder_idx = entry.folder_idx,
            is_owner = entry.is_owner,
            modified = entry.modified,
            prefab_type = entry.prefab_type,
            file_path = entry.file_path,
            size = entry.size,
        }
    end
    return make_success({
        owid = tonumber(args.owid) or args.owid,
        name = map_display_name(source_map, args.owid),
        resources = JsonArray(out),
        total = total,
        returned = #out,
        offset = offset,
        limit = limit,
    })
end)

MiniWorldMCP.register('list_cloud_resources', function(args)
    args = args or {}
    ensure_globals()
    local cloud = get_inst("ResourceCloudData")
    if not cloud then return make_error("ResourceCloudData not available", "TOOL_UNAVAILABLE") end
    local kind = normalize_kind(args.asset_kind)
    local name_contains = args.name_contains
    local wait_seconds = tonumber(args.wait_seconds) or 15
    return run_after_cloud_pull(cloud, args.refresh == true, wait_seconds, function()
        local entries = collect_cloud_entries(cloud)
        local filtered = {}
        for _, entry in ipairs(entries) do
            local ok_kind = (kind == nil or kind == "all" or entry.asset_kind == kind)
            if ok_kind and contains_text(entry.name, name_contains) then
                filtered[#filtered + 1] = entry
            end
        end
        table.sort(filtered, function(a, b)
            if tostring(a.name) ~= tostring(b.name) then return tostring(a.name) < tostring(b.name) end
            return tostring(a.resource_id) < tostring(b.resource_id)
        end)
        local total = #filtered
        local limit = tonumber(args.limit) or 100
        if limit < 1 then limit = 1 end
        if limit > 500 then limit = 500 end
        local offset = tonumber(args.offset) or 0
        if offset < 0 then offset = 0 end
        local out = {}
        for index = offset + 1, math.min(offset + limit, #filtered) do
            local entry = filtered[index]
            out[#out + 1] = {
                resource_id = entry.resource_id,
                name = entry.name,
                asset_kind = entry.asset_kind,
                asset_type = entry.asset_type,
                asset_type_id = entry.asset_type_id,
                first_classify = entry.first_classify,
                folder_path = entry.folder_path,
                server_id = entry.server_id,
                upload_version = entry.upload_version,
                status = entry.status,
                size = entry.size,
            }
        end
        return make_success({
            resources = JsonArray(out),
            total = total,
            returned = #out,
            offset = offset,
            limit = limit,
            cloud_pulled = true,
        })
    end)
end)

MiniWorldMCP.register('resource_transfer_chunk', function(args)
    args = args or {}
    ensure_globals()
    local transfer_id = args.transfer_id
    if type(transfer_id) ~= "string" or transfer_id == "" then
        return make_error("transfer_id required", "INVALID_PARAMS")
    end
    local index = tonumber(args.index)
    local total = tonumber(args.total)
    if not index or not total or index < 1 or index > total or total > MAX_TRANSFER_CHUNKS then
        return make_error("invalid chunk index/total", "INVALID_PARAMS")
    end
    local data = args.data
    if type(data) ~= "string" then
        return make_error("chunk data required", "INVALID_PARAMS")
    end
    local state = transfers[transfer_id]
    if not state then
        state = {
            total = total,
            parts = {},
            count = 0,
            file_name = args.file_name,
            asset_kind = args.asset_kind,
        }
        transfers[transfer_id] = state
    end
    if state.total ~= total then
        transfers[transfer_id] = nil
        return make_error("chunk total mismatch", "INVALID_PARAMS")
    end
    if state.parts[index] == nil then state.count = state.count + 1 end
    state.parts[index] = data
    if state.count < total then
        return make_success({
            transfer_id = transfer_id,
            index = index,
            total = total,
            complete = false,
            received = state.count,
        })
    end
    local parts = {}
    for part = 1, total do
        if state.parts[part] == nil then
            return make_error("missing chunk " .. tostring(part), "INVALID_PARAMS")
        end
        parts[part] = state.parts[part]
    end
    transfers[transfer_id] = nil
    local bytes = base64_decode(table.concat(parts))
    local kind = normalize_kind(state.asset_kind)
    local asset_type = (kind and kind ~= "all") and asset_type_for_kind(kind) or nil
    local mgr = get_map_mgr()
    local staging_dir = "data/ugc/resource/import_staging/"
    if mgr and type(mgr.GetDirByType) == "function" and asset_type ~= nil then
        local ok_dir, dir = pcall(function()
            return mgr:GetDirByType(asset_type, UGCResourceDef and UGCResourceDef.EnterWorldType.local_self or 1)
        end)
        if ok_dir and type(dir) == "string" and dir ~= "" then
            staging_dir = dir .. "temp/"
        end
    end
    if type(gFunc_makeStdioDir) == "function" then
        pcall(gFunc_makeStdioDir, staging_dir)
    end
    local rel_path = staging_dir .. sanitize_name(transfer_id) .. "_" .. sanitize_name(state.file_name or "file")
    local wrote, write_err = write_binary_file(rel_path, bytes)
    if not wrote then
        return make_error("failed to write staged file: " .. tostring(write_err), "EXEC_FAILED")
    end
    local md5 = nil
    if type(gFunc_getBigFileMd5) == "function" then
        local ok_md5, value = pcall(gFunc_getBigFileMd5, rel_path)
        if ok_md5 then md5 = value end
    end
    return make_success({
        transfer_id = transfer_id,
        complete = true,
        path = rel_path,
        bytes = #bytes,
        file_name = state.file_name,
        asset_kind = state.asset_kind,
        md5 = md5,
    })
end)

MiniWorldMCP.register('import_local_resource', function(args)
    args = args or {}
    ensure_globals()
    local uploads = args.uploads
    if type(uploads) ~= "table" or #uploads == 0 then
        return make_error("uploads required: pass file or files", "INVALID_PARAMS")
    end
    if #uploads > MAX_UPLOADS then
        return make_error("too many files; max " .. tostring(MAX_UPLOADS), "INVALID_PARAMS")
    end
    local mgr = get_map_mgr()
    local cur_map = get_cur_map(mgr)
    if not cur_map then
        return make_error("no current map loaded", "SESSION_UNAVAILABLE")
    end
    local cloud = get_inst("ResourceCloudData")
    local server = get_inst("UGCResourceServerV3")
    if not server or type(server.UploadFile) ~= "function" then
        return make_error("UGCResourceServerV3 not available", "TOOL_UNAVAILABLE")
    end
    local job = new_job("local_import", #uploads, { owid = cur_map.owid })
    for index, upload in ipairs(uploads) do
        local function fail_item(code, message)
            finish_item(job, index, {
                index = index,
                id = upload.file_name or upload.path,
                name = upload.file_name or upload.path,
                file = upload.file_name,
                success = false,
                error = tostring(message),
                error_code = code,
            })
        end
        local ok_run, run_err = pcall(function()
            local kind = normalize_kind(upload.asset_kind or args.asset_kind)
            if kind == nil or kind == "all" then kind = ext_kind(upload.file_name or upload.path) end
            if kind == nil then
                return fail_item("INVALID_PARAMS", "cannot determine asset kind; pass asset_kind")
            end
            if kind ~= "image" and kind ~= "audio" and kind ~= "model" then
                return fail_item("TOOL_UNAVAILABLE", "local import supports image, audio and model; got " .. tostring(kind))
            end
            local asset_type = asset_type_for_kind(kind)
            local first_classify = first_classify_for_kind(kind)
            if asset_type == nil then
                return fail_item("TOOL_UNAVAILABLE", "UgcAssetType not available")
            end
            local staged = upload.path
            if type(staged) ~= "string" or staged == "" then
                return fail_item("INVALID_PARAMS", "staged file path missing")
            end
            if type(gFunc_isStdioFileExist) == "function" and not gFunc_isStdioFileExist(staged) then
                return fail_item("NOT_FOUND", "staged file missing: " .. tostring(staged))
            end
            local size = 0
            if type(gFunc_getStdioFileSize) == "function" then
                local ok_size, value = pcall(gFunc_getStdioFileSize, staged)
                if ok_size and type(value) == "number" then size = value end
            end
            if size <= 0 and type(upload.size) == "number" then size = upload.size end
            local md5 = upload.md5
            if (not md5 or md5 == "") and type(gFunc_getBigFileMd5) == "function" then
                local ok_md5, value = pcall(gFunc_getBigFileMd5, staged)
                if ok_md5 then md5 = value end
            end
            md5 = md5 or ""
            local stem, ext = strip_ext(upload.file_name or staged)
            local display_name = upload.name
            if not display_name or display_name == "" then
                if args.name and args.name ~= "" and #uploads == 1 then
                    display_name = args.name
                elseif args.name_prefix and args.name_prefix ~= "" then
                    display_name = args.name_prefix .. stem
                else
                    display_name = stem
                end
            end
            local folder_index = upload.folderIdx or args.folderIdx
                or default_second_classify(first_classify, 1)
            local logic_id = "ugc_import_" .. tostring(asset_type) .. "_" .. tostring(os.time())
                .. "_" .. tostring(math.random(100000, 999999))
            local dir = "data/ugc/resource/assets/" .. kind .. "/"
            if type(mgr.GetDirByType) == "function" then
                local ok_dir, value = pcall(function()
                    return mgr:GetDirByType(asset_type, UGCResourceDef and UGCResourceDef.EnterWorldType.local_self or 1)
                end)
                if ok_dir and type(value) == "string" and value ~= "" then dir = value end
            end
            local zipdir = dir .. "temp/"
            if type(gFunc_makeStdioDir) == "function" then pcall(gFunc_makeStdioDir, zipdir) end
            local file_name = logic_id .. ".uasset"
            if type(mgr.GetDefaultFileName) == "function" then
                local ok_name, value = pcall(function() return mgr:GetDefaultFileName(logic_id, asset_type) end)
                if ok_name and type(value) == "string" and value ~= "" then file_name = value end
            end
            local dest_path
            if kind == "model" then
                local keep_ext = ext ~= "" and ("." .. ext) or ".fbx"
                dest_path = zipdir .. logic_id .. keep_ext
            else
                dest_path = zipdir .. file_name
            end
            if type(gFunc_renameStdioPath) == "function" then
                pcall(gFunc_renameStdioPath, staged, dest_path)
            end
            if (type(gFunc_isStdioFileExist) ~= "function" or not gFunc_isStdioFileExist(dest_path))
                and type(gFunc_copyWritePathFileOrDir) == "function" then
                pcall(gFunc_copyWritePathFileOrDir, staged, dest_path)
            end
            if type(gFunc_isStdioFileExist) == "function" and not gFunc_isStdioFileExist(dest_path) then
                return fail_item("EXEC_FAILED", "could not stage file into " .. tostring(dest_path))
            end
            if staged ~= dest_path and type(gFunc_isStdioFileExist) == "function"
                and gFunc_isStdioFileExist(staged) and type(gFunc_deleteStdioFile) == "function" then
                pcall(gFunc_deleteStdioFile, staged)
            end
            local task = {
                dir = dir,
                zipDir = zipdir,
                logicId = logic_id,
                fileName = file_name,
                assetType = asset_type,
                filePath = dest_path,
                createTime = os.time(),
                folderIndex = folder_index,
                resClass = 0,
                name = display_name,
                desc = upload.desc or args.desc or "",
                srcMd5 = md5,
            }
            if cloud and type(cloud.GetFolderPathByUploadInfo) == "function" then
                local ok_path, folder_path = pcall(function() return cloud:GetFolderPathByUploadInfo(task) end)
                if ok_path and folder_path ~= nil then task.folderPath = folder_path end
            end
            if kind == "image" then
                local limit_cfg = { pic_file_size = 3145728, pic_width_height = 2073600 }
                local cfg_mgr = get_inst("UGCRemoteConfig")
                if cfg_mgr and type(cfg_mgr.GetConfigByKey) == "function" then
                    local ok_cfg, cfg = pcall(function() return cfg_mgr:GetConfigByKey("ugc_import_resource_v3") end)
                    if ok_cfg and type(cfg) == "table" then
                        if tonumber(cfg.pic_file_size) then limit_cfg.pic_file_size = tonumber(cfg.pic_file_size) end
                        if tonumber(cfg.pic_width_height) then limit_cfg.pic_width_height = tonumber(cfg.pic_width_height) end
                    end
                end
                if size > limit_cfg.pic_file_size then
                    return fail_item("INVALID_PARAMS", "image is " .. tostring(size) .. " bytes; limit is " .. tostring(limit_cfg.pic_file_size))
                end
                if type(server.CheckFileMd5Exist) == "function" and md5 ~= "" then
                    local ok_md5, exists = pcall(function() return server:CheckFileMd5Exist(md5) end)
                    if ok_md5 and exists == true then
                        return fail_item("INVALID_PARAMS", "the same file is already uploading or exists")
                    end
                end
                local asset_mgr = rawget(_G, "UgcAssetMgr")
                if asset_mgr == nil or type(asset_mgr.ImportTexture) ~= "function" then
                    return fail_item("TOOL_UNAVAILABLE", "UgcAssetMgr.ImportTexture not available")
                end
                local ret, width, height = asset_mgr:ImportTexture(logic_id, 0, 0)
                if not ret or not width or not height or width <= 0 or height <= 0 then
                    return fail_item("EXEC_FAILED", "failed to load image (ImportTexture)")
                end
                local texture_type = upload.textureType or args.texture_type
                if texture_type == nil and width * height > limit_cfg.pic_width_height then
                    return fail_item("INVALID_PARAMS", "image dimensions " .. tostring(width) .. "x" .. tostring(height) .. " exceed limit")
                end
                if texture_type == 1 and not ((width == 128 and height == 128) or (width == 256 and height == 256)) then
                    return fail_item("INVALID_PARAMS", "block texture must be 128x128 or 256x256")
                end
                if texture_type == 2 and not ((width == 1024 and height == 512) or (width == 2048 and height == 1024)) then
                    return fail_item("INVALID_PARAMS", "cubemap texture must be 1024x512 or 2048x1024")
                end
                task.width = width
                task.height = height
                if texture_type ~= nil then task.textureType = tonumber(texture_type) or texture_type end
            elseif kind == "audio" then
                if ext == "mid" or ext == "midi" then
                    return fail_item("TOOL_UNAVAILABLE", "MIDI import needs the in-game preview; convert to a supported audio format")
                end
                local single_limit = 10485760
                local ns = rawget(_G, "ns_version")
                if type(ns) == "table" and type(ns.ugc_import_resource_v3) == "table"
                    and tonumber(ns.ugc_import_resource_v3.music_file_size) then
                    single_limit = tonumber(ns.ugc_import_resource_v3.music_file_size)
                end
                if size <= 0 then return fail_item("INVALID_PARAMS", "audio file is empty") end
                if size > single_limit then
                    return fail_item("INVALID_PARAMS", "audio is " .. tostring(size) .. " bytes; limit is " .. tostring(single_limit))
                end
                local duration = 0
                local fmod = rawget(_G, "FmodSoundSystemEX")
                if fmod ~= nil and type(fmod.GetSingletonPtr) == "function" then
                    local ok_ptr, ptr = pcall(function() return fmod:GetSingletonPtr() end)
                    if ok_ptr and ptr ~= nil and type(ptr.CheckAndGetSound2DDuration) == "function" then
                        local ok_dur, is_sound, value = pcall(function() return ptr:CheckAndGetSound2DDuration(dest_path, 0) end)
                        if ok_dur and is_sound == false then
                            return fail_item("INVALID_PARAMS", "not a supported audio file")
                        end
                        if ok_dur then duration = tonumber(value) or 0 end
                    end
                end
                task.duration = duration
                task.audioSize = size
            elseif kind == "model" then
                local valid_ext = { fbx = true, obj = true, glb = true, bbmodel = true }
                if not valid_ext[ext] then
                    return fail_item("INVALID_PARAMS", "unsupported model format: ." .. tostring(ext) .. " (fbx/obj/glb/bbmodel)")
                end
                if cloud and type(cloud.EnsureModelImportFolders) == "function" then
                    pcall(function() cloud:EnsureModelImportFolders() end)
                end
                local upload_types = (ResourceDef and ResourceDef.uploadModelType) or { fbx = 1, obj = 4, gltf = 6, bbmodel = 5 }
                local model_type = nil
                if args.model_type ~= nil and args.model_type ~= "" then
                    local map_name = { fbx = "fbx", obj = "obj", gltf = "gltf", glb = "gltf", bbmodel = "bbmodel" }
                    local key = map_name[tostring(args.model_type):lower()] or tostring(args.model_type):lower()
                    model_type = upload_types[key] or tonumber(args.model_type)
                end
                if model_type == nil then
                    if ext == "fbx" then model_type = upload_types.fbx
                    elseif ext == "obj" then model_type = upload_types.obj
                    elseif ext == "glb" then model_type = upload_types.gltf
                    elseif ext == "bbmodel" then model_type = upload_types.bbmodel
                    end
                end
                task.filename = stem
                task.iszip = false
                task.isBat = true
                task.noTips = true
                task.cullMode = 2
                task.material = 0
                task.stateM = 2
                task.modelType = model_type or 0
                task.logicId = dest_path
                task.resId = dest_path
                task.filePath = dest_path
            end
            local actor_body = nil
            local model_full_path = nil
            if kind == "model" then
                local body_mgr = rawget(_G, "UIActorBodyManager")
                if body_mgr == nil or type(body_mgr.getUgcTempModelBody) ~= "function" then
                    return fail_item("TOOL_UNAVAILABLE", "UIActorBodyManager.getUgcTempModelBody not available")
                end
                model_full_path = stdio_root() .. dest_path
                local ok_body, body = pcall(function()
                    return body_mgr:getUgcTempModelBody(model_full_path, asset_type, false, true)
                end)
                if not ok_body or body == nil then
                    return fail_item("EXEC_FAILED", "model preview actor body failed: " .. tostring(body))
                end
                actor_body = body
                if type(actor_body.ModelImport_SetPackageName) == "function" then
                    pcall(function() actor_body:ModelImport_SetPackageName(display_name) end)
                end
                if type(actor_body.ModelImport_SetPackageDesc) == "function" then
                    pcall(function() actor_body:ModelImport_SetPackageDesc(upload.desc or args.desc or "") end)
                end
                task.logicId = model_full_path
                task.resId = model_full_path
                task.filePath = model_full_path
            end
            task.callBack = function(info, success, error_msg)
                local item = {
                    index = index,
                    id = (info and info.logicId) or logic_id,
                    name = (info and info.name) or display_name,
                    file = upload.file_name,
                    asset_kind = kind,
                    asset_type = asset_type_name(asset_type),
                    success = success == true,
                    status = success and "uploaded" or "failed",
                    server_id = info and info.serverId or nil,
                    upload_version = info and info.uploadVersion or nil,
                    map_uuid = (info and info.logicId) and ("s_" .. tostring(info.logicId)) or nil,
                    folder_idx = info and info.folderIndex or folder_index,
                }
                if not item.success then
                    item.error = tostring(error_msg or "upload failed")
                    item.error_code = "EXEC_FAILED"
                end
                if type(gFunc_isStdioFileExist) == "function" and gFunc_isStdioFileExist(dest_path) then
                    local keep = false
                    local map_res = cur_map:GetResourceInfo(item.map_uuid or "")
                    if map_res and type(map_res.GetFilePath) == "function" then
                        local ok_p, path_value = pcall(function() return map_res:GetFilePath() end)
                        if ok_p and path_value == dest_path then keep = true end
                    end
                    if not keep and type(gFunc_deleteStdioFile) == "function" then
                        pcall(gFunc_deleteStdioFile, dest_path)
                    end
                end
                finish_item(job, index, item)
            end
            local function cleanup_temp()
                if type(gFunc_isStdioFileExist) == "function" and gFunc_isStdioFileExist(dest_path)
                    and type(gFunc_deleteStdioFile) == "function" then
                    pcall(gFunc_deleteStdioFile, dest_path)
                end
            end
            local function start_upload()
                local ok_call, call_err = pcall(function() server:UploadFile(task, actor_body) end)
                if not ok_call then
                    cleanup_temp()
                    finish_item(job, index, {
                        index = index,
                        id = upload.file_name or logic_id,
                        name = display_name,
                        file = upload.file_name,
                        asset_kind = kind,
                        asset_type = asset_type_name(asset_type),
                        success = false,
                        status = "failed",
                        error = "UploadFile failed: " .. tostring(call_err),
                        error_code = "EXEC_FAILED",
                    })
                end
            end
            local function model_ready()
                if actor_body == nil then return true end
                if type(actor_body.isLoadModelFinished) == "function" then
                    local ok_lf, value = pcall(function() return actor_body:isLoadModelFinished() end)
                    if not (ok_lf and value == true) then return false end
                end
                if type(actor_body.getModel) == "function" then
                    local ok_m, model = pcall(function() return actor_body:getModel() end)
                    if not (ok_m and model ~= nil) then return false end
                end
                return true
            end
            local load_finished = model_ready()
            if load_finished then
                start_upload()
            else
                local pool = rawget(_G, "threadpool")
                if type(pool) ~= "table" or type(pool.work) ~= "function"
                    or type(pool.wait) ~= "function" then
                    start_upload()
                else
                    task.actorBody = actor_body
                    local ok_work = pcall(pool.work, pool, function()
                        local deadline = os.time() + 10
                        local finished = false
                        while os.time() < deadline do
                            if model_ready() then
                                finished = true
                                break
                            end
                            pool.wait(pool, 0.05)
                        end
                        if not finished then
                            cleanup_temp()
                            finish_item(job, index, {
                                index = index,
                                id = upload.file_name or logic_id,
                                name = display_name,
                                file = upload.file_name,
                                asset_kind = kind,
                                asset_type = asset_type_name(asset_type),
                                success = false,
                                status = "failed",
                                error = "model preview load timed out",
                                error_code = "EXEC_FAILED",
                            })
                            return
                        end
                        start_upload()
                    end)
                    if not ok_work then
                        start_upload()
                    end
                end
            end
        end)
        if not ok_run then
            fail_item("EXEC_FAILED", run_err)
        end
    end
    local wait = args.wait ~= false
    local wait_seconds = tonumber(args.wait_seconds) or 30
    if wait then
        return respond_when_done(job, wait_seconds, job_view)
    end
    return make_success(job_view(job))
end)

MiniWorldMCP.register('import_resource_from_map', function(args)
    args = args or {}
    ensure_globals()
    if args.source_owid == nil or args.source_owid == "" then
        return make_error("source_owid required", "INVALID_PARAMS")
    end
    local mgr = get_map_mgr()
    if not mgr then return make_error("UGCMapResourceMgr not available", "TOOL_UNAVAILABLE") end
    local cur_map = get_cur_map(mgr)
    if not cur_map then return make_error("no current map loaded", "SESSION_UNAVAILABLE") end
    local cur_owid = get_cur_owid(mgr)
    local source_owid = args.source_owid
    if tostring(source_owid) == cur_owid then
        return make_error("source_owid is the current map; choose another map", "INVALID_PARAMS")
    end
    local source_map = find_source_map(mgr, source_owid, cur_owid)
    if not source_map then
        return make_error("source map not found: " .. tostring(source_owid), "NOT_FOUND")
    end
    local kind = normalize_kind(args.asset_kind)
    local entries = collect_map_entries(source_map, kind)
    local selected = {}
    local by_id = {}
    for _, entry in ipairs(entries) do
        by_id[entry.resource_id] = entry
        by_id[entry.id] = entry
    end
    if type(args.ids) == "table" and #args.ids > 0 then
        for _, raw_id in ipairs(args.ids) do
            local text = tostring(raw_id)
            local entry = by_id[text] or by_id["s_" .. text] or by_id[text:gsub("^s_", "")]
            if not entry then
                return make_error("resource not found in source map: " .. text, "NOT_FOUND")
            end
            selected[#selected + 1] = entry
        end
    else
        local limit = tonumber(args.limit) or 100
        if limit < 1 then limit = 1 end
        if limit > 500 then limit = 500 end
        for _, entry in ipairs(entries) do
            if entry.is_owner ~= false and entry.modified ~= true
                and contains_text(entry.name, args.name_contains) then
                selected[#selected + 1] = entry
                if #selected >= limit then break end
            end
        end
    end
    if #selected == 0 then
        return make_error("no matching resources in source map", "NOT_FOUND")
    end
    local groups = {}
    for _, entry in ipairs(selected) do
        local fc = entry.first_classify or first_classify_for_asset_type(entry.asset_type_id) or 0
        groups[fc] = groups[fc] or {}
        groups[fc][#groups[fc] + 1] = entry
    end
    local rf = get_inst("ResourceFunction")
    local use_v3 = args.include_dependencies ~= false and rf ~= nil
        and type(rf.ImportFromMapV3) == "function"
    local imported = 0
    local groups_out = {}
    local errors = {}
    local owid_number = tonumber(source_owid) or source_owid
    for fc, list in pairs(groups) do
        local folder_index = args.folderIdx or default_second_classify(fc, 1)
        if folder_index == nil and list[1] then folder_index = list[1].folder_idx end
        local ids = {}
        for _, entry in ipairs(list) do ids[#ids + 1] = entry.resource_id end
        if use_v3 then
            local infos = {}
            for _, entry in ipairs(list) do
                local info = entry.raw or {
                    resId = entry.id,
                    resourceID = entry.resource_id,
                    resourceName = entry.name,
                    assetType = entry.asset_type_id,
                    resType = entry.first_classify,
                    secondClassify = entry.folder_idx,
                    isOwner = entry.is_owner,
                }
                infos[#infos + 1] = info
            end
            local ok, err = pcall(function()
                rf:ImportFromMapV3(owid_number, infos, fc, folder_index)
            end)
            if ok then
                imported = imported + #list
                groups_out[#groups_out + 1] = {
                    first_classify = fc,
                    folder_idx = folder_index,
                    requested = #list,
                    imported = #list,
                    method = "v3",
                    ids = JsonArray(ids),
                }
            else
                errors[#errors + 1] = { first_classify = fc, error = tostring(err) }
            end
        else
            local res_infos = {}
            for _, entry in ipairs(list) do
                res_infos[#res_infos + 1] = { owid = owid_number, logicId = entry.resource_id }
            end
            local ok, err = pcall(function()
                mgr:ImportFromMap(res_infos, folder_index)
            end)
            if ok then
                imported = imported + #list
                groups_out[#groups_out + 1] = {
                    first_classify = fc,
                    folder_idx = folder_index,
                    requested = #list,
                    imported = #list,
                    method = "direct",
                    ids = JsonArray(ids),
                }
            else
                errors[#errors + 1] = { first_classify = fc, error = tostring(err) }
            end
        end
    end
    if imported > 0 then
        local data_mgr = get_inst("ResourceDataMgr")
        if data_mgr and type(data_mgr.SetReloadResourceDataState) == "function" then
            pcall(function() data_mgr:SetReloadResourceDataState(true) end)
        end
    end
    if imported == 0 and #errors > 0 then
        return make_error("import failed: " .. tostring(errors[1].error), "EXEC_FAILED")
    end
    return make_success({
        source_owid = owid_number,
        source_name = map_display_name(source_map, source_owid),
        imported = imported,
        requested = #selected,
        method = use_v3 and "v3" or "direct",
        folderIdx = args.folderIdx,
        groups = JsonArray(groups_out),
        errors = JsonArray(errors),
    })
end)

MiniWorldMCP.register('import_resource_from_cloud', function(args)
    args = args or {}
    ensure_globals()
    local cloud = get_inst("ResourceCloudData")
    if not cloud then return make_error("ResourceCloudData not available", "TOOL_UNAVAILABLE") end
    local mgr = get_map_mgr()
    local cur_map = get_cur_map(mgr)
    if not cur_map then return make_error("no current map loaded", "SESSION_UNAVAILABLE") end
    local kind = normalize_kind(args.asset_kind)
    local name_contains = args.name_contains
    local wait_seconds = tonumber(args.wait_seconds) or 15
    return run_after_cloud_pull(cloud, args.refresh == true, wait_seconds, function()
        local entries = collect_cloud_entries(cloud)
        local by_id = {}
        for _, entry in ipairs(entries) do by_id[entry.resource_id] = entry end
        local selected = {}
        if type(args.ids) == "table" and #args.ids > 0 then
            for _, raw_id in ipairs(args.ids) do
                local id = normalize_cloud_id(raw_id)
                if not id then
                    return make_error("invalid cloud resource id: " .. tostring(raw_id), "INVALID_PARAMS")
                end
                local entry = by_id[id]
                if not entry then
                    local base = lookup_cloud_base(id)
                    if base then entry = entry_from_cloud_base(base, "") end
                end
                if not entry then
                    return make_error("cloud resource not found: " .. tostring(raw_id), "NOT_FOUND")
                end
                selected[#selected + 1] = entry
            end
        else
            local limit = tonumber(args.limit) or 100
            if limit < 1 then limit = 1 end
            if limit > 500 then limit = 500 end
            for _, entry in ipairs(entries) do
                if (kind == nil or kind == "all" or entry.asset_kind == kind)
                    and contains_text(entry.name, name_contains) then
                    selected[#selected + 1] = entry
                    if #selected >= limit then break end
                end
            end
        end
        if #selected == 0 then
            return make_error("no cloud resources matched", "NOT_FOUND")
        end
        local allowed = allowed_cloud_first_classifies()
        local groups = {}
        local unsupported = {}
        local selected_ids = {}
        for _, entry in ipairs(selected) do
            selected_ids[#selected_ids + 1] = entry.resource_id
            local fc = entry.first_classify or first_classify_for_asset_type(entry.asset_type_id)
            if fc ~= nil and allowed[fc] then
                groups[fc] = groups[fc] or {}
                groups[fc][#groups[fc] + 1] = {
                    resourceID = entry.resource_id,
                    firstClassify = fc,
                }
            else
                unsupported[#unsupported + 1] = {
                    id = entry.resource_id,
                    name = entry.name,
                    asset_kind = entry.asset_kind,
                    reason = "asset type is not importable from cloud resources",
                }
            end
        end
        local imported = 0
        local groups_out = {}
        for fc, items in pairs(groups) do
            local second = args.folderIdx or default_second_classify(fc, 1)
            local ok, count = pcall(function()
                return cloud:ImportResToMap(items, fc, second)
            end)
            if ok then
                local count_number = tonumber(count) or #items
                imported = imported + count_number
                groups_out[#groups_out + 1] = {
                    first_classify = fc,
                    folder_idx = second,
                    requested = #items,
                    imported = count_number,
                }
            else
                groups_out[#groups_out + 1] = {
                    first_classify = fc,
                    folder_idx = second,
                    requested = #items,
                    imported = 0,
                    error = tostring(count),
                }
            end
        end
        if imported > 0 then
            if cur_map and type(cur_map.DelaySave) == "function" then
                pcall(function() cur_map:DelaySave() end)
            end
            local data_mgr = get_inst("ResourceDataMgr")
            if data_mgr and type(data_mgr.SetReloadResourceDataState) == "function" then
                pcall(function() data_mgr:SetReloadResourceDataState(true) end)
            end
        end
        return make_success({
            imported = imported,
            requested = #selected,
            ids = JsonArray(selected_ids),
            groups = JsonArray(groups_out),
            unsupported = JsonArray(unsupported),
            folderIdx = args.folderIdx,
        })
    end)
end)

MiniWorldMCP.register('upload_resource_to_cloud', function(args)
    args = args or {}
    ensure_globals()
    local mgr = get_map_mgr()
    local cur_map = get_cur_map(mgr)
    if not cur_map then return make_error("no current map loaded", "SESSION_UNAVAILABLE") end
    local entries = {}
    if type(args.ids) == "table" and #args.ids > 0 then
        for _, raw_id in ipairs(args.ids) do
            local id = tostring(raw_id)
            local res_base = nil
            if type(cur_map.GetResourceInfo) == "function" then
                local ok, value = pcall(function() return cur_map:GetResourceInfo(id) end)
                if ok then res_base = value end
            end
            if res_base == nil then
                return make_error("resource not found in current map: " .. id, "NOT_FOUND")
            end
            local entry = entry_from_resbase(cur_map, res_base)
            if entry then entries[#entries + 1] = entry end
        end
    else
        local kind = normalize_kind(args.asset_kind)
        local all = collect_map_entries(cur_map, kind or "all")
        local limit = tonumber(args.limit) or 100
        if limit < 1 then limit = 1 end
        if limit > 500 then limit = 500 end
        for _, entry in ipairs(all) do
            if (kind == nil or kind == "all" or entry.asset_kind == kind)
                and contains_text(entry.name, args.name_contains)
                and starts_with(entry.name, args.name_prefix)
                and (args.modified_only ~= true or entry.modified == true) then
                entries[#entries + 1] = entry
                if #entries >= limit then break end
            end
        end
    end
    if #entries == 0 then
        return make_error("no map resources matched", "NOT_FOUND")
    end
    local job = new_job("upload", #entries, { owid = cur_map.owid })
    local owid = tonumber(cur_map.owid) or tonumber(cur_map.fromOwid)
    local pkg_ids = {}
    local pkg_items = {}
    local other_items = {}
    for index, entry in ipairs(entries) do
        job.items[index] = {
            index = index,
            id = entry.resource_id,
            name = entry.name,
            asset_kind = entry.asset_kind,
            asset_type = entry.asset_type,
            status = "queued",
            success = false,
        }
        if entry.asset_kind == "material" or entry.asset_kind == "effect" then
            pkg_ids[#pkg_ids + 1] = entry.resource_id
            pkg_items[#pkg_items + 1] = { index = index, entry = entry }
        else
            other_items[#other_items + 1] = { index = index, entry = entry }
        end
    end
    if #pkg_ids > 0 then
        local upload_mgr = get_inst("UGCMapResourceUpload")
        if upload_mgr == nil or type(upload_mgr.UpdateResouceListV3) ~= "function" then
            for _, item in ipairs(pkg_items) do
                finish_item(job, item.index, {
                    index = item.index,
                    id = item.entry.resource_id,
                    name = item.entry.name,
                    asset_kind = item.entry.asset_kind,
                    success = false,
                    error = "UGCMapResourceUpload not available",
                    error_code = "TOOL_UNAVAILABLE",
                })
            end
        else
            local busy = false
            if type(upload_mgr.GetV3Uploading) == "function" then
                local ok_busy, value = pcall(function() return upload_mgr:GetV3Uploading() end)
                busy = ok_busy and value == true
            end
            if busy then
                for _, item in ipairs(pkg_items) do
                    finish_item(job, item.index, {
                        index = item.index,
                        id = item.entry.resource_id,
                        name = item.entry.name,
                        asset_kind = item.entry.asset_kind,
                        success = false,
                        error = "another package upload is already running",
                        error_code = "EXEC_FAILED",
                    })
                end
            else
                local index_by_id = {}
                for _, item in ipairs(pkg_items) do
                    index_by_id[item.entry.resource_id] = item.index
                end
                local ok_call, call_err = pcall(function()
                    upload_mgr:UpdateResouceListV3(pkg_ids, function(_finish_num, _total_num, fail_ids, success_ids)
                        local seen = {}
                        for _, logic_id in ipairs(success_ids or {}) do
                            local idx = index_by_id[logic_id]
                            if idx then
                                seen[idx] = true
                                local entry = entries[idx]
                                local res_base = cur_map:GetResourceInfo(logic_id)
                                finish_item(job, idx, {
                                    index = idx,
                                    id = logic_id,
                                    name = entry and entry.name,
                                    asset_kind = entry and entry.asset_kind,
                                    asset_type = entry and entry.asset_type,
                                    success = true,
                                    status = "updated_package",
                                    server_id = res_base and safe_string(res_base, "GetServerId") or nil,
                                    upload_version = res_base and safe_number(res_base, "GetUploadVersion") or nil,
                                })
                            end
                        end
                        for _, logic_id in ipairs(fail_ids or {}) do
                            local idx = index_by_id[logic_id]
                            if idx then
                                seen[idx] = true
                                local entry = entries[idx]
                                finish_item(job, idx, {
                                    index = idx,
                                    id = logic_id,
                                    name = entry and entry.name,
                                    asset_kind = entry and entry.asset_kind,
                                    asset_type = entry and entry.asset_type,
                                    success = false,
                                    status = "failed",
                                    error = "cloud package upload failed",
                                    error_code = "EXEC_FAILED",
                                })
                            end
                        end
                        for _, item in ipairs(pkg_items) do
                            if not seen[item.index] then
                                finish_item(job, item.index, {
                                    index = item.index,
                                    id = item.entry.resource_id,
                                    name = item.entry.name,
                                    asset_kind = item.entry.asset_kind,
                                    asset_type = item.entry.asset_type,
                                    success = false,
                                    status = "failed",
                                    error = "upload finished without a result for this resource",
                                    error_code = "EXEC_FAILED",
                                })
                            end
                        end
                    end, function(total_num)
                        job.meta = job.meta or {}
                        job.meta.upload_total = tonumber(total_num) or #pkg_ids
                        if type(upload_mgr.WantUploadResouceV3) == "function" then
                            pcall(function() upload_mgr:WantUploadResouceV3() end)
                        end
                    end, function(finish_num, total_num)
                        job.meta = job.meta or {}
                        job.meta.progress = {
                            finish = tonumber(finish_num) or 0,
                            total = tonumber(total_num) or 0,
                        }
                    end, owid, false)
                end)
                if not ok_call then
                    for _, item in ipairs(pkg_items) do
                        finish_item(job, item.index, {
                            index = item.index,
                            id = item.entry.resource_id,
                            name = item.entry.name,
                            asset_kind = item.entry.asset_kind,
                            success = false,
                            error = "UpdateResouceListV3 failed: " .. tostring(call_err),
                            error_code = "EXEC_FAILED",
                        })
                    end
                end
            end
        end
    end
    for _, item in ipairs(other_items) do
        local idx = item.index
        local entry = item.entry
        if entry.server_id ~= nil and tostring(entry.server_id) ~= "" then
            finish_item(job, idx, {
                index = idx,
                id = entry.resource_id,
                name = entry.name,
                asset_kind = entry.asset_kind,
                asset_type = entry.asset_type,
                success = true,
                status = "already_uploaded",
                server_id = entry.server_id,
                upload_version = entry.upload_version,
            })
        else
            finish_item(job, idx, {
                index = idx,
                id = entry.resource_id,
                name = entry.name,
                asset_kind = entry.asset_kind,
                asset_type = entry.asset_type,
                success = false,
                status = "unsupported",
                error = "no safe cloud upload path for " .. tostring(entry.asset_kind)
                    .. " map resources; only material/effect packages sync to cloud "
                    .. "(local imports upload to cloud at creation)",
                error_code = "TOOL_UNAVAILABLE",
            })
        end
    end
    local wait = args.wait ~= false
    local wait_seconds = tonumber(args.wait_seconds) or 30
    if wait then
        return respond_when_done(job, wait_seconds, job_view)
    end
    return make_success(job_view(job))
end)

MiniWorldMCP.register('resource_job_status', function(args)
    args = args or {}
    local job_id = args.job_id
    if job_id ~= nil and job_id ~= "" then
        local job = jobs[tostring(job_id)]
        if not job then
            return make_error("job not found: " .. tostring(job_id), "NOT_FOUND")
        end
        local wait_seconds = tonumber(args.wait_seconds) or 0
        if wait_seconds > 0 then
            return respond_when_done(job, wait_seconds, job_view)
        end
        return make_success(job_view(job))
    end
    local list = {}
    for index = #job_order, 1, -1 do
        local job = jobs[job_order[index]]
        if job then list[#list + 1] = job_view(job) end
    end
    local limit = tonumber(args.limit) or 20
    if limit < 1 then limit = 1 end
    if limit > 100 then limit = 100 end
    local out = {}
    for index = 1, math.min(limit, #list) do
        out[index] = list[index]
    end
    return make_success({
        jobs = JsonArray(out),
        total = #list,
        returned = #out,
    })
end)
