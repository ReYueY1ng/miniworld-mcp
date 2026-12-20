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
    local seenIdentity = {}

    local function identityKey(meta)
        if not meta then return nil end
        return string.format("%s|%s|%s", tostring(meta.name), tostring(meta.assetTypeId), tostring(meta.folderIdx))
    end

    for uuid, data in pairs(dataMgr.datas or {}) do
        if type(data) == "table" and MatchesResourceFilter(data, args) then
            local meta = ToResourceMeta(data, "ResourceDataMgr")
            local id = meta and tostring(meta.uuid)
            local identity = identityKey(meta)
            if dedupe then
                if id then seen[id] = true end
                if identity then seenIdentity[identity] = true end
            end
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
                            local id = meta and tostring(meta.uuid)
                            local identity = identityKey(meta)
                            local hidden = dedupe and ((id and seen[id]) or (identity and seenIdentity[identity]))
                            if not hidden then
                                if dedupe and id then seen[id] = true end
                                if dedupe and identity then seenIdentity[identity] = true end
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

    local is_prefab = UgcAssetType ~= nil and meta.assetTypeId == UgcAssetType.PREFAB
    -- Internal guard for the delete_asset kind=prefab fallback: that path may
    -- only ever touch a real PREFAB resource, never another resource type that
    -- happens to share the uuid argument.
    if args._prefab_only == true and not is_prefab then
        return make_error("resource is not a PREFAB: " .. tostring(args.uuid), "NOT_FOUND")
    end
    if is_prefab and args.allow_prefab ~= true then
        return make_error("PREFAB resources should be deleted with delete_prefab", "INVALID_PARAMS")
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
