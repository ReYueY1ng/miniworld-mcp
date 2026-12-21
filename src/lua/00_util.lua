-- 00_util.lua — shared utilities (make_success/make_error/SanitizeForJson/DeepCopy/Merge/WalkPrefab/count_nodes/rawLoadstring)
-- Dependencies: none (this is the root module)
-- Exports via M: make_success, make_error, tool_unavailable, safe_require, safe_instance,
--                     DeepNullToNil, SanitizeForJson, DeepCopy, Merge, WalkPrefab, count_nodes,
--                     rawLoadstring, RAW_LOADER_MISSING

---@param result any|nil
---@return table
local function make_success(result)
    if result ~= nil then
        return { success = true, result = result }
    end
    return { success = true }
end

local EMPTY_ARRAY_MARKER = "__mcp_empty_array"

--- Mark an empty list so the JSON bridge keeps it as [] instead of {}.
--- Non-empty arrays already serialize as arrays and are returned unchanged.
---@param values table|nil
---@return table
local function JsonArray(values)
    if type(values) ~= "table" then return values or {} end
    if next(values) == nil then
        return { [EMPTY_ARRAY_MARKER] = true }
    end
    return values
end

--- Classify a resolver/session error string into an MCP error code.
---@param msg string|nil
---@return string
local function error_code_for(msg)
    local text = tostring(msg or "")
    if text:find("Missing", 1, true) or text:find("required", 1, true)
        or text:find("provide", 1, true) then
        return "INVALID_PARAMS"
    end
    if text:find("not found", 1, true) then
        return "NOT_FOUND"
    end
    if text:find("not available", 1, true) or text:find("not logged", 1, true)
        or text:find("No active account", 1, true)
        or text:find("Failed to require", 1, true) then
        return "SESSION_UNAVAILABLE"
    end
    return "EXEC_FAILED"
end

local function classify_error(msg)
    local text = tostring(msg or "")
    if text:find("Missing", 1, true) or text:find("required", 1, true)
        or text:find("provide", 1, true) then
        return "INVALID_PARAMS"
    end
    if text:find("not found", 1, true) then
        return "NOT_FOUND"
    end
    return "EXEC_FAILED"
end

---@param msg string
---@param code? string  one of the closed MCP error codes; defaults to EXEC_FAILED
---@return table
local function make_error(msg, code)
    local message = tostring(msg)
    local explicit = code ~= nil and code ~= ""
    -- Every error gets a code in the structured table; the Python bridge no
    -- longer has to re-derive it from the message prefix.  The prefix remains
    -- only for explicit call sites and older text-only clients.
    local resolved = explicit and tostring(code) or classify_error(message)
    local text = message
    if explicit then
        local prefix = resolved .. ": "
        if message:sub(1, #prefix) ~= prefix then
            text = prefix .. message
        end
    end
    return {
        success = false,
        result = text,
        error = {
            code = resolved,
            message = message,
            outcome = "failed",
            retryable = false,
        },
    }
end

-- 1.61 swaps _G.loadstring for a policy layer that rejects real code, so
-- compiling a script body needs a loader that still compiles.  Candidates, in
-- order: MWRCClient.rawLoadstring (published by MWRCClient), MWRC.loadstring
-- (published by lua_injector), SecurityMgr.native.loadstring (the pre-swap
-- original kept by 1.61 itself), and finally the global loadstring.
--
-- Resolved per call, never cached: MWRCClient publishes rawLoadstring after
-- plugins may already have loaded, so an eager capture would freeze the 1.61
-- policy layer in place and make exec_code fail at runtime.
local RAW_LOADER_MISSING =
    "no raw loader available (tried MWRCClient.rawLoadstring, MWRC.loadstring, "
    .. "SecurityMgr.native.loadstring, _G.loadstring)"

local function pick_raw_loadstring()
    local found = {}
    pcall(function() found[#found + 1] = MWRCClient.rawLoadstring end)
    pcall(function() found[#found + 1] = MWRC.loadstring end)
    pcall(function() found[#found + 1] = SecurityMgr.native.loadstring end)
    pcall(function() found[#found + 1] = loadstring end)
    for index = 1, #found do
        if type(found[index]) == "function" then
            return found[index]
        end
    end
    return nil
end

--- Compile a script body with the first raw loader that exists.
--- Returns (chunk, nil) on success and (nil, errorlog) otherwise; when no
--- candidate exists the errorlog is exactly RAW_LOADER_MISSING.
---@param code string
---@param name? string
---@return function|nil
---@return string|nil
local function rawLoadstring(code, name)
    local loader = pick_raw_loadstring()
    if not loader then
        return nil, RAW_LOADER_MISSING
    end
    return loader(code, name)
end

--- Structured "this game build lacks the module" error, recognised by clients.
---@param msg string
---@return table
local function tool_unavailable(msg)
    return make_error(msg, "TOOL_UNAVAILABLE")
end

-- cjson.null arrives as a userdata sentinel from the JSON bridge. Resolve it once.
local json_null
local json_null_resolved = false

local function get_json_null()
    if not json_null_resolved then
        json_null_resolved = true
        local ok, cjson = pcall(require, "cjson")
        if ok and type(cjson) == "table" and cjson.null ~= nil then
            json_null = cjson.null
        end
    end
    return json_null
end

--- Recursively replace JSON null sentinels with nil, in place.
--- Used on inbound request args so an omitted optional parameter stays omitted.
---@param value any
---@param depth? number
---@param visited? table
---@return any
local function DeepNullToNil(value, depth, visited)
    depth = depth or 0
    if depth > 20 or value == nil then return value end

    local null = get_json_null()
    if null ~= nil and value == null then return nil end
    if type(value) ~= "table" then return value end

    visited = visited or {}
    if visited[value] then return value end
    visited[value] = true

    for k, v in pairs(value) do
        if null ~= nil and v == null then
            value[k] = nil
        elseif type(v) == "table" then
            DeepNullToNil(v, depth + 1, visited)
        end
    end

    visited[value] = nil
    return value
end

--- require() that reports a missing optional module instead of raising.
---@param name string
---@param fallback_error? string
---@return any|nil module
---@return string|nil error
local function safe_require(name, fallback_error)
    local ok, mod = pcall(require, name)
    if ok and mod ~= nil then return mod end
    return nil, fallback_error or ("module not available: " .. tostring(name))
end

--- Resolve an optional engine singleton (UGCGetInst/GetInst) without raising.
---@param name string
---@param fallback_error? string
---@return any|nil instance
---@return string|nil error
local function safe_instance(name, fallback_error)
    local inst
    if type(UGCGetInst) == "function" then
        local ok, value = pcall(UGCGetInst, name)
        if ok then inst = value end
    end
    if inst == nil and type(GetInst) == "function" then
        local ok, value = pcall(GetInst, name)
        if ok then inst = value end
    end
    if inst ~= nil then return inst end
    return nil, fallback_error or ("instance not available: " .. tostring(name))
end

-- Recursively sanitize Lua values for JSON: handles cycles, functions, userdata, SceneData __type__
---@param value any
---@param depth? number
---@param visited? table
---@return any
local function SanitizeForJson(value, depth, visited)
    depth = depth or 0
    if depth > 10 then return "[depth exceeded]" end
    if value == nil then return nil end

    local null = get_json_null()
    if null ~= nil and value == null then return nil end

    local t = type(value)
    if t == "number" or t == "string" or t == "boolean" then
        return value
    end
    if t == "function" or t == "userdata" or t == "thread" then
        return "[" .. t .. "]"
    end
    if t == "table" then
        visited = visited or {}
        if visited[value] then return "[circular]" end
        visited[value] = true

        local result
        local handled = false
        if value.__type__ then
            local ok, v = pcall(function()
                if value.GetBaseTypeValue then return value:GetBaseTypeValue() end
                if value.GetValue then return value:GetValue() end
                return value.value
            end)
            if ok and v ~= nil then
                result = SanitizeForJson(v, depth + 1, visited)
                handled = true
            end
        end

        if not handled then
            result = {}
            for k, v in pairs(value) do
                local key = k
                if type(k) ~= "string" and type(k) ~= "number" then
                    key = tostring(k)
                end
                result[key] = SanitizeForJson(v, depth + 1, visited)
            end
        end

        -- A shared sub-table must be serialized every time it is seen; only the
        -- current recursion path counts as a cycle.
        visited[value] = nil
        return result
    end

    return tostring(value)
end

--- Deep copy a value (unified from DeepCopy and CopyPresetValue).
--- Does not handle circular references (matches original behavior).
---@param value any
---@return any
local function DeepCopy(value)
    if type(value) ~= "table" then return value end
    if copy_table then return copy_table(value) end
    local out = {}
    for k, v in pairs(value) do
        out[DeepCopy(k)] = DeepCopy(v)
    end
    return out
end

---@param dst table
---@param src table
---@return table
local function Merge(dst, src)
    if type(dst) ~= "table" or type(src) ~= "table" then return dst end
    for k, v in pairs(src) do
        if type(v) == "table" and type(dst[k]) == "table" then
            Merge(dst[k], v)
        else
            dst[k] = DeepCopy(v)
        end
    end
    return dst
end

--- Walk a prefab node tree depth-first, calling visitor on each node.
--- visitor(node) returns false to skip the subtree (optional pruning).
---@param root table|nil
---@param visitor fun(node: table): boolean|nil
local function WalkPrefab(root, visitor)
    if not root then return end
    local stack = { root }
    while #stack > 0 do
        local node = table.remove(stack)
        if visitor(node) ~= false and node.children then
            for i = #node.children, 1, -1 do
                stack[#stack + 1] = node.children[i]
            end
        end
    end
end

--- Count nodes in a prefab tree.
---@param node table|nil
---@return number
local function count_nodes(node)
    if not node then return 0 end
    local count = 0
    WalkPrefab(node, function() count = count + 1 end)
    return count
end

M.make_success = make_success
M.JsonArray = JsonArray
M.EMPTY_ARRAY_MARKER = EMPTY_ARRAY_MARKER
M.make_error = make_error
M.error_code_for = error_code_for
M.tool_unavailable = tool_unavailable
M.safe_require = safe_require
M.safe_instance = safe_instance
M.DeepNullToNil = DeepNullToNil
M.SanitizeForJson = SanitizeForJson
M.DeepCopy = DeepCopy
M.Merge = Merge
M.WalkPrefab = WalkPrefab
M.count_nodes = count_nodes
M.rawLoadstring = rawLoadstring
M.RAW_LOADER_MISSING = RAW_LOADER_MISSING
