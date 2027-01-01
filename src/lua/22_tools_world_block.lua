-- 22_tools_world_block.lua — read side of the world block surface.
--
-- Registers: get_block, read_block_region, find_blocks, list_blocks,
-- get_block_icon.  The write side lives in 23_tools_world_edit.lua.
--
-- The region views exist so an agent can inspect a build without one call per
-- cell: palettes come from the AreaManager counter when that binding exists,
-- and a sampled scan always reports the stride it used rather than pretending
-- it saw every cell.

local MiniWorldMCP = M.MiniWorldMCP
local make_success = M.make_success
local make_error = M.make_error
local JsonArray = M.JsonArray
local core = M.block_core

local MAX_SCAN_CELLS = 262144
local MAX_HEIGHT_COLUMNS = 16384
local CATALOG_LIMIT = 200
local SAMPLE_STEP_CAP = 64

local catalog_cache = nil

local function block_entry(blockId)
    local def = core.BlockDef(blockId)
    local icon = core.IconInfo(blockId)
    local numeric = tonumber(blockId)
    return {
        block_id = numeric or blockId,
        name = core.BlockName(blockId),
        description = core.BlockDesc(blockId),
        icon_key = icon.icon_key,
        icon_id = icon.icon_id,
        script_usable = core.Placeable(blockId),
        two_size = core.IsTwoSize(blockId),
        multi_grids = type(def) == "table" and def.MultiGridsBlockType == true or false,
        size = type(def) == "table" and def.sMultiSize or nil,
        trigger_type = type(def) == "table" and def.TriggerType or nil,
        item_group = type(def) == "table" and def.ItemGroup or nil,
        mesh_type = type(def) == "table" and def.MeshType or nil,
    }
end

-- The client service is the only block catalog in the running game: the
-- BlockDefCsv table the editor sandbox uses is not reachable from the plugin
-- VM, so ids are found by asking the service for a name and skipping misses.
local PROBE_MAX = 2048
local PROBE_GAP = 48

local function service_catalog()
    local service = rawget(_G, "Service")
    if type(service) ~= "table" or type(service.Block) ~= "table"
        or type(service.Block.GetBlockDefName) ~= "function" then
        return nil
    end
    local entries, gap = {}, 0
    for id = 1, PROBE_MAX do
        local name = core.BlockName(id)
        if type(name) == "string" and name ~= "" then
            entries[#entries + 1] = { block_id = id, name = name }
            gap = 0
        else
            gap = gap + 1
            if id > 1200 and gap >= PROBE_GAP then break end
        end
    end
    return entries
end

local function catalog_entries()
    if catalog_cache ~= nil then return catalog_cache end
    local csv = rawget(_G, "BlockDefCsv")
    local entries = {}
    if type(csv) == "table" and type(csv.getNum) == "function" and type(csv.get) == "function" then
        local ok, count = pcall(csv.getNum, csv)
        if ok and tonumber(count) then
            for index = 1, tonumber(count) do
                local okDef, def = pcall(csv.get, csv, index - 1, false)
                if okDef and type(def) == "table" and tonumber(def.ID) then
                    entries[#entries + 1] = block_entry(tonumber(def.ID))
                end
            end
        end
    else
        entries = service_catalog() or {}
    end
    catalog_cache = entries
    return entries
end

--- Walk the box in engine order (y, then x, then z), optionally starting at a
--- flat index and taking every ``step``-th cell.  Returns whether the walk
--- reached the end plus the flat index to resume from.
local function scan_cells(box, start, step, limit, visit)
    local index, visited = 0, 0
    local next_cursor = nil
    for y = box.y0, box.y1 do
        for x = box.x0, box.x1 do
            for z = box.z0, box.z1 do
                if index >= start then
                    local stride = step or 1
                    if stride <= 1 or ((index - start) % stride) == 0 then
                        visited = visited + 1
                        if visit(x, y, z) == true then return false, index + 1, visited end
                        if visited >= limit then
                            if index + 1 >= box.volume then return true, nil, visited end
                            next_cursor = index + 1
                            return false, next_cursor, visited
                        end
                    end
                end
                index = index + 1
            end
        end
    end
    return true, nil, visited
end

local function empty_to_nil(value)
    if type(value) == "string" and value == "" then return nil end
    return value
end

local function id_filter(values)
    if type(values) ~= "table" or next(values) == nil then return nil end
    local allowed = {}
    for _, value in ipairs(values) do
        local numeric = tonumber(value)
        allowed[tostring(numeric or value)] = true
    end
    return allowed
end

local function palette_rows(counts, allowed)
    local rows = {}
    for key, count in pairs(counts) do
        if allowed == nil or allowed[key] then
            local entry = block_entry(tonumber(key) or key)
            entry.count = count
            rows[#rows + 1] = entry
        end
    end
    table.sort(rows, function(left, right)
        if left.count ~= right.count then return left.count > right.count end
        return tostring(left.block_id) < tostring(right.block_id)
    end)
    return rows
end

MiniWorldMCP.register('get_block', function(args)
    args = args or {}
    local x, y, z = core.ToCoord(args.x), core.ToCoord(args.y), core.ToCoord(args.z)
    if not x or not y or not z then
        return make_error("x, y and z are required block coordinates", "INVALID_PARAMS")
    end
    local ctx, err, code = core.Context()
    if not ctx then return make_error(err, code) end
    local info = core.BlockInfo(ctx, x, y, z)
    if info.block_id == nil then
        return make_error("could not read the block at " .. x .. "," .. y .. "," .. z, "EXEC_FAILED")
    end
    local entry = block_entry(info.block_id)
    info.world_id = ctx.world_id
    info.block_name = entry.name
    info.block_description = entry.description
    info.icon_key = entry.icon_key
    info.two_size = entry.two_size
    info.script_usable = entry.script_usable
    info.solid = core.BlockFlag(ctx, "solid", x, y, z)
    info.liquid = core.BlockFlag(ctx, "liquid", x, y, z)
    info.air = core.BlockFlag(ctx, "air", x, y, z)
    info.top_height = core.TopHeight(x, z)
    return make_success(info)
end)

MiniWorldMCP.register('read_block_region', function(args)
    args = args or {}
    local box, boxErr = core.Box(args.x1, args.y1, args.z1, args.x2, args.y2, args.z2)
    if not box then return make_error(boxErr, "INVALID_PARAMS") end
    if box.volume > MAX_SCAN_CELLS then
        return make_error(string.format(
            "region has %d cells, above the %d read cap; split the box",
            box.volume, MAX_SCAN_CELLS), "INVALID_PARAMS")
    end
    local ctx, err, code = core.Context()
    if not ctx then return make_error(err, code) end

    local view = tostring(args.view or "summary")
    local limit = core.ToInt(args.limit) or 4096
    limit = math.max(1, math.min(limit, MAX_SCAN_CELLS))
    local allowed = id_filter(args.ids)
    local cursor = core.ToInt(args.cursor) or 0

    local result = {
        world_id = ctx.world_id,
        from = core.BoxList(box),
        to = { x = box.x1, y = box.y1, z = box.z1 },
        view = view,
        volume = box.volume,
        limit = limit,
    }

    if view == "heightmap" then
        local columns = (box.x1 - box.x0 + 1) * (box.z1 - box.z0 + 1)
        if columns > MAX_HEIGHT_COLUMNS then
            return make_error(string.format(
                "heightmap needs %d columns, above the %d cap; split the box",
                columns, MAX_HEIGHT_COLUMNS), "INVALID_PARAMS")
        end
        local rows = {}
        for z = box.z0, box.z1 do
            local row = {}
            for x = box.x0, box.x1 do
                row[#row + 1] = core.TopHeight(x, z)
            end
            rows[#rows + 1] = JsonArray(row)
        end
        result.columns = JsonArray(rows)
        result.rows = box.z1 - box.z0 + 1
        result.cols = box.x1 - box.x0 + 1
        result.scan_complete = true
        return make_success(result)
    end

    if view == "grid" then        if box.volume > limit then
            return make_error(string.format(
                "grid view needs one cell per slot: %d cells over limit=%d; raise limit or shrink the box",
                box.volume, limit), "INVALID_PARAMS")
        end
        local symbols, rows, legend = {}, {}, {}
        for y = box.y0, box.y1 do
            local lines = {}
            for z = box.z0, box.z1 do
                local line = {}
                for x = box.x0, box.x1 do
                    local id = core.ReadId(ctx, x, y, z)
                    local key = tostring(id)
                    local symbol = symbols[key]
                    if symbol == nil then
                        symbol = #legend + 1
                        symbols[key] = symbol
                        local entry = block_entry(tonumber(key) or key)
                        entry.symbol = symbol
                        legend[#legend + 1] = entry
                    end
                    line[#line + 1] = symbol
                end
                lines[#lines + 1] = JsonArray(line)
            end
            rows[#rows + 1] = JsonArray(lines)
        end
        result.layers = JsonArray(rows)
        result.legend = JsonArray(legend)
        result.scan_complete = true
        return make_success(result)
    end

    local counts, air = {}, 0
    local areaIds = core.AreaIds(ctx, box)
    if areaIds ~= nil and #areaIds > 0 and cursor == 0 then
        for _, id in ipairs(areaIds) do
            local value = core.AreaCount(ctx, box, id)
            if value ~= nil then
                counts[tostring(id)] = value
                if id == 0 then air = value end
            end
        end
        result.palette = JsonArray(palette_rows(counts, allowed))
        result.via = "area"
        result.scanned = 0
        for _, value in pairs(counts) do result.scanned = result.scanned + value end
        result.air = air
        result.non_air = result.scanned - air
        result.scan_complete = true
        return make_success(result)
    end

    local step = 1
    if box.volume > limit then
        step = math.ceil(box.volume / limit)
        step = math.max(1, math.min(step, SAMPLE_STEP_CAP))
    end
    local scanned = 0
    local complete, next_cursor = scan_cells(box, cursor, step, limit, function(x, y, z)
        local id = core.ReadId(ctx, x, y, z)
        if id ~= nil then
            local key = tostring(id)
            counts[key] = (counts[key] or 0) + 1
            scanned = scanned + 1
            if tonumber(id) == 0 then air = air + 1 end
        end
        return false
    end)
    result.palette = JsonArray(palette_rows(counts, allowed))
    result.via = "native"
    result.scanned = scanned
    result.step = step
    result.sampled = step > 1
    result.air = air
    result.non_air = scanned - air
    result.scan_complete = complete
    result.cursor = next_cursor
    return make_success(result)
end)

MiniWorldMCP.register('find_blocks', function(args)
    args = args or {}
    local box, boxErr = core.Box(args.x1, args.y1, args.z1, args.x2, args.y2, args.z2)
    if not box then return make_error(boxErr, "INVALID_PARAMS") end
    local allowed = id_filter(args.ids)
    if allowed == nil then
        return make_error("ids is required: a list of block ids to look for", "INVALID_PARAMS")
    end
    local ctx, err, code = core.Context()
    if not ctx then return make_error(err, code) end
    if box.volume > MAX_SCAN_CELLS then
        return make_error(string.format(
            "region has %d cells, above the %d scan cap; split the box",
            box.volume, MAX_SCAN_CELLS), "INVALID_PARAMS")
    end

    local limit = math.max(1, math.min(core.ToInt(args.limit) or 256, MAX_SCAN_CELLS))
    local max_scan = math.max(1, math.min(core.ToInt(args.max_scan) or 65536, MAX_SCAN_CELLS))
    local cursor = core.ToInt(args.cursor) or 0
    local hits = {}
    local complete, next_cursor = scan_cells(box, cursor, 1, max_scan, function(x, y, z)
        local id = core.ReadId(ctx, x, y, z)
        if id ~= nil and allowed[tostring(id)] then
            hits[#hits + 1] = { x = x, y = y, z = z, block_id = id }
            if #hits >= limit then return true end
        end
        return false
    end)

    return make_success({
        world_id = ctx.world_id,
        from = core.BoxList(box),
        to = { x = box.x1, y = box.y1, z = box.z1 },
        ids = JsonArray(args.ids),
        count = #hits,
        positions = JsonArray(hits),
        truncated = #hits >= limit,
        scan_complete = complete,
        cursor = next_cursor,
    })
end)

MiniWorldMCP.register('list_blocks', function(args)
    args = args or {}
    local entries = catalog_entries()
    if #entries == 0 then
        return make_error("BlockDefCsv is unavailable in this session", "NOT_SUPPORTED")
    end
    local query = args.query
    local numericQuery = tonumber(query)
    local scriptOnly = args.script_only == true
    local offset = math.max(0, core.ToInt(args.offset) or 0)
    local limit = math.max(1, math.min(core.ToInt(args.limit) or 50, CATALOG_LIMIT))

    local matched = {}
    for _, entry in ipairs(entries) do
        local ok = true
        if numericQuery ~= nil then
            ok = tonumber(entry.block_id) == numericQuery
        elseif query ~= nil and tostring(query) ~= "" then
            local needle = tostring(query):lower()
            ok = (entry.name and entry.name:lower():find(needle, 1, true) ~= nil)
                or tostring(entry.block_id) == tostring(query)
            if not ok and entry.description ~= nil then
                ok = entry.description:lower():find(needle, 1, true) ~= nil
            end
            if not ok then
                local detail = block_entry(entry.block_id)
                ok = detail.description ~= nil
                    and detail.description:lower():find(needle, 1, true) ~= nil
            end
        end
        if ok and scriptOnly then
            local detail = block_entry(entry.block_id)
            if detail.script_usable == false then ok = false end
        end
        if ok then matched[#matched + 1] = entry end
    end

    local page = {}
    for index = offset + 1, math.min(#matched, offset + limit) do
        page[#page + 1] = block_entry(matched[index].block_id)
    end
    local nextOffset = offset + #page < #matched and (offset + #page) or nil
    return make_success({
        total = #matched,
        catalog_size = #entries,
        offset = offset,
        limit = limit,
        count = #page,
        next_offset = nextOffset,
        items = JsonArray(page),
    })
end)

MiniWorldMCP.register('get_block_icon', function(args)
    args = args or {}
    local blockId = core.BlockIdArg(args.block_id)
    if blockId == nil then
        return make_error("block_id is required (a block id)", "INVALID_PARAMS")
    end
    local entry = block_entry(blockId)
    if entry.name == nil and entry.description == nil then
        return make_error("no block definition for id " .. tostring(blockId), "NOT_FOUND")
    end
    return make_success({
        block_id = entry.block_id,
        name = entry.name,
        description = entry.description,
        icon_key = empty_to_nil(entry.icon_key),
        icon_id = entry.icon_id,
        shape = {
            two_size = entry.two_size,
            multi_grids = entry.multi_grids,
            size = entry.size,
            mesh_type = entry.mesh_type,
            trigger_type = entry.trigger_type,
        },
        script_usable = entry.script_usable,
        image_available = false,
        image_note = "the client exposes block icons as UI icon keys, not decodable PNG bytes; "
            .. "use icon_key with the game UI or screenshot the block in-world",
    })
end)
