-- 34_ui_shot.lua — ported from ui-agent 14_ui_shot.lua; registered as fgui_* tools by 19_tools_fgui.lua.
-- Dependencies: 00_util (make_success/make_error), 30_ui_ref for M.ui.
-- Exports via M: ui_shot_run

local ui = M.ui
local seq = 0

local PNG_MAGIC = "\137PNG\r\n\026\n"
local PNG_IEND = "IEND\174B`\130"
local SHOT_WAIT_SECONDS = 5
local IMAGE_CHUNK_CHARS = 256 * 1024
local B64_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
local B64_ENC = {}
for index = 1, #B64_CHARS do
    B64_ENC[index - 1] = B64_CHARS:sub(index, index)
end

local function crypto_codec()
    local rainbow = rawget(_G, "Rainbow")
    if rainbow == nil then
        return nil
    end
    local okCrypto, crypto = pcall(function()
        return rainbow.Crypto
    end)
    if not okCrypto or crypto == nil then
        return nil
    end
    local okCodec, codec = pcall(function()
        return crypto.CryptoCodec
    end)
    if not okCodec or codec == nil then
        return nil
    end
    return codec
end

local function native_base64_encode(data)
    local codec = crypto_codec()
    if codec == nil then
        return nil
    end
    local okCall, encodedOk, encoded = pcall(function()
        return codec:EncodeBase64(data, B64_CHARS)
    end)
    if okCall and encodedOk == true and type(encoded) == "string" then
        return encoded
    end
    return nil
end

local function base64_encode(data)
    local native = native_base64_encode(data)
    if native ~= nil then
        return native
    end
    local parts = {}
    local chunk = {}
    local count = 0
    local length = #data
    local index = 1
    while index + 2 <= length do
        local a, b, c = string.byte(data, index, index + 2)
        local value = a * 65536 + b * 256 + c
        count = count + 4
        chunk[count - 3] = B64_ENC[math.floor(value / 262144)]
        chunk[count - 2] = B64_ENC[math.floor(value / 4096) % 64]
        chunk[count - 1] = B64_ENC[math.floor(value / 64) % 64]
        chunk[count] = B64_ENC[value % 64]
        if count >= 1024 then
            parts[#parts + 1] = table.concat(chunk)
            chunk = {}
            count = 0
        end
        index = index + 3
    end
    local remaining = length - index + 1
    if remaining == 1 then
        local a = string.byte(data, index)
        local value = a * 65536
        count = count + 4
        chunk[count - 3] = B64_ENC[math.floor(value / 262144)]
        chunk[count - 2] = B64_ENC[math.floor(value / 4096) % 64]
        chunk[count - 1] = "="
        chunk[count] = "="
    elseif remaining == 2 then
        local a, b = string.byte(data, index, index + 1)
        local value = a * 65536 + b * 256
        count = count + 4
        chunk[count - 3] = B64_ENC[math.floor(value / 262144)]
        chunk[count - 2] = B64_ENC[math.floor(value / 4096) % 64]
        chunk[count - 1] = B64_ENC[math.floor(value / 64) % 64]
        chunk[count] = "="
    end
    if count > 0 then
        parts[#parts + 1] = table.concat(chunk)
    end
    return table.concat(parts)
end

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

---@param pool table|nil
---@param count number
local function pump(pool, count)
    if pool == nil or type(pool.wait) ~= "function" then
        return
    end
    for _ = 1, count do
        pcall(pool.wait, pool, 0.05)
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

---@param full string
---@param relative string
---@return boolean
local function file_exists(full, relative)
    for _, name in ipairs({ "gFunc_isStdioFileExist", "gFunc_isFileExist" }) do
        local native = rawget(_G, name)
        if type(native) == "function" then
            local ok, exists = pcall(native, relative)
            if ok and exists == true then
                return true
            end
        end
    end
    local io_lib = rawget(_G, "io")
    if type(io_lib) == "table" and type(io_lib.open) == "function" then
        local ok, handle = pcall(io_lib.open, full, "rb")
        if ok and handle ~= nil then
            handle:close()
            return true
        end
    end
    return false
end

---@param full string
---@return string|nil
local function read_file(full)
    local io_lib = rawget(_G, "io")
    if type(io_lib) ~= "table" or type(io_lib.open) ~= "function" then
        return nil
    end
    local okOpen, handle = pcall(io_lib.open, full, "rb")
    if not okOpen or handle == nil then
        return nil
    end
    local okRead, data = pcall(function()
        return handle:read("*a")
    end)
    pcall(function()
        handle:close()
    end)
    if okRead and type(data) == "string" then
        return data
    end
    return nil
end

---@param full string
---@return string|nil
local function read_png(full)
    local data = read_file(full)
    if type(data) ~= "string" or #data < #PNG_MAGIC + #PNG_IEND then
        return nil
    end
    if data:sub(1, #PNG_MAGIC) ~= PNG_MAGIC then
        return nil
    end
    if data:sub(-#PNG_IEND) ~= PNG_IEND then
        return nil
    end
    return data
end

---@param full string
---@param relative string
local function remove_file(full, relative)
    local full_delete = rawget(_G, "gFunc_deleteFileByFullPath")
    if type(full_delete) == "function" then
        pcall(full_delete, full)
    end
    local stdio = rawget(_G, "gFunc_deleteStdioFile")
    if type(stdio) == "function" then
        pcall(stdio, relative)
    end
    local os_lib = rawget(_G, "os")
    if type(os_lib) == "table" and type(os_lib.remove) == "function" then
        pcall(os_lib.remove, full)
    end
end

---@param full string
---@param fallback_full string
---@param relative string
---@param fallback_relative string
local function cleanup_capture(full, fallback_full, relative, fallback_relative)
    remove_file(full, relative)
    remove_file(fallback_full, fallback_relative)
end

---@param pool table
---@param primary string
---@param fallback string
---@param seconds number
---@return string|nil
---@return string|nil
local function wait_png(pool, primary, fallback, seconds)
    local start = os.time()
    local polls = 0
    local max_polls = math.max(1, math.floor(seconds * 20))
    while true do
        local data = read_png(primary)
        if data ~= nil then
            return data, primary
        end
        data = read_png(fallback)
        if data ~= nil then
            return data, fallback
        end
        if polls >= max_polls or os.time() - start >= seconds then
            break
        end
        polls = polls + 1
        pump(pool, 1)
    end
    data = read_png(primary)
    if data ~= nil then
        return data, primary
    end
    data = read_png(fallback)
    if data ~= nil then
        return data, fallback
    end
    return nil, nil
end

--- Rasterise one FGUI node (capture_node path). Kept for element crops only:
--- the renderer ignores ancestor visibility/clipping and applies the UI scale,
--- so it is never used for a full-screen shot.
---@param node any
---@param full string
---@param relative string
---@return boolean, string|nil
local function capture_node(node, full, relative)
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
    return done and file_exists(full, relative) or false, saveError
end

local function deliver_image(reply, tag, result, encoded)
    result.pending = false
    result.image_mime = "image/png"
    if #encoded <= IMAGE_CHUNK_CHARS then
        result.image_base64 = encoded
        reply(M.make_success(result))
        return
    end
    local total = math.ceil(#encoded / IMAGE_CHUNK_CHARS)
    if type(MWRCClient) ~= "table"
        or type(MWRCClient.sendRemoteEvent) ~= "function"
        or tag == nil then
        result.image_base64 = encoded
        reply(M.make_success(result))
        return
    end
    for index = 1, total do
        local start = (index - 1) * IMAGE_CHUNK_CHARS + 1
        local finish = math.min(index * IMAGE_CHUNK_CHARS, #encoded)
        local ok, sent = pcall(MWRCClient.sendRemoteEvent, MWRCClient, "miniworld_mcp_image_chunk", {
            tag = tag,
            index = index,
            total = total,
            data = encoded:sub(start, finish),
        })
        if not ok or sent == false then
            result.inline_error = "failed to send image chunk "
                .. index
                .. "/"
                .. total
                .. ": "
                .. tostring(sent)
            reply(M.make_success(result))
            return
        end
    end
    result.image_chunks = total
    reply(M.make_success(result))
end

local function schedule_capture(
    pool,
    capture,
    overlay,
    scope,
    full,
    fallback_full,
    relative,
    fallback_relative,
    state
)
    if pool == nil or type(pool.delay) ~= "function" then
        return false
    end
    local ok = pcall(pool.delay, pool, 0.15, capture)
    if not ok then
        return false
    end
    if overlay ~= nil then
        pcall(pool.delay, pool, 0.8, function()
            clear_overlay(overlay)
        end)
    end
    if scope ~= "node" then
        pcall(pool.delay, pool, 1.8, function()
            if not (state and state.done) and not file_exists(full, relative) then
                capture_node(ui.groot(), fallback_full, fallback_relative)
            end
        end)
    end
    return true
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
        local w, h
        if size then
            local okW, valueW = pcall(function() return size.x or size.width end)
            local okH, valueH = pcall(function() return size.y or size.height end)
            if okW then w = tonumber(valueW) end
            if okH then h = tonumber(valueH) end
        end
        width = w or 1280
        height = h or 720
    end

    --- The engine writes the frame on its own thread a moment later.  Blocking
    --- the request worker here starves that writer (and the MCP keepalive), so the
    --- capture is scheduled on the game loop and the caller polls the path.
    local function capture()
        if scope == "node" then
            capture_node(node, full, relative)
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
    local inline = args.inline ~= false
    local capture_state = { done = false }

    local function result_envelope()
        return {
            scope = scope,
            path = full,
            relative = relative,
            stdio_root = root,
            host_access = false,
            path_note = "path is the game-side capture path; use inline=true so the host receives PNG bytes",
            pending = true,
            via = scope == "node" and "capture_node" or (with_ui and "snapshot_with_ui" or "snapshot_no_ui"),
            with_ui = with_ui,
            overlay = overlay ~= nil,
            width = width,
            height = height,
            fallback_path = fallback_full,
            fallback_relative = fallback_relative,
        }
    end

    if inline and pool ~= nil and type(pool.work) == "function" and type(pool.wait) == "function" then
        if not schedule_capture(
            pool,
            capture,
            overlay,
            scope,
            full,
            fallback_full,
            relative,
            fallback_relative,
            capture_state
        ) then
            capture()
        end
        return {
            __deferred = function(reply, tag)
                local okStart, started, startError = pcall(pool.work, pool, function()
                    local okWork, failure = pcall(function()
                        local data, used_path = wait_png(
                            pool,
                            full,
                            fallback_full,
                            SHOT_WAIT_SECONDS
                        )
                        capture_state.done = true
                        local result = result_envelope()
                        if data ~= nil then
                            cleanup_capture(full, fallback_full, relative, fallback_relative)
                            result.path = used_path or result.path
                            result.relative = used_path == fallback_full and fallback_relative or relative
                            result.bytes = #data
                            result.cleaned = true
                            deliver_image(reply, tag, result, base64_encode(data))
                        else
                            result.inline_error = "capture timed out after "
                                .. SHOT_WAIT_SECONDS
                                .. "s; no complete PNG returned from Lua"
                            result.path = full
                            result.relative = relative
                            reply(M.make_success(result))
                        end
                    end)
                    if not okWork then
                        reply(M.make_error("capture failed: " .. tostring(failure), "EXEC_FAILED"))
                    end
                end)
                if not okStart or started == false then
                    reply(M.make_error(
                        "capture worker failed to start: " .. tostring(startError or started),
                        "EXEC_FAILED"
                    ))
                end
            end,
        }
    end

    if inline then
        if not schedule_capture(
            pool,
            capture,
            overlay,
            scope,
            full,
            fallback_full,
            relative,
            fallback_relative,
            capture_state
        ) then
            capture()
        end
        local data = read_png(full)
        local used_path = full
        local used_relative = relative
        if data == nil then
            data = read_png(fallback_full)
            used_path = fallback_full
            used_relative = fallback_relative
        end
        capture_state.done = true
        local result = result_envelope()
        if data ~= nil then
            cleanup_capture(full, fallback_full, relative, fallback_relative)
            result.pending = false
            result.path = used_path
            result.relative = used_relative
            result.bytes = #data
            result.image_mime = "image/png"
            result.image_base64 = base64_encode(data)
            result.cleaned = true
        else
            result.inline_error = "capture not ready and threadpool.work is unavailable"
        end
        return M.make_success(result)
    end

    if not schedule_capture(
        pool,
        capture,
        overlay,
        scope,
        full,
        fallback_full,
        relative,
        fallback_relative,
        capture_state
    ) then
        capture()
    end
    return M.make_success(result_envelope())
end
