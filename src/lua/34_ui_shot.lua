-- 34_ui_shot.lua — ported from ui-agent 14_ui_shot.lua; registered as fgui_* tools by 19_tools_fgui.lua.
-- Dependencies: 00_util (make_success/make_error), 30_ui_ref for M.ui.
-- Exports via M: ui_shot_run

local ui = M.ui
local seq = 0

---@return string
local function stdio_root()
    local interface = rawget(_G, "LuaInterface")
    if interface ~= nil and type(interface.getStdioRoot) == "function" then
        local ok, root = pcall(interface.getStdioRoot, interface)
        if ok and type(root) == "string" then
            return root
        end
    end
    return ""
end

---@param count number
local function pump(count)
    local threadpool = rawget(_G, "threadpool")
    if threadpool == nil or type(threadpool.wait) ~= "function" then
        return
    end
    for _ = 1, count do
        pcall(threadpool.wait, 0.05)
    end
end

---@param node any
---@param width number
---@param height number
---@param label string
---@return any|nil
local function make_box(node, width, height, label)
    local groot = ui.groot()
    local graphClass = rawget(_G, "GGraph")
    if groot == nil or graphClass == nil then
        return nil
    end
    local ok, graph = pcall(function()
        return graphClass:create()
    end)
    if not ok or graph == nil then
        return nil
    end
    local cc = rawget(_G, "cc")
    local lineColor = cc and cc.c4f(1, 0.15, 0.15, 1) or nil
    local fillColor = cc and cc.c4f(0, 0, 0, 0) or nil
    local drawn = pcall(function()
        graph:drawRect(width, height, 2, lineColor, fillColor)
        graph:setPosition(node.rect.x, node.rect.y)
        groot:addChild(graph)
    end)
    if not drawn then
        return nil
    end
    local textClass = rawget(_G, "GTextField")
    if textClass ~= nil and label ~= nil then
        local okText, textField = pcall(function()
            return textClass:create()
        end)
        if okText and textField ~= nil then
            pcall(function()
                textField:setText(label)
                textField:setPosition(node.rect.x + 2, node.rect.y - 14)
                groot:addChild(textField)
            end)
            return { graph = graph, text = textField }
        end
    end
    return { graph = graph }
end

---@param handle table|nil
local function clear_overlay(handle)
    if handle == nil then
        return
    end
    for _, item in ipairs(handle) do
        for _, object in pairs(item) do
            pcall(function()
                object:removeFromParent()
            end)
        end
    end
end

---@param path string
---@return boolean
local function file_exists(path)
    local handle = io.open(path, "rb")
    if handle == nil then
        return false
    end
    handle:close()
    return true
end

--- Wait for the async snapshot writer, yielding to the game loop between polls.
---@param path string
---@param seconds number
---@return boolean
local function wait_file(path, seconds)
    local deadline = os.clock() + seconds
    while os.clock() < deadline do
        if file_exists(path) then
            return true
        end
        pump(1)
    end
    return file_exists(path)
end

--- Rasterise one FGUI node (capture_node path). Kept for element crops only:
--- the renderer ignores ancestor visibility/clipping and applies the UI scale,
--- so it is never used for a full-screen shot.
---@param node any
---@param full string
---@return boolean, string|nil
local function capture_node(node, full)
    local utils = rawget(_G, "ccUtils")
    if utils == nil or type(utils.captureNode) ~= "function" or type(utils.saveRainbowTexture2D) ~= "function" then
        return false, "ccUtils.captureNode unavailable"
    end
    local okDisplay, display = pcall(function()
        return node:displayObject()
    end)
    if not okDisplay or display == nil then
        return false, "target has no displayObject()"
    end
    local done, saveError = false, nil
    local ok, callErr = pcall(utils.captureNode, display, function(texture)
        local saved, err = pcall(utils.saveRainbowTexture2D, texture, full)
        done = saved == true
        saveError = saved and nil or tostring(err)
    end, true)
    if not ok then
        return false, tostring(callErr)
    end
    pump(4)
    return done and file_exists(full) or false, saveError
end

---@param args table
---@return table
function M.ui_shot_run(args)
    args = args or {}
    local scope = args.scope or "ui"
    local node, err
    if scope == "node" then
        node, err = ui.resolve(args.target)
        if node == nil then
            return M.make_error(err or "target not found", "STALE_REF")
        end
    elseif scope ~= "ui" and scope ~= "screen" then
        return M.make_error("scope must be node|ui|screen", "INVALID_PARAMS")
    end

    local root = stdio_root()
    seq = seq + 1
    local relative = string.format("data/http/fgui_%d_%d.png", os.time(), seq)
    local full = root .. relative

    -- ui = the composited frame (what the player sees); screen honours hide_ui.
    local with_ui = true
    if scope == "screen" and args.hide_ui == true then
        with_ui = false
    end

    local overlay = nil
    if args.overlay == true and scope ~= "node" then
        local snapped = M.ui_snapshot.build({ max_nodes = tonumber(args.max_nodes) or 200, max_depth = tonumber(args.max_depth) or 6 })
        if snapped.ok then
            overlay = {}
            for index, entry in ipairs(snapped.nodes) do
                if entry.rect ~= nil and entry.rect.w > 0 then
                    local handle = make_box(entry, entry.rect.w, entry.rect.h, tostring(index))
                    if handle ~= nil then
                        overlay[#overlay + 1] = { handle.graph, handle.text }
                    end
                end
            end
            if #overlay > 0 then
                -- The boxes live in the FGUI layer, so a UI-less frame would not show them.
                with_ui = true
                pump(3)
            end
        end
    end

    local via, captureError = nil, nil
    if scope == "node" then
        local ok, nodeErr = capture_node(node, full)
        via = "capture_node"
        if not ok then
            captureError = nodeErr
        end
    else
        local snapshotMgr = rawget(_G, "Snapshot")
        if snapshotMgr == nil or type(snapshotMgr.doSnapshotWithCompress) ~= "function" then
            captureError = "Snapshot:doSnapshotWithCompress unavailable"
        else
            local width = tonumber(args.width) or 0
            local height = tonumber(args.height) or 0
            if width <= 0 or height <= 0 then
                local size = M.ui.call(M.ui.groot(), "getSize")
                width = size and size.x or 1280
                height = size and size.y or 720
            end
            -- Sixth arg is ``withUI`` (1 = include UI).  The game's own call sites
            -- pass ``hideUI and 0 or 1``; passing `hide_ui and 1 or 0` is what made
            -- hide_ui show the UI.
            local function shoot(include_ui)
                local ok, callErr = pcall(
                    snapshotMgr.doSnapshotWithCompress,
                    snapshotMgr,
                    relative,
                    -1,
                    -1,
                    width,
                    height,
                    include_ui and 1 or 0
                )
                if not ok then
                    return tostring(callErr)
                end
                return nil
            end

            local callError = shoot(with_ui)
            if callError ~= nil then
                captureError = callError
            else
                via = with_ui and "snapshot_with_ui" or "snapshot_no_ui"
                if not wait_file(full, 2.0) then
                    -- Outside a world (login, lobby) the engine frame has nothing to
                    -- render, so a UI-less snapshot writes no file.  Retry with UI.
                    if not with_ui then
                        local secondError = shoot(true)
                        if secondError ~= nil then
                            captureError = secondError
                        elseif wait_file(full, 2.0) then
                            via = "snapshot_with_ui_fallback"
                        end
                    end
                end
            end

            if captureError == nil and not file_exists(full) then
                local ok, nodeErr = capture_node(ui.groot(), full)
                if ok then
                    via = "capture_node_fallback"
                else
                    captureError = nodeErr or "no frame captured"
                end
            end
        end
    end

    clear_overlay(overlay)

    return M.make_success({
        scope = scope,
        path = full,
        relative = relative,
        pending = false,
        captured = file_exists(full),
        via = via,
        with_ui = with_ui,
        overlay = overlay ~= nil,
        error = captureError,
    })
end
