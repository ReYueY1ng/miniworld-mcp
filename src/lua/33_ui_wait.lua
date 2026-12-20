-- 33_ui_wait.lua — ported from ui-agent 13_ui_wait.lua; registered as fgui_* tools by 19_tools_fgui.lua.
-- Dependencies: 00_util (make_success/make_error), 30_ui_ref for M.ui.
-- Exports via M: ui_wait_run

local ui = M.ui

local function pool()
    local threadpool = rawget(_G, "threadpool")
    if threadpool ~= nil and type(threadpool.wait) == "function" then
        return threadpool
    end
    return nil
end

---@param args table
---@return table
local function probe(args)
    args = args or {}
    local condition = args.condition or "exists"
    if condition ~= "exists" and condition ~= "visible"
        and condition ~= "gone" and condition ~= "text" then
        return { ok = false, error = "condition must be exists|visible|gone|text", code = "INVALID_PARAMS" }
    end
    local node, err = ui.resolve(args.target)
    if node == nil then
        if condition == "gone" then
            return { ok = true, condition = "gone" }
        end
        return { ok = false, error = err or "STALE_REF", missing = true }
    end
    if condition == "exists" then
        return { ok = true, condition = condition }
    end
    if condition == "visible" then
        local visible = ui.call(node, "isVisible") ~= false
        return { ok = visible, condition = condition, value = visible }
    end
    if condition == "gone" then
        return { ok = false, condition = condition, value = true }
    end
    if condition == "text" then
        local text = ui.text(node)
        local want = args.text
        local matched = want == nil or string.find(text, want, 1, true) ~= nil
        return { ok = matched, condition = condition, value = text }
    end
    return { ok = false, condition = condition }
end

---@param args table
---@return table
function M.ui_probe(args)
    local result = probe(args)
    if result.error and result.code then
        return M.make_error(result.error, result.code)
    end
    return M.make_success(result)
end

---@param args table
---@return table
function M.ui_wait_run(args)
    args = args or {}
    local timeout = tonumber(args.timeout_ms) or 2000
    if timeout < 0 then
        timeout = 0
    end
    if timeout > 30000 then
        timeout = 30000
    end
    local step = 0.05
    local iterations = math.max(1, math.floor(timeout / (step * 1000)))
    local scheduler = pool()
    local started = os.clock()
    local last

    for index = 1, iterations do
        last = probe(args)
        if last.error and last.code then
            return M.make_error(last.error, last.code)
        end
        if last.ok then
            return M.make_success(last)
        end
        if scheduler ~= nil then
            pcall(scheduler.wait, step)
        end
        if index > 4 and (os.clock() - started) < 0.002 then
            return M.make_success({
                supported = false,
                ok = false,
                condition = args.condition,
                hint = "threadpool.wait does not yield here; poll fgui action=probe from the host",
            })
        end
    end

    last = last or { ok = false }
    last.supported = true
    last.timed_out = true
    return M.make_success(last)
end