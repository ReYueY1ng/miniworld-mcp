-- 36_ui_session.lua — ported from ui-agent 16_ui_session.lua; registered as fgui_* tools by 19_tools_fgui.lua.
-- Dependencies: 00_util (make_success/make_error), 30_ui_ref for M.ui.
-- Exports via M: ui_session

local session = {}

---@return table
function session.status()
    local groot = M.ui and M.ui.groot()
    local caps = {
        fgui = groot ~= nil,
        capture_node = rawget(_G, "ccUtils") ~= nil and type(rawget(_G, "ccUtils").captureNode) == "function",
        snapshot_mgr = rawget(_G, "Snapshot") ~= nil,
        grich = rawget(_G, "GGraph") ~= nil,
        stdio_root = rawget(_G, "LuaInterface") ~= nil,
        threadpool_wait = rawget(_G, "threadpool") ~= nil and type(rawget(_G, "threadpool").wait) == "function",
    }
    return { ok = true, caps = caps }
end

M.ui_session = session
