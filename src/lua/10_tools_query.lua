-- 10_tools_query.lua — query/status tools
-- Dependencies: 00_util (make_success, make_error, tool_unavailable, safe_instance, rawLoadstring,
--             RAW_LOADER_MISSING), 01_registry (MiniWorldMCP), 02_session (get_current_uin, get_current_owid, with_session, Resolver, is_session_initialized)
-- Registers: get_state, get_component_info, get_component_code, get_cur_map_mods, save_component_code, exec_ugc_code, exec_code, ping, mcp_status, list_component_types, list_scene_data_types

-- Existing tools: get_state, get_component_info, get_component_code, etc.

MiniWorldMCP.register('get_state', function(args)
    return make_success({
        uin = AccountManager:getUin(),
        name = AccountManager:getNickName(),
        mapid = WorldMgr and WorldMgr:getFromWorldID() or -1,
        mapname = WorldMgr and WorldMgr:getCurWorldName() or 'Not in a map',
        owid = M.get_current_owid and M.get_current_owid() or 0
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
        return make_error("failed to read component info")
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
        return make_error("failed to read component code")
    end
end)

MiniWorldMCP.register('get_cur_map_mods', function(args)
    local modsMgr, uerr = safe_instance("ModPacksDataManager", "ModPacksDataManager not available")
    if not modsMgr or not modsMgr.GetMapStoreMods then return tool_unavailable(uerr) end
    return make_success(modsMgr:GetMapStoreMods())
end)

MiniWorldMCP.register('save_component_code', function(args)
    local ComponentsMgr = UGCGetInst('ComponentsMgr')
    local info = ComponentsMgr.scriptInfo[args.component_id]

    if not info then
        return make_error("Component is not created. Please create new component first.")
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
            return make_error(result)
        end
    end

    ComponentsMgr:SaveScript(args.component_id, args.content, args.select_type, args.display_name)
    return make_success()
end)

MiniWorldMCP.register('exec_ugc_code', function(args)
    local ScriptEnvMgr = UGCGetInst('ScriptEnvMgr')
    if args.script_source_type == ModScriptSourceType.Official and not args.mod_id then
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
        returns[#returns + 1] = rets[i]
    end
    return make_success({ returns = returns })
end)

MiniWorldMCP.register('exec_code', function(args)
    local body = args.code
    local fun, result = rawLoadstring(body, args.name)
    if not fun then
        if result == RAW_LOADER_MISSING then
            return make_error(RAW_LOADER_MISSING, "RAW_LOADER_MISSING")
        end
        return make_error('loadstring failed: ' .. tostring(result))
    else
        local execok, ret = pcall(fun)
        return { success = execok, result = ret }
    end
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

    return make_success({
        uin = uin,
        owid = owid,
        session_initialized = is_session_initialized(),
        prefab_logged_on = prefab_logged_on,
        prefab_mgr_ready = prefab_mgr_ready,
        prefab_mgr_error = prefab_mgr_error,
        current_prefab = current_prefab,
        libs = libs,
        skill_session = skill_status.skill_session,
        skill_session_error = skill_status.skill_session_error,
    })
end)

MiniWorldMCP.register('list_component_types', with_session(function(args)
    local SchemaExporter = UGCGetInst("SchemaExporter")
    if not SchemaExporter then
        return make_error("SchemaExporter not available")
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

    local returned = math.min(limit, total)
    local components = {}
    for i = 1, returned do
        components[names[i]] = catalog[names[i]]
    end

    return make_success({
        components = components,
        total = total,
        truncated = total > returned
    })
end))

MiniWorldMCP.register('list_scene_data_types', with_session(function(args)
    local SchemaExporter = UGCGetInst("SchemaExporter")
    if not SchemaExporter then
        return make_error("SchemaExporter not available")
    end

    local types = SchemaExporter:BuildSceneDataTypeList()
    if not types then
        return make_error("BuildSceneDataTypeList returned nil")
    end

    return make_success({ types = types })
end))
