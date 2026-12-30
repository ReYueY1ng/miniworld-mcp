-- 18_tools_debuglog.lua — debug log tool
-- Dependencies: 00_util (make_success, make_error, SanitizeForJson), 02_session (Resolver), 01_registry (MiniWorldMCP)
-- Registers: read_debug_log

 ---------------------------------------------------------------------------
-- Tools: read_debug_log
---------------------------------------------------------------------------

local MiniWorldMCP = M.MiniWorldMCP
local make_success = M.make_success
local make_error = M.make_error
local SanitizeForJson = M.SanitizeForJson
local safe_instance = M.safe_instance
local tool_unavailable = M.tool_unavailable
local JsonArray = M.JsonArray

local LOG_LEVEL_PRINT = 1
local LOG_LEVEL_WARN = 2
local LOG_LEVEL_ERROR = 3

local LOG_LEVEL_NAMES = {
    [LOG_LEVEL_PRINT] = "print",
    [LOG_LEVEL_WARN] = "warn",
    [LOG_LEVEL_ERROR] = "error",
}

local OBJ_TYPE_NAMES = {
    [1] = "world",
    [2] = "player",
    [3] = "mob",
    [4] = "item",
    [5] = "block",
    [6] = "entity",
    [7] = "status",
    [8] = "area",
    [9] = "ui",
}

local function GetObjTypeName(objid)
    if objid == "system" then return "system" end
    if ObjType then
        for name, val in pairs(ObjType) do
            if val == objid then return string.lower(name) end
        end
    end
    return OBJ_TYPE_NAMES[objid] or "unknown"
end

local function ParseLogEntry(entry)
    if type(entry) ~= "table" then return nil end
    local level = entry[1] or LOG_LEVEL_PRINT
    local msg = entry[2] or ""
    return {
        level = level,
        level_name = LOG_LEVEL_NAMES[level] or "unknown",
        message = msg,
    }
end

local function IsTriggerHistoryEntry(entry)
    return type(entry) == "table" and (entry.event ~= nil or entry.item ~= nil or entry.ti ~= nil)
end

local function IsScriptHistoryEntry(entry)
    if type(entry) ~= "table" then return false end
    if entry.event ~= nil or entry.item ~= nil then return false end
    return entry[1] ~= nil and entry[2] ~= nil and type(entry[2]) == "string"
end

local function ProcessScriptHistory(history, objid, cmpid, cmpName, entries)
    for i = #history, 1, -1 do
        local hist = history[i]
        if IsScriptHistoryEntry(hist) then
            local parsed = ParseLogEntry(hist)
            local itemEntries = {}
            if parsed then
                itemEntries[#itemEntries + 1] = parsed
            end
            entries[#entries + 1] = {
                objid = tostring(objid),
                obj_type = "system",
                cmpid = cmpid,
                cmp_name = cmpName,
                script_type = "script",
                funcid = "script",
                entries = JsonArray(itemEntries),
            }
        end
    end
end

local function ProcessTriggerHistory(history, funcid, objid, cmpid, cmpName, scriptType, entries)
    for i = #history, 1, -1 do
        local hist = history[i]
        if type(hist) == "table" and IsTriggerHistoryEntry(hist) then
            local itemEntries = {}
            if hist.item then
                for j = 1, #hist.item do
                    local item = hist.item[j]
                    if type(item) == "table" then
                        local defid = item.defid or ""
                        local ret = item.ret or {}
                        local ok = ret[1]
                        local msg = ""
                        if type(defid) == "number" then
                            local CsvConfig = GetInst and GetInst("CsvConfig")
                            if CsvConfig then
                                local ok2, def = pcall(function()
                                    return CsvConfig:GetOneLineById("CmpCodeBlockConfig", defid)
                                end)
                                if ok2 and def then
                                    msg = def.Desc or tostring(defid)
                                else
                                    msg = tostring(defid)
                                end
                            else
                                msg = tostring(defid)
                            end
                        elseif type(defid) == "string" then
                            msg = defid
                        end
                        local level = LOG_LEVEL_PRINT
                        if type(ok) == "boolean" then
                            level = ok and LOG_LEVEL_PRINT or LOG_LEVEL_ERROR
                        elseif ok == nil then
                            level = LOG_LEVEL_WARN
                        end
                        itemEntries[#itemEntries + 1] = {
                            level = level,
                            level_name = LOG_LEVEL_NAMES[level] or "unknown",
                            defid = defid,
                            message = msg,
                            ret = SanitizeForJson(ret),
                            param = SanitizeForJson(item.param),
                        }
                    end
                end
            end
            entries[#entries + 1] = {
                objid = tostring(objid),
                obj_type = GetObjTypeName(objid),
                cmpid = cmpid,
                cmp_name = cmpName,
                script_type = scriptType,
                funcid = funcid,
                event = SanitizeForJson(hist.event),
                entries = JsonArray(itemEntries),
                timestamp = hist.ti,
            }
        end
    end
end

local function FlattenDebugCache(cache, headTitle)
    if not cache then return {} end

    local entries = {}

    for objid, cmps in pairs(cache) do
        if type(cmps) == "table" then
            for cmpid, cmpData in pairs(cmps) do
                if type(cmpData) == "table" then
                    local cmpName = cmpData.name or cmpid
                    local scriptType = cmpData.scripttype or "trigger"

                    local passFilter = true
                    if headTitle and headTitle ~= "all" then
                        if scriptType == "script" and headTitle ~= "script" then
                            passFilter = false
                        elseif scriptType ~= "script" and headTitle ~= "trigger" then
                            passFilter = false
                        end
                    end

                    if passFilter then
                        local handled = false
                        if cmpData.history and #cmpData.history > 0 then
                            if IsScriptHistoryEntry(cmpData.history[1]) then
                                ProcessScriptHistory(cmpData.history, objid, cmpid, cmpName, entries)
                                handled = true
                            end
                        end
                        if not handled then
                            for funcid, funcData in pairs(cmpData) do
                                if type(funcData) == "table" then
                                    if funcData.history and #funcData.history > 0 then
                                        if IsTriggerHistoryEntry(funcData.history[1]) then
                                            ProcessTriggerHistory(funcData.history, funcid, objid, cmpid, cmpName, scriptType, entries)
                                        elseif IsScriptHistoryEntry(funcData.history[1]) then
                                            ProcessScriptHistory(funcData.history, objid, cmpid, cmpName, entries)
                                        end
                                    end
                                end
                            end
                        end
                        if not handled then
                            local rawKeys = {}
                            for k, v in pairs(cmpData) do
                                rawKeys[#rawKeys + 1] = { k = k, t = type(v) }
                            end
                            entries[#entries + 1] = {
                                objid = tostring(objid),
                                obj_type = "system",
                                cmpid = cmpid,
                                cmp_name = cmpName,
                                script_type = "unhandled",
                                funcid = "raw",
                                entries = JsonArray({}),
                                _raw_keys = rawKeys,
                            }
                        end
                    end
                end
            end
        end
    end

    table.sort(entries, function(a, b)
        return (a.timestamp or 0) > (b.timestamp or 0)
    end)

    return entries
end

MiniWorldMCP.register('read_debug_log', function(args)
    args = args or {}

    local scriptType = args.script_type or args.head_title or "all"
    if type(scriptType) ~= "string"
        or (scriptType ~= "all" and scriptType ~= "script" and scriptType ~= "trigger") then
        return make_error("script_type must be one of: all, script, trigger", "INVALID_PARAMS")
    end
    if args.level ~= nil then
        local levelValue = tonumber(args.level)
        if not levelValue or levelValue ~= math.floor(levelValue)
            or levelValue < 1 or levelValue > 3 then
            return make_error("level must be an integer 1-3", "INVALID_PARAMS")
        end
    end

    local ScriptLog, uerr = safe_instance("ScriptLog",
        "ScriptLog not available (UGC runtime not initialized)")
    if not ScriptLog then return tool_unavailable(uerr) end

    if not ScriptLog:IsOpenDebug() then
        return make_error("Debug logging is not enabled. Enable it from the in-game DebugLog panel first; ScriptLog is not exposed to the UGC sandbox, so exec_lua(mode=ugc) cannot toggle it.")
    end

    local cache = ScriptLog:GetDebugCache()
    if not cache then
        return make_success({
            entries = JsonArray({}),
            total = 0,
            debug_enabled = true,
            note = "No debug cache data available. Trigger some events first.",
        })
    end

    local cacheKeys = nil
    if args.include_cache_keys == true then
        cacheKeys = {}
        for objid, cmps in pairs(cache) do
        if type(cmps) == "table" then
            local cmpKeys = {}
            for cmpid, cmpData in pairs(cmps) do
                if type(cmpData) == "table" then
                    local childKeys = {}
                    for k, v in pairs(cmpData) do
                        childKeys[#childKeys + 1] = k
                    end
                    cmpKeys[#cmpKeys + 1] = {
                        cmpid = cmpid,
                        keys = childKeys,
                        has_history = cmpData.history ~= nil,
                        history_len = type(cmpData.history) == "table" and #cmpData.history or 0,
                        scripttype = cmpData.scripttype,
                    }
                end
            end
            cacheKeys[#cacheKeys + 1] = { objid = tostring(objid), components = cmpKeys }
        end
    end
    end

    local entries = FlattenDebugCache(cache, scriptType)

    -- Filter by level
    local levelFilter = tonumber(args.level)
    if levelFilter and levelFilter > 0 then
        local filtered = {}
        for _, entry in ipairs(entries) do
            local passLevel = false
            for _, logEntry in ipairs(entry.entries or {}) do
                if logEntry.level and logEntry.level >= levelFilter then
                    passLevel = true
                    break
                end
            end
            if passLevel then
                filtered[#filtered + 1] = entry
            end
        end
        entries = filtered
    end

    local grepPattern = args.grep
    if grepPattern and grepPattern ~= "" then
        local filtered = {}
        for _, entry in ipairs(entries) do
            local match = false
            for _, logEntry in ipairs(entry.entries or {}) do
                if logEntry.message and string.find(logEntry.message, grepPattern, 1, true) then
                    match = true
                    break
                end
            end
            if match then
                filtered[#filtered + 1] = entry
            end
        end
        entries = filtered
    end

    local total = #entries

    -- Apply limit
    local limit = tonumber(args.limit) or 50
    if limit < 1 then limit = 1 end
    if limit > 500 then limit = 500 end

    local out = {}
    for i = 1, math.min(limit, #entries) do
        out[i] = entries[i]
    end

    -- Clear cache if requested
    if args.clear == true then
        ScriptLog:ClearRunData()
    end

    local result = {
        entries = JsonArray(out),
        total = total,
        returned = #out,
        debug_enabled = true,
        script_type = scriptType,
    }
    if cacheKeys ~= nil then
        result._debug_cache_keys = JsonArray(cacheKeys)
    end
    return make_success(result)
end)
