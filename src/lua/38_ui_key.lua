-- 38_ui_key.lua — in-game key input transports: engine / win_post_message / lua.
-- Dependencies: 00_util (make_success, make_error).
-- Exports via M: ui_key_run
--
-- engine: synthetic Rainbow::InputEvent (0x40 bytes; +0x00 type 4/5, +0x2A SDL
-- InputKeyCode, +0x38 up flag) -> ClientCurGame:OnInputEvent.
-- win_post_message: user32 PostMessageA WM_KEYDOWN/UP with VK codes (Windows/Wine).
-- lua: fires MiniUIEventDispatcher KeyDown/KeyUp Lua listeners and UGCCommon:KeyCodeEvent.

local KEY_NAMES = {
    escape = "SDLK_ESCAPE",
    backspace = "SDLK_BACKSPACE",
    ["return"] = "SDLK_RETURN",
    enter = "SDLK_RETURN",
    tab = "SDLK_TAB",
    delete = "SDLK_DELETE",
    space = "SDLK_SPACE",
    spacebar = "SDLK_SPACE",
    up = "SDLK_UP",
    down = "SDLK_DOWN",
    left = "SDLK_LEFT",
    right = "SDLK_RIGHT",
    home = "SDLK_HOME",
    ["end"] = "SDLK_END",
    prior = "SDLK_PAGEUP",
    pageup = "SDLK_PAGEUP",
    next = "SDLK_PAGEDOWN",
    pagedown = "SDLK_PAGEDOWN",
    period = "SDLK_PERIOD",
    dot = "SDLK_PERIOD",
    ["."] = "SDLK_PERIOD",
    minus = "SDLK_MINUS",
    ["-"] = "SDLK_MINUS",
    comma = "SDLK_COMMA",
    [","] = "SDLK_COMMA",
    slash = "SDLK_SLASH",
    ["/"] = "SDLK_SLASH",
    equal = "SDLK_EQUALS",
    ["="] = "SDLK_EQUALS",
    plus = "SDLK_PLUS",
    ["+"] = "SDLK_PLUS",
    apostrophe = "SDLK_QUOTE",
    backslash = "SDLK_BACKSLASH",
}

local CHAR_NAMES = {
    [" "] = "SDLK_SPACE",
    ["."] = "SDLK_PERIOD",
    [","] = "SDLK_COMMA",
    ["-"] = "SDLK_MINUS",
    ["/"] = "SDLK_SLASH",
    ["="] = "SDLK_EQUALS",
    ["'"] = "SDLK_QUOTE",
    ["\\"] = "SDLK_BACKSLASH",
    [";"] = "SDLK_SEMICOLON",
    ["["] = "SDLK_LEFTBRACKET",
    ["]"] = "SDLK_RIGHTBRACKET",
    ["`"] = "SDLK_BACKQUOTE",
    ["\n"] = "SDLK_RETURN",
    ["\t"] = "SDLK_TAB",
}

local MODIFIER_NAMES = {
    ctrl = "SDLK_LCTRL",
    shift = "SDLK_LSHIFT",
    alt = "SDLK_LALT",
    super = "SDLK_LSUPER",
}

local VK_NAMES = {
    escape = 0x1B,
    backspace = 0x08,
    ["return"] = 0x0D,
    enter = 0x0D,
    tab = 0x09,
    delete = 0x2E,
    space = 0x20,
    spacebar = 0x20,
    up = 0x26,
    down = 0x28,
    left = 0x25,
    right = 0x27,
    home = 0x24,
    ["end"] = 0x23,
    prior = 0x21,
    pageup = 0x21,
    next = 0x22,
    pagedown = 0x22,
    period = 0xBE,
    dot = 0xBE,
    ["."] = 0xBE,
    minus = 0xBD,
    ["-"] = 0xBD,
    comma = 0xBC,
    [","] = 0xBC,
    slash = 0xBF,
    ["/"] = 0xBF,
    equal = 0xBB,
    ["="] = 0xBB,
    plus = 0xBB,
    ["+"] = 0xBB,
    apostrophe = 0xDE,
    backslash = 0xDC,
}

local VK_CHAR_NAMES = {
    [" "] = 0x20,
    ["."] = 0xBE,
    [","] = 0xBC,
    ["-"] = 0xBD,
    ["+"] = 0xBB,
    ["_"] = 0xBD,
    ["/"] = 0xBF,
    ["="] = 0xBB,
    ["'"] = 0xDE,
    ["\\"] = 0xDC,
    [";"] = 0xBA,
    ["["] = 0xDB,
    ["]"] = 0xDD,
    ["`"] = 0xC0,
    ["\n"] = 0x0D,
    ["\t"] = 0x09,
}

local VK_CHAR_SHIFT = { ["+"] = true, ["_"] = true }

local VK_MODIFIER_CODES = {
    ctrl = 0xA2,
    shift = 0xA0,
    alt = 0xA4,
    super = 0x5B,
}

local EXTENDED_VK = {
    [0x21] = true,
    [0x22] = true,
    [0x23] = true,
    [0x24] = true,
    [0x25] = true,
    [0x26] = true,
    [0x27] = true,
    [0x28] = true,
    [0x2D] = true,
    [0x2E] = true,
    [0x5B] = true,
    [0x5C] = true,
    [0x5D] = true,
    [0x90] = true,
    [0xA3] = true,
    [0xA5] = true,
}

local ffi_lib = nil
local ffi_checked = false
local win32_state = nil
local win32_checked = false

local function get_ffi()
    if ffi_checked then
        return ffi_lib
    end
    ffi_checked = true
    local lib = rawget(_G, "ffi")
    if type(lib) ~= "table" then
        local ok, mod = pcall(require, "ffi")
        if ok and type(mod) == "table" then
            lib = mod
        end
    end
    if type(lib) == "table" then
        ffi_lib = lib
    end
    return ffi_lib
end

local function keycode(sdl_name)
    local codes = rawget(_G, "InputKeyCode")
    if type(codes) ~= "table" then
        return nil
    end
    local value = codes[sdl_name]
    if type(value) ~= "number" then
        return nil
    end
    return value
end

local function parse_spec(spec)
    if type(spec) ~= "string" or spec == "" then
        return nil, "empty key name"
    end
    local parts = {}
    for part in string.gmatch(spec, "[^+]+") do
        parts[#parts + 1] = part
    end
    if #parts == 0 then
        return nil, "empty key name"
    end
    local mods = {}
    for index = 1, #parts - 1 do
        local low = string.lower(parts[index])
        if MODIFIER_NAMES[low] == nil then
            return nil, "unknown modifier: " .. parts[index]
        end
        mods[#mods + 1] = low
    end
    return { mods = mods, base = parts[#parts] }, nil
end

local function sdl_modifier(name)
    local code = keycode(MODIFIER_NAMES[name])
    if code == nil then
        return nil, "InputKeyCode missing for modifier " .. name
    end
    return code, nil
end

local function sdl_token(token)
    local low = string.lower(token)
    if KEY_NAMES[low] ~= nil then
        local code = keycode(KEY_NAMES[low])
        if code == nil then
            return nil, nil, "InputKeyCode missing: " .. KEY_NAMES[low]
        end
        return code, nil, nil
    end
    if #token == 1 then
        if token >= "0" and token <= "9" then
            local code = keycode("SDLK_" .. token)
            if code == nil then
                return nil, nil, "InputKeyCode missing: SDLK_" .. token
            end
            return code, nil, nil
        end
        if token >= "a" and token <= "z" then
            local code = keycode("SDLK_" .. token)
            if code == nil then
                return nil, nil, "InputKeyCode missing: SDLK_" .. token
            end
            return code, nil, nil
        end
        if token >= "A" and token <= "Z" then
            local code = keycode("SDLK_" .. string.lower(token))
            if code == nil then
                return nil, nil, "InputKeyCode missing: SDLK_" .. string.lower(token)
            end
            return code, { "shift" }, nil
        end
    end
    local fnum = string.match(token, "^[Ff](%d+)$")
    if fnum ~= nil then
        local name = "SDLK_F" .. fnum
        local code = keycode(name)
        if code == nil then
            return nil, nil, "InputKeyCode missing: " .. name
        end
        return code, nil, nil
    end
    return nil, nil, "unknown key: " .. token
end

local function resolve_sdl_spec(spec)
    local parsed, perr = parse_spec(spec)
    if parsed == nil then
        return nil, nil, perr
    end
    local mods = {}
    for _, name in ipairs(parsed.mods) do
        local code, err = sdl_modifier(name)
        if code == nil then
            return nil, nil, err
        end
        mods[#mods + 1] = code
    end
    local code, implicit, err = sdl_token(parsed.base)
    if code == nil then
        return nil, nil, err
    end
    for _, name in ipairs(implicit or {}) do
        local mcode, merr = sdl_modifier(name)
        if mcode == nil then
            return nil, nil, merr
        end
        mods[#mods + 1] = mcode
    end
    return code, mods, nil
end

local function resolve_sdl_char(ch)
    if CHAR_NAMES[ch] ~= nil then
        local code = keycode(CHAR_NAMES[ch])
        if code == nil then
            return nil, nil, "InputKeyCode missing: " .. CHAR_NAMES[ch]
        end
        return code, nil, nil
    end
    local token = nil
    if ch >= "0" and ch <= "9" then
        token = ch
    elseif ch >= "a" and ch <= "z" then
        token = ch
    elseif ch >= "A" and ch <= "Z" then
        token = string.lower(ch)
    else
        return nil, nil, "cannot type character " .. string.format("%q", ch)
    end
    local code = keycode("SDLK_" .. token)
    if code == nil then
        return nil, nil, "InputKeyCode missing: SDLK_" .. token
    end
    if ch >= "A" and ch <= "Z" then
        local shift, err = sdl_modifier("shift")
        if shift == nil then
            return nil, nil, err
        end
        return code, { shift }, nil
    end
    return code, nil, nil
end

local function vk_token(token)
    local low = string.lower(token)
    if low == "plus" or low == "+" then
        return 0xBB, { "shift" }, nil
    end
    if VK_NAMES[low] ~= nil then
        return VK_NAMES[low], nil, nil
    end
    if #token == 1 then
        if token >= "0" and token <= "9" then
            return 0x30 + (string.byte(token) - string.byte("0")), nil, nil
        end
        if token >= "a" and token <= "z" then
            return 0x41 + (string.byte(token) - string.byte("a")), nil, nil
        end
        if token >= "A" and token <= "Z" then
            return 0x41 + (string.byte(token) - string.byte("A")), { "shift" }, nil
        end
    end
    local fnum = string.match(token, "^[Ff](%d+)$")
    if fnum ~= nil then
        local n = tonumber(fnum)
        if n ~= nil and n >= 1 and n <= 24 then
            return 111 + n, nil, nil
        end
    end
    return nil, nil, "unknown key: " .. token
end

local function resolve_vk_spec(spec)
    local parsed, perr = parse_spec(spec)
    if parsed == nil then
        return nil, nil, perr
    end
    local mods = {}
    for _, name in ipairs(parsed.mods) do
        mods[#mods + 1] = VK_MODIFIER_CODES[name]
    end
    local code, implicit, err = vk_token(parsed.base)
    if code == nil then
        return nil, nil, err
    end
    for _, name in ipairs(implicit or {}) do
        mods[#mods + 1] = VK_MODIFIER_CODES[name]
    end
    return code, mods, nil
end

local function resolve_vk_char(ch)
    local code = VK_CHAR_NAMES[ch]
    if code ~= nil then
        if VK_CHAR_SHIFT[ch] then
            return code, { VK_MODIFIER_CODES.shift }, nil
        end
        return code, nil, nil
    end
    if ch >= "0" and ch <= "9" then
        return 0x30 + (string.byte(ch) - string.byte("0")), nil, nil
    end
    if ch >= "a" and ch <= "z" then
        return 0x41 + (string.byte(ch) - string.byte("a")), nil, nil
    end
    if ch >= "A" and ch <= "Z" then
        return 0x41 + (string.byte(ch) - string.byte("A")), { VK_MODIFIER_CODES.shift }, nil
    end
    return nil, nil, "win_post_message text supports ASCII keys only: " .. string.format("%q", ch)
end

local function tap_codes(emit, code, mods)
    for _, mod_code in ipairs(mods or {}) do
        local ok, err = emit(mod_code, 4)
        if not ok then
            return false, err
        end
    end
    local ok, err = emit(code, 4)
    if ok then
        ok, err = emit(code, 5)
    end
    for index = #(mods or {}), 1, -1 do
        local mok, merr = emit(mods[index], 5)
        if ok and not mok then
            ok, err = false, merr
        end
    end
    return ok, err
end

local function run_sequence(specs, text, resolve_spec, resolve_char, emitter)
    local sent = {}
    for _, spec in ipairs(specs) do
        local code, mods, err = resolve_spec(spec)
        if code == nil then
            return nil, "INVALID_PARAMS", err or ("unknown key: " .. tostring(spec))
        end
        local ok, emit_err = tap_codes(emitter, code, mods)
        if not ok then
            return nil, "EXEC_FAILED", tostring(emit_err)
        end
        sent[#sent + 1] = spec
    end
    if text ~= nil and text ~= "" then
        for index = 1, #text do
            local ch = string.sub(text, index, index)
            local code, mods, err = resolve_char(ch)
            if code == nil then
                return nil, "TOOL_UNAVAILABLE", err or ("cannot type character " .. string.format("%q", ch))
            end
            local ok, emit_err = tap_codes(emitter, code, mods)
            if not ok then
                return nil, "EXEC_FAILED", tostring(emit_err)
            end
        end
    end
    return sent, nil, nil
end

local function input_candidates()
    local list, seen = {}, {}
    local function push(obj)
        if obj == nil then
            return
        end
        local key = tostring(obj)
        if seen[key] then
            return
        end
        seen[key] = true
        list[#list + 1] = obj
    end
    local game = rawget(_G, "ClientCurGame")
    if game ~= nil then
        local ok, cast = pcall(function()
            return tolua.cast(game, "SurviveGame")
        end)
        if ok and cast ~= nil then
            push(cast)
        end
        push(game)
    end
    local mgr = rawget(_G, "ClientGameMgr")
    if mgr ~= nil and type(mgr.getCurGame) == "function" then
        local ok, cur = pcall(mgr.getCurGame, mgr)
        if ok and cur ~= nil then
            local okCast, cast = pcall(function()
                return tolua.cast(cur, "SurviveGame")
            end)
            if okCast and cast ~= nil then
                push(cast)
            end
            push(cur)
        end
    end
    return list
end

local function make_engine_event(ffi, kind, code)
    local buf = ffi.new("uint64_t[8]")
    local bytes = ffi.cast("uint8_t*", buf)
    ffi.cast("uint64_t*", bytes)[0] = kind
    ffi.cast("uint16_t*", bytes + 0x2a)[0] = code
    bytes[0x38] = (kind == 5) and 1 or 0
    local okProxy, proxy = pcall(newproxy)
    if not okProxy or proxy == nil then
        return nil, buf, "newproxy() unavailable"
    end
    local okCast, ud = pcall(tolua.cast, proxy, "Rainbow::InputEvent")
    if not okCast or ud == nil then
        return nil, buf, "tolua.cast(Rainbow::InputEvent) unavailable"
    end
    local addr
    local okPtr, value = pcall(function()
        return ffi.cast("uintptr_t", ud)
    end)
    if okPtr and value ~= nil and tonumber(value) ~= 0 then
        addr = value
    else
        local hex = string.match(tostring(ud), "0x(%x+)")
        if hex ~= nil then
            addr = ffi.cast("uintptr_t", tonumber(hex, 16))
        end
    end
    if addr == nil then
        return nil, buf, "cannot address InputEvent userdata"
    end
    ffi.cast("void**", addr)[0] = ffi.cast("void*", bytes)
    return ud, buf, nil
end

local function dispatch_engine(candidates, ffi, code, kind)
    local ud, _buf, err = make_engine_event(ffi, kind, code)
    if ud == nil then
        return false, err
    end
    local last_error
    for _, target in ipairs(candidates) do
        local ok, result = pcall(function()
            return target:OnInputEvent(ud)
        end)
        if ok then
            return true, nil
        end
        last_error = tostring(result)
    end
    return false, last_error or "no OnInputEvent target accepted the event"
end

local function run_engine(specs, text)
    local ffi = get_ffi()
    if ffi == nil then
        return M.make_error("ffi unavailable in this Lua VM", "TOOL_UNAVAILABLE")
    end
    if type(newproxy) ~= "function" or type(tolua) ~= "table" or type(tolua.cast) ~= "function" then
        return M.make_error("newproxy/tolua.cast unavailable for Rainbow::InputEvent", "TOOL_UNAVAILABLE")
    end
    if type(rawget(_G, "InputKeyCode")) ~= "table" then
        return M.make_error("InputKeyCode table unavailable", "TOOL_UNAVAILABLE")
    end
    local candidates = input_candidates()
    if #candidates == 0 then
        return M.make_error("ClientCurGame:OnInputEvent unavailable", "TOOL_UNAVAILABLE")
    end
    local emitter = function(code, kind)
        return dispatch_engine(candidates, ffi, code, kind)
    end
    local sent, err_code, err_msg = run_sequence(specs, text, resolve_sdl_spec, resolve_sdl_char, emitter)
    if sent == nil then
        return M.make_error("engine: " .. tostring(err_msg), err_code)
    end
    local result = {
        action = "key",
        via = "engine",
        keys = sent,
        target = "ClientCurGame:OnInputEvent",
    }
    if text ~= nil then
        result.text = text
    end
    return M.make_success(result)
end

local function get_inst(name)
    local get = rawget(_G, "GetInst")
    if type(get) ~= "function" then
        return nil
    end
    local ok, inst = pcall(get, name)
    if ok then
        return inst
    end
    return nil
end

local function get_groot()
    local groot = rawget(_G, "GRoot")
    if groot == nil then
        return nil
    end
    local ok, inst = pcall(function()
        return groot:getInstance()
    end)
    if ok then
        return inst
    end
    return nil
end

local function make_lua_context(event_type, code, root)
    local ctx = { __prevented = false, __stopped = false }
    ctx.getType = function()
        return event_type
    end
    ctx.getDataValue = function()
        return code
    end
    ctx.getData = function()
        return nil
    end
    ctx.getSender = function()
        return root
    end
    ctx.getTarget = function()
        return root
    end
    ctx.getInput = function()
        return nil
    end
    ctx.preventDefault = function()
        ctx.__prevented = true
    end
    ctx.stopPropagation = function()
        ctx.__stopped = true
    end
    ctx.captureTouch = function() end
    return ctx
end

local function make_lua_emitter()
    local dispatcher = get_inst("MiniUIEventDispatcher")
    local root = get_groot()
    local ugc = get_inst("UGCCommon")
    local keydown_type = rawget(_G, "UIEventType_KeyDown") or 30
    local keyup_type = rawget(_G, "UIEventType_KeyUp") or 31
    local dispatcher_ready = dispatcher ~= nil and root ~= nil and type(dispatcher.response) == "function"
    local ugc_ok = ugc ~= nil and type(ugc.KeyCodeEvent) == "function"
    if not dispatcher_ready and not ugc_ok then
        return nil, nil, "MiniUIEventDispatcher/GRoot and UGCCommon are unavailable"
    end
    local summary = { events = 0, listeners = 0, prevented = 0, stopped = 0 }

    local function emit(code, kind)
        local event_type = (kind == 4) and keydown_type or keyup_type
        local is_down = kind == 4
        summary.events = summary.events + 1
        local ugc_listener_key = nil
        if ugc_ok and is_down then
            ugc_listener_key = ugc.keyDownListener
        elseif ugc_ok then
            ugc_listener_key = ugc.keyUpListener
        end
        local ugc_covered = false
        local stopped_early = false
        if dispatcher_ready then
            local keys = {}
            local key2Type = dispatcher.key2Type
            if type(key2Type) == "table" then
                for key, evt in pairs(key2Type) do
                    if evt == event_type then
                        keys[#keys + 1] = key
                        if ugc_listener_key ~= nil and key == ugc_listener_key then
                            ugc_covered = true
                        end
                    end
                end
            end
            table.sort(keys, function(a, b)
                return (tonumber(a) or 0) < (tonumber(b) or 0)
            end)
            for _, key in ipairs(keys) do
                local has_cb = true
                if type(dispatcher.checkCallback) == "function" then
                    has_cb = dispatcher:checkCallback(key)
                end
                if has_cb then
                    local ctx = make_lua_context(event_type, code, root)
                    local ok = pcall(function()
                        dispatcher:response(root, key, ctx)
                    end)
                    if ok then
                        summary.listeners = summary.listeners + 1
                        if ctx.__prevented then
                            summary.prevented = summary.prevented + 1
                        end
                        if ctx.__stopped then
                            summary.stopped = summary.stopped + 1
                            stopped_early = true
                            break
                        end
                    end
                end
            end
        end
        if ugc_ok and not stopped_early and not ugc_covered then
            local ok = pcall(ugc.KeyCodeEvent, ugc, code, is_down)
            if ok then
                summary.listeners = summary.listeners + 1
            end
        end
        return true, nil
    end

    return emit, summary, nil
end

local function run_lua(specs, text)
    if type(rawget(_G, "InputKeyCode")) ~= "table" then
        return M.make_error("InputKeyCode table unavailable", "TOOL_UNAVAILABLE")
    end
    local emitter, summary, err = make_lua_emitter()
    if emitter == nil then
        return M.make_error(tostring(err), "TOOL_UNAVAILABLE")
    end
    local sent, err_code, err_msg = run_sequence(specs, text, resolve_sdl_spec, resolve_sdl_char, emitter)
    if sent == nil then
        return M.make_error("lua: " .. tostring(err_msg), err_code)
    end
    local result = {
        action = "key",
        via = "lua",
        keys = sent,
        events = summary.events,
        listeners = summary.listeners,
    }
    if text ~= nil then
        result.text = text
    end
    return M.make_success(result)
end

local function get_win32(ffi)
    if win32_checked then
        return win32_state
    end
    win32_checked = true
    local ok, err = pcall(ffi.cdef, [[
        int EnumWindows(int (*cb)(void*, void*), void* lparam);
        unsigned int GetWindowThreadProcessId(void* hwnd, unsigned int* pid);
        unsigned int GetCurrentProcessId(void);
        int IsWindowVisible(void* hwnd);
        void* GetForegroundWindow(void);
        void* GetActiveWindow(void);
        void* FindWindowA(const char* cls, const char* title);
        int PostMessageA(void* hwnd, unsigned int msg, unsigned long long wparam, long long lparam);
        unsigned int MapVirtualKeyA(unsigned int vk, unsigned int mapType);
        unsigned int GetLastError(void);
    ]])
    if not ok then
        win32_state = { error = "win_post_message cdef failed: " .. tostring(err) }
        return win32_state
    end
    local okU, u32 = pcall(ffi.load, "user32.dll")
    if not okU then
        win32_state = {
            error = "win_post_message requires Windows or Wine (user32.dll unavailable): " .. tostring(u32),
        }
        return win32_state
    end
    local okK, k32 = pcall(ffi.load, "kernel32.dll")
    if not okK then
        win32_state = {
            error = "win_post_message requires Windows or Wine (kernel32.dll unavailable): " .. tostring(k32),
        }
        return win32_state
    end
    win32_state = { u32 = u32, k32 = k32 }
    return win32_state
end

local function pointer_nonnull(ffi, ptr)
    if ptr == nil then
        return false
    end
    local ok, value = pcall(function()
        return tonumber(ffi.cast("uintptr_t", ptr))
    end)
    return ok and value ~= nil and value ~= 0
end

local function find_game_window(state, ffi)
    local u32, k32 = state.u32, state.k32
    local pid = k32.GetCurrentProcessId()
    local out = ffi.new("void*[1]")
    local callback = ffi.cast("int (*)(void*, void*)", function(hwnd, _lparam)
        local p = ffi.new("unsigned int[1]")
        u32.GetWindowThreadProcessId(hwnd, p)
        if p[0] == pid and u32.IsWindowVisible(hwnd) ~= 0 then
            out[0] = hwnd
            return 0
        end
        return 1
    end)
    u32.EnumWindows(callback, nil)
    if pointer_nonnull(ffi, out[0]) then
        return out[0]
    end
    local hwnd = u32.GetForegroundWindow()
    if pointer_nonnull(ffi, hwnd) then
        local p = ffi.new("unsigned int[1]")
        u32.GetWindowThreadProcessId(hwnd, p)
        if p[0] == pid then
            return hwnd
        end
    end
    hwnd = u32.GetActiveWindow()
    if pointer_nonnull(ffi, hwnd) then
        local p = ffi.new("unsigned int[1]")
        u32.GetWindowThreadProcessId(hwnd, p)
        if p[0] == pid then
            return hwnd
        end
    end
    hwnd = u32.FindWindowA("noace.exe", nil)
    if pointer_nonnull(ffi, hwnd) then
        return hwnd
    end
    return nil
end

local function run_win_post_message(specs, text)
    local ffi = get_ffi()
    if ffi == nil then
        return M.make_error("ffi unavailable in this Lua VM", "TOOL_UNAVAILABLE")
    end
    local state = get_win32(ffi)
    if state.error ~= nil then
        return M.make_error(state.error, "TOOL_UNAVAILABLE")
    end
    local hwnd = find_game_window(state, ffi)
    if hwnd == nil then
        return M.make_error("no visible game window found in the current process", "NOT_FOUND")
    end
    local emitter = function(code, kind)
        local msg = (kind == 4) and 0x100 or 0x101
        local scan = state.u32.MapVirtualKeyA(code, 0)
        local lp = 1 + scan * 0x10000
        if EXTENDED_VK[code] then
            lp = lp + 0x01000000
        end
        if kind == 5 then
            lp = lp + 0x40000000 + 0x80000000
        end
        local ok = state.u32.PostMessageA(hwnd, msg, code, lp)
        if ok == 0 then
            local last = state.k32.GetLastError()
            return false, "PostMessageA failed for vk=" .. tostring(code) .. " (err=" .. tostring(last) .. ")"
        end
        return true, nil
    end
    local sent, err_code, err_msg = run_sequence(specs, text, resolve_vk_spec, resolve_vk_char, emitter)
    if sent == nil then
        return M.make_error("win_post_message: " .. tostring(err_msg), err_code)
    end
    local hwnd_num = tonumber(ffi.cast("uintptr_t", hwnd)) or 0
    local result = {
        action = "key",
        via = "win_post_message",
        window = string.format("0x%x", hwnd_num),
        keys = sent,
    }
    if text ~= nil then
        result.text = text
    end
    return M.make_success(result)
end

local function parse_args(args)
    local specs = {}
    if args.key ~= nil then
        if type(args.key) ~= "string" then
            return nil, nil, "key must be a string"
        end
        specs[#specs + 1] = args.key
    end
    if args.keys ~= nil then
        if type(args.keys) ~= "table" then
            return nil, nil, "keys must be a list of strings"
        end
        for _, item in ipairs(args.keys) do
            if type(item) ~= "string" then
                return nil, nil, "keys must be strings"
            end
            specs[#specs + 1] = item
        end
    end
    local text = args.text
    if text ~= nil and type(text) ~= "string" then
        return nil, nil, "text must be a string"
    end
    if #specs == 0 and (text == nil or text == "") then
        return nil, nil, "pass key, keys or text"
    end
    if #specs > 64 then
        return nil, nil, "too many keys"
    end
    if text ~= nil and #text > 128 then
        return nil, nil, "text too long"
    end
    return specs, text, nil
end

---@param args table
---@return table
function M.ui_key_run(args)
    args = args or {}
    local via = string.lower(tostring(args.via or "engine"))
    if via ~= "engine" and via ~= "win_post_message" and via ~= "lua" then
        return M.make_error("via must be engine|win_post_message|lua", "INVALID_PARAMS")
    end
    local specs, text, perr = parse_args(args)
    if specs == nil then
        return M.make_error(perr or "invalid key arguments", "INVALID_PARAMS")
    end
    if via == "engine" then
        return run_engine(specs, text)
    end
    if via == "win_post_message" then
        return run_win_post_message(specs, text)
    end
    return run_lua(specs, text)
end
