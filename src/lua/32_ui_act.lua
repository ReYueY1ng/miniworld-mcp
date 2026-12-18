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
--- Text inputs commit at two different moments depending on the screen:
--- live filters listen to UIEventType_TextChange, while the UGC page editor's
--- property fields commit on UIEventType_LostFocus (see uieditor .../propertypicturestyle.lua
--- and projectpropertynode.lua).  Lua cannot build the fairygui.UIEvent that
--- dispatchEvent/bubbleEvent demand, but MiniUIEventDispatcher:response(obj, key, ctx)
--- runs the callback registered under a key, and key2Type lists them by type.
---@param node any
---@return table counts per event name
local function notify_changed(node)
    local counts = {}
    local getinst = rawget(_G, "GetInst")
    if type(getinst) ~= "function" then
        return counts
    end
    local ok, dispatcher = pcall(getinst, "MiniUIEventDispatcher")
    if not ok or dispatcher == nil then
        return counts
    end
    local okMap, map = pcall(function()
        return dispatcher.key2Type -- normal index: the instance proxies its fields
    end)
    if not okMap or type(map) ~= "table" then
        return counts
    end
    -- TextChange first (live filters), then LostFocus (commit-on-blur fields).
    for _, name in ipairs({ "UIEventType_TextChange", "UIEventType_LostFocus" }) do
        local want = rawget(_G, name)
        if want ~= nil then
            local fired = 0
            for key, kind in pairs(map) do
                if kind == want then
                    if pcall(dispatcher.response, dispatcher, node, key, nil) then
                        fired = fired + 1
                    end
                end
            end
            counts[name] = fired
        end
    end
    return counts
end

---@param node any
---@param text string
---@param notify boolean|nil
---@return string|nil via, table notified
local function set_native_text(node, text)
    -- GTextInput keeps a second, native buffer (miniui.FUIInput) that the engine
    -- writes back on focus-out. Writing only setText leaves that buffer empty, so
    -- the blur reverts the field; write both.
    if type(node.getFuiInput) ~= "function" then
        return nil
    end
    local ok, fui = pcall(node.getFuiInput, node)
    if not ok or not fui or type(fui.setText) ~= "function" then
        return nil
    end
    local okSet = pcall(fui.setText, fui, text)
    return okSet and true or nil
end

local function apply_text(node, text, notify, blur, settle_ms)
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
        return nil, {}
    end
    local native = set_native_text(node, text)
    local counts = {}
    if native then
        counts["native_text"] = 1
    end
    if notify == true then
        for k, v in pairs(notify_changed(node)) do
            counts[k] = v
        end
    end
    if blur == true then
        -- Focus now and blur from a delayed callback: the engine only emits the
        -- focus-out pair when the widget held focus for a beat, and
        -- threadpool.wait is only legal inside a threadpool worker, so the delay
        -- goes through the game's own scheduler (MiniuiPrivateDelay ties the timer
        -- to the node and cancels it on Exit).
        pcall(function()
            if type(node.setFocus) == "function" then
                node:setFocus(true)
            end
        end)
        local delay_ms = tonumber(settle_ms) or 200
        local scheduled = false
        pcall(function()
            if type(MiniuiPrivateDelay) == "function" then
                MiniuiPrivateDelay(node, delay_ms / 1000, function()
                    pcall(function()
                        if type(node.setFocus) == "function" then
                            node:setFocus(false)
                        end
                    end)
                end)
                scheduled = true
            end
        end)
        if not scheduled then
            pcall(function()
                if type(node.setFocus) == "function" then
                    node:setFocus(false)
                end
            end)
        end
        counts["blur"] = scheduled and "scheduled" or "immediate"
        counts["settle_ms"] = delay_ms
    end
    local okTxt, txt = pcall(function() return node:getText() end)
    if okTxt then
        counts["text_after"] = tostring(txt)
    end
    return via, counts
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
    -- ``action`` is the facade selector upstream (action=act), so the op the
    -- caller wants on the node travels as ``op``; plain fgui_act calls still
    -- use ``action``.
    local action = args.op or args.action or "click"
    if action ~= "click" and action ~= "set" and action ~= "focus" and action ~= "scroll" and action ~= "back"
        and action ~= "invoke" then
        return M.make_error("op must be click|set|focus|scroll|back|invoke", "INVALID_PARAMS")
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
        local applied, notified = apply_text(node, tostring(args.text), args.notify == true, args.blur == true, args.settle_ms)
        if applied == nil then
            return M.make_error("target has no setText/setTitle", "NOT_SUPPORTED")
        end
        local total = 0
        for _, count in pairs(notified) do
            if type(count) == "number" then
                total = total + count
            end
        end
        return M.make_success({
            action = "set",
            via = applied,
            notified = total > 0,
            fired = notified,
            text_after = notified.text_after,
            target = entry,
            text = tostring(args.text),
        })
    end

    if action == "invoke" then
        local method = args.method
        if type(method) ~= "string" or method == "" then
            return M.make_error("invoke requires method", "INVALID_PARAMS")
        end
        if type(node[method]) ~= "function" then
            return M.make_error("target has no method " .. method, "NOT_SUPPORTED")
        end
        local ok, value
        if args.text == nil then
            ok, value = pcall(node[method], node)
        else
            ok, value = pcall(node[method], node, tostring(args.text))
        end
        if not ok then
            return M.make_error(tostring(value), "EXEC_FAILED")
        end
        return M.make_success({ action = "invoke", method = method, value = type(value) == "string" and value or nil, target = entry })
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