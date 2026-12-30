-- 31_ui_snapshot.lua — ported from ui-agent 11_ui_snapshot.lua; registered as fgui_* tools by 19_tools_fgui.lua.
-- Dependencies: 00_util (make_success/make_error), 30_ui_ref for M.ui.
-- Exports via M: ui_snapshot

local ui = M.ui
local JsonArray = M.JsonArray

local snapshot = { epoch = 0, last = nil, last_scope = nil, last_truncated = false }

local function scope_key(opts, maxNodes, maxDepth)
    local ref = opts.ref
    local refKey = ""
    if type(ref) == "table" then
        refKey = tostring(ref.ref or ref.uid or "") .. "|" .. tostring(ref.path or "")
    elseif ref ~= nil then
        refKey = tostring(ref)
    end
    return table.concat({
        tostring(opts.root or ""), refKey, tostring(opts.filter or ""),
        tostring(maxNodes), tostring(maxDepth),
    }, ";")
end

local INTERACTIVE_HINTS = { "Button", "TextInput", "List", "ComboBox", "Slider", "Tree" }

---@param cls string
---@return boolean
local function interactive_class(cls)
    for _, hint in ipairs(INTERACTIVE_HINTS) do
        if string.find(cls, hint, 1, true) then
            return true
        end
    end
    return false
end

---@param node table
---@return string
local function fingerprint(node)
    local rect = node.rect or {}
    return table.concat({
        tostring(node.ref),
        tostring(node.text or ""),
        tostring(rect.x), tostring(rect.y), tostring(rect.w), tostring(rect.h),
        tostring(node.visible),
        tostring(node.children or 0),
    }, "|")
end

---@param node any
---@param depth number
---@param maxDepth number
---@param budget table
---@param out table
---@param root any
local function walk(node, depth, maxDepth, budget, out, root)
    if budget.left <= 0 then
        budget.truncated = true
        return
    end
    local entry = ui.make(node, root)
    if entry == nil then
        return
    end
    budget.left = budget.left - 1
    entry.interactive = entry.touchable and (interactive_class(entry.cls) or entry.text ~= "")
    entry.depth = depth
    out[#out + 1] = entry
    if depth >= maxDepth then
        if (entry.children or 0) > 0 then
            budget.truncated = true
        end
        return
    end
    local count = ui.call(node, "numChildren") or 0
    for index = 0, count - 1 do
        local child = ui.call(node, "getChildAt", index)
        if child ~= nil then
            walk(child, depth + 1, maxDepth, budget, out, root)
        end
    end
end

---@param opts table
---@return table
function snapshot.build(opts)
    opts = opts or {}
    local root = nil
    local roots = nil
    if opts.ref ~= nil then
        local err
        root, err = ui.resolve(opts.ref)
        if root == nil then
            return { ok = false, error = err or "STALE_REF" }
        end
    elseif opts.root == "all" then
        roots = ui.roots()
        if #roots == 0 then
            return { ok = false, error = "no FGUI root (game UI not ready)" }
        end
        root = roots[1].node
    elseif opts.root ~= nil and opts.root ~= "" then
        root = ui.root_by_name(opts.root) or ui.groot()
    else
        root = ui.groot()
    end
    if root == nil then
        return { ok = false, error = "no GRoot (game UI not ready)" }
    end

    snapshot.epoch = snapshot.epoch + 1
    local maxNodes = math.max(1, tonumber(opts.max_nodes) or 250)
    local budget = {
        left = maxNodes,
        truncated = false,
    }
    local nodes = {}
    local maxDepth = tonumber(opts.max_depth) or 6
    local started = os.clock()
    local currentScope = scope_key(opts, maxNodes, maxDepth)

    if opts.filter == "interactive" then
        local matches = ui.find({ limit = budget.left, depth = maxDepth }, root)
        for _, entry in ipairs(matches) do
            entry.interactive = entry.touchable and (interactive_class(entry.cls) or entry.text ~= "")
            entry.depth = 0
            nodes[#nodes + 1] = entry
        end
    elseif roots ~= nil then
        for _, entry in ipairs(roots) do
            local before = #nodes
            walk(entry.node, 0, maxDepth, budget, nodes, entry.node)
            for index = before + 1, #nodes do
                local inner = nodes[index].path
                if inner == nil or inner == "" then
                    nodes[index].path = entry.name
                else
                    nodes[index].path = entry.name .. "/" .. inner
                end
            end
            if budget.left <= 0 then
                budget.truncated = true
                break
            end
        end
    else
        walk(root, 0, maxDepth, budget, nodes, root)
    end

    local flat = {}
    for _, entry in ipairs(nodes) do
        if entry.ref ~= nil then
            flat[tostring(entry.ref)] = fingerprint(entry)
        end
    end

    local diff = nil
    local scopeChanged = snapshot.last ~= nil and snapshot.last_scope ~= nil
        and snapshot.last_scope ~= currentScope
    if opts.mode == "diff" and snapshot.last ~= nil then
        if scopeChanged then
            diff = {
                added = JsonArray({}),
                removed = JsonArray({}),
                changed = JsonArray({}),
                comparable = false,
                scope_changed = true,
                previous_scope = snapshot.last_scope,
                scope = currentScope,
            }
        else
            local partial = snapshot.last_truncated or budget.truncated
            diff = {
                added = {},
                removed = {},
                changed = {},
                comparable = true,
                partial = partial,
            }
            for uid, value in pairs(flat) do
                local before = snapshot.last[uid]
                if before == nil then
                    if not snapshot.last_truncated then
                        diff.added[#diff.added + 1] = uid
                    end
                elseif before ~= value then
                    diff.changed[#diff.changed + 1] = uid
                end
            end
            if not budget.truncated then
                for uid in pairs(snapshot.last) do
                    if flat[uid] == nil then
                        diff.removed[#diff.removed + 1] = uid
                    end
                end
            end
            diff.added = JsonArray(diff.added)
            diff.removed = JsonArray(diff.removed)
            diff.changed = JsonArray(diff.changed)
        end
    end

    local rootSize = ui.call(root, "getSize")
    local size = nil
    if rootSize then
        local okW, w = pcall(function() return rootSize.x or rootSize.width end)
        local okH, h = pcall(function() return rootSize.y or rootSize.height end)
        if okW and okH and type(w) == "number" and type(h) == "number" then
            size = { w = w, h = h }
        end
    end
    local result = {
        ok = true,
        epoch = snapshot.epoch,
        ms = math.floor((os.clock() - started) * 1000),
        size = size,
        count = #nodes,
        truncated = budget.truncated,
        nodes = JsonArray(nodes),
        diff = diff,
    }

    snapshot.last = flat
    snapshot.last_scope = currentScope
    snapshot.last_truncated = budget.truncated

    if opts.filter == "interactive" then
        result.count = #nodes
    end
    return result
end

---@return number
function snapshot.current_epoch()
    return snapshot.epoch
end

M.ui_snapshot = snapshot