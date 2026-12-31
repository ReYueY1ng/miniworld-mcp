-- 22_tools_world_block.lua — world block read/write (map blocks)
-- Dependencies: 00_util (make_success, make_error, JsonArray), 01_registry (MiniWorldMCP)
-- Registers: get_block, set_block, destroy_block, fill_blocks
--
-- These tools edit the blocks of the *current world* (the map open in the
-- scene editor or the running game), not prefab nodes.  Writes follow the
-- same paths as the editor's own AI building executor:
--   1. the UGC framework service Service.Block (2-size blocks, archive
--      notification and the script-use check),
--   2. CurWorld directly (world:setBlockAll / setBlockEx / destroyBlockEx)
--      when the framework service is not initialized.
-- Edits apply immediately and are not recorded on the editor undo stack; the
-- caller is expected to save/exit the editor as usual.

local MiniWorldMCP = M.MiniWorldMCP
local make_success = M.make_success
local make_error = M.make_error
local JsonArray = M.JsonArray

-- Hard ceiling for one fill call; bigger regions must be split so a single
-- request never freezes the main Lua thread for long.
local MAX_FILL_BLOCKS = 16384
local DEFAULT_FILL_BLOCKS = 4096
local FAILURE_SAMPLES = 5

-- Ids the Block service hard-codes as two-grid blocks in addition to the
-- definition flags below (mirrors services/block.lua is2Sizeblock).
local TWO_SIZE_IDS = { [582] = true, [722] = true, [883] = true, [828] = true, [884] = true, [885] = true, [1180] = true }

local function IsFiniteNumber(value)
    return type(value) == "number" and value == value
        and value ~= math.huge and value ~= -math.huge
end

---@param value any
---@return integer|nil
local function ToBlockCoord(value)
    local number = tonumber(value)
    if not IsFiniteNumber(number) then return nil end
    return math.floor(number)
end

local function ToInt(value)
    local number = tonumber(value)
    if not IsFiniteNumber(number) then return nil end
    return math.floor(number)
end

local function ServiceTable()
    return rawget(_G, "Service")
end

--- Current world: Service.World:GetWorldById(nil) returns CurWorld in the
--- official world service; fall back to the CurWorld global directly.
local function CurrentWorld()
    local service = ServiceTable()
    if type(service) == "table" and type(service.World) == "table"
        and type(service.World.GetWorldById) == "function" then
        local ok, world = pcall(function() return service.World:GetWorldById(nil) end)
        if ok and world then return world end
    end
    return rawget(_G, "CurWorld")
end

local function CurrentWorldId()
    local service = ServiceTable()
    if type(service) == "table" and type(service.World) == "table"
        and type(service.World.GetCurMapId) == "function" then
        local ok, id = pcall(function() return service.World:GetCurMapId() end)
        if ok and IsFiniteNumber(tonumber(id)) then return tonumber(id) end
    end
    local world = CurrentWorld()
    if world and type(world.getCurMapID) == "function" then
        local ok, id = pcall(function() return world:getCurMapID() end)
        if ok and IsFiniteNumber(tonumber(id)) then return tonumber(id) end
    end
    return nil
end

--- The UGC framework block service.  It is the only path that handles
--- two-grid blocks and notifies WorldArchiveMgr after a write.
local function BlockService()
    local service = ServiceTable()
    if type(service) == "table" and type(service.Block) == "table" then
        return service.Block
    end
    return nil
end

local function Context()
    local world = CurrentWorld()
    if not world then
        return nil, "no current world is loaded; open a map first", "SESSION_UNAVAILABLE"
    end
    return {
        world = world,
        world_id = CurrentWorldId(),
        service = BlockService(),
    }
end

local function NotifyChanged()
    local manager = rawget(_G, "WorldArchiveMgr")
    if type(manager) == "table" and type(manager.OnBlockChangedByManual) == "function" then
        pcall(function() manager:OnBlockChangedByManual() end)
    end
end

--- Read the block id at a coordinate: framework service first (custom blocks
--- come back as their asset id string), then the world object directly.
---@return integer|string|nil
local function ReadBlockId(ctx, x, y, z)
    local service = ctx.service
    if service and type(service.GetBlockID) == "function" then
        local ok, value = pcall(function()
            return service:GetBlockID(x, y, z, ctx.world_id)
        end)
        if ok and value ~= nil and value ~= false then
            return tonumber(value) or value
        end
    end
    local world = ctx.world
    if world and type(world.getBlockID) == "function" then
        local ok, value = pcall(function() return world:getBlockID(x, y, z) end)
        if ok and value ~= nil and value ~= false then
            return tonumber(value) or value
        end
    end
    return nil
end

local function ReadBlockData(ctx, x, y, z)
    local service = ctx.service
    if service and type(service.GetBlockData) == "function" then
        local ok, value = pcall(function() return service:GetBlockData(x, y, z, ctx.world_id) end)
        if ok and value ~= nil then return tonumber(value) or value end
    end
    local world = ctx.world
    if world and type(world.getBlockData) == "function" then
        local ok, value = pcall(function() return world:getBlockData(x, y, z) end)
        if ok and value ~= nil then return tonumber(value) or value end
    end
    return 0
end

local function BlockName(blockId)
    if blockId == nil then return nil end
    if tonumber(blockId) == 0 then return "air" end
    local service = BlockService()
    if service and type(service.GetBlockDefName) == "function" then
        local ok, name = pcall(function() return service:GetBlockDefName(blockId) end)
        if ok and type(name) == "string" and name ~= "" then return name end
    end
    local csv = rawget(_G, "BlockDefCsv")
    if type(csv) == "table" and type(csv.get) == "function" then
        local ok, def = pcall(csv.get, csv, tonumber(blockId) or blockId, false)
        if ok and type(def) == "table" and type(def.Name) == "string" then return def.Name end
    end
    return nil
end

local function IsTwoSize(blockId)
    local id = tonumber(blockId)
    if not id then return false end
    if TWO_SIZE_IDS[id] then return true end
    local defMgr = rawget(_G, "DefMgr")
    if type(defMgr) == "table" and type(defMgr.getBlockDef) == "function" then
        local ok, def = pcall(defMgr.getBlockDef, defMgr, id, false)
        if ok and type(def) == "table" then
            if def.MultiGridsBlockType then return true end
            if tonumber(def.sMultiSize) and tonumber(def.sMultiSize) > 0 then return true end
        end
    end
    return false
end

--- Place one non-air block.  Returns true when the write was accepted.
local function WriteBlock(ctx, x, y, z, blockId, data)
    local service = ctx.service
    if service and type(service.SetBlockAll) == "function" then
        local ok, ret = pcall(function()
            return service:SetBlockAll(x, y, z, blockId, data, ctx.world_id, true)
        end)
        return ok and ret == true
    end

    local world = ctx.world
    local numericId = tonumber(blockId)
    if not world or not numericId then return false end

    if IsTwoSize(numericId) and type(world.setBlockEx) == "function" then
        local ok, ret = pcall(function() return world:setBlockEx(numericId, x, y, z, data) end)
        if ok and ret ~= false then NotifyChanged() return true end
    end
    if type(world.setBlockAll) == "function" then
        local ok, ret = pcall(function() return world:setBlockAll(x, y, z, numericId, data, 3) end)
        if not ok then
            ok, ret = pcall(function() return world:setBlockAll(x, y, z, numericId, data) end)
        end
        if ok and ret ~= false then NotifyChanged() return true end
    end
    return false
end

--- Remove one block (block id 0).  Returns true when the cell is gone.
local function RemoveBlock(ctx, x, y, z, drop)
    local service = ctx.service
    if service and type(service.DestroyBlock) == "function" then
        local ok, ret = pcall(function()
            return service:DestroyBlock(x, y, z, drop == true, ctx.world_id, true)
        end)
        return ok and ret == true
    end

    local world = ctx.world
    if world and type(world.destroyBlockEx) == "function" then
        local ok, ret = pcall(function() return world:destroyBlockEx(x, y, z, drop == true) end)
        if ok and ret ~= false then NotifyChanged() return true end
    end
    if world and type(world.setBlockAll) == "function" then
        local ok, ret = pcall(function() return world:setBlockAll(x, y, z, 0, 0, 3) end)
        if ok and ret ~= false then NotifyChanged() return true end
    end
    return false
end

local function BlockFlag(ctx, method, x, y, z)
    local service = ctx.service
    if service and type(service[method]) == "function" then
        local ok, value = pcall(function()
            return service[method](service, x, y, z, ctx.world_id)
        end)
        if ok and type(value) == "boolean" then return value end
    end
    local world = ctx.world
    local worldMethod = method:sub(1, 1):lower() .. method:sub(2)
    if world and type(world[worldMethod]) == "function" then
        local ok, value = pcall(function() return world[worldMethod](world, x, y, z) end)
        if ok and type(value) == "boolean" then return value end
    end
    return nil
end

local function SameBlock(left, right)
    if left == nil or right == nil then return false end
    return tostring(left) == tostring(right)
end

local function BlockInfo(ctx, x, y, z)
    local id = ReadBlockId(ctx, x, y, z)
    return {
        x = x,
        y = y,
        z = z,
        block_id = id,
        block_name = BlockName(id),
        data = ReadBlockData(ctx, x, y, z),
    }
end

local function CoordArgs(args)
    local x = ToBlockCoord(args.x)
    local y = ToBlockCoord(args.y)
    local z = ToBlockCoord(args.z)
    if not x or not y or not z then return nil end
    return x, y, z
end

local function BlockIdArg(value)
    if IsFiniteNumber(tonumber(value)) then
        local id = math.floor(tonumber(value))
        if id < 0 then return nil end
        return id
    end
    if type(value) == "string" and value ~= "" then return value end
    return nil
end

MiniWorldMCP.register('get_block', function(args)
    args = args or {}
    local x, y, z = CoordArgs(args)
    if not x then
        return make_error("x, y and z are required block coordinates", "INVALID_PARAMS")
    end
    local ctx, err, code = Context()
    if not ctx then return make_error(err, code) end

    local info = BlockInfo(ctx, x, y, z)
    if info.block_id == nil then
        return make_error("could not read the block at " .. x .. "," .. y .. "," .. z,
            "EXEC_FAILED")
    end
    info.world_id = ctx.world_id
    info.solid = BlockFlag(ctx, "IsSolidBlock", x, y, z)
    info.liquid = BlockFlag(ctx, "IsLiquidBlock", x, y, z)
    info.air = BlockFlag(ctx, "IsAirBlock", x, y, z)
    return make_success(info)
end)

MiniWorldMCP.register('set_block', function(args)
    args = args or {}
    local x, y, z = CoordArgs(args)
    if not x then
        return make_error("x, y and z are required block coordinates", "INVALID_PARAMS")
    end
    local blockId = BlockIdArg(args.block_id)
    if blockId == nil then
        return make_error("block_id required (a block id; 0 clears the cell)", "INVALID_PARAMS")
    end
    local isClear = tonumber(blockId) == 0
    if isClear and args.confirm ~= true then
        return make_error("clearing a block (block_id=0) requires confirm=true",
            "CONFIRM_REQUIRED")
    end
    local data = ToInt(args.data) or 0

    local ctx, err, code = Context()
    if not ctx then return make_error(err, code) end

    local previous = BlockInfo(ctx, x, y, z)
    local ok
    if isClear then
        ok = RemoveBlock(ctx, x, y, z, false)
    else
        ok = WriteBlock(ctx, x, y, z, blockId, data)
    end
    if not ok then
        return make_error("block write failed at " .. x .. "," .. y .. "," .. z
            .. " (block_id " .. tostring(blockId) .. ")", "EXEC_FAILED")
    end

    local now = BlockInfo(ctx, x, y, z)
    return make_success({
        world_id = ctx.world_id,
        x = x,
        y = y,
        z = z,
        block_id = now.block_id,
        block_name = now.block_name,
        data = now.data,
        requested_block_id = blockId,
        requested_data = data,
        previous = previous,
        verified = isClear and tonumber(now.block_id) == 0 or SameBlock(now.block_id, blockId),
    })
end)

MiniWorldMCP.register('destroy_block', function(args)
    args = args or {}
    if args.confirm ~= true then
        return make_error("destroy_block requires confirm=true", "CONFIRM_REQUIRED")
    end
    local x, y, z = CoordArgs(args)
    if not x then
        return make_error("x, y and z are required block coordinates", "INVALID_PARAMS")
    end

    local ctx, err, code = Context()
    if not ctx then return make_error(err, code) end

    local previous = BlockInfo(ctx, x, y, z)
    if tonumber(previous.block_id) == 0 then
        return make_success({
            world_id = ctx.world_id,
            x = x,
            y = y,
            z = z,
            destroyed = false,
            already_air = true,
            previous = previous,
        })
    end

    local ok = RemoveBlock(ctx, x, y, z, args.drop == true)
    if not ok then
        return make_error("destroy failed at " .. x .. "," .. y .. "," .. z, "EXEC_FAILED")
    end
    local now = BlockInfo(ctx, x, y, z)
    return make_success({
        world_id = ctx.world_id,
        x = x,
        y = y,
        z = z,
        destroyed = true,
        drop = args.drop == true,
        previous = previous,
        block_id = now.block_id,
        verified = tonumber(now.block_id) == 0,
    })
end)

MiniWorldMCP.register('fill_blocks', function(args)
    args = args or {}
    if args.confirm ~= true then
        return make_error("fill_blocks requires confirm=true", "CONFIRM_REQUIRED")
    end
    local x1 = ToBlockCoord(args.x1)
    local y1 = ToBlockCoord(args.y1)
    local z1 = ToBlockCoord(args.z1)
    local x2 = ToBlockCoord(args.x2)
    local y2 = ToBlockCoord(args.y2)
    local z2 = ToBlockCoord(args.z2)
    if not x1 or not y1 or not z1 or not x2 or not y2 or not z2 then
        return make_error("x1, y1, z1, x2, y2 and z2 are required block coordinates",
            "INVALID_PARAMS")
    end
    local blockId = BlockIdArg(args.block_id)
    if blockId == nil then
        return make_error("block_id required (a block id; 0 clears the box)", "INVALID_PARAMS")
    end
    local data = ToInt(args.data) or 0
    local isClear = tonumber(blockId) == 0

    local limit = ToInt(args.max_blocks) or DEFAULT_FILL_BLOCKS
    limit = math.max(1, math.min(limit, MAX_FILL_BLOCKS))

    local fromX, toX = math.min(x1, x2), math.max(x1, x2)
    local fromY, toY = math.min(y1, y2), math.max(y1, y2)
    local fromZ, toZ = math.min(z1, z2), math.max(z1, z2)
    local volume = (toX - fromX + 1) * (toY - fromY + 1) * (toZ - fromZ + 1)
    if volume > limit then
        return make_error(string.format(
            "region has %d blocks, exceeds max_blocks=%d; split the region or raise max_blocks (ceiling %d)",
            volume, limit, MAX_FILL_BLOCKS), "INVALID_PARAMS")
    end

    local ctx, err, code = Context()
    if not ctx then return make_error(err, code) end

    local changed, failed = 0, {}
    for y = fromY, toY do
        for x = fromX, toX do
            for z = fromZ, toZ do
                local ok
                if isClear then
                    ok = RemoveBlock(ctx, x, y, z, false)
                else
                    ok = WriteBlock(ctx, x, y, z, blockId, data)
                end
                if ok then
                    changed = changed + 1
                else
                    if #failed < FAILURE_SAMPLES then
                        failed[#failed + 1] = { x = x, y = y, z = z }
                    end
                end
            end
        end
    end

    return make_success({
        world_id = ctx.world_id,
        from = { x = fromX, y = fromY, z = fromZ },
        to = { x = toX, y = toY, z = toZ },
        volume = volume,
        block_id = blockId,
        block_name = isClear and "air" or BlockName(blockId),
        data = data,
        cleared = isClear and changed or 0,
        placed = isClear and 0 or changed,
        failed = volume - changed,
        sample_failures = JsonArray(failed),
        max_blocks = limit,
    })
end)
