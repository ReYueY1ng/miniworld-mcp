-- 10_tools_query.lua — query/status tools
-- Dependencies: 00_util (make_success, make_error, tool_unavailable, safe_instance, rawLoadstring,
--             RAW_LOADER_MISSING), 01_registry (MiniWorldMCP), 02_session (get_current_uin, get_current_owid, with_session, Resolver, is_session_initialized)
-- Registers: get_state, get_component_info, get_component_code, get_cur_map_mods, save_component_code, exec_ugc_code, exec_code, ping, mcp_status, list_component_types, list_scene_data_types

-- Existing tools: get_state, get_component_info, get_component_code, etc.

local MiniWorldMCP = M.MiniWorldMCP
local make_success = M.make_success
local make_error = M.make_error
local tool_unavailable = M.tool_unavailable
local safe_instance = M.safe_instance
local rawLoadstring = M.rawLoadstring
local RAW_LOADER_MISSING = M.RAW_LOADER_MISSING
local SanitizeForJson = M.SanitizeForJson
local with_session = M.with_session
local get_current_uin = M.get_current_uin
local get_current_owid = M.get_current_owid
local is_session_initialized = M.is_session_initialized
local JsonArray = M.JsonArray

MiniWorldMCP.register('get_state', function(args)
    local name = ""
    if AccountManager and AccountManager.getNickName then
        local ok, value = pcall(AccountManager.getNickName, AccountManager)
        if ok and value ~= nil then name = value end
    end

    local mapid = -1
    local mapname = 'Not in a map'
    if WorldMgr and WorldMgr.getFromWorldID then
        local ok, value = pcall(WorldMgr.getFromWorldID, WorldMgr)
        if ok and value ~= nil then mapid = value end
    end
    if WorldMgr and WorldMgr.getCurWorldName then
        local ok, value = pcall(WorldMgr.getCurWorldName, WorldMgr)
        if ok and value ~= nil then mapname = value end
    end

    return make_success({
        uin = get_current_uin(),
        name = name,
        mapid = mapid,
        mapname = mapname,
        owid = get_current_owid()
    })
end)

MiniWorldMCP.register('get_component_info', function(args)
    args = args or {}
    local resMgr, uerr = safe_instance("UGCMapResourceMgr", "UGCMapResourceMgr not available")
    if not resMgr or not resMgr.ReadDataAsString then return tool_unavailable(uerr) end
    local code, info = resMgr:ReadDataAsString(args.component_id, args.mod_id)
    if info then
        return make_success(info)
    else
        return make_error("failed to read component info: component not found: "
            .. tostring(args.component_id), "NOT_FOUND")
    end
end)

MiniWorldMCP.register('get_component_code', function(args)
    args = args or {}
    local resMgr, uerr = safe_instance("UGCMapResourceMgr", "UGCMapResourceMgr not available")
    if not resMgr or not resMgr.ReadDataAsString then return tool_unavailable(uerr) end
    local code, info = resMgr:ReadDataAsString(args.component_id, args.mod_id)
    if info then
        return make_success(code)
    else
        return make_error("failed to read component code: component not found: "
            .. tostring(args.component_id), "NOT_FOUND")
    end
end)

MiniWorldMCP.register('get_cur_map_mods', function(args)
    local modsMgr, uerr = safe_instance("ModPacksDataManager", "ModPacksDataManager not available")
    if not modsMgr or not modsMgr.GetMapStoreMods then return tool_unavailable(uerr) end
    local mods = modsMgr:GetMapStoreMods()
    if type(mods) ~= "table" then mods = {} end
    return make_success(JsonArray(mods))
end)

MiniWorldMCP.register('save_component_code', function(args)
    local ComponentsMgr = UGCGetInst and UGCGetInst('ComponentsMgr')
    if not ComponentsMgr or not ComponentsMgr.scriptInfo then
        return tool_unavailable("ComponentsMgr not available")
    end
    local info = ComponentsMgr.scriptInfo[args.component_id]

    if not info then
        return make_error("Component is not created. Please create new component first.", "NOT_FOUND")
    elseif info.sourceType ~= ComponentSourceType.ScriptDev then
        for k, v in pairs(ComponentSourceType) do
            if v == info.sourceType then
                return make_error("Component source type is not Scriptdev: " .. k)
            end
        end
        return make_error("Component source type is not Scriptdev: " .. tostring(info.sourceType))
    end

    if args.check then
        local ok, result = ComponentsMgr:CheckCmpCode(args.content)
        if not ok then
            return make_error(result, "VALIDATION_FAILED")
        end
    end

    ComponentsMgr:SaveScript(args.component_id, args.content, args.select_type, args.display_name)
    return make_success({
        saved = true,
        component_id = args.component_id,
        bytes = #(args.content or ""),
        checked = args.check == true,
        display_name = args.display_name,
    })
end)

MiniWorldMCP.register('exec_ugc_code', function(args)
    local sourceTypes = ModScriptSourceType
    if not sourceTypes then
        return tool_unavailable("ModScriptSourceType not available")
    end
    local ScriptEnvMgr = UGCGetInst and UGCGetInst('ScriptEnvMgr')
    if not ScriptEnvMgr or not ScriptEnvMgr.GetScriptFenv then
        return tool_unavailable("ScriptEnvMgr not available")
    end
    if sourceTypes.Official and args.script_source_type == sourceTypes.Official and not args.mod_id then
        args.mod_id = 'AgentOfficialEnv'
    end
    local env = ScriptEnvMgr:GetScriptFenv(args.mod_id, args.script_source_type)
    if not env then
        return make_error('Failed to get script fenv.')
    end

    env.GlobalEnv = _G

    -- The raw loader, never the global one: 1.61 replaced _G.loadstring with a
    -- policy layer that refuses anything that is not a literal data payload.
    local body = args.code
    local f, errorlog = rawLoadstring(body, args.name)

    if not f then
        if errorlog == RAW_LOADER_MISSING then
            return make_error(RAW_LOADER_MISSING, "RAW_LOADER_MISSING")
        end
        Service.Log:PrintDevLog(CmpLogType.System, CmpEnvEnum.LogLevel.Error, errorlog, {
            tag = "Agent load lua error",
            cmpId = args.name,
            modId = args.mod_id
        })
        return make_error('loadstring failed: ' .. errorlog)
    end

    setfenv(f, env)

    local rets = {pcall(f)}
    local ok = rets[1]

    if not ok then
        Service.Log:PrintDevLog(CmpLogType.System, CmpEnvEnum.LogLevel.Error, rets[2], {
            tag = "Agent load lua error",
            cmpId = args.name,
            modId = args.mod_id
        })
        return make_error(rets[2])
    end

    local returns = {}
    for i = 2, #rets do
        returns[#returns + 1] = SanitizeForJson(rets[i])
    end
    return make_success({ returns = returns })
end)

MiniWorldMCP.register('exec_code', function(args)
    local body = args.code
    if type(body) ~= "string" or body == "" then
        return make_error("code required", "INVALID_PARAMS")
    end
    local fun, result = rawLoadstring(body, args.name)
    if not fun then
        if result == RAW_LOADER_MISSING then
            return make_error(RAW_LOADER_MISSING, "RAW_LOADER_MISSING")
        end
        local message = 'loadstring failed: ' .. tostring(result)
        local out = make_error(message, "EXEC_FAILED")
        -- Keep the legacy text; the error table carries the machine code.
        out.result = message
        return out
    end

    local rets = { pcall(fun) }
    if not rets[1] then
        local message = tostring(rets[2])
        local out = make_error(message, "EXEC_FAILED")
        out.result = message
        return out
    end
    local returns = {}
    for i = 2, #rets do
        returns[#returns + 1] = SanitizeForJson(rets[i])
    end
    return make_success({ returns = returns })
end)

 ---------------------------------------------------------------------------
-- Tools: ping, mcp_status, list_component_types, list_scene_data_types
---------------------------------------------------------------------------

MiniWorldMCP.register('ping', function(args)
    return make_success({
        pong = "ok",
        server_time = os.time(),
    })
end)

MiniWorldMCP.register('mcp_status', function(args)
    local uin = get_current_uin()
    local owid = get_current_owid()

    local prefab_logged_on = false
    local prefab_mgr_ready = false
    local prefab_mgr_error = nil
    local current_prefab = nil
    local libs = {}

    local mgr = GetInst("ScenePrefabMgr")
    if mgr then
        prefab_mgr_ready = true
        if mgr.logoned then
            prefab_logged_on = true

            if mgr.curPrefab then
                current_prefab = {
                    uuid = mgr.curPrefab.uuid,
                    name = mgr.curPrefab.name,
                    libdir = mgr.curPrefab.libdir,
                    classType = mgr.curPrefab.classType,
                }
            end

            if mgr.LibDB then
                for dir, bucket in pairs(mgr.LibDB) do
                    local count = 0
                    if bucket then
                        for _ in pairs(bucket) do count = count + 1 end
                    end
                    libs[#libs + 1] = { libdir = dir, prefab_count = count }
                end
            end
        end
    else
        prefab_mgr_error = "ScenePrefabMgr not loaded"
    end

    -- Recorded by ensure_session: a failed skill bootstrap must stay visible
    -- here without ever taking the prefab session down.
    local skill_status = { skill_session = false, skill_session_error = nil }
    if type(M.get_skill_session_status) == "function" then
        local status_ok, recorded = pcall(M.get_skill_session_status)
        if status_ok and type(recorded) == "table" then
            skill_status = recorded
        end
    end

    local session_owid = nil
    if type(M.get_session_owid) == "function" then
        local ok, value = pcall(M.get_session_owid)
        if ok then session_owid = value end
    end

    local skill_root_cause = nil
    if type(skill_status.skill_session_error) == "string" then
        skill_root_cause = skill_status.skill_session_error:match("^[^\n]*")
    end

    return make_success({
        uin = uin,
        owid = owid,
        session_initialized = is_session_initialized(),
        prefab_logged_on = prefab_logged_on,
        prefab_mgr_ready = prefab_mgr_ready,
        prefab_mgr_error = prefab_mgr_error,
        current_prefab = current_prefab,
        libs = JsonArray(libs),
        session_owid = session_owid,
        skill_session = skill_status.skill_session,
        skill_session_error = skill_status.skill_session_error,
        skill_session_root_cause = skill_root_cause,
        skill_session_owid = skill_status.skill_session_owid,
    })
end)

MiniWorldMCP.register('list_component_types', with_session(function(args)
    local SchemaExporter = UGCGetInst("SchemaExporter")
    if not SchemaExporter then
        return make_error("SchemaExporter not available")
    end
    if not SchemaExporter.BuildComponentCatalog then
        return tool_unavailable("SchemaExporter.BuildComponentCatalog not available")
    end

    local catalog = SchemaExporter:BuildComponentCatalog()
    if not catalog then
        return make_error("BuildComponentCatalog returned nil")
    end

    local needle = nil
    if args.name_filter and args.name_filter ~= "" then
        needle = string.lower(args.name_filter)
    end

    local names = {}
    for name in pairs(catalog) do
        if not needle or string.find(string.lower(name), needle, 1, true) then
            names[#names + 1] = name
        end
    end
    table.sort(names)

    local total = #names
    local limit = tonumber(args.limit) or 100
    if limit < 1 then limit = 1 end
    if limit > 1000 then limit = 1000 end
    local offset = tonumber(args.offset) or 0
    if offset < 0 then offset = 0 end
    offset = math.floor(offset)

    local returned = 0
    if offset < total then returned = math.min(limit, total - offset) end
    local include_schema = args.include_schema == true
    local components
    if include_schema then
        components = {}
        for i = offset + 1, offset + returned do
            components[names[i]] = catalog[names[i]]
        end
    else
        components = {}
        for i = offset + 1, offset + returned do
            components[#components + 1] = names[i]
        end
        components = JsonArray(components)
    end

    return make_success({
        components = components,
        detail = include_schema and "full" or "names",
        total = total,
        returned = returned,
        offset = offset,
        limit = limit,
        truncated = (offset + returned) < total,
    })
end))

MiniWorldMCP.register('list_scene_data_types', with_session(function(args)
    local SchemaExporter = UGCGetInst("SchemaExporter")
    if not SchemaExporter then
        return make_error("SchemaExporter not available")
    end
    if not SchemaExporter.BuildSceneDataTypeList then
        return tool_unavailable("SchemaExporter.BuildSceneDataTypeList not available")
    end

    local types = SchemaExporter:BuildSceneDataTypeList()
    if not types then
        return make_error("BuildSceneDataTypeList returned nil")
    end

    return make_success({ types = JsonArray(types) })
end))
