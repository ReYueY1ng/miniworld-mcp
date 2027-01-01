-- 22_block_core.lua — world block plumbing shared by the world_block (read) and
-- world_edit (write) facades.
--
-- Reads use the native ``CurWorld`` getters.  Writes default to the native
-- ``setBlockAll`` / ``setBlockEx`` / ``destroyBlockEx`` path: it applies on the
-- same frame and is not gated by the UGC framework's ``CheckItemScriptUse``
-- filter that ``Service.World`` / ``Service.Block`` apply.  ``AreaManager``
-- keeps the one-call batch operations for very large regions, but accepts them
-- a frame or more later, so an area write reports ``settled`` from a read-back.
--
-- Dependencies: 00_util (JsonArray), 01_registry (MiniWorldMCP)

local MiniWorldMCP = M.MiniWorldMCP
local JsonArray = M.JsonArray

local core = {}

core.MAX_CELLS = 262144
core.PATH_THRESHOLD = 4096
core.UNDO_STEPS = 8
core.UNDO_CELLS = 262144

-- Native write flags: 1 = notify, 2 = mark dirty.
local NATIVE_FLAGS = 3

local function ServiceTable()
    return rawget(_G, "Service")
end

local function IsFiniteNumber(value)
    return type(value) == "number" and value == value
        and value ~= math.huge and value ~= -math.huge
end

---@param value any
---@return integer|nil
local function ToCoord(value)
    local number = tonumber(value)
    if not IsFiniteNumber(number) then return nil end
    return math.floor(number)
end

---@param value any
---@return integer|nil
local function ToInt(value)
    local number = tonumber(value)
    if not IsFiniteNumber(number) then return nil end
    return math.floor(number)
end

core.ToCoord = ToCoord
core.ToInt = ToInt

-- ── world / service resolution ─────────────────────────────────────────────

function core.CurrentWorld()
    local service = ServiceTable()
    if type(service) == "table" and type(service.World) == "table"
        and type(service.World.GetWorldById) == "function" then
        local ok, world = pcall(function() return service.World:GetWorldById(nil) end)
        if ok and world then return world end
    end
    return rawget(_G, "CurWorld")
end

function core.WorldId()
    local service = ServiceTable()
    if type(service) == "table" and type(service.World) == "table"
        and type(service.World.GetCurMapId) == "function" then
        local ok, id = pcall(function() return service.World:GetCurMapId() end)
        if ok and IsFiniteNumber(tonumber(id)) then return tonumber(id) end
    end
    local world = core.CurrentWorld()
    if world and type(world.getCurMapID) == "function" then
        local ok, id = pcall(function() return world:getCurMapID() end)
        if ok and IsFiniteNumber(tonumber(id)) then return tonumber(id) end
    end
    return nil
end

--- tolua exposes AreaManager as userdata, so a table check alone would miss it.
function core.AreaManager()
    local manager = rawget(_G, "AreaManager")
    local kind = type(manager)
    if kind == "table" or kind == "userdata" then return manager end
    return nil
end

---@return string
function core.ResolvePath(requested, volume)
    local path = tostring(requested or "auto")
    if path == "native" or path == "area" or path == "service" then return path end
    if core.AreaManager() ~= nil and (tonumber(volume) or 0) > core.PATH_THRESHOLD then
        return "area"
    end
    return "native"
end

---@return table|nil, string|nil, string|nil
function core.Context()
    local world = core.CurrentWorld()
    if not world then
        return nil, "no current world is loaded; open a map first", "SESSION_UNAVAILABLE"
    end
    local service = ServiceTable()
    local blockService = type(service) == "table" and type(service.Block) == "table"
        and service.Block or nil
    return {
        world = world,
        world_id = core.WorldId(),
        service = blockService,
    }
end

-- ── box math ──────────────────────────────────────────────────────────────

---@return table|nil, string|nil
function core.Box(x1, y1, z1, x2, y2, z2)
    local ax, ay, az = ToCoord(x1), ToCoord(y1), ToCoord(z1)
    local bx, by, bz = ToCoord(x2), ToCoord(y2), ToCoord(z2)
    if not ax or not ay or not az or not bx or not by or not bz then
        return nil, "x1, y1, z1, x2, y2 and z2 are required block coordinates"
    end
    local box = {
        x0 = math.min(ax, bx),
        y0 = math.min(ay, by),
        z0 = math.min(az, bz),
        x1 = math.max(ax, bx),
        y1 = math.max(ay, by),
        z1 = math.max(az, bz),
    }
    box.volume = (box.x1 - box.x0 + 1) * (box.y1 - box.y0 + 1) * (box.z1 - box.z0 + 1)
    return box
end

function core.BoxList(box)
    return { x = box.x0, y = box.y0, z = box.z0 }
end

--- Stops early when ``fn`` returns true; order is y -> x -> z like the editor's
--- own AI builder, so a partial slice leaves a contiguous lower slab.
function core.ForEachCell(box, fn)
    for y = box.y0, box.y1 do
        for x = box.x0, box.x1 do
            for z = box.z0, box.z1 do
                local stop = fn(x, y, z)
                if stop then return true end
            end
        end
    end
    return false
end

-- ── block identity ─────────────────────────────────────────────────────────

--- tolua hands engine objects over as userdata, so a ``type(x) == "table"``
--- check silently hides BlockDefCsv, DefMgr and CustomUI in the running game.
function core.IsObject(value)
    local kind = type(value)
    return kind == "table" or kind == "userdata"
end

function core.BlockIdArg(value)
    if IsFiniteNumber(tonumber(value)) then
        local id = math.floor(tonumber(value))
        if id < 0 then return nil end
        return id
    end
    if type(value) == "string" and value ~= "" then return value end
    return nil
end

function core.BlockDef(blockId)
    local csv = rawget(_G, "BlockDefCsv")
    if core.IsObject(csv) and type(csv.get) == "function" then
        local ok, def = pcall(csv.get, csv, tonumber(blockId) or blockId, false)
        if ok and core.IsObject(def) then return def end
    end
    return nil
end

function core.BlockName(blockId)
    if blockId == nil then return nil end
    local numeric = tonumber(blockId)
    if numeric == 0 then return "air" end
    local service = ServiceTable()
    if type(service) == "table" and type(service.Block) == "table"
        and type(service.Block.GetBlockDefName) == "function" then
        local ok, name = pcall(function() return service.Block:GetBlockDefName(numeric or blockId) end)
        if ok and type(name) == "string" and name ~= "" then return name end
    end
    local def = core.BlockDef(blockId)
    if core.IsObject(def) and type(def.Name) == "string" and def.Name ~= "" then return def.Name end
    return nil
end

--- Game descriptions carry colour markup (#rrggbbaa) and item references
--- (@item_102#); an agent reading them wants the plain sentence.
local function plain_text(value)
    if type(value) ~= "string" then return value end
    local text = value:gsub("#[rn]", "\n")
    text = text:gsub("#%x+", "")
    text = text:gsub("@[%w_]+#", "")
    return (text:gsub("\n%s*", "\n"))
end

function core.BlockDesc(blockId)
    local numeric = tonumber(blockId)
    if numeric then
        local defMgr = rawget(_G, "DefMgr")
        if core.IsObject(defMgr) and type(defMgr.getItemDef) == "function" then
            local ok, def = pcall(defMgr.getItemDef, defMgr, numeric, false)
            if ok and core.IsObject(def) and type(def.Desc) == "string" and def.Desc ~= "" then
                return plain_text(def.Desc)
            end
        end
    end
    local def = core.BlockDef(blockId)
    if core.IsObject(def) and type(def.Desc) == "string" and def.Desc ~= "" then
        return plain_text(def.Desc)
    end
    local service = ServiceTable()
    if type(service) == "table" and core.IsObject(service.Block)
        and type(service.Block.GetBlockDefDesc) == "function" then
        local ok, desc = pcall(service.Block.GetBlockDefDesc, service.Block, numeric or blockId)
        if ok and type(desc) == "string" and desc ~= "" then return plain_text(desc) end
    end
    return nil
end

--- Two-grid blocks (doors, beds …) are written through setBlockEx.
function core.IsTwoSize(blockId)
    local id = tonumber(blockId)
    if not id then return false end
    local def = core.BlockDef(id)
    if core.IsObject(def) then
        if def.MultiGridsBlockType then return true end
        if tonumber(def.sMultiSize) and tonumber(def.sMultiSize) > 0 then return true end
    end
    return false
end

function core.IsColorBlock(blockId)
    local checker = rawget(_G, "IsColorBlock")
    if type(checker) == "function" then
        local ok, value = pcall(checker, tonumber(blockId) or blockId)
        if ok and type(value) == "boolean" then return value end
    end
    return false
end

function core.Placeable(blockId)
    local checker = rawget(_G, "CheckItemScriptUse")
    if type(checker) ~= "function" then return nil end
    local ok, value = pcall(checker, tonumber(blockId) or blockId)
    if ok and type(value) == "boolean" then return value end
    return nil
end

function core.IconInfo(blockId)
    local info = { icon_key = nil, icon_id = nil }
    local service = ServiceTable()
    if type(service) == "table" and core.IsObject(service.CustomUI) then
        local custom = service.CustomUI
        if type(custom.GetBlockIcon) == "function" then
            local ok, value = pcall(function() return custom:GetBlockIcon(tonumber(blockId) or blockId) end)
            if ok then
                if type(value) == "string" and value ~= "" then
                    info.icon_key = value
                elseif IsFiniteNumber(tonumber(value)) and tonumber(value) > 0 then
                    info.icon_id = tonumber(value)
                end
            end
        end
    end
    local gamevm = rawget(_G, "GameVM")
    if info.icon_key == nil and info.icon_id == nil and type(gamevm) == "table"
        and type(gamevm.Customui) == "table"
        and type(gamevm.Customui.getBlockIcon) == "function" then
        local ok, value = pcall(gamevm.Customui.getBlockIcon, gamevm.Customui, tonumber(blockId) or blockId)
        if ok and IsFiniteNumber(tonumber(value)) and tonumber(value) > 0 then
            info.icon_id = tonumber(value)
        end
    end
    return info
end

-- ── reads ─────────────────────────────────────────────────────────────────

function core.ReadId(ctx, x, y, z)
    local world = ctx.world
    if world and type(world.getBlockID) == "function" then
        local ok, value = pcall(world.getBlockID, world, x, y, z)
        if ok and value ~= nil and value ~= false then
            return tonumber(value) or value
        end
    end
    local service = ctx.service
    if service and type(service.GetBlockID) == "function" then
        local ok, value = pcall(service.GetBlockID, service, x, y, z, ctx.world_id)
        if ok and value ~= nil and value ~= false then
            return tonumber(value) or value
        end
    end
    return nil
end

function core.ReadData(ctx, x, y, z)
    local world = ctx.world
    if world and type(world.getBlockData) == "function" then
        local ok, value = pcall(world.getBlockData, world, x, y, z)
        if ok and value ~= nil then return tonumber(value) or 0 end
    end
    local service = ctx.service
    if service and type(service.GetBlockData) == "function" then
        local ok, value = pcall(service.GetBlockData, service, x, y, z, ctx.world_id)
        if ok and value ~= nil then return tonumber(value) or 0 end
    end
    return 0
end

-- The framework service and the native world use different spellings for the
-- same predicate, so the flag name maps to both instead of deriving one from
-- the other (``IsSolidBlock`` vs ``isBlockSolid``).
local FLAG_METHODS = {
    solid = { world = "isBlockSolid", service = "IsSolidBlock" },
    liquid = { world = "isBlockLiquid", service = "IsLiquidBlock" },
    air = { world = "isBlockAir", service = "IsAirBlock" },
}

function core.BlockFlag(ctx, flag, x, y, z)
    local names = FLAG_METHODS[flag]
    if names == nil then return nil end
    local world = ctx.world
    if world and type(world[names.world]) == "function" then
        local ok, value = pcall(world[names.world], world, x, y, z)
        if ok and type(value) == "boolean" then return value end
    end
    local service = ctx.service
    if service and type(service[names.service]) == "function" then
        local ok, value = pcall(service[names.service], service, x, y, z, ctx.world_id)
        if ok and type(value) == "boolean" then return value end
    end
    return nil
end

function core.TopHeight(x, z)
    local world = core.CurrentWorld()
    if world and type(world.getTopHeight) == "function" then
        local ok, value = pcall(world.getTopHeight, world, x, z)
        if ok and IsFiniteNumber(tonumber(value)) then return tonumber(value) end
    end
    return nil
end

---@return table
function core.BlockInfo(ctx, x, y, z)
    local id = core.ReadId(ctx, x, y, z)
    return {
        x = x,
        y = y,
        z = z,
        block_id = id,
        block_name = core.BlockName(id),
        data = core.ReadData(ctx, x, y, z),
    }
end

-- ── native writes ─────────────────────────────────────────────────────────

function core.NotifyArchive()
    local manager = rawget(_G, "WorldArchiveMgr")
    if type(manager) == "table" and type(manager.OnBlockChangedByManual) == "function" then
        pcall(function() manager:OnBlockChangedByManual() end)
    end
end

--- Two-grid blocks need setBlockEx; non-numeric (custom asset) ids cannot go
--- native at all and fall through to the framework service.
function core.WriteNative(ctx, x, y, z, blockId, data)
    local world = ctx.world
    local numeric = tonumber(blockId)
    if not world or not numeric then
        return core.WriteService(ctx, x, y, z, blockId, data)
    end
    if core.IsTwoSize(numeric) and type(world.setBlockEx) == "function" then
        local ok, ret = pcall(world.setBlockEx, world, numeric, x, y, z, data)
        if ok and ret ~= false then return true end
    end
    if type(world.setBlockAll) == "function" then
        local ok, ret = pcall(world.setBlockAll, world, x, y, z, numeric, data, NATIVE_FLAGS)
        if ok and ret ~= false then return true end
    end
    return false
end

function core.WriteService(ctx, x, y, z, blockId, data)
    local service = ctx.service
    if service and type(service.SetBlockAll) == "function" then
        local ok, ret = pcall(service.SetBlockAll, service, x, y, z, blockId, data, ctx.world_id, true)
        if ok and ret == true then return true end
        return false
    end
    return false
end

function core.DestroyNative(ctx, x, y, z, drop)
    local world = ctx.world
    if world and type(world.destroyBlockEx) == "function" then
        local ok, ret = pcall(world.destroyBlockEx, world, x, y, z, drop == true)
        if ok and ret ~= false then return true end
    end
    if world and type(world.setBlockAll) == "function" then
        local ok, ret = pcall(world.setBlockAll, world, x, y, z, 0, 0, NATIVE_FLAGS)
        if ok and ret ~= false then return true end
    end
    return core.DestroyService(ctx, x, y, z, drop)
end

function core.DestroyService(ctx, x, y, z, drop)
    local service = ctx.service
    if service and type(service.DestroyBlock) == "function" then
        local ok, ret = pcall(service.DestroyBlock, service, x, y, z, drop == true, ctx.world_id, true)
        if ok and ret == true then return true end
    end
    return false
end

function core.MarkDirty(box)
    local world = core.CurrentWorld()
    if not world or type(world.markBlockForUpdate) ~= "function" then return false end
    local coord = rawget(_G, "WCoord")
    if type(coord) == "function" then
        local okBegin, start = pcall(coord, box.x0, box.y0, box.z0)
        local okEnd, finish = pcall(coord, box.x1, box.y1, box.z1)
        if okBegin and okEnd and start and finish then
            local ok, ret = pcall(world.markBlockForUpdate, world, start, finish, true)
            if ok and ret ~= false then return true end
        end
    end
    return false
end

function core.WriteCell(ctx, path, x, y, z, blockId, data)
    if path == "service" then
        return core.WriteService(ctx, x, y, z, blockId, data)
    end
    return core.WriteNative(ctx, x, y, z, blockId, data)
end

function core.ClearCell(ctx, path, x, y, z, drop)
    if path == "service" then
        return core.DestroyService(ctx, x, y, z, drop)
    end
    return core.DestroyNative(ctx, x, y, z, drop)
end

-- ── AreaManager batch writes (large regions) ──────────────────────────────

---@return boolean, any
local function area_call(method, ...)
    local manager = core.AreaManager()
    if manager == nil then return false, "AreaManager unavailable" end
    local fn = manager[method]
    if type(fn) ~= "function" then return false, "AreaManager." .. method .. " unavailable" end
    local ok, ret = pcall(fn, manager, ...)
    if not ok then return false, tostring(ret) end
    return ret ~= false, ret
end

function core.AreaFill(ctx, box, blockId, itype)
    local ok, err = area_call("FillAreaRangeByBlock", ctx.world_id,
        box.x0, box.y0, box.z0, box.x1, box.y1, box.z1, blockId, 0, itype or 0)
    return ok, err
end

function core.AreaReplace(ctx, box, srcId, destId, face, inair)
    local ok, err = area_call("ReplaceAreaRangeBlock", ctx.world_id,
        box.x0, box.y0, box.z0, box.x1, box.y1, box.z1, srcId, destId, face or 0, inair ~= false)
    return ok, err
end

function core.AreaClear(ctx, box, blockId, num, trigger)
    local ok, err = area_call("ClearAllBlockAreaRange", ctx.world_id,
        box.x0, box.y0, box.z0, box.x1, box.y1, box.z1, blockId or 0, num or 0, trigger == true)
    return ok, err
end

function core.AreaDestroy(ctx, box, blockId, num, drop, trigger)
    local ok, err = area_call("DestroyBlockAreaRange", ctx.world_id,
        box.x0, box.y0, box.z0, box.x1, box.y1, box.z1, blockId or 0, num or 0,
        drop == true, trigger == true)
    return ok, err
end

function core.AreaClone(ctx, box, destX, destY, destZ, itype)
    local ok, err = area_call("CopyAllBlockAreaRangeToArea", ctx.world_id,
        box.x0, box.y0, box.z0, box.x1, box.y1, box.z1, destX, destY, destZ, itype or 1)
    return ok, err
end

function core.AreaCount(ctx, box, blockId)
    local ok, value = area_call("GetBlockNum", ctx.world_id,
        box.x0, box.y0, box.z0, box.x1, box.y1, box.z1, blockId or 0)
    if ok and IsFiniteNumber(tonumber(value)) then return tonumber(value) end
    return nil
end

function core.AreaIds(ctx, box)
    local ok, value = area_call("GetBlockIds", ctx.world_id,
        box.x0, box.y0, box.z0, box.x1, box.y1, box.z1)
    if not ok or value == nil then return nil end
    if type(value) == "table" then
        local ids = {}
        for _, id in ipairs(value) do
            local numeric = tonumber(id)
            if numeric then ids[#ids + 1] = numeric end
        end
        return ids
    end
    if type(value) == "string" then
        local ids = {}
        for token in value:gmatch("[^|,]+") do
            local numeric = tonumber(token)
            if numeric then ids[#ids + 1] = numeric end
        end
        return ids
    end
    return nil
end

function core.AreaFind(ctx, box, blockId)
    local ok, found = area_call("FindBlock", ctx.world_id,
        box.x0, box.y0, box.z0, box.x1, box.y1, box.z1, blockId)
    return ok and found == true
end

-- ── undo journal ──────────────────────────────────────────────────────────

core._journal = { stack = {}, cells = 0 }

--- Returns nil plus a reason when the boxes are over the journal budget, so
--- the caller can report ``undoable=false`` instead of silently skipping.
function core.SnapshotBoxes(ctx, boxes, label)
    local total = 0
    for _, box in ipairs(boxes) do total = total + box.volume end
    if total > core.UNDO_CELLS then
        return nil, "region has " .. tostring(total) .. " cells, above the undo budget of "
            .. tostring(core.UNDO_CELLS)
    end
    local cells = {}
    local bounds = {
        x0 = math.huge,
        y0 = math.huge,
        z0 = math.huge,
        x1 = -math.huge,
        y1 = -math.huge,
        z1 = -math.huge,
    }
    for _, box in ipairs(boxes) do
        bounds.x0 = math.min(bounds.x0, box.x0)
        bounds.y0 = math.min(bounds.y0, box.y0)
        bounds.z0 = math.min(bounds.z0, box.z0)
        bounds.x1 = math.max(bounds.x1, box.x1)
        bounds.y1 = math.max(bounds.y1, box.y1)
        bounds.z1 = math.max(bounds.z1, box.z1)
        core.ForEachCell(box, function(x, y, z)
            local id = core.ReadId(ctx, x, y, z)
            if id ~= nil then
                cells[#cells + 1] = { x, y, z, id, core.ReadData(ctx, x, y, z) }
            end
            return false
        end)
    end
    local entry = {
        label = tostring(label or "edit"),
        cells = cells,
        box = bounds,
        created = os.time(),
    }
    local journal = core._journal
    journal.stack[#journal.stack + 1] = entry
    journal.cells = journal.cells + #cells
    while #journal.stack > core.UNDO_STEPS or journal.cells > core.UNDO_CELLS do
        local dropped = table.remove(journal.stack, 1)
        if dropped then journal.cells = journal.cells - #dropped.cells end
    end
    return entry
end

function core.Snapshot(ctx, box, label)
    return core.SnapshotBoxes(ctx, { box }, label)
end

function core.Undo(ctx, steps)
    local journal = core._journal
    local restored, entries = 0, 0
    for _ = 1, steps do
        local entry = table.remove(journal.stack)
        if not entry then break end
        for _, cell in ipairs(entry.cells) do
            local ok
            if tonumber(cell[4]) == 0 then
                ok = core.DestroyNative(ctx, cell[1], cell[2], cell[3], false)
            else
                ok = core.WriteNative(ctx, cell[1], cell[2], cell[3], cell[4], cell[5] or 0)
            end
            if ok then restored = restored + 1 end
        end
        journal.cells = math.max(0, journal.cells - #entry.cells)
        if entry.box ~= nil and entry.box.x0 ~= math.huge then
            core.MarkDirty(entry.box)
        end
        entries = entries + 1
    end
    return { entries = entries, cells = restored }
end

function core.JournalInfo()
    local journal = core._journal
    local labels = {}
    for index = #journal.stack, 1, -1 do
        local entry = journal.stack[index]
        labels[#labels + 1] = {
            label = entry.label,
            cells = #entry.cells,
            created = entry.created,
        }
    end
    return { entries = #journal.stack, cells = journal.cells, stack = JsonArray(labels) }
end

function core.ResetJournal()
    core._journal = { stack = {}, cells = 0 }
end

-- ── progress display ──────────────────────────────────────────────────────

core._progress = { label = nil, mode = nil }

local function log_progress(text)
    local socket = rawget(_G, "MWRCWebSocket")
    if type(socket) == "table" and type(socket.sendPrintWithTag) == "function" then
        local ok = pcall(function() socket:sendPrintWithTag("miniworld-mcp", text) end)
        if ok then return true end
    end
    local printer = rawget(_G, "LogInfo")
    if type(printer) == "function" then
        pcall(printer, text)
        return true
    end
    return false
end

local function text_class()
    local fairy = rawget(_G, "FairyGUI")
    if type(fairy) == "table" and type(fairy.GTextField) == "table" then return fairy.GTextField end
    local direct = rawget(_G, "GTextField")
    if type(direct) == "table" then return direct end
    return nil
end

local function make_label()
    local groot = rawget(_G, "GRoot")
    local kind = type(groot)
    if kind ~= "table" and kind ~= "userdata" then return nil end
    local klass = text_class()
    if klass == nil or type(klass.new) ~= "function" then return nil end
    local ok, node = pcall(klass.new)
    if ok and node ~= nil then return node end
    return nil
end

function core.ProgressStart(text)
    local node = make_label()
    if node ~= nil then
        local groot = rawget(_G, "GRoot")
        local ok = pcall(function()
            if type(node.setText) == "function" then node:setText(text) end
            if type(node.setPosition) == "function" then node:setPosition(40, 120) end
            groot:addChild(node)
        end)
        if ok then
            core._progress.label = node
            core._progress.mode = "overlay"
            return "overlay"
        end
    end
    core._progress.mode = log_progress(text) and "log" or nil
    return core._progress.mode
end

function core.ProgressUpdate(done, total)
    local text = string.format("[block] %d/%d", done or 0, total or 0)
    local node = core._progress.label
    if node ~= nil then
        local ok = pcall(function() node:setText(text) end)
        if ok then return end
    end
    log_progress(text)
end

function core.ProgressFinish()
    local node = core._progress.label
    if node ~= nil then
        pcall(function()
            if type(node.removeFromParent) == "function" then node:removeFromParent() end
        end)
    end
    core._progress.label = nil
    local mode = core._progress.mode
    core._progress.mode = nil
    return mode
end

-- ── timing ────────────────────────────────────────────────────────────────

function core.NowMs()
    return os.clock() * 1000
end

M.block_core = core
