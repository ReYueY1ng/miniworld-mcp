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
    -- GTextField has no create/new in this engine; text is made from
    -- GBasicTextField (every miniui field does it this way) or GLabel.
    local textClass = rawget(_G, "GBasicTextField") or rawget(_G, "GLabel")
    if textClass ~= nil and label ~= nil then
        local okText, textField = pcall(function()
            return textClass:create()
        end)
        if okText and textField ~= nil then
            pcall(function()
                textField:setText(label)
                textField:setFontSize(18)
                if cc ~= nil and type(cc.c4f) == "function" then
                    textField:setColor(cc.c4f(1, 1, 1, 1))
                end
                textField:setPosition(node.rect.x + 2, node.rect.y - 22)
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
    -- The engine writes with native path handling; Lua's io.open on the same
    -- "C:/..." string is sandboxed and misses the file. gFunc_isFileExist is the
    -- game's own check and sees what the writer wrote.
    local native = rawget(_G, "gFunc_isFileExist")
    if type(native) == "function" then
        local ok, exists = pcall(native, path)
        if ok and exists == true then
            return true
        end
    end
    local handle = io.open(path, "rb")
    if handle == nil then
        return false
    end
    handle:close()
    return true
end

--- Wait for the async snapshot writer, yielding to the game loop between polls.
--- Counted in polls, not os.clock(): os.clock() is CPU time and barely moves while
--- threadpool.wait yields, so a clock deadline spins instead of waiting.
---@param path string
---@param polls number
---@return boolean
local function wait_file(path, seconds)
    -- os.time, not os.clock: the engine writes the frame asynchronously a couple
    -- of seconds later, and os.clock only counts CPU time (threadpool.wait yields).
    local start = os.time()
    while os.time() - start < seconds do
        if file_exists(path) then
            return true
        end
        pump(2)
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

    -- ui = the composited frame (what the player sees).  screen honours hide_ui.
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
                -- The boxes live in the FGUI layer; a UI-less frame would not show them.
                with_ui = true
            end
        end
    end

    local width = tonumber(args.width) or 0
    local height = tonumber(args.height) or 0
    if width <= 0 or height <= 0 then
        local size = M.ui.call(ui.groot(), "getSize")
        width = size and size.x or 1280
        height = size and size.y or 720
    end

    --- The engine writes the frame on its own thread a moment later.  Blocking
    --- the request worker here starves that writer (and the MCP keepalive), so the
    --- capture is scheduled on the game loop and the caller polls the path.
    local function capture()
        if scope == "node" then
            capture_node(node, full)
        else
            local snapshotMgr = rawget(_G, "Snapshot")
            if snapshotMgr ~= nil and type(snapshotMgr.doSnapshotWithCompress) == "function" then
                -- Sixth argument is ``withUI`` (1 = include UI); the game's own call
                -- sites pass ``hideUI and 0 or 1``.
                pcall(
                    snapshotMgr.doSnapshotWithCompress,
                    snapshotMgr,
                    relative,
                    -1,
                    -1,
                    width,
                    height,
                    with_ui and 1 or 0
                )
            end
        end
    end

    local fallback_relative = relative:gsub("%.png$", "_ui.png")
    local fallback_full = root .. fallback_relative

    local pool = rawget(_G, "threadpool")
    if pool ~= nil and type(pool.delay) == "function" then
        pcall(pool.delay, pool, 0.15, capture)
        if overlay ~= nil then
            -- The snapshot is rendered asynchronously; clearing the boxes with the
            -- capture call removed them before the frame was drawn.  0.8s is after
            -- the write and short enough not to linger on screen.
            pcall(pool.delay, pool, 0.8, function()
                clear_overlay(overlay)
            end)
        end
        if scope ~= "node" then
            -- Outside a world the engine has no frame at all, so a UI-less
            -- snapshot writes nothing.  Late check on the game loop: rasterise the
            -- FGUI layer instead, under a sibling name the snapshot never touches.
            pcall(pool.delay, pool, 1.8, function()
                if not file_exists(full) then
                    capture_node(ui.groot(), fallback_full)
                end
            end)
        end
    else
        capture()
    end

    return M.make_success({
        scope = scope,
        path = full,
        relative = relative,
        pending = true,
        via = scope == "node" and "capture_node" or (with_ui and "snapshot_with_ui" or "snapshot_no_ui"),
        with_ui = with_ui,
        overlay = overlay ~= nil,
        width = width,
        height = height,
        fallback_path = fallback_full,
        fallback_relative = fallback_relative,
    })
end
