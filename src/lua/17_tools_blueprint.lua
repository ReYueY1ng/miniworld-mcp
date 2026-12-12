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
    local name = (type(blueprint.GetName) == "function" and blueprint:GetName()) or blueprint.name
    local modPath = (type(blueprint.GetModPath) == "function" and blueprint:GetModPath()) or blueprint.modPath or ""
    local dim
    if type(blueprint.GetDim) == "function" then
        local d = blueprint:GetDim()
        if d then dim = { x = tonumber(d.x) or 0, y = tonumber(d.y) or 0, z = tonumber(d.z) or 0 } end
    end
    return {
        key = key, uuid = key, name = name, type = typeId,
        blueprint_type = BpTypeName(typeId), index = index,
        modPath = modPath, dim = dim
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

    local out = {}
    for i = 1, math.min(limit, total) do out[i] = list[i] end

    return make_success({
        blueprints = out, total = total, returned = #out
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
