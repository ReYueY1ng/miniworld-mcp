-- 17_tools_blueprint.lua — blueprint tools
-- Dependencies: 00_util (make_success, make_error), 02_session (with_session), 01_registry (MiniWorldMCP)
-- Registers: list_blueprints, place_blueprint

 ---------------------------------------------------------------------------
-- Tools: list_blueprints, place_blueprint
---------------------------------------------------------------------------

local MiniWorldMCP = M.MiniWorldMCP
local make_success = M.make_success
local make_error = M.make_error
local with_session = M.with_session
local JsonArray = M.JsonArray

local BlueprintNameCache = {}
local BlueprintDimCache = {}

local function BlueprintCacheKey(typeId, key, modPath)
    return tostring(typeId) .. "|" .. tostring(key) .. "|" .. tostring(modPath or "")
end

local function LooksGeneratedBlueprintName(name, key)
    if type(name) ~= "string" or name == "" then return true end
    if key ~= nil and name == tostring(key) then return true end
    if name:match("^_?%d+_%d+_?$") or name:match("^bp%d+_") or name:match("^%d+$") then
        return true
    end
    return false
end

local function BlueprintDescName(typeId, key)
    local getInst = rawget(_G, "GetInst")
    if type(getInst) ~= "function" then return nil end
    local okDesc, descMgr = pcall(getInst, "UgcBluePrintListDesc")
    if okDesc and type(descMgr) == "table" then
        if type(descMgr.GetBluePrintDescDB) == "function" then
            local ok, db = pcall(function() return descMgr:GetBluePrintDescDB(typeId) end)
            if ok and type(db) == "table" then
                for _, desc in ipairs(db) do
                    if desc.key ~= nil and tostring(desc.key) == tostring(key)
                        and type(desc.name) == "string" and desc.name ~= "" then
                        return desc.name
                    end
                end
            end
        end
        if type(descMgr.GetBluePrintDesc) == "function" then
            local ok, desc = pcall(function() return descMgr:GetBluePrintDesc(key) end)
            if ok and type(desc) == "table" and type(desc.name) == "string" and desc.name ~= "" then
                return desc.name
            end
        end
    end
    local okSvc, service = pcall(getInst, "UgcBluePrintService")
    if okSvc and type(service) == "table" then
        for _, getter in ipairs({ "GetUploadList", "GetOfficeList" }) do
            if type(service[getter]) == "function" then
                local ok, list = pcall(function() return service[getter](service) end)
                if ok and type(list) == "table" then
                    for _, entry in ipairs(list) do
                        local entryKey = entry.id or entry.localId or entry.key or entry.uuid
                        if entryKey ~= nil and tostring(entryKey) == tostring(key)
                            and type(entry.name) == "string" and entry.name ~= "" then
                            return entry.name
                        end
                    end
                end
            end
        end
    end
    return nil
end

local function IsPlaceholderDim(dim)
    return type(dim) == "table" and dim.x == 1 and dim.y == 1 and dim.z == 1
end

local function BetterDim(current, candidate)
    if type(candidate) ~= "table" then return current end
    if type(current) ~= "table" then return candidate end
    if IsPlaceholderDim(current) and not IsPlaceholderDim(candidate) then return candidate end
    return current
end

local function ResolveBlueprintName(typeId, key, modPath, liveName)
    local cacheKey = BlueprintCacheKey(typeId, key, modPath)
    if not LooksGeneratedBlueprintName(liveName, key) then
        BlueprintNameCache[cacheKey] = liveName
    end
    local descName = BlueprintDescName(typeId, key)
    if descName and not LooksGeneratedBlueprintName(descName, key) then
        BlueprintNameCache[cacheKey] = descName
        return descName
    end
    local cached = BlueprintNameCache[cacheKey]
    if cached ~= nil and LooksGeneratedBlueprintName(liveName, key) then
        return cached
    end
    return liveName
end

local function BlueprintTypeDefs()
    local function gnum(name, fallback)
        local v = rawget(_G, name)
        v = tonumber(v)
        return v or fallback
    end
    return {
        { placeable = true,  name = "CustomBluePrint",   key = "custom",   id = gnum("CustomBluePrint", 0),
          aliases = { "custom", "self", "user" } },
        { placeable = true,  name = "OfficialBluePrint",  key = "official", id = gnum("OfficialBluePrint", 1),
          aliases = { "official", "office" } },
        { placeable = false, name = "ResBluePrint",       key = "res",      id = gnum("ResBluePrint", 2),
          aliases = { "res", "resource" } },
        { placeable = true,  name = "VarLibBluePrint",    key = "varlib",   id = gnum("VarLibBluePrint", 3),
          aliases = { "varlib", "var", "variable" } },
    }
end

local function BpTypeName(typeId)
    typeId = tonumber(typeId)
    for _, def in ipairs(BlueprintTypeDefs()) do
        if def.id == typeId then return def.key end
    end
    return tostring(typeId)
end

local function BpResolveType(value)
    if value == nil or value == "" or value == "all" then return nil end
    local num = tonumber(value)
    if num then return num end
    local text = string.lower(tostring(value))
    for _, def in ipairs(BlueprintTypeDefs()) do
        if text == string.lower(def.key) or text == string.lower(def.name) then return def.id end
        for _, alias in ipairs(def.aliases or {}) do
            if text == string.lower(alias) then return def.id end
        end
    end
    return nil
end

local function BpResolveTypeList(args, placeableOnly)
    local explicit = BpResolveType(args.blueprint_type or args.type)
    if explicit ~= nil then return { explicit } end
    local out = {}
    for _, def in ipairs(BlueprintTypeDefs()) do
        if not placeableOnly or def.placeable then out[#out + 1] = def.id end
    end
    return out
end

local function BpIsPlaceable(typeId)
    typeId = tonumber(typeId)
    for _, def in ipairs(BlueprintTypeDefs()) do
        if def.id == typeId then return def.placeable == true end
    end
    return false
end

local function BpMeta(blueprint, typeId, index)
    if not blueprint then return nil end
    local key = (type(blueprint.GetKey) == "function" and blueprint:GetKey()) or blueprint.key
    local liveName = (type(blueprint.GetName) == "function" and blueprint:GetName()) or blueprint.name
    local modPath = (type(blueprint.GetModPath) == "function" and blueprint:GetModPath()) or blueprint.modPath or ""
    local dim
    if type(blueprint.GetDim) == "function" then
        local d = blueprint:GetDim()
        if d then dim = { x = tonumber(d.x) or 0, y = tonumber(d.y) or 0, z = tonumber(d.z) or 0 } end
    end
    local cacheKey = BlueprintCacheKey(typeId, key, modPath)
    local cachedDim = BlueprintDimCache[cacheKey]
    if type(dim) == "table" and not IsPlaceholderDim(dim) then
        BlueprintDimCache[cacheKey] = dim
    else
        dim = BetterDim(dim, cachedDim)
    end
    local name = ResolveBlueprintName(typeId, key, modPath, liveName)
    return {
        key = key, uuid = key, name = name, type = typeId,
        blueprint_type = BpTypeName(typeId), index = index,
        modPath = modPath, dim = dim,
        dim_loaded = dim ~= nil and not IsPlaceholderDim(dim),
        dim_placeholder = IsPlaceholderDim(dim),
    }
end

local function BpMatches(meta, args)
    if not meta then return false end
    local name = tostring(meta.name or "")
    local key = tostring(meta.key or "")
    if args.key and args.key ~= "" and key ~= tostring(args.key) then return false end
    if args.name and args.name ~= "" and name ~= tostring(args.name) then return false end
    if args.name_prefix and string.sub(name, 1, #args.name_prefix) ~= args.name_prefix then return false end
    if args.key_prefix and string.sub(key, 1, #args.key_prefix) ~= args.key_prefix then return false end
    if args.name_contains and not string.find(name, tostring(args.name_contains), 1, true) then return false end
    if args.key_contains and not string.find(key, tostring(args.key_contains), 1, true) then return false end
    return true
end

local function ListBlueprintsInternal(args)
    if not UGCBluePrintMgrIns then return nil, "UGCBluePrintMgrIns not available" end
    args = args or {}
    local out = {}
    for _, typeId in ipairs(BpResolveTypeList(args, false)) do
        local ok, count = pcall(function() return UGCBluePrintMgrIns:GetBluePrintNums(typeId) end)
        count = ok and tonumber(count) or 0
        for index = 0, count - 1 do
            local ok2, bp = pcall(function() return UGCBluePrintMgrIns:GetBluePrint(typeId, index) end)
            if ok2 and bp then
                local meta = BpMeta(bp, typeId, index)
                if meta and (meta.dim_placeholder or LooksGeneratedBlueprintName(meta.name, meta.key))
                    and type(UGCBluePrintMgrIns.GetBluePrintByKey) == "function" then
                    local ok3, loaded = pcall(function()
                        return UGCBluePrintMgrIns:GetBluePrintByKey(
                            typeId, tostring(meta.key), meta.modPath or "")
                    end)
                    if ok3 and loaded and loaded ~= bp then
                        local loadedMeta = BpMeta(loaded, typeId, index)
                        if loadedMeta then
                            meta.dim = BetterDim(meta.dim, loadedMeta.dim)
                            meta.dim_loaded = meta.dim ~= nil and not IsPlaceholderDim(meta.dim)
                            meta.dim_placeholder = IsPlaceholderDim(meta.dim)
                            if LooksGeneratedBlueprintName(meta.name, meta.key)
                                and not LooksGeneratedBlueprintName(loadedMeta.name, meta.key) then
                                meta.name = loadedMeta.name
                            end
                        end
                    end
                end
                if BpMatches(meta, args) then
                    out[#out + 1] = meta
                end
            end
        end
    end
    table.sort(out, function(a, b)
        return tostring(a.name or a.key or "") < tostring(b.name or b.key or "")
    end)
    return out
end

local function FindBlueprintInternal(args)
    if not UGCBluePrintMgrIns then return nil, nil, "UGCBluePrintMgrIns not available" end
    args = args or {}
    local typeList = BpResolveTypeList(args, true)
    local modPath = args.modPath or args.mod_path or ""
    if args.key and args.key ~= "" then
        for _, typeId in ipairs(typeList) do
            local ok, bp = pcall(function()
                return UGCBluePrintMgrIns:GetBluePrintByKey(typeId, tostring(args.key), modPath)
            end)
            if ok and bp then return bp, BpMeta(bp, typeId, nil) end
        end
    end
    local list = ListBlueprintsInternal(args)
    if list and #list > 0 then
        local meta = list[1]
        local ok, bp = pcall(function()
            return UGCBluePrintMgrIns:GetBluePrintByKey(meta.type, meta.key, meta.modPath or "")
                or UGCBluePrintMgrIns:GetBluePrint(meta.type, meta.index or 0)
        end)
        if ok and bp then return bp, meta end
    end
    return nil, nil, "blueprint not found"
end

MiniWorldMCP.register('list_blueprints', with_session(function(args)
    args = args or {}
    local list, err = ListBlueprintsInternal(args)
    if not list then return make_error(err) end

    local total = #list
    local limit = tonumber(args.limit) or 100
    if limit < 1 then limit = 1 end
    if limit > 500 then limit = 500 end
    local offset = tonumber(args.offset) or 0
    if offset < 0 then offset = 0 end
    offset = math.floor(offset)

    local out = {}
    for i = offset + 1, math.min(offset + limit, total) do out[#out + 1] = list[i] end

    return make_success({
        blueprints = JsonArray(out),
        total = total,
        returned = #out,
        offset = offset,
    })
end))

local function ToBlockCoord(value, fallback)
    value = tonumber(value)
    if not value then return fallback end
    local blockSize = tonumber(BLOCK_SIZE) or 100
    return value / blockSize
end

MiniWorldMCP.register('place_blueprint', with_session(function(args)
    args = args or {}
    if (not args.key or args.key == "") and (not args.name or args.name == "")
        and (not args.name_contains or args.name_contains == "") then
        return make_error("key, name or name_contains required")
    end
    if not UGCBluePrintMgrIns then
        return make_error("UGCBluePrintMgrIns not available")
    end

    local blueprint, meta, findErr = FindBlueprintInternal(args)
    if not blueprint then return make_error(findErr or "blueprint not found") end

    if not BpIsPlaceable(meta.type) then
        return make_error("blueprint_type is not placeable: " .. tostring(meta.blueprint_type))
    end

    local pos = args.position or {}
    local px, py, pz
    if args.x ~= nil and args.y ~= nil and args.z ~= nil then
        px = math.floor(tonumber(args.x) or 0)
        py = math.floor(tonumber(args.y) or 0)
        pz = math.floor(tonumber(args.z) or 0)
    elseif pos.x ~= nil and pos.y ~= nil and pos.z ~= nil then
        px = math.floor(tonumber(pos.x) or 0)
        py = math.floor(tonumber(pos.y) or 0)
        pz = math.floor(tonumber(pos.z) or 0)
    else
        local cx, cy, cz = 0, 5, 0
        if CurMainPlayer and CurMainPlayer.getPosition then
            local ok, r1, r2, r3 = pcall(function()
                return CurMainPlayer:getPosition(0, 0, 0)
            end)
            if ok then cx, cy, cz = r1 or 0, r2 or 5, r3 or 0 end
            cx = ToBlockCoord(cx, 0)
            cy = ToBlockCoord(cy, 5)
            cz = ToBlockCoord(cz, 0)
        end
        local dx, dz = 0, -1
        if CurMainPlayer and CurMainPlayer.GetPlayerControl then
            local ok, lookDir = pcall(function()
                return CurMainPlayer:GetPlayerControl():getLookDir()
            end)
            if ok and lookDir then
                local lx = tonumber(lookDir.x) or 0
                local lz = tonumber(lookDir.z) or 0
                if math.abs(lx) > math.abs(lz) then
                    dx = lx >= 0 and 1 or -1; dz = 0
                else
                    dx = 0; dz = lz >= 0 and 1 or -1
                end
            end
        end
        local distance = tonumber(args.distance) or 6
        cx = cx + dx * distance
        cz = cz + dz * distance
        if meta.dim then
            cx = cx - (tonumber(meta.dim.x) or 0) / 2
            cz = cz - (tonumber(meta.dim.z) or 0) / 2
        end
        px = math.floor(cx)
        py = math.floor(cy)
        pz = math.floor(cz)
    end

    local rotateAngle = math.floor(tonumber(args.rotateAngle or args.rotate) or 0)
    local mirrorX = args.mirrorX == true
    local replaceAll = args.replaceAll == true
    local modPath = args.modPath or meta.modPath or ""

    local ok, ret = pcall(function()
        return UGCBluePrintMgrIns:BuildBluePrintByKeyForTrigger(
            px, py, pz, tostring(meta.key), tonumber(meta.type),
            rotateAngle, mirrorX, replaceAll, tostring(modPath)
        )
    end)
    if not ok then return make_error(tostring(ret)) end

    if type(meta.key) ~= "nil" and type(UGCBluePrintMgrIns.GetBluePrintByKey) == "function" then
        local okReload, refreshed = pcall(function()
            return UGCBluePrintMgrIns:GetBluePrintByKey(
                tonumber(meta.type), tostring(meta.key), meta.modPath or "")
        end)
        if okReload and refreshed then
            local refreshedMeta = BpMeta(refreshed, tonumber(meta.type), meta.index)
            if refreshedMeta then
                meta.name = ResolveBlueprintName(tonumber(meta.type), meta.key, meta.modPath,
                    refreshedMeta.name)
                local liveDim = refreshedMeta.dim
                if type(liveDim) == "table" and not IsPlaceholderDim(liveDim) then
                    meta.dim = liveDim
                    meta.dim_loaded = true
                    meta.dim_placeholder = false
                    BlueprintDimCache[BlueprintCacheKey(meta.type, meta.key, meta.modPath)] = liveDim
                end
            end
        end
    end

    local pending = ret ~= true and meta.blueprint_type == "official"

    return make_success({
        ok = ret == true or pending,
        placed = ret == true,
        pending = pending,
        blueprint = meta,
        key = meta.key,
        name = meta.name,
        blueprint_type = meta.blueprint_type,
        position = { x = px, y = py, z = pz },
        rotateAngle = rotateAngle,
        mirrorX = mirrorX,
        replaceAll = replaceAll,
        modPath = modPath,
    })
end))
