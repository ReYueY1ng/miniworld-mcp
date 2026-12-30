-- 35_ui_events.lua — ported from ui-agent 15_ui_events.lua; registered as fgui_* tools by 19_tools_fgui.lua.
-- Dependencies: 00_util (make_success/make_error), 30_ui_ref for M.ui.
-- Exports via M: ui_events

local ui = M.ui
local events = { buffer = {}, listener = nil, target = nil, dropped = 0, next_seq = 0 }

local MAX_BUFFER = 64

---@param entry table
local function push(entry)
    events.next_seq = events.next_seq + 1
    entry.seq = events.next_seq
    entry.at = os.time()
    if type(os.timeMs) == "function" then
        local ok, now = pcall(os.timeMs)
        if ok then entry.at_ms = now end
    end
    local buffer = events.buffer
    buffer[#buffer + 1] = entry
    while #buffer > MAX_BUFFER do
        table.remove(buffer, 1)
        events.dropped = events.dropped + 1
    end
end

---@return boolean
function events.install()
    if events.listener ~= nil then
        return true
    end
    local root = ui.groot()
    if root == nil then
        return false
    end
    local dispatcher = nil
    local getInst = rawget(_G, "GetInst")
    if type(getInst) == "function" then
        local ok, value = pcall(getInst, "MiniUIEventDispatcher")
        if ok then
            dispatcher = value
        end
    end
    local eventType = rawget(_G, "UIEventType_TouchBegin")
    if dispatcher == nil or type(dispatcher.addEventListener) ~= "function" or eventType == nil then
        return false
    end
    local ok, handle = pcall(dispatcher.addEventListener, dispatcher, root, eventType, function(_, context)
        local target = nil
        if context ~= nil and type(context.getInput) == "function" then
            local input = ui.call(context, "getInput")
            if input ~= nil then
                target = input
            end
        end
        local node = ui.call(root, "getTouchTarget")
        if node == nil then
            node = target
        end
        local entry = { at = os.time(), type = "touch_begin" }
        if node ~= nil then
            local made = ui.make(node, root)
            if made ~= nil then
                entry.target = made
            end
        end
        push(entry)
    end)
    if not ok then
        return false
    end
    events.listener = handle
    events.target = root
    return true
end

---@return boolean
function events.remove()
    if events.listener == nil then
        return true
    end
    local getInst = rawget(_G, "GetInst")
    local okInst, dispatcher = pcall(getInst, "MiniUIEventDispatcher")
    if okInst and dispatcher ~= nil and type(dispatcher.removeEventListener) == "function" then
        pcall(dispatcher.removeEventListener, dispatcher, events.target, events.listener)
    end
    events.listener = nil
    events.target = nil
    return true
end

---@param args table
---@return table
function events.run(args)
    args = args or {}
    local action = args.op or args.action or "poll"
    if action == "install" or action == "subscribe" then
        local ok = events.install()
        return M.make_success({ subscribed = ok, pending = #events.buffer })
    end
    if action == "uninstall" or action == "unsubscribe" then
        events.remove()
        return M.make_success({ subscribed = false, pending = #events.buffer })
    end
    if action == "clear" then
        local cleared = #events.buffer
        events.buffer = {}
        events.dropped = 0
        return M.make_success({
            cleared = cleared,
            subscribed = events.listener ~= nil,
            next_seq = events.next_seq,
        })
    end
    if action ~= "poll" then
        return M.make_error("op must be poll|clear|subscribe|unsubscribe", "INVALID_PARAMS")
    end
    local limit = tonumber(args.limit) or MAX_BUFFER
    if limit < 1 then limit = 1 end
    if limit > MAX_BUFFER then limit = MAX_BUFFER end
    local since = tonumber(args.since)
    local selected = {}
    local remaining = {}
    if since ~= nil then
        for _, entry in ipairs(events.buffer) do
            local seq = type(entry) == "table" and tonumber(entry.seq) or 0
            if seq >= since then
                if #selected < limit then
                    selected[#selected + 1] = entry
                else
                    remaining[#remaining + 1] = entry
                end
            end
        end
        events.buffer = remaining
    else
        for index = 1, math.min(#events.buffer, limit) do
            selected[#selected + 1] = events.buffer[index]
        end
        if #events.buffer > limit then
            for index = limit + 1, #events.buffer do
                remaining[#remaining + 1] = events.buffer[index]
            end
            events.buffer = remaining
        else
            events.buffer = {}
        end
    end
    local dropped = events.dropped
    events.dropped = 0
    return M.make_success({
        subscribed = events.listener ~= nil,
        events = M.JsonArray(selected),
        returned = #selected,
        dropped = dropped,
        next_seq = events.next_seq,
        has_more = #events.buffer > 0,
        since = since,
    })
end

M.ui_events = events