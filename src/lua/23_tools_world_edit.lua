-- 23_tools_world_edit.lua — write side of the world block surface.
--
-- Registers: set_block, fill_blocks, replace_blocks, clear_blocks, clone_blocks,
-- apply_block_ops, undo_block_edits, block_edit_status.
--
-- Writes are resumable slices: a call spends at most ``slice_ms`` in the game
-- loop (or ``max_cells`` cells, whichever comes first), then parks the job and
-- reports ``pending`` with a ``job_id``.  ``block_edit_status`` advances the
-- same job, and each slice re-estimates the batch size from the measured cost
-- per cell, so the pause stays inside the budget on slow and fast machines
-- alike.  There is no frame callback in the plugin VM, so a parked job only
-- moves when the caller advances it.

local MiniWorldMCP = M.MiniWorldMCP
local make_success = M.make_success
local make_error = M.make_error
local JsonArray = M.JsonArray
local core = M.block_core

local jobs = {}
local job_order = {}
local job_seq = 0
local MAX_JOBS = 8
local MIN_BATCH = 64
local MAX_BATCH = 65536
local DEFAULT_SLICE_MS = 8
local SETTLE_SAMPLES = 16

local function forget_job(jobId)
    if jobs[jobId] == nil then return end
    jobs[jobId] = nil
    for index, value in ipairs(job_order) do
        if value == jobId then
            table.remove(job_order, index)
            break
        end
    end
end

local function remember_job(job)
    jobs[job.id] = job
    job_order[#job_order + 1] = job.id
    while #job_order > MAX_JOBS do
        forget_job(job_order[1])
    end
end

local function settle_check(ctx, box, blockId, samples)
    local wanted = samples or SETTLE_SAMPLES
    local stride = math.max(1, math.floor(box.volume / wanted))
    local checked, matched, index = 0, 0, 0
    core.ForEachCell(box, function(x, y, z)
        if (index % stride) == 0 then
            checked = checked + 1
            local current = core.ReadId(ctx, x, y, z)
            if tostring(current) == tostring(blockId) then matched = matched + 1 end
        end
        index = index + 1
        return checked >= wanted
    end)
    return {
        checked = checked,
        matched = matched,
        settled = checked > 0 and matched == checked,
    }
end

local function slice_view(job)
    return {
        job_id = job.id,
        label = job.label,
        path = job.path,
        pending = job.pending,
        done = job.done,
        failed = job.failed,
        total = job.total,
        slices = job.slices,
        batch = job.batch,
        last_slice_ms = job.last_slice_ms,
        cancelled = job.cancelled,
    }
end

local function scan_spec(box, start, limit, visit)
    local index, visited = 0, 0
    for y = box.y0, box.y1 do
        for x = box.x0, box.x1 do
            for z = box.z0, box.z1 do
                if index >= start then
                    visited = visited + 1
                    if visit(x, y, z) == true then return false, index + 1 end
                    if visited >= limit then return false, index + 1 end
                end
                index = index + 1
            end
        end
    end
    return true, nil
end

--- Walk one spec of a job for at most ``budget_ms``; returns true when the
--- job has nothing left to do.
local function advance(job, budget_ms)
    local started = core.NowMs()
    while (job.specIndex or 1) <= #job.specs do
        local spec = job.specs[job.specIndex]
        local elapsed = core.NowMs() - started
        if elapsed >= budget_ms then return false end
        local want = job.batch or MIN_BATCH
        local visited = 0
        local complete, next_cursor = scan_spec(spec.box, job.cursor or 0, want, function(x, y, z)
            visited = visited + 1
            local ok = spec.apply(x, y, z)
            if ok then
                job.done = job.done + 1
            elseif ok == false then
                job.failed = job.failed + 1
            end
            if job.cancelled then return true end
            return false
        end)
        job.slices = job.slices + 1
        local slice_ms = core.NowMs() - started
        job.last_slice_ms = math.floor(slice_ms * 100) / 100
        if visited > 0 and slice_ms > 0 then
            local per_cell = slice_ms / visited
            job.batch = math.max(MIN_BATCH, math.min(MAX_BATCH, math.floor(budget_ms / per_cell)))
        end
        if job.show_progress then core.ProgressUpdate(job.done, job.total) end
        if complete or job.cancelled then
            job.cursor = nil
            job.specIndex = job.specIndex + 1
            if job.cancelled then return true end
        else
            job.cursor = next_cursor
            return false
        end
    end
    return true
end

local function finish_job(job)
    job.pending = false
    job.finished = true
    if job.show_progress then core.ProgressFinish() end
    if job.on_finish ~= nil then pcall(job.on_finish, job) end
    local view = slice_view(job)
    view.finished = true
    forget_job(job.id)
    return view
end

---@return table
local function new_job(label, path, specs, opts)
    job_seq = job_seq + 1
    local job = {
        id = "block-" .. job_seq,
        label = label,
        path = path,
        specs = specs,
        specIndex = 1,
        done = 0,
        failed = 0,
        total = 0,
        slices = 0,
        batch = opts.max_cells or 4096,
        pending = true,
        cancelled = false,
        show_progress = false,
    }
    for _, spec in ipairs(specs) do
        job.total = job.total + (spec.box.volume or 0)
    end
    -- A job that fits one slice has nothing to report, so progress only starts
    -- when the work will actually be parked and resumed.
    job.show_progress = opts.show_progress ~= false and job.total > job.batch
    remember_job(job)
    if job.show_progress then core.ProgressStart("[block] " .. label) end
    return job
end

local function run_job(job, opts)
    local budget = core.ToInt(opts.slice_ms) or DEFAULT_SLICE_MS
    budget = math.max(1, math.min(budget, 1000))
    local complete = advance(job, budget)
    if complete then return finish_job(job) end
    return slice_view(job)
end

local function wants_snapshot(opts)
    return opts.snapshot ~= false
end

local function record_snapshot(ctx, box, label, opts)
    if not wants_snapshot(opts) then
        return false, "snapshot=false"
    end
    local entry, reason = core.Snapshot(ctx, box, label)
    if entry == nil then return false, reason end
    return true
end

local function single_cell_box(x, y, z)
    return core.Box(x, y, z, x, y, z)
end

local function apply_mode(mode)
    return tostring(mode or "replace") == "keep" and "keep" or "replace"
end

MiniWorldMCP.register('set_block', function(args)
    args = args or {}
    local x, y, z = core.ToCoord(args.x), core.ToCoord(args.y), core.ToCoord(args.z)
    if not x or not y or not z then
        return make_error("x, y and z are required block coordinates", "INVALID_PARAMS")
    end
    local blockId = core.BlockIdArg(args.block_id)
    if blockId == nil then
        return make_error("block_id is required; 0 clears the cell", "INVALID_PARAMS")
    end
    local data = core.ToInt(args.data) or 0
    local ctx, err, code = core.Context()
    if not ctx then return make_error(err, code) end

    local box = single_cell_box(x, y, z)
    local undoable, undoReason = record_snapshot(ctx, box, "set " .. tostring(blockId), args)
    local previous = core.BlockInfo(ctx, x, y, z)
    local path = core.ResolvePath(args.path, 1)
    local ok
    if tonumber(blockId) == 0 then
        ok = core.ClearCell(ctx, path, x, y, z, args.drop == true)
    else
        ok = core.WriteCell(ctx, path, x, y, z, blockId, data)
    end
    if not ok then
        return make_error("block write failed at " .. x .. "," .. y .. "," .. z
            .. " (block_id " .. tostring(blockId) .. ")", "EXEC_FAILED")
    end
    core.MarkDirty(box)
    local now = core.BlockInfo(ctx, x, y, z)
    return make_success({
        world_id = ctx.world_id,
        x = x,
        y = y,
        z = z,
        block_id = now.block_id,
        block_name = now.block_name,
        data = now.data,
        previous = previous,
        path = path,
        verified = tostring(now.block_id) == tostring(blockId),
        undoable = undoable,
        undo_reason = undoReason,
    })
end)

local function resolve_write_args(args)
    local box, boxErr = core.Box(args.x1, args.y1, args.z1, args.x2, args.y2, args.z2)
    if not box then return nil, boxErr end
    if box.volume > core.MAX_CELLS then
        return nil, string.format(
            "region has %d cells, above the %d cap; split it or use path=area",
            box.volume, core.MAX_CELLS)
    end
    return box
end

MiniWorldMCP.register('fill_blocks', function(args)
    args = args or {}
    local box, boxErr = resolve_write_args(args)
    if not box then return make_error(boxErr, "INVALID_PARAMS") end
    local blockId = core.BlockIdArg(args.block_id)
    if blockId == nil then
        return make_error("block_id is required; 0 clears the region", "INVALID_PARAMS")
    end
    local data = core.ToInt(args.data) or 0
    local mode = apply_mode(args.mode)
    local ctx, err, code = core.Context()
    if not ctx then return make_error(err, code) end

    local path = core.ResolvePath(args.path, box.volume)
    local undoable, undoReason = record_snapshot(ctx, box, "fill " .. tostring(blockId), args)

    if path == "area" then
        local ok, areaErr
        if tonumber(blockId) == 0 then
            ok, areaErr = core.AreaClear(ctx, box, 0, 0, false)
        elseif mode == "keep" then
            ok, areaErr = core.AreaReplace(ctx, box, 0, blockId, 0, true)
        else
            ok, areaErr = core.AreaFill(ctx, box, blockId, 0)
        end
        if not ok then
            return make_error("area fill failed: " .. tostring(areaErr), "EXEC_FAILED")
        end
        core.MarkDirty(box)
        local settle = settle_check(ctx, box, blockId)
        return make_success({
            world_id = ctx.world_id,
            path = path,
            from = core.BoxList(box),
            to = { x = box.x1, y = box.y1, z = box.z1 },
            volume = box.volume,
            block_id = blockId,
            placed = (tonumber(blockId) ~= 0 and mode ~= "keep") and box.volume or nil,
            cleared = tonumber(blockId) == 0 and box.volume or nil,
            settled = settle.settled,
            settle = settle,
            pending = false,
            undoable = undoable,
            undo_reason = undoReason,
        })
    end

    local applyFn
    if tonumber(blockId) == 0 then
        applyFn = function(x, y, z) return core.ClearCell(ctx, path, x, y, z, args.drop == true) end
    elseif mode == "keep" then
        applyFn = function(x, y, z)
            local current = core.ReadId(ctx, x, y, z)
            if tonumber(current) ~= 0 then return nil end
            return core.WriteCell(ctx, path, x, y, z, blockId, data)
        end
    else
        applyFn = function(x, y, z) return core.WriteCell(ctx, path, x, y, z, blockId, data) end
    end

    local job = new_job("fill " .. tostring(blockId), path, { { box = box, apply = applyFn } }, args)
    local view = run_job(job, args)
    view.world_id = ctx.world_id
    view.volume = box.volume
    view.block_id = blockId
    view.from = core.BoxList(box)
    view.to = { x = box.x1, y = box.y1, z = box.z1 }
    view.placed = (tonumber(blockId) ~= 0 and mode ~= "keep") and view.done or nil
    view.cleared = tonumber(blockId) == 0 and view.done or nil
    view.undoable = undoable
    view.undo_reason = undoReason
    if not view.pending then
        core.MarkDirty(box)
        local settle = settle_check(ctx, box, blockId)
        view.settled = settle.settled
        view.settle = settle
    end
    return make_success(view)
end)

MiniWorldMCP.register('replace_blocks', function(args)
    args = args or {}
    local box, boxErr = resolve_write_args(args)
    if not box then return make_error(boxErr, "INVALID_PARAMS") end
    local dest = core.BlockIdArg(args.block_id)
    if dest == nil then
        return make_error("block_id is required: the replacement block id", "INVALID_PARAMS")
    end
    local srcIds = {}
    if type(args.ids) == "table" and next(args.ids) ~= nil then
        for _, value in ipairs(args.ids) do
            local id = core.BlockIdArg(value)
            if id ~= nil then srcIds[tostring(id)] = id end
        end
    elseif args.src_id ~= nil then
        local id = core.BlockIdArg(args.src_id)
        if id ~= nil then srcIds[tostring(id)] = id end
    else
        return make_error("ids is required: block ids to replace", "INVALID_PARAMS")
    end
    local data = core.ToInt(args.data) or 0
    local inAir = args.in_air
    if inAir == nil then inAir = true end
    local ctx, err, code = core.Context()
    if not ctx then return make_error(err, code) end

    local path = core.ResolvePath(args.path, box.volume)
    local undoable, undoReason = record_snapshot(ctx, box, "replace to " .. tostring(dest), args)

    if path == "area" and tonumber(dest) then
        local replaced, firstError = 0, nil
        for _, src in pairs(srcIds) do
            local ok, areaErr = core.AreaReplace(ctx, box, tonumber(src) or src, dest, 0, inAir)
            if ok then
                replaced = replaced + 1
            elseif firstError == nil then
                firstError = areaErr
            end
        end
        if replaced == 0 then
            return make_error("area replace failed: " .. tostring(firstError), "EXEC_FAILED")
        end
        core.MarkDirty(box)
        local settle = settle_check(ctx, box, dest)
        return make_success({
            world_id = ctx.world_id,
            path = path,
            volume = box.volume,
            block_id = dest,
            sources = JsonArray(srcIds),
            settled = settle.settled,
            settle = settle,
            pending = false,
            undoable = undoable,
            undo_reason = undoReason,
        })
    end

    local applyFn = function(x, y, z)
        local current = core.ReadId(ctx, x, y, z)
        if current == nil then return nil end
        if not srcIds[tostring(current)] then return nil end
        return core.WriteCell(ctx, path, x, y, z, dest, data)
    end
    local job = new_job("replace to " .. tostring(dest), path, { { box = box, apply = applyFn } }, args)
    local view = run_job(job, args)
    view.world_id = ctx.world_id
    view.volume = box.volume
    view.block_id = dest
    view.undoable = undoable
    view.undo_reason = undoReason
    if not view.pending then
        core.MarkDirty(box)
        local settle = settle_check(ctx, box, dest)
        view.settled = settle.settled
        view.settle = settle
    end
    return make_success(view)
end)

MiniWorldMCP.register('clear_blocks', function(args)
    args = args or {}
    local box, boxErr = resolve_write_args(args)
    if not box then return make_error(boxErr, "INVALID_PARAMS") end
    local filter = nil
    if type(args.ids) == "table" and next(args.ids) ~= nil then
        filter = {}
        for _, value in ipairs(args.ids) do
            local id = core.BlockIdArg(value)
            if id ~= nil then filter[tostring(id)] = true end
        end
    end
    local ctx, err, code = core.Context()
    if not ctx then return make_error(err, code) end

    local path = core.ResolvePath(args.path, box.volume)
    local undoable, undoReason = record_snapshot(ctx, box, "clear", args)

    if path == "area" and filter == nil then
        local ok, areaErr = core.AreaClear(ctx, box, 0, 0, args.trigger_events == true)
        if not ok then return make_error("area clear failed: " .. tostring(areaErr), "EXEC_FAILED") end
        core.MarkDirty(box)
        local settle = settle_check(ctx, box, 0)
        return make_success({
            world_id = ctx.world_id,
            path = path,
            volume = box.volume,
            cleared = nil,
            settled = settle.settled,
            settle = settle,
            pending = false,
            undoable = undoable,
            undo_reason = undoReason,
        })
    end

    local applyFn = function(x, y, z)
        if filter ~= nil then
            local current = core.ReadId(ctx, x, y, z)
            if current == nil or not filter[tostring(current)] then return nil end
        end
        return core.ClearCell(ctx, path, x, y, z, args.drop == true)
    end
    local job = new_job("clear", path, { { box = box, apply = applyFn } }, args)
    local view = run_job(job, args)
    view.world_id = ctx.world_id
    view.volume = box.volume
    view.undoable = undoable
    view.undo_reason = undoReason
    if not view.pending then
        core.MarkDirty(box)
        local settle = settle_check(ctx, box, 0)
        view.settled = settle.settled
        view.settle = settle
    end
    return make_success(view)
end)

MiniWorldMCP.register('clone_blocks', function(args)
    args = args or {}
    local box, boxErr = resolve_write_args(args)
    if not box then return make_error(boxErr, "INVALID_PARAMS") end
    local destX, destY, destZ = core.ToCoord(args.dest_x), core.ToCoord(args.dest_y), core.ToCoord(args.dest_z)
    if not destX or not destY or not destZ then
        return make_error("dest_x, dest_y and dest_z are required", "INVALID_PARAMS")
    end
    local ctx, err, code = core.Context()
    if not ctx then return make_error(err, code) end
    local destBox = {
        x0 = destX,
        y0 = destY,
        z0 = destZ,
        x1 = destX + (box.x1 - box.x0),
        y1 = destY + (box.y1 - box.y0),
        z1 = destZ + (box.z1 - box.z0),
    }
    destBox.volume = box.volume

    local path = core.ResolvePath(args.path, box.volume)
    local undoable, undoReason = record_snapshot(ctx, destBox, "clone dest", args)

    if path == "area" then
        local ok, areaErr = core.AreaClone(ctx, box, destX, destY, destZ, 1)
        if not ok then return make_error("area clone failed: " .. tostring(areaErr), "EXEC_FAILED") end
        core.MarkDirty(destBox)
        if args.clear_source == true then
            core.AreaClear(ctx, box, 0, 0, false)
            core.MarkDirty(box)
        end
        return make_success({
            world_id = ctx.world_id,
            path = path,
            volume = box.volume,
            from = core.BoxList(box),
            dest = { x = destX, y = destY, z = destZ },
            cleared_source = args.clear_source == true,
            pending = false,
            undoable = undoable,
            undo_reason = undoReason,
        })
    end

    local applyFn = function(x, y, z)
        local offsetX = x - box.x0
        local offsetY = y - box.y0
        local offsetZ = z - box.z0
        local id = core.ReadId(ctx, x, y, z)
        if id == nil then return nil end
        local targetX, targetY, targetZ = destX + offsetX, destY + offsetY, destZ + offsetZ
        local ok
        if tonumber(id) == 0 then
            ok = core.ClearCell(ctx, path, targetX, targetY, targetZ, false)
        else
            ok = core.WriteCell(ctx, path, targetX, targetY, targetZ, id, core.ReadData(ctx, x, y, z))
        end
        return ok
    end
    local specs = { { box = box, apply = applyFn } }
    if args.clear_source == true then
        specs[#specs + 1] = {
            box = box,
            apply = function(x, y, z) return core.ClearCell(ctx, path, x, y, z, false) end,
        }
    end
    local job = new_job("clone", path, specs, args)
    local view = run_job(job, args)
    view.world_id = ctx.world_id
    view.volume = box.volume
    view.from = core.BoxList(box)
    view.dest = { x = destX, y = destY, z = destZ }
    view.undoable = undoable
    view.undo_reason = undoReason
    if not view.pending then core.MarkDirty(destBox) end
    view.cleared_source = args.clear_source == true
    return make_success(view)
end)

local OP_KINDS = {
    set = true,
    fill = true,
    replace = true,
    clear = true,
}

local function op_box(op)
    if op.op == "set" then
        return core.Box(op.x, op.y, op.z, op.x, op.y, op.z)
    end
    return core.Box(op.x1, op.y1, op.z1, op.x2, op.y2, op.z2)
end

MiniWorldMCP.register('apply_block_ops', function(args)
    args = args or {}
    local ops = args.ops
    if type(ops) ~= "table" or #ops == 0 then
        return make_error("ops is required: a non-empty list of block operations", "INVALID_PARAMS")
    end
    if #ops > 256 then
        return make_error("ops has " .. #ops .. " entries, above the 256 cap; split the call",
            "INVALID_PARAMS")
    end
    local ctx, err, code = core.Context()
    if not ctx then return make_error(err, code) end

    local specs, dryRun = {}, args.dry_run == true
    local volume, snapshots = 0, {}
    for index, op in ipairs(ops) do
        if type(op) ~= "table" or not OP_KINDS[tostring(op.op or "fill")] then
            return make_error("op #" .. index .. " has an unknown op; use set|fill|replace|clear",
                "INVALID_PARAMS")
        end
        local kind = tostring(op.op or "fill")
        local box, boxErr = op_box(op)
        if not box then
            return make_error("op #" .. index .. ": " .. tostring(boxErr), "INVALID_PARAMS")
        end
        volume = volume + box.volume
        if volume > core.MAX_CELLS then
            return make_error("ops cover more than " .. core.MAX_CELLS .. " cells in total",
                "INVALID_PARAMS")
        end
        local blockId = core.BlockIdArg(op.block_id)
        local data = core.ToInt(op.data) or 0
        local applyFn
        if kind == "clear" then
            applyFn = function(x, y, z) return core.ClearCell(ctx, "native", x, y, z, op.drop == true) end
        elseif kind == "replace" then
            local src = {}
            if type(op.ids) == "table" then
                for _, value in ipairs(op.ids) do
                    local id = core.BlockIdArg(value)
                    if id ~= nil then src[tostring(id)] = true end
                end
            elseif op.src_id ~= nil then
                local id = core.BlockIdArg(op.src_id)
                if id ~= nil then src[tostring(id)] = true end
            end
            applyFn = function(x, y, z)
                local current = core.ReadId(ctx, x, y, z)
                if current == nil or not src[tostring(current)] then return nil end
                return core.WriteCell(ctx, "native", x, y, z, blockId, data)
            end
        else
            if blockId == nil then
                return make_error("op #" .. index .. " needs block_id", "INVALID_PARAMS")
            end
            applyFn = function(x, y, z) return core.WriteCell(ctx, "native", x, y, z, blockId, data) end
        end
        specs[#specs + 1] = { box = box, apply = applyFn }
        snapshots[#snapshots + 1] = box
    end

    if dryRun then
        return make_success({
            world_id = ctx.world_id,
            dry_run = true,
            ops = #ops,
            volume = volume,
            pending = false,
        })
    end

    local undoable, undoReason = true, nil
    if wants_snapshot(args) then
        local entry, reason = core.SnapshotBoxes(ctx, snapshots, "apply")
        if entry == nil then
            undoable, undoReason = false, reason
        end
    else
        undoable, undoReason = false, "snapshot=false"
    end

    local job = new_job("apply " .. #ops .. " ops", "native", specs, args)
    local view = run_job(job, args)
    view.world_id = ctx.world_id
    view.ops = #ops
    view.volume = volume
    view.undoable = undoable
    view.undo_reason = undoReason
    if not view.pending then
        for _, box in ipairs(snapshots) do core.MarkDirty(box) end
    end
    return make_success(view)
end)

MiniWorldMCP.register('block_edit_status', function(args)
    args = args or {}
    local jobId = args.job_id
    if jobId == nil then
        local active = {}
        for _, id in ipairs(job_order) do
            local job = jobs[id]
            if job ~= nil then active[#active + 1] = slice_view(job) end
        end
        return make_success({ jobs = JsonArray(active), count = #active })
    end
    local job = jobs[tostring(jobId)]
    if job == nil then
        return make_error("unknown or finished job: " .. tostring(jobId), "NOT_FOUND")
    end
    if args.cancel == true then
        job.cancelled = true
        local view = finish_job(job)
        view.cancelled = true
        return make_success(view)
    end
    local budget = core.ToInt(args.slice_ms) or DEFAULT_SLICE_MS
    local complete = advance(job, math.max(1, math.min(budget, 1000)))
    if complete then
        local view = finish_job(job)
        view.finished = true
        return make_success(view)
    end
    return make_success(slice_view(job))
end)

MiniWorldMCP.register('undo_block_edits', function(args)
    args = args or {}
    local ctx, err, code = core.Context()
    if not ctx then return make_error(err, code) end
    local journal = core.JournalInfo()
    if args.list == true then
        return make_success(journal)
    end
    if journal.entries == 0 then
        return make_error("nothing to undo in this session", "NOT_FOUND")
    end
    local steps = math.max(1, math.min(core.ToInt(args.steps) or 1, core.UNDO_STEPS))
    local result = core.Undo(ctx, steps)
    return make_success({
        world_id = ctx.world_id,
        steps = result.entries,
        cells = result.cells,
        remaining = core.JournalInfo().entries,
    })
end)
