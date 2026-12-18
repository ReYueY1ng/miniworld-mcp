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
--- Inputs only commit when the player types: miniui listens for
--- UIEventType_TextChange, which FairyGUI dispatches as "onChanged".  Setting the
--- text without that event leaves handlers (search filters, submit enable, the
--- login button) reading the old value.
---@param node any
---@return boolean
local function notify_changed(node)
    local dispatched = pcall(function()
        node:dispatchEvent("onChanged")
    end)
    if dispatched then
        return true
    end
    return pcall(function()
        node:onChanged()
    end)
end

---@param node any
---@param text string
---@return string|nil via, boolean notified
local function apply_text(node, text)
    pcall(function()
        if type(node.setFocus) == "function" then
            node:setFocus(true)
        end
    end)
    if type(node.setText) == "function" then
        local ok = pcall(node.setText, node, text)
        if ok then
            return "setText", notify_changed(node)
        end
    end
    if type(node.setTitle) == "function" then
        local ok = pcall(node.setTitle, node, text)
        if ok then
            return "setTitle", notify_changed(node)
        end
    end
    return nil, false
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
        local applied, notified = apply_text(node, tostring(args.text))
        if applied == nil then
            return M.make_error("target has no setText/setTitle", "NOT_SUPPORTED")
        end
        return M.make_success({ action = "set", via = applied, notified = notified, target = entry, text = tostring(args.text) })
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