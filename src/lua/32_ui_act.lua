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
local function resolve_event(value)
    if type(value) == "number" then
        return value
    end
    if type(value) ~= "string" or value == "" then
        return nil
    end
    local direct = rawget(_G, value)
    if type(direct) == "number" then
        return direct
    end
    local prefixed = rawget(_G, "UIEventType_" .. value)
    if type(prefixed) == "number" then
        return prefixed
    end
    return tonumber(value)
end

local function emit_event(node, event, data)
    -- GObject:dispatchEvent accepts the type alone, type+data, or type+data+ctx
    -- (found by the sibling agent; verified here: dispatchEvent(UIEventType_Click)
    -- runs every Click listener, native and MiniUIEventDispatcher alike). It
    -- returns whatever the handler chain returns, so `false` is not a failure.
    if type(node.dispatchEvent) ~= "function" then
        return nil
    end
    local ok, ret = pcall(function()
        if data == nil then
            return node:dispatchEvent(event)
        end
        return node:dispatchEvent(event, data)
    end)
    if not ok then
        return nil
    end
    return { ok = true, ret = type(ret) == "boolean" and ret or nil }
end

local function notify_changed(node)
    local fired = {}
    local via = "dispatchEvent"
    for _, name in ipairs({ "UIEventType_TextChange", "UIEventType_LostFocus" }) do
        local ev = rawget(_G, name)
        if ev ~= nil then
            local res = emit_event(node, ev, nil)
            if res ~= nil then
                fired[name] = true
            end
        end
    end
    if next(fired) == nil then
        -- Fallback for widgets whose dispatchEvent is unusable: walk the
        -- dispatcher registry by key (this misses natively registered handlers).
        via = "keys"
        local getinst = rawget(_G, "GetInst")
        if type(getinst) == "function" then
            local ok, dispatcher = pcall(getinst, "MiniUIEventDispatcher")
            if ok and dispatcher ~= nil then
                local okMap, map = pcall(function()
                    return dispatcher.key2Type
                end)
                if okMap and type(map) == "table" then
                    for _, name in ipairs({ "UIEventType_TextChange", "UIEventType_LostFocus" }) do
                        local want = rawget(_G, name)
                        if want ~= nil then
                            local count = 0
                            for key, kind in pairs(map) do
                                if kind == want and pcall(dispatcher.response, dispatcher, node, key, nil) then
                                    count = count + 1
                                end
                            end
                            if count > 0 then
                                fired[name] = count
                            end
                        end
                    end
                end
            end
        end
    end
    fired["dispatch_via"] = via
    return fired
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
    if action == "key" then
        if M.ui_key_run == nil then
            return M.make_error("ui_key_run unavailable", "NOT_SUPPORTED")
        end
        return M.ui_key_run(args)
    end
    if action ~= "click" and action ~= "set" and action ~= "focus" and action ~= "scroll" and action ~= "back"
        and action ~= "invoke" and action ~= "emit" then
        return M.make_error("op must be click|set|focus|scroll|back|invoke|emit", "INVALID_PARAMS")
    end
    if action == "back" then
        local getInst = rawget(_G, "GetInst")
        local manager = type(getInst) == "function" and select(2, pcall(getInst, "MiniUIManager")) or nil
        if manager == nil or type(manager.OnAccelKey_Escape) ~= "function" then
            return M.make_error("MiniUIManager:OnAccelKey_Escape unavailable", "NOT_SUPPORTED")
        end
        local times = tonumber(args.times) or 1
        if times < 1 then times = 1 end
        if times > 5 then times = 5 end
        local handled = false
        for _ = 1, times do
            local ok, value = pcall(manager.OnAccelKey_Escape, manager)
            if not ok then
                return M.make_error("OnAccelKey_Escape failed: " .. tostring(value), "XPCALL_FAILED")
            end
            if value == true then handled = true end
        end
        local creatorClosed = false
        local popupHidden = false
        if not handled then
            -- UI-editor creator popups (labelCreator/textureCreator/...) are
            -- FGUI children, not tracked FGUI screens, so Escape ignores them.
            local popupNames = { labelCreator = true, textureCreator = true,
                uitemplateCreator = true, inputCreator = true }
            local foundPopup = false
            for _, entry in ipairs(ui.roots()) do
                local stack = { entry.node }
                local budget = 4000
                while #stack > 0 and budget > 0 and not foundPopup do
                    budget = budget - 1
                    local node = table.remove(stack)
                    if ui.call(node, "isVisible") ~= false then
                        if popupNames[ui.name(node)] then
                            foundPopup = true
                            break
                        end
                        local count = ui.call(node, "numChildren") or 0
                        for index = 0, math.min(count, 100) - 1 do
                            local child = ui.call(node, "getChildAt", index)
                            if child ~= nil then stack[#stack + 1] = child end
                        end
                    end
                end
                if foundPopup then break end
            end
            if foundPopup then
                local editorMsg = rawget(_G, "UIEditorMsg")
                local ugcMsg = type(getInst) == "function" and select(2, pcall(getInst, "UgcMsgHandler")) or nil
                local handler = type(ugcMsg) == "table" and type(ugcMsg.GetUIEditor) == "function"
                    and select(2, pcall(ugcMsg.GetUIEditor, ugcMsg)) or nil
                if type(editorMsg) == "table" and type(editorMsg.UIEDITOR_MSG) == "table"
                    and type(handler) == "table" and type(handler.dispatcher) == "function" then
                    local ok = pcall(function()
                        handler:dispatcher(editorMsg.UIEDITOR_MSG.ui_close_creator_node)
                    end)
                    creatorClosed = ok == true
                    handled = creatorClosed
                end
            end
            if not creatorClosed then
                local groot = ui.groot()
                if groot ~= nil and type(groot.hasAnyPopup) == "function" then
                    local hasOk, hasPopup = pcall(function() return groot:hasAnyPopup() end)
                    if hasOk and hasPopup == true then
                        local hideOk = pcall(function() groot:hidePopup() end)
                        popupHidden = hideOk == true
                        handled = popupHidden or handled
                    end
                end
            end
        end
        return M.make_success({
            action = "back",
            via = "MiniUIManager:OnAccelKey_Escape",
            times = times,
            handled = handled,
            creator_closed = creatorClosed,
            popup_hidden = popupHidden,
        })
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

    if action == "emit" then
        local ev = resolve_event(args.event)
        if ev == nil then
            return M.make_error("emit requires event (name or UIEventType_* id)", "INVALID_PARAMS")
        end
        local res = emit_event(node, ev, args.data)
        if res == nil then
            return M.make_error("dispatchEvent failed for this target", "EXEC_FAILED")
        end
        return M.make_success({ action = "emit", event = ev, returned = res.ret, target = entry })
    end

    if action == "invoke" then
        local method = args.method
        if type(method) ~= "string" or method == "" then
            return M.make_error("invoke requires method", "INVALID_PARAMS")
        end
        local dangerous = {
            remove = true, removefromparent = true, removefromparentandcleanup = true,
            dispose = true, destroy = true, delete = true, clear = true,
            close = true, exit = true, quit = true,
        }
        if dangerous[string.lower(method)] and args.confirm ~= true then
            return M.make_error("invoke on '" .. method .. "' requires confirm=true", "CONFIRM_REQUIRED")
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