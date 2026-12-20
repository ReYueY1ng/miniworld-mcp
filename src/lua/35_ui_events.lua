-- 35_ui_events.lua — ported from ui-agent 15_ui_events.lua; registered as fgui_* tools by 19_tools_fgui.lua.
-- Dependencies: 00_util (make_success/make_error), 30_ui_ref for M.ui.
-- Exports via M: ui_events

local ui = M.ui
local events = { buffer = {}, listener = nil, target = nil, dropped = 0 }

local MAX_BUFFER = 64

---@param entry table
local function push(entry)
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
        return M.make_success({ cleared = cleared, subscribed = events.listener ~= nil })
    end
    if action ~= "poll" then
        return M.make_error("op must be poll|clear|subscribe|unsubscribe", "INVALID_PARAMS")
    end
    local drained = events.buffer
    events.buffer = {}
    local dropped = events.dropped
    events.dropped = 0
    return M.make_success({
        subscribed = events.listener ~= nil,
        events = M.JsonArray(drained),
        dropped = dropped,
    })
end

M.ui_events = events