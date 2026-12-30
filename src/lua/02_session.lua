-- 02_session.lua — session management + Resolver (prefab→node→component resolution)
-- Dependencies: 00_util (make_error, SanitizeForJson, count_nodes)
-- Exports via M: is_session_initialized, get_current_uin, get_current_owid, ensure_session, with_session, Resolver

-- Session management

local make_error = M.make_error
local SanitizeForJson = M.SanitizeForJson
local count_nodes = M.count_nodes
local WalkPrefab = M.WalkPrefab
local JsonArray = M.JsonArray

local session_initialized = false

-- SkillTools keeps its own session on top of the prefab session.  It is
-- bootstrapped once, from ensure_session, and a failure there must never take
-- the prefab session down: skill tools stay gated and mcp_status reports why.
local SKILL_CONFIG_BRIDGE = "luascript.ugc.mcp.tools.SkillConfigBridge"
local skill_session_initialized = false
local skill_session_error = nil
local skill_session_owid = nil
local session_owid = nil

local function get_current_uin()
    return AccountManager and AccountManager:getUin() or 0
end

local function get_current_owid()
    return WorldMgr and WorldMgr:getFromWorldID() or 0
end

local function skill_first_line(text)
    local value = tostring(text)
    return value:match("^[^\n]*") or value
end

local function start_skill_session(owid)
    local required, bridge = pcall(require, SKILL_CONFIG_BRIDGE)
    if not required then
        return false, "SkillConfigBridge unavailable: " .. skill_first_line(bridge)
    end
    if type(bridge) ~= "table" or type(bridge.BeginSession) ~= "function" then
        return false, "SkillConfigBridge.BeginSession unavailable"
    end

    local called, response = pcall(bridge.BeginSession, owid)
    if not called then
        return false, "Skill session bootstrap failed: " .. skill_first_line(response)
    end
    if type(response) == "table" and response.ok == true then
        return true
    end

    local message
    if type(response) == "table" then
        message = response.message or response.code
    else
        message = response
    end
    return false, tostring(message or "Skill session is not initialized")
end

local function get_skill_session_status()
    return {
        skill_session = skill_session_initialized,
        skill_session_error = skill_session_error,
        skill_session_owid = skill_session_owid,
    }
end

local function ensure_session()
    local owid = get_current_owid()

    -- Asset globals (UgcAssetType.PREFAB=7, ...) are normally loaded by the
    -- prefab/asset handlers. ReloadPrefabLib needs PREFAB before those run on a
    -- fresh client, otherwise it queries asset type 1 (empty) and the disk
    -- prefab library never repopulates.
    if type(M.EnsureGlobals) == "function" then pcall(M.EnsureGlobals) end

    -- A world change invalidates the map library and the skill session.  An
    -- owid of 0 (lobby/editor before a map) must not latch the session.  A
    -- logged-out manager also falls through so the next call re-logs on.
    if session_initialized and (owid == 0 or owid == session_owid) then
        local current = GetInst("ScenePrefabMgr")
        if current and current.logoned then
            if owid ~= 0 and type(M.ReloadPrefabLib) == "function"
                and current.GenMapDefaultLibDir then
                local okDir, libdir = pcall(function() return current:GenMapDefaultLibDir(owid) end)
                if okDir and libdir then pcall(M.ReloadPrefabLib, current, libdir, owid) end
            end
            return true
        end
    end

    local mgr = GetInst("ScenePrefabMgr")
    if not mgr then
        if package and package.loaded then
            package.loaded["miniui/module/ugc/scenetree/prefabeditor/ScenePrefabMgr.lua"] = nil
        end
        local ok, err = xpcall(require, debug.traceback,
            "miniui/module/ugc/scenetree/prefabeditor/ScenePrefabMgr.lua")
        if not ok then
            return false, "Failed to require ScenePrefabMgr: " .. tostring(err)
        end
        mgr = GetInst("ScenePrefabMgr")
    end

    if not mgr then
        return false, "ScenePrefabMgr not available"
    end

    if not mgr.logoned then
        local uin = get_current_uin()
        if uin == 0 then
            return false, "No active account; cannot LogOn"
        end
        mgr:LogOn(uin)
    end

    if owid ~= 0 then
        mgr:PlugMapDefaultLib(owid)
        if type(M.ReloadPrefabLib) == "function" and mgr.GenMapDefaultLibDir then
            local okDir, libdir = pcall(function() return mgr:GenMapDefaultLibDir(owid) end)
            if okDir and libdir then
                pcall(M.ReloadPrefabLib, mgr, libdir, owid)
            end
        end

        -- Once per world: called after the map library so the skill backend
        -- sees the same owid.  A later world change retries the bootstrap.
        local skill_ok, skill_err = start_skill_session(owid)
        skill_session_initialized = skill_ok
        skill_session_error = skill_ok and nil or skill_err
        skill_session_owid = owid
        if not skill_ok then
            print("[miniworld-mcp] skill session bootstrap failed: " .. tostring(skill_err))
        end
    else
        skill_session_error = "No active world; skill session not started"
    end

    session_initialized = true
    session_owid = owid
    return true
end

local function with_session(fn)
    return function(args)
        local ok, err = ensure_session()
        if not ok then return make_error(err) end
        return fn(args)
    end
end

-- PrefabResolver: unified three-layer resolution (prefab -> node -> component)

local Resolver = {}

function Resolver.GetPrefabMgr()
    local ok, err = ensure_session()
    if not ok then return nil, err end
    local mgr = GetInst("ScenePrefabMgr")
    if not mgr then return nil, "ScenePrefabMgr not available after init" end
    if not mgr.logoned then return nil, "ScenePrefabMgr not logged on" end
    return mgr
end

-- Priority: explicit args.libdir > generate from args.owid > first key from LibDB
function Resolver.ResolveLibDir(mgr, args)
    if args and args.libdir and args.libdir ~= "" then
        return args.libdir
    end
    local owid = (args and args.owid) or get_current_owid()
    if owid and owid ~= 0 and mgr.GenMapDefaultLibDir then
        return mgr:GenMapDefaultLibDir(owid)
    end
    if mgr.LibDB then
        for dir, _ in pairs(mgr.LibDB) do
            return dir
        end
    end
    return nil
end

-- Returns (prefab, nil, libdir) or (nil, error, libdir)
function Resolver.ResolvePrefab(args)
    local mgr, err = Resolver.GetPrefabMgr()
    if not mgr then return nil, err end

    local libdir = Resolver.ResolveLibDir(mgr, args)
    if not libdir then
        return nil, "Could not determine lib directory; provide owid or libdir"
    end

    local prefab_uuid = args.prefab_uuid or args.uuid
    if not prefab_uuid or prefab_uuid == "" then
        return nil, "Missing prefab_uuid", libdir
    end

    local prefab = mgr:GetPrefabByUUID(libdir, prefab_uuid)
    if not prefab then
        return nil, "Prefab not found: " .. tostring(prefab_uuid) .. " in " .. libdir, libdir
    end

    return prefab, nil, libdir
end

local function dfs_find_node(node, uuid)
    if not node then return nil end
    if node.uuid == uuid then return node end
    if node.children then
        for _, child in ipairs(node.children) do
            local found = dfs_find_node(child, uuid)
            if found then return found end
        end
    end
    return nil
end

function Resolver.FindNodeByUUID(prefab, uuid)
    if not prefab or not prefab.root or not uuid or uuid == "" then
        return nil
    end
    return dfs_find_node(prefab.root, uuid)
end

local function node_child_position(parent, target)
    local children = parent and parent.children or {}
    for index = 1, #children do
        if children[index] == target then
            return index - 1
        end
    end
    return nil
end

--- Stable tree path from the root: root is "0", children append "/<0-based index>".
---@param node table|nil
---@return string|nil
function Resolver.NodePath(node)
    if not node then return nil end
    local pieces = {}
    local cursor = node
    local guard = 0
    while cursor ~= nil and guard < 128 do
        local parent = cursor.parent
        if parent == nil then
            table.insert(pieces, 1, "0")
            break
        end
        local position = node_child_position(parent, cursor)
        if position == nil then
            position = tonumber(cursor.index) or 0
        end
        table.insert(pieces, 1, tostring(position))
        cursor = parent
        guard = guard + 1
    end
    if #pieces == 0 then return nil end
    if pieces[1] ~= "0" then table.insert(pieces, 1, "0") end
    return table.concat(pieces, "/")
end

---@param prefab table|nil
---@param path string|number|nil
---@return table|nil
function Resolver.FindNodeByPath(prefab, path)
    if not prefab or not prefab.root or path == nil then return nil end
    if type(path) == "number" then path = tostring(path) end
    local text = tostring(path)
    if text == "" or text == "0" or text == "root" then return prefab.root end
    local cursor = prefab.root
    local started = false
    for piece in string.gmatch(text, "[^/]+") do
        local number = tonumber(piece)
        if number == nil then return nil end
        if not started then
            if number ~= 0 then return nil end
            started = true
        else
            local children = cursor.children or {}
            cursor = children[number + 1]
            if cursor == nil then return nil end
        end
    end
    if not started then return nil end
    return cursor
end

---@param prefab table|nil
---@param index number|string|nil
---@return table|nil
function Resolver.FindNodeByIndex(prefab, index)
    if not prefab or not prefab.root or index == nil then return nil end
    local wanted = tonumber(index)
    if wanted == nil then return nil end
    local found = nil
    WalkPrefab(prefab.root, function(node)
        if found == nil and tonumber(node.index) == wanted then found = node end
    end)
    return found
end

---@param prefab table|nil
---@param name string|nil
---@return table|nil
function Resolver.FindNodeByName(prefab, name)
    if not prefab or not prefab.root or name == nil or name == "" then return nil end
    local wanted = tostring(name)
    local found = nil
    WalkPrefab(prefab.root, function(node)
        if found == nil and tostring(node.name or "") == wanted then found = node end
    end)
    return found
end

--- Resolve a node by uuid, with stable fallbacks node_path/node_index/node_name.
--- Returns (node, nil) or (nil, error_message).
function Resolver.ResolveNodeSelector(prefab, args)
    args = args or {}
    local has_uuid = args.node_uuid ~= nil and args.node_uuid ~= ""
    if has_uuid then
        local node = Resolver.FindNodeByUUID(prefab, args.node_uuid)
        if node then return node, nil end
    end
    if args.node_path ~= nil and args.node_path ~= "" then
        local node = Resolver.FindNodeByPath(prefab, args.node_path)
        if node then return node, nil end
        return nil, "node_path not found: " .. tostring(args.node_path)
    end
    if args.node_index ~= nil and args.node_index ~= "" then
        local node = Resolver.FindNodeByIndex(prefab, args.node_index)
        if node then return node, nil end
        return nil, "node_index not found: " .. tostring(args.node_index)
    end
    if args.node_name ~= nil and args.node_name ~= "" then
        local node = Resolver.FindNodeByName(prefab, args.node_name)
        if node then return node, nil end
        return nil, "node_name not found: " .. tostring(args.node_name)
    end
    if has_uuid then
        return nil, "Node not found: " .. tostring(args.node_uuid)
    end
    return nil, "Missing node_uuid (or node_path/node_index/node_name)"
end

-- Returns (prefab, node, nil, comp) or (prefab, node, error_msg)
function Resolver.ResolveNodeAndComp(args)
    local prefab, err, libdir = Resolver.ResolvePrefab(args)
    if not prefab then
        return nil, nil, err
    end

    local node, nodeErr = Resolver.ResolveNodeSelector(prefab, args)
    if not node then
        return prefab, nil, nodeErr
    end

    local component_name = args.component_name
    if not component_name or component_name == "" then
        return prefab, node, "Missing component_name"
    end

    local comp = node:GetComponentByName(component_name)
    if not comp then
        return prefab, node, "Component not found: " .. tostring(component_name)
            .. " on node " .. tostring(node.uuid or args.node_uuid)
    end

    return prefab, node, nil, comp
end

-- Resolve node only (no component required). Returns (prefab, node, nil) or (nil, nil, err)
function Resolver.ResolveNode(args)
    local prefab, err = Resolver.ResolvePrefab(args)
    if not prefab then return nil, nil, err end

    local node, nodeErr = Resolver.ResolveNodeSelector(prefab, args)
    if not node then
        return prefab, nil, nodeErr
    end

    return prefab, node, nil
end

-- Helper meta functions

function Resolver.NodeMeta(node)
    if not node then return nil end

    local children = {}
    if node.children then
        for _, child in ipairs(node.children) do
            children[#children + 1] = child.uuid
        end
    end

    local components = {}
    if node.components then
        for _, comp in ipairs(node.components) do
            components[#components + 1] = comp.__name__ or comp.name or ""
        end
    end

    local parent_uuid = nil
    local parent_path = nil
    if node.parent then
        parent_uuid = node.parent.uuid
        parent_path = Resolver.NodePath(node.parent)
    end

    return {
        uuid = node.uuid,
        index = node.index,
        path = Resolver.NodePath(node),
        name = node.name,
        active = node.active,
        parent_uuid = parent_uuid,
        parent_path = parent_path,
        children = JsonArray(children),
        components = JsonArray(components),
    }
end

function Resolver.PrefabMeta(prefab)
    if not prefab then return nil end
    return {
        uuid = prefab.uuid,
        name = prefab.name,
        classType = prefab.classType,
        libdir = prefab.libdir,
        uin = prefab.uin,
        version = prefab.version,
        nodecount = count_nodes(prefab.root),
    }
end

function Resolver.PropertyValueForJson(property)
    if not property then return nil end
    local val = nil
    if property.GetBaseTypeValue then
        local ok, v = pcall(property.GetBaseTypeValue, property)
        if ok then val = v end
    end
    if val == nil and property.GetValue then
        local ok, v = pcall(property.GetValue, property)
        if ok then val = v end
    end
    if val == nil then
        val = property.value
    end
    return Resolver.SanitizeForJson(val)
end

-- Alias: Resolver.SanitizeForJson points to the shared SanitizeForJson from 00_util
Resolver.SanitizeForJson = SanitizeForJson

function Resolver.PropertyMeta(property)
    if not property then return nil end
    return {
        name = property.name,
        type = property.__type__,
        value = Resolver.PropertyValueForJson(property),
    }
end

function Resolver.ComponentMeta(comp)
    if not comp then return nil end
    local properties = {}
    if comp.properties then
        for i = 1, #comp.properties do
            properties[#properties + 1] = Resolver.PropertyMeta(comp.properties[i])
        end
    end
    return {
        name = comp.__name__ or comp.name,
        displayName = comp.displayName or comp.__name__ or comp.name,
        properties = JsonArray(properties),
    }
end

local function is_session_initialized()
    return session_initialized
end

local function get_session_owid()
    return session_owid
end

M.is_session_initialized = is_session_initialized
M.get_session_owid = get_session_owid
M.get_skill_session_status = get_skill_session_status
M.get_current_uin = get_current_uin
M.get_current_owid = get_current_owid
M.ensure_session = ensure_session
M.with_session = with_session
M.Resolver = Resolver
