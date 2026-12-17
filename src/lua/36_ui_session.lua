-- 36_ui_session.lua — ported from ui-agent 16_ui_session.lua; registered as fgui_* tools by 19_tools_fgui.lua.
-- Dependencies: 00_util (make_success/make_error), 30_ui_ref for M.ui.
-- Exports via M: ui_session

local session = {
    mode = "observe",
    expires_at = nil,
    lease_ms = 60000,
}

---@return table
function session.status()
    local now = os.time()
    if session.mode == "control" and session.expires_at ~= nil and now >= session.expires_at then
        session.mode = "observe"
        session.expires_at = nil
    end
    local groot = M.ui and M.ui.groot()
    local caps = {
        fgui = groot ~= nil,
        capture_node = rawget(_G, "ccUtils") ~= nil and type(rawget(_G, "ccUtils").captureNode) == "function",
        snapshot_mgr = rawget(_G, "Snapshot") ~= nil,
        grich = rawget(_G, "GGraph") ~= nil,
        stdio_root = rawget(_G, "LuaInterface") ~= nil,
        threadpool_wait = rawget(_G, "threadpool") ~= nil and type(rawget(_G, "threadpool").wait) == "function",
    }
    return {
        ok = true,
        mode = session.mode,
        expires_in_ms = session.expires_at and math.max(0, (session.expires_at - now) * 1000) or nil,
        caps = caps,
    }
end

---@param args table
---@return table
function session.set(args)
    args = args or {}
    local mode = args.mode
    if mode == nil then
        return session.status()
    end
    if mode ~= "observe" and mode ~= "control" then
        return { ok = false, error = "mode must be observe or control" }
    end
    if mode == "observe" then
        session.mode = "observe"
        session.expires_at = nil
        return session.status()
    end
    if M.ui == nil or M.ui.groot() == nil then
        return { ok = false, error = "no GRoot (game UI not ready)" }
    end
    local lease = tonumber(args.lease_ms) or 60000
    if lease < 5000 then
        lease = 5000
    end
    if lease > 3600000 then
        lease = 3600000
    end
    session.lease_ms = lease
    session.mode = "control"
    session.expires_at = os.time() + math.floor(lease / 1000)
    return session.status()
end

---@return string
function session.current_mode()
    session.status()
    return session.mode
end

---@return boolean
function session.can_write()
    return session.current_mode() == "control"
end

M.ui_session = session