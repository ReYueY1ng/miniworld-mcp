-- 32_ui_act.lua — ported from ui-agent 12_ui_act.lua; registered as fgui_* tools by 19_tools_fgui.lua.
-- Dependencies: 00_util (make_success/make_error), 30_ui_ref for M.ui.
-- Exports via M: ui_act_run

local ui = M.ui

local DENY_WORDS = {
    "购买", "充值", "支付", "删除", "发布", "退出", "分享", "解散", "举报", "清空",
}

---@param node any
---@return string|nil
local function denied_word(node)
    local haystack = ui.text(node) .. " " .. ui.name(node)
    for _, word in ipairs(DENY_WORDS) do
        if string.find(haystack, word, 1, true) then
            return word
        end
    end
    return nil
end

---@param node any
---@param text string
---@return string|nil
--- Inputs only commit when the player types.  The engine dispatches
--- UIEventType_TextChange from C++ and Lua cannot build the fairygui.UIEvent that
--- dispatchEvent/bubbleEvent demand (only 1 arg, a UIEvent userdata; _G.UIEvent is
--- overwritten by the legacy table in uicommon.lua).  What Lua *can* do is call the
--- callbacks by key: MiniUIEventDispatcher:response(obj, key, ctx) runs the callback
--- registered under key, and key2Type (a plain Lua table) lists them by type.
---@param node any
---@return number fired
local function notify_changed(node)
    local getinst = rawget(_G, "GetInst")
    if type(getinst) ~= "function" then
        return 0
    end
    local ok, dispatcher = pcall(getinst, "MiniUIEventDispatcher")
    if not ok or dispatcher == nil then
        return 0
    end
    -- normal index: the instance keeps key2Type on its class proxy, rawget misses it
    local okMap, map = pcall(function()
        return dispatcher.key2Type
    end)
    if not okMap then
        map = nil
    end
    local text_change = rawget(_G, "UIEventType_TextChange")
    if type(map) ~= "table" or text_change == nil then
        return 0
    end
    local fired = 0
    for key, kind in pairs(map) do
        if kind == text_change then
            local called = pcall(dispatcher.response, dispatcher, node, key, nil)
            if called then
                fired = fired + 1
            end
        end
    end
    return fired
end

---@param node any
---@param text string
---@param notify boolean|nil
---@return string|nil via, number notified
local function apply_text(node, text, notify)
    pcall(function()
        if type(node.setFocus) == "function" then
            node:setFocus(true)
        end
    end)
    local via = nil
    if type(node.setText) == "function" then
        local ok = pcall(node.setText, node, text)
        if ok then
            via = "setText"
        end
    end
    if via == nil and type(node.setTitle) == "function" then
        local ok = pcall(node.setTitle, node, text)
        if ok then
            via = "setTitle"
        end
    end
    if via == nil then
        return nil, 0
    end
    if notify == true then
        return via, notify_changed(node)
    end
    return via, 0
end

---@param node any
---@param args table
---@return table
local function do_scroll(node, args)
    local pane = ui.call(node, "getScrollPane")
    if pane == nil then
        return M.make_error("target has no scroll pane", "NOT_SUPPORTED")
    end
    local x = tonumber(args.x) or 0
    local y = tonumber(args.y) or (tonumber(args.dy) or 0)
    if type(pane.setPos) == "function" and pcall(pane.setPos, pane, x, y) then
        return M.make_success({ action = "scroll", via = "ScrollPane:setPos", x = x, y = y })
    end
    if type(pane.setScrollOffset) == "function" and pcall(pane.setScrollOffset, pane, x, y) then
        return M.make_success({ action = "scroll", via = "ScrollPane:setScrollOffset", x = x, y = y })
    end
    return M.make_error("scroll pane has no usable setter", "NOT_SUPPORTED")
end

---@param args table
---@return table
function M.ui_act_run(args)
    args = args or {}
    -- ``action`` is the facade selector upstream (action=act), so the op the
    -- caller wants on the node travels as ``op``; plain fgui_act calls still
    -- use ``action``.
    local action = args.op or args.action or "click"
    if action ~= "click" and action ~= "set" and action ~= "focus" and action ~= "scroll" and action ~= "back" then
        return M.make_error("action must be click|set|focus|scroll|back", "INVALID_PARAMS")
    end
    if M.ui_session == nil or not M.ui_session.can_write() then
        return M.make_error(
            "ui_session(mode='control') required; current mode is observe",
            "READ_ONLY",
            { hint = "call ui_session with mode=control before acting" }
        )
    end

    if action == "back" then
        local getInst = rawget(_G, "GetInst")
        local manager = type(getInst) == "function" and select(2, pcall(getInst, "MiniUIManager")) or nil
        if manager == nil or type(manager.OnAccelKey_Escape) ~= "function" then
            return M.make_error("MiniUIManager:OnAccelKey_Escape unavailable", "NOT_SUPPORTED")
        end
        local ok = pcall(manager.OnAccelKey_Escape, manager)
        if not ok then
            return M.make_error("OnAccelKey_Escape failed", "XPCALL_FAILED")
        end
        return M.make_success({ action = "back", via = "MiniUIManager:OnAccelKey_Escape" })
    end

    local node, err = ui.resolve(args.target)
    if node == nil then
        return M.make_error(err or "target not found", "STALE_REF")
    end

    if action == "click" or action == "set" then
        local word = denied_word(node)
        if word ~= nil and args.confirm ~= true then
            return M.make_error(
                "target matches a guarded action ('" .. word .. "'); pass confirm=true",
                "CONFIRM_REQUIRED",
                { guarded_word = word }
            )
        end
    end

    local entry = ui.make(node)
    if action == "click" then
        local groot = ui.groot()
        local processor = ui.call(groot, "getInputProcessor")
        if processor == nil then
            return M.make_error("GRoot:getInputProcessor() unavailable", "NOT_SUPPORTED")
        end
        if type(processor.simulateClick) ~= "function" then
            return M.make_error("InputProcessor:simulateClick unavailable", "NOT_SUPPORTED")
        end
        local ok, clickErr = pcall(processor.simulateClick, processor, node)
        if not ok then
            return M.make_error("simulateClick failed: " .. tostring(clickErr), "XPCALL_FAILED")
        end
        return M.make_success({
            action = "click",
            via = "InputProcessor:simulateClick",
            target = entry,
            epoch = M.ui_snapshot and M.ui_snapshot.current_epoch() or nil,
        })
    end

    if action == "set" then
        if args.text == nil then
            return M.make_error("set requires text", "INVALID_PARAMS")
        end
        local applied, notified = apply_text(node, tostring(args.text), args.notify == true)
        if applied == nil then
            return M.make_error("target has no setText/setTitle", "NOT_SUPPORTED")
        end
        return M.make_success({ action = "set", via = applied, notified = notified > 0, fired = notified, target = entry, text = tostring(args.text) })
    end

    if action == "focus" then
        if type(node.setFocus) ~= "function" then
            return M.make_error("target has no setFocus", "NOT_SUPPORTED")
        end
        local ok, focusErr = pcall(node.setFocus, node, true)
        if not ok then
            return M.make_error("setFocus failed: " .. tostring(focusErr), "XPCALL_FAILED")
        end
        return M.make_success({ action = "focus", via = "GTextInput:setFocus", target = entry })
    end

    return do_scroll(node, args)
end