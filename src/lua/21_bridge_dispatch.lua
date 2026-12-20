-- 21_bridge_dispatch.lua — dispatch bridged official tools from the generated contract
-- Dependencies: 00_util (DeepNullToNil, make_error, make_success, tool_unavailable),
--               01_registry (MiniWorldMCP), 02_session (ensure_session),
--               21_tool_contract (M.tool_contract)
--
-- The generated table is data only; this file is the hand-written half.  It
-- registers exactly the entries with surface == "bridged", keeps any native
-- handler that already owns the name, validates caller arguments against the
-- official inputSchema and calls the official module as def.run(args).
--
-- Exports via M: bridge, bridge_dispatch, bridge_resolve

local MiniWorldMCP = M.MiniWorldMCP
local make_success = M.make_success
local make_error = M.make_error
local tool_unavailable = M.tool_unavailable
local DeepNullToNil = M.DeepNullToNil

local contract = M.tool_contract or { tools = {} }
local tools = contract.tools or {}

-- SkillTools owns a Skill session that is separate from the prefab session.
local SKILL_MODULES = {
    ["luascript.ugc.mcp.tools.SkillTools"] = true,
}

-- These official modules locate the prefab library themselves, so the plugin
-- session must be ready before their def.run is called.  Modules with their
-- own session models (SkillTools, AITreeTools, UINodeTools, SessionTools,
-- VarTools) are deliberately not gated here.
local SESSION_MODULES = {
    ["luascript.ugc.mcp.tools.NodeTools"] = true,
    ["luascript.ugc.mcp.tools.PrefabTools"] = true,
    ["luascript.ugc.mcp.tools.PrefabTemplateTools"] = true,
    ["luascript.ugc.mcp.tools.PrefabPresetTools"] = true,
    ["luascript.ugc.mcp.tools.PrefabCapabilityTools"] = true,
    ["luascript.ugc.mcp.tools.ThumbnailTools"] = true,
}

local SKILL_CONFIG_BRIDGE = "luascript.ugc.mcp.tools.SkillConfigBridge"

-- Upstream code -> MCP code.  Codes outside this table fall through to
-- revision/session heuristics and finally UPSTREAM_ERROR.
local RPC_CODE_MAP = {
    INVALID_PARAMS = "INVALID_PARAMS",
    ["-32602"] = "INVALID_PARAMS",
    SKILL_SESSION_UNAVAILABLE = "SESSION_UNAVAILABLE",
    AI_SESSION_UNAVAILABLE = "SESSION_UNAVAILABLE",
}

local Bridge = {
    contract = tools,
    registered = {},
    shadowed = {},
    unavailable = {},
    aliases = {},
    folded_aliases = {},
    folded_missing = {},
}
MiniWorldMCP.bridge = Bridge
M.bridge = Bridge

local function contains(text, needle)
    return text ~= nil and string.find(text, needle, 1, true) ~= nil
end

local function rpc_error_result(err)
    if type(err) ~= "table" then
        err = { code = "UNKNOWN", message = tostring(err) }
    end

    local code = err.code
    local data = type(err.data) == "table" and err.data or nil
    local business_code = data ~= nil and data.code or nil
    if type(business_code) ~= "string" and type(business_code) ~= "number" then
        business_code = nil
    end

    local message = err.message
    if message == nil or message == "" then
        message = code ~= nil and tostring(code) or "tool call failed"
    else
        message = tostring(message)
    end

    -- Official modules use the JSON-RPC code for the transport error and put
    -- the business code (revision/session/validation) in ``data.code``.
    local raw_code = code == nil and "" or tostring(code)
    local business_text = business_code == nil and "" or tostring(business_code)
    local mapped = RPC_CODE_MAP[raw_code] or RPC_CODE_MAP[business_text]
    if mapped ~= nil then
        return make_error(message, mapped)
    end

    local upper_code = string.upper(raw_code)
    local upper_business = string.upper(business_text)
    local lower_message = string.lower(message)
    local revision = contains(upper_code, "REVISION")
        or contains(upper_business, "REVISION")
        or contains(lower_message, "revision")
    if revision then
        return make_error(message, "REVISION_MISMATCH")
    end
    local session_missing = contains(upper_code, "SESSION_UNAVAILABLE")
        or contains(upper_business, "SESSION_UNAVAILABLE")
        or contains(lower_message, "skill session")
        or contains(lower_message, "session is not initialized")
    if session_missing then
        return make_error(message, "SESSION_UNAVAILABLE")
    end

    local out = make_error(message, "UPSTREAM_ERROR")
    out.error.upstream_code = business_code ~= nil and business_code or code
    out.error.upstream_message = message
    return out
end

local function validate_args(entry, args)
    local schema = entry.inputSchema
    if type(schema) ~= "table" then
        return true
    end

    local properties = schema.properties
    if type(properties) == "table" then
        for key in pairs(args) do
            if properties[key] == nil then
                return false, "unknown parameter: " .. tostring(key)
            end
        end
    end

    local required = schema.required
    if type(required) == "table" then
        for _, key in ipairs(required) do
            if args[key] == nil then
                return false, tostring(key) .. " required"
            end
        end
    end
    return true
end

local function inject_owid(entry, args)
    if SKILL_MODULES[entry.module] then
        -- The Skill session owns the authoritative owid; injecting a second
        -- one here would make official session matching fail.
        return args
    end

    local schema = entry.inputSchema
    local properties = type(schema) == "table" and schema.properties or nil
    if type(properties) ~= "table" or properties.owid == nil or args.owid ~= nil then
        return args
    end

    local required = schema.required
    if type(required) == "table" then
        for _, key in ipairs(required) do
            if key == "owid" then
                return args
            end
        end
    end

    if type(M.get_current_owid) ~= "function" then
        return args
    end
    local ok, current = pcall(M.get_current_owid)
    if not ok or type(current) ~= "number" or current == 0 then
        return args
    end

    local injected = {}
    for key, value in pairs(args) do
        injected[key] = value
    end
    injected.owid = current
    return injected
end

local function ensure_prefab_session()
    if type(M.ensure_session) ~= "function" then
        return true
    end
    local called, ready, err = pcall(M.ensure_session)
    if not called then
        return false, tostring(ready)
    end
    if ready then
        return true
    end
    return false, err or "session unavailable"
end

local function skill_session_ready()
    local ok, bridge = pcall(require, SKILL_CONFIG_BRIDGE)
    if not ok or type(bridge) ~= "table" or type(bridge.GetStatus) ~= "function" then
        return false, "Skill session is not initialized"
    end
    local status_ok, status = pcall(bridge.GetStatus)
    if not status_ok or type(status) ~= "table" or status.ok ~= true then
        return false, "Skill session is not initialized"
    end
    return true
end

local function first_line(text)
    local value = tostring(text)
    return value:match("^[^\n]*") or value
end

local function load_tool(entry, name)
    local ok, module = pcall(require, entry.module)
    if not ok then
        local detail = tostring(module)
        Bridge.unavailable[name] = detail
        return nil, "module " .. entry.module .. " unavailable: " .. first_line(detail)
    end
    if type(module) ~= "table" then
        local reason = "module " .. entry.module .. " returned no table"
        Bridge.unavailable[name] = reason
        return nil, reason
    end

    local def = module[entry.symbol]
    if type(def) ~= "table" or type(def.run) ~= "function" then
        local reason = "tool " .. entry.symbol .. " is not implemented by " .. entry.module
        Bridge.unavailable[name] = reason
        return nil, reason
    end

    Bridge.unavailable[name] = nil
    return def
end

-- Native tools delegate one parameter they do not implement themselves
-- (create_script_component.attach_to_world, create_ui_project.template) to the
-- official module. The module is resolved at call time so a build without it
-- answers TOOL_UNAVAILABLE instead of failing registration.
local function official_tool(module_name, symbol, args)
    local ok, module = pcall(require, module_name)

    if not ok or type(module) ~= "table" then
        return tool_unavailable(
            "official module " .. module_name .. " unavailable: " .. first_line(tostring(module))
        )
    end

    local def = module[symbol]

    if type(def) ~= "table" or type(def.run) ~= "function" then
        return tool_unavailable(
            "official tool " .. tostring(symbol) .. " is not implemented by " .. module_name
        )
    end

    local ran, result = pcall(def.run, args or {})

    if not ran then
        return make_error("tool error: " .. tostring(result), "EXEC_FAILED")
    end

    if type(result) == "table" and result.__rpc_error ~= nil then
        return rpc_error_result(result.__rpc_error)
    end

    return make_success(result)
end

local function validate_ui_parent(args)
    if type(args.parent_id) ~= "string" or args.parent_id == "" then
        return true
    end
    local ok, resolver = pcall(require, "luascript.ugc.mcp.tools.UIEditorResolver")
    if not ok or type(resolver) ~= "table" or type(resolver.FindNode) ~= "function" then
        return true
    end
    local called, model = pcall(resolver.ResolveModel, args.uiid)
    if not called or type(model) ~= "table" then
        return true
    end
    local foundOk, found = pcall(resolver.FindNode, model, args.parent_id)
    if foundOk and found == nil then
        return false, "parent_id not found: " .. tostring(args.parent_id)
    end
    return true
end

local function make_handler(name, entry)
    return function(args)
        args = DeepNullToNil(args) or {}
        if type(args) ~= "table" then
            return make_error("arguments must be an object", "INVALID_PARAMS")
        end

        local valid, problem = validate_args(entry, args)
        if not valid then
            return make_error(problem, "INVALID_PARAMS")
        end

        args = inject_owid(entry, args)

        if SESSION_MODULES[entry.module] then
            local ready, err = ensure_prefab_session()
            if not ready then
                return make_error(err, "SESSION_UNAVAILABLE")
            end
        end
        if SKILL_MODULES[entry.module] then
            local ready, err = skill_session_ready()
            if not ready then
                return make_error(err, "SESSION_UNAVAILABLE")
            end
        end

        local def, load_error = load_tool(entry, name)
        if not def then
            return tool_unavailable(load_error)
        end

        if name == "add_ui_node" then
            local parentOk, parentErr = validate_ui_parent(args)
            if not parentOk then
                return make_error(parentErr, "NOT_FOUND")
            end
        end

        local ok, result = pcall(def.run, args)
        if not ok then
            return make_error("tool error: " .. tostring(result), "EXEC_FAILED")
        end
        if type(result) == "table" and result.__rpc_error ~= nil then
            return rpc_error_result(result.__rpc_error)
        end
        return make_success(result)
    end
end

local function register_one(name, entry)
    if MiniWorldMCP.tools[name] ~= nil then
        Bridge.shadowed[name] = true
        return
    end

    local handler = make_handler(name, entry)
    MiniWorldMCP.register(name, handler)
    Bridge.registered[name] = true

    for _, alias in ipairs(entry.aliases or {}) do
        if MiniWorldMCP.tools[alias] == nil then
            MiniWorldMCP.register(alias, handler)
            Bridge.aliases[alias] = name
        else
            Bridge.shadowed[alias] = true
        end
    end
end

local bridged_names = {}
for name, entry in pairs(tools) do
    if entry.surface == "bridged" then
        bridged_names[#bridged_names + 1] = name
    end
end
table.sort(bridged_names)
for _, name in ipairs(bridged_names) do
    register_one(name, tools[name])
end

-- Folded official names are never advertised, but a client migrating from the
-- official MCP may still call them.  Register them as direct aliases of the
-- native handler that replaced them; the five array_* names differ only by the
-- action they inject into array_op.
local FOLDED_ACTIONS = {
    list_array_items = "list",
    array_add_item = "add",
    array_set_item_member = "set_member",
    array_remove_item = "remove",
    array_clear = "clear",
}

local folded_names = {}
for name, entry in pairs(tools) do
    if entry.surface == "folded" then
        folded_names[#folded_names + 1] = name
    end
end
table.sort(folded_names)
for _, name in ipairs(folded_names) do
    local entry = tools[name]
    local target = entry.aliases and entry.aliases[1] or nil
    local handler = target and MiniWorldMCP.tools[target] or nil
    if type(handler) == "function" then
        local action = FOLDED_ACTIONS[name]
        if action ~= nil then
            local target_name = target
            MiniWorldMCP.register(name, function(args)
                local forwarded = DeepNullToNil(args) or {}
                if type(forwarded) ~= "table" then
                    return make_error("arguments must be an object", "INVALID_PARAMS")
                end
                forwarded.action = action
                local current = MiniWorldMCP.tools[target_name]
                if type(current) ~= "function" then
                    return tool_unavailable("tool " .. tostring(target_name) .. " is not available")
                end
                return current(forwarded)
            end)
        else
            MiniWorldMCP.register(name, handler)
        end
        Bridge.folded_aliases[name] = target
    else
        Bridge.folded_missing[name] = true
    end
end

local function bridge_resolve(tool_name)
    local entry = tools[tool_name]
    if entry ~= nil and entry.surface == "bridged" then
        return entry
    end
    for _, candidate in pairs(tools) do
        if candidate.surface == "bridged" then
            for _, alias in ipairs(candidate.aliases or {}) do
                if alias == tool_name then
                    return candidate
                end
            end
        end
    end
    return nil
end

local function bridge_dispatch(tool_name, args)
    local entry = bridge_resolve(tool_name)
    if entry == nil then
        return nil
    end
    local handler = MiniWorldMCP.tools[entry.name]
    if type(handler) ~= "function" then
        return nil
    end
    return handler(args)
end

MiniWorldMCP.bridge_resolve = bridge_resolve
MiniWorldMCP.bridge_dispatch = bridge_dispatch
M.bridge_resolve = bridge_resolve
M.bridge_dispatch = bridge_dispatch
M.official_tool = official_tool
