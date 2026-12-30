-- 15_tools_preset.lua — preset tools
-- Dependencies: 00_util (make_success, make_error, DeepCopy), 02_session (with_session), 01_registry (MiniWorldMCP)
-- Registers: list_presets, get_preset, create_from_preset, create_preset_batch

 ---------------------------------------------------------------------------
-- Helpers: Preset support functions
---------------------------------------------------------------------------

local MiniWorldMCP = M.MiniWorldMCP
local make_success = M.make_success
local make_error = M.make_error
local DeepCopy = M.DeepCopy
local with_session = M.with_session
local JsonArray = M.JsonArray

local _presetDefModule = nil
local _presetDefLoaded = false

local function LoadPresetDef()
    if _presetDefLoaded then return _presetDefModule end
    _presetDefLoaded = true
    local ok, mod = pcall(require, "luascript.ugc.mcp.tools.PrefabPresetDef")
    if ok and type(mod) == "table" then
        _presetDefModule = mod
    end
    return _presetDefModule
end

-- CopyPresetValue is now an alias for the unified DeepCopy (from 00_util)
local CopyPresetValue = DeepCopy

local function IsPrefabPreset(preset)
    return not preset.kind or preset.kind == "" or preset.kind == "prefab"
end

local function CallRegisteredTool(toolName, args)
    local handler = MiniWorldMCP.tools[toolName]
    if not handler then return nil, "tool not found: " .. tostring(toolName) end
    local ok, result = pcall(handler, args or {})
    if not ok then return nil, tostring(result) end
    if type(result) == "table" and result.success == false then
        return nil, tostring(result.result or "tool error")
    end
    return result, nil
end

local function PresetWaitSavedOnce(args, prefabUuid)
    local waited, waitErr
    if MiniWorldMCP.tools.wait_prefab_saved ~= nil then
        waited, waitErr = CallRegisteredTool("wait_prefab_saved", {
            owid = args.owid,
            libdir = args.libdir,
            uuid = prefabUuid,
        })
    end
    if not waited then
        waited, waitErr = CallRegisteredTool("wait_saved", { uuid = prefabUuid })
    end
    return waited, waitErr
end

local function Vec3ToArray(value)
    if type(value) ~= "table" then return nil end
    if #value >= 3 then return { value[1], value[2], value[3] } end
    return { value.x or 0, value.y or 0, value.z or 0 }
end

local function SanitizePresetId(value)
    value = tostring(value or "preset")
    value = string.gsub(value, "%W", "_")
    value = string.gsub(value, "_+", "_")
    return value
end

local function DefaultPresetName(preset)
    return "mcp_preset_" .. SanitizePresetId(preset and preset.id) .. "_" .. tostring(os.time())
end

local function AddUnique(list, value)
    if value == nil or value == "" then return end
    for _, existing in ipairs(list) do
        if existing == value then return end
    end
    list[#list + 1] = value
end

local function MergeInto(base, override)
    if type(override) ~= "table" then return base end
    if type(base) ~= "table" then base = {} end
    for key, value in pairs(override) do
        if type(value) == "table" and type(base[key]) == "table" then
            MergeInto(base[key], value)
        else
            base[key] = CopyPresetValue(value)
        end
    end
    return base
end

local function ApplyPresetOverrides(preset, overrides)
    preset = CopyPresetValue(preset)
    overrides = overrides or {}
    preset.root = preset.root or {}
    if type(overrides.required_components) == "table" then
        preset.root.required_components = preset.root.required_components or {}
        for _, componentName in ipairs(overrides.required_components) do
            AddUnique(preset.root.required_components, componentName)
        end
    end
    if type(overrides.remove_components) == "table" then
        preset.root.remove_components = preset.root.remove_components or {}
        for _, componentName in ipairs(overrides.remove_components) do
            AddUnique(preset.root.remove_components, componentName)
        end
    end
    if type(overrides.properties) == "table" then
        preset.root.properties = preset.root.properties or {}
        MergeInto(preset.root.properties, overrides.properties)
    end
    if type(overrides.transform) == "table" then
        preset.root.transform = preset.root.transform or {}
        MergeInto(preset.root.transform, overrides.transform)
    end
    if type(overrides.arrays) == "table" then
        preset.root.arrays = preset.root.arrays or {}
        for key, value in pairs(overrides.arrays) do
            if type(key) == "string" and type(value) == "table" then
                local dot = string.find(key, ".", 1, true)
                if dot then
                    preset.root.arrays[#preset.root.arrays + 1] = {
                        mode = "replace",
                        component = string.sub(key, 1, dot - 1),
                        property = string.sub(key, dot + 1),
                        items = CopyPresetValue(value),
                    }
                end
            elseif type(value) == "table" then
                preset.root.arrays[#preset.root.arrays + 1] = CopyPresetValue(value)
            end
        end
    end
    return preset
end

local function ApplyPresetArrays(args, prefabUuid, rootUuid, preset, report)
    local arrays = preset.root and preset.root.arrays
    if type(arrays) ~= "table" then return end
    report.arrays = report.arrays or {}
    for _, arrayDef in ipairs(arrays) do
        local componentName = arrayDef.component
        local propertyName = arrayDef.property
        if componentName and propertyName then
            if arrayDef.mode == "replace" or arrayDef.mode == nil then
                local _, clearErr = CallRegisteredTool("array_op", {
                    action = "clear",
                    owid = args.owid,
                    libdir = args.libdir,
                    prefab_uuid = prefabUuid,
                    node_uuid = rootUuid,
                    component_name = componentName,
                    property_name = propertyName,
                })
                if clearErr then
                    report.warnings[#report.warnings + 1] =
                        "array_clear failed: " .. tostring(componentName) .. "."
                        .. tostring(propertyName) .. ": " .. tostring(clearErr)
                end
            end
            for _, item in ipairs(arrayDef.items or {}) do
                local added, addErr = CallRegisteredTool("array_op", {
                    action = "add",
                    owid = args.owid,
                    libdir = args.libdir,
                    prefab_uuid = prefabUuid,
                    node_uuid = rootUuid,
                    component_name = componentName,
                    property_name = propertyName,
                    value = CopyPresetValue(item),
                })
                if added then
                    report.arrays_ok = (report.arrays_ok or 0) + 1
                else
                    report.arrays_failed = (report.arrays_failed or 0) + 1
                    report.warnings[#report.warnings + 1] = "array_add_item failed: "
                        .. tostring(componentName) .. "." .. tostring(propertyName)
                        .. ": " .. tostring(addErr)
                end
            end
            local listed = CallRegisteredTool("array_op", {
                action = "list",
                owid = args.owid,
                libdir = args.libdir,
                prefab_uuid = prefabUuid,
                node_uuid = rootUuid,
                component_name = componentName,
                property_name = propertyName,
            })
            if listed and type(listed.result) == "table" then
                local array = listed.result.array or {}
                local total = listed.result.total or array.total or array.count or array.size
                if total == nil and type(array.items) == "table" then total = #array.items end
                if total == nil and type(array.list) == "table" then total = #array.list end
                report.arrays[#report.arrays + 1] = {
                    component = componentName,
                    property = propertyName,
                    total = total,
                }
            end
        end
    end
end

 ---------------------------------------------------------------------------
-- Tools: list_presets, get_preset, create_from_preset, create_preset_batch
---------------------------------------------------------------------------

MiniWorldMCP.register('list_presets', with_session(function(args)
    args = args or {}
    local PresetDef = LoadPresetDef()
    if not PresetDef then
        return make_error("PrefabPresetDef not available")
    end

    local presets = PresetDef.List(args)
    return make_success({ presets = presets, total = #presets })
end))

MiniWorldMCP.register('get_preset', with_session(function(args)
    args = args or {}
    if not args.preset_id or args.preset_id == "" then
        return make_error("preset_id required")
    end

    local PresetDef = LoadPresetDef()
    if not PresetDef then
        return make_error("PrefabPresetDef not available")
    end

    local preset = PresetDef.Find(args.preset_id)
    if not preset then
        return make_error("preset not found: " .. tostring(args.preset_id), "NOT_FOUND")
    end

    if args.include_defaults == false then
        preset.root = nil
    end
    if args.include_acceptance == false then
        preset.acceptance = nil
    end

    return make_success({ preset = preset })
end))

local function CreateFromPresetInternal(args)
    args = args or {}
    local PresetDef = LoadPresetDef()
    if not PresetDef then
        return nil, "PrefabPresetDef not available"
    end

    local preset = PresetDef.Find(args.preset_id)
    if not preset then
        return nil, "preset not found: " .. tostring(args.preset_id)
    end

    if not IsPrefabPreset(preset) then
        return nil, "preset is not a prefab preset: " .. tostring(args.preset_id)
    end

    preset = ApplyPresetOverrides(preset, args.overrides)

    local createDef = preset.create
    if not createDef or not createDef.tool then
        return nil, "preset has no create tool: " .. tostring(args.preset_id)
    end

    local createArgs = CopyPresetValue(createDef.args or {})
    createArgs.owid = args.owid
    createArgs.libdir = args.libdir
    createArgs.name = args.name or DefaultPresetName(preset)
    -- Official presets carry manual steps; allow_open_editor lets the create
    -- step open its editor instead of failing on one.
    if args.allow_open_editor == true and createArgs.open_editor == nil then
        createArgs.open_editor = true
    end
    if type(args.create_args) == "table" then
        for k, v in pairs(args.create_args) do createArgs[k] = CopyPresetValue(v) end
    end

    local created, createErr = CallRegisteredTool(createDef.tool, createArgs)
    if not created then
        return nil, "create failed: " .. tostring(createErr)
    end
    local result = created.result or created
    if type(result) ~= "table" then
        return nil, "create returned unexpected result"
    end

    local prefabUuid = result.prefab and result.prefab.uuid
    if not prefabUuid then
        return nil, "create returned no prefab uuid"
    end

    local nodesResult, nodesErr = CallRegisteredTool("list_nodes", {
        owid = args.owid, libdir = args.libdir, prefab_uuid = prefabUuid
    })
    local rootUuid = nodesResult and nodesResult.result and nodesResult.result.root_uuid
    if not rootUuid then
        return nil, "root not found after create: " .. tostring(nodesErr)
    end

    local report = {
        properties_ok = 0, properties_failed = 0,
        components_added = {}, components_removed = {},
        arrays_ok = 0, arrays_failed = 0, arrays = {},
        warnings = {}
    }

    local removeComps = preset.root and preset.root.remove_components
    if type(removeComps) == "table" then
        for _, compName in ipairs(removeComps) do
            local ok, err = CallRegisteredTool("remove_component", {
                confirm = true, owid = args.owid, libdir = args.libdir,
                prefab_uuid = prefabUuid, node_uuid = rootUuid,
                component_name = compName
            })
            if ok then
                report.components_removed[#report.components_removed + 1] = compName
            else
                report.warnings[#report.warnings + 1] = "remove_component " .. compName .. ": " .. tostring(err)
            end
        end
    end

    local reqComps = preset.root and preset.root.required_components
    if type(reqComps) == "table" then
        for _, compName in ipairs(reqComps) do
            local _, err = CallRegisteredTool("add_component", {
                owid = args.owid, libdir = args.libdir,
                prefab_uuid = prefabUuid, node_uuid = rootUuid,
                component_name = compName
            })
            if not err then
                report.components_added[#report.components_added + 1] = compName
            end
        end
    end

    local props = preset.root and preset.root.properties
    if type(props) == "table" then
        if args.name and args.name ~= "" then
            for _, componentName in ipairs({ "BlockEdit", "ItemEdit" }) do
                if type(props[componentName]) == "table" and props[componentName].name == nil then
                    props[componentName].name = args.name
                end
            end
        end
        for componentName, componentProps in pairs(props) do
            for propertyName, value in pairs(componentProps or {}) do
                local propResult, propErr = CallRegisteredTool("set_property", {
                    owid = args.owid, libdir = args.libdir,
                    prefab_uuid = prefabUuid, node_uuid = rootUuid,
                    component_name = componentName,
                    property_name = propertyName,
                    value = CopyPresetValue(value)
                })
                if propResult and type(propResult) == "table" and propResult.result then
                    local r = propResult.result
                    if r.applied ~= false then
                        report.properties_ok = report.properties_ok + 1
                    else
                        report.properties_failed = report.properties_failed + 1
                        report.warnings[#report.warnings + 1] = string.format("set_property %s.%s failed: %s",
                            componentName, propertyName, tostring(r.note or "unknown"))
                    end
                else
                    report.properties_failed = report.properties_failed + 1
                    report.warnings[#report.warnings + 1] = string.format("set_property %s.%s error: %s",
                        componentName, propertyName, tostring(propErr))
                end
            end
        end
    end

    local transform = preset.root and preset.root.transform
    if type(transform) == "table" then
        local tArgs = {
            owid = args.owid, libdir = args.libdir,
            prefab_uuid = prefabUuid, node_uuid = rootUuid
        }
        if transform.position then tArgs.position = Vec3ToArray(transform.position) end
        if transform.rotation then tArgs.rotation = Vec3ToArray(transform.rotation) end
        if transform.scale then tArgs.scale = Vec3ToArray(transform.scale) end
        local tResult, tErr = CallRegisteredTool("update_node", tArgs)
        if not tResult then
            report.warnings[#report.warnings + 1] = "set_transform failed: " .. tostring(tErr)
        end
    end

    ApplyPresetArrays(args, prefabUuid, rootUuid, preset, report)

    if args.validate ~= false then
        local valResult, valErr = CallRegisteredTool("validate_prefab", {
            owid = args.owid, libdir = args.libdir, prefab_uuid = prefabUuid
        })
        if valResult and valResult.result then
            local vr = valResult.result
            if vr.ok == false and args.save_on_validation_error ~= true then
                return {
                    ok = false,
                    preset_id = args.preset_id,
                    name = createArgs.name,
                    prefab = { uuid = prefabUuid, root_uuid = rootUuid },
                    validation = vr,
                    applied = report,
                    warnings = JsonArray(report.warnings),
                    saved = false,
                    save_skipped_reason = "validation failed"
                }
            end
        end
    end

    local saved = false
    if args.save ~= false then
        local saveResult, saveErr = CallRegisteredTool("save_prefab", {
            owid = args.owid, libdir = args.libdir, uuid = prefabUuid
        })
        saved = saveResult ~= nil
        if not saved then
            report.warnings[#report.warnings + 1] = "save_prefab failed: " .. tostring(saveErr)
        end
    end

    local acceptance = nil
    if args.accept == true then
        local acceptResult, acceptErr = CallRegisteredTool("accept_prefab", {
            owid = args.owid, libdir = args.libdir, uuid = prefabUuid
        })
        if acceptResult and acceptResult.result then
            acceptance = acceptResult.result
        else
            report.warnings[#report.warnings + 1] = "accept_prefab failed: " .. tostring(acceptErr)
        end
    end

    local waitResult = nil
    if args.wait_saved == true then
        -- wait_prefab_saved checks ScenePrefabMgr plus resource data for a
        -- prefab UUID; fall back to the resource wait_saved for builds without
        -- the bridged PrefabTools module/stubs.
        local waited, waitErr
        if MiniWorldMCP.tools.wait_prefab_saved ~= nil then
            waited, waitErr = CallRegisteredTool("wait_prefab_saved", {
                owid = args.owid, libdir = args.libdir, uuid = prefabUuid,
            })
        end
        if not waited then
            waited, waitErr = CallRegisteredTool("wait_saved", { uuid = prefabUuid })
        end
        if waited and waited.result then
            waitResult = waited.result
        else
            report.warnings[#report.warnings + 1] = "wait_saved failed: " .. tostring(waitErr)
        end
    end

    return {
        ok = true,
        preset_id = args.preset_id,
        name = createArgs.name,
        prefab = { uuid = prefabUuid, root_uuid = rootUuid },
        components_added = report.components_added,
        components_removed = report.components_removed,
        properties = { ok = report.properties_ok, failed = report.properties_failed },
        arrays = {
            ok = report.arrays_ok,
            failed = report.arrays_failed,
            results = report.arrays,
        },
        saved = saved,
        acceptance = acceptance,
        wait_saved = waitResult,
        wait_attempts = waitResult ~= nil and 1 or nil,
        warnings = JsonArray(report.warnings),
    }
end

MiniWorldMCP.register('create_from_preset', with_session(function(args)
    args = args or {}
    if not args.preset_id or args.preset_id == "" then
        return make_error("preset_id required")
    end

    if args.validate == nil then args.validate = true end
    if args.save == nil then args.save = true end

    local result, err = CreateFromPresetInternal(args)
    if not result then
        local code = "NOT_FOUND"
        if err and not string.find(err, "preset not found", 1, true)
            and not string.find(err, "unknown preset", 1, true) then
            code = "EXEC_FAILED"
        end
        return make_error(err, code)
    end
    if args.wait_saved == true and type(result.wait_saved) == "table"
        and result.wait_saved.ready ~= true then
        local prefabUuid = type(result.prefab) == "table" and result.prefab.uuid or nil
        local pool = rawget(_G, "threadpool")
        local hasWorker = type(pool) == "table" and type(pool.work) == "function"
            and type(pool.wait) == "function"
        if prefabUuid and prefabUuid ~= "" and hasWorker then
            return {
                __deferred = function(reply)
                    local okStart, started, startError = pcall(pool.work, pool, function()
                        local waitResult = result.wait_saved
                        local attempts = result.wait_attempts or 1
                        local timeout = tonumber(args.wait_timeout) or 10
                        if timeout <= 0 then timeout = 0.1 end
                        local maxAttempts = math.max(1, math.ceil(timeout / 0.05))
                        local pollFailed = nil
                        while type(waitResult) == "table" and waitResult.ready ~= true
                            and attempts < maxAttempts do
                            pool.wait(pool, 0.05)
                            attempts = attempts + 1
                            local waited, waitErr
                            if MiniWorldMCP.tools.wait_prefab_saved ~= nil then
                                waited, waitErr = CallRegisteredTool("wait_prefab_saved", {
                                    owid = args.owid,
                                    libdir = args.libdir,
                                    uuid = prefabUuid,
                                })
                            end
                            if not waited then
                                waited, waitErr = CallRegisteredTool("wait_saved", {
                                    uuid = prefabUuid,
                                })
                            end
                            if waited and waited.result then
                                waitResult = waited.result
                            else
                                pollFailed = waitErr or "wait_saved failed"
                                break
                            end
                        end
                        result.wait_attempts = attempts
                        result.wait_saved = waitResult
                        if type(waitResult) == "table" and waitResult.ready == true then
                            result.waited = true
                        else
                            result.waited = false
                            local reason = pollFailed
                                or ("wait_saved timed out after " .. tostring(attempts)
                                    .. " attempts")
                            result.warnings[#result.warnings + 1] = reason
                        end
                        reply(make_success(result))
                    end)
                    if not okStart or started == false then
                        reply(make_error("preset wait worker failed to start: "
                            .. tostring(startError or started), "EXEC_FAILED"))
                    end
                end,
            }
        end
    end
    return make_success(result)
end))

MiniWorldMCP.register('create_preset_batch', with_session(function(args)
    args = args or {}
    if type(args.items) ~= "table" then
        return make_error("items array required")
    end

    local maxItems = tonumber(args.max_items or 10) or 10
    if maxItems < 1 then maxItems = 1 end
    if maxItems > 10 then maxItems = 10 end
    if #args.items > maxItems then
        return make_error("too many items; max_items=" .. tostring(maxItems))
    end

    local out = {
        ok = true,
        max_items = maxItems,
        summary = { failed = 0, created = 0, total = 0 },
        items = {},
        warnings = {}
    }
    local continueOnError = args.continue_on_error ~= false
    local namePrefix = args.name_prefix
    local batchItemArgs = {}

    for index, item in ipairs(args.items) do
        item = CopyPresetValue(item or {})
        item.owid = item.owid or args.owid
        item.libdir = item.libdir or args.libdir
        batchItemArgs[index] = { owid = item.owid, libdir = item.libdir }
        if item.validate == nil then item.validate = args.validate end
        if item.save == nil then item.save = args.save end
        if item.accept == nil then item.accept = args.accept end
        if item.wait_saved == nil then item.wait_saved = args.wait_saved end
        if item.allow_open_editor == nil then item.allow_open_editor = args.allow_open_editor end
        if (item.name == nil or item.name == "")
            and namePrefix ~= nil and namePrefix ~= "" then
            local suffix = item.name_suffix or ("_" .. SanitizePresetId(item.preset_id))
            item.name = namePrefix .. suffix
        end

        local report
        local ok, resultOrErr = pcall(function()
            return CreateFromPresetInternal(item)
        end)

        if ok and resultOrErr and type(resultOrErr) == "table" then
            report = resultOrErr
        else
            report = {
                ok = false,
                preset_id = item.preset_id,
                error = tostring(resultOrErr)
            }
        end

        out.summary.total = out.summary.total + 1
        if report.ok then
            out.summary.created = out.summary.created + 1
        else
            out.summary.failed = out.summary.failed + 1
            out.ok = false
        end

        out.items[#out.items + 1] = report

        if not report.ok and not continueOnError then
            out.warnings[#out.warnings + 1] = "batch stopped at item " .. tostring(index)
            break
        end
    end

    local pending = {}
    if args.wait_saved == true then
        for index, report in ipairs(out.items) do
            local waitResult = report.wait_saved
            local prefabUuid = type(report.prefab) == "table" and report.prefab.uuid or nil
            if report.ok and type(waitResult) == "table" and waitResult.ready ~= true
                and prefabUuid and prefabUuid ~= "" then
                local itemArgs = batchItemArgs[index] or {}
                pending[#pending + 1] = {
                    report = report,
                    uuid = prefabUuid,
                    owid = itemArgs.owid or args.owid,
                    libdir = itemArgs.libdir or args.libdir,
                }
            end
        end
    end
    out.items = JsonArray(out.items)
    out.warnings = JsonArray(out.warnings)
    local pool = rawget(_G, "threadpool")
    local hasWorker = type(pool) == "table" and type(pool.work) == "function"
        and type(pool.wait) == "function"
    if #pending > 0 and hasWorker then
        return {
            __deferred = function(reply)
                local okStart, started, startError = pcall(pool.work, pool, function()
                    local timeout = tonumber(args.wait_timeout) or 10
                    if timeout <= 0 then timeout = 0.1 end
                    local maxAttempts = math.max(1, math.ceil(timeout / 0.05))
                    local rounds = 0
                    while #pending > 0 and rounds < maxAttempts do
                        rounds = rounds + 1
                        local nextPending = {}
                        for _, entry in ipairs(pending) do
                            local report = entry.report
                            if type(report.wait_saved) == "table"
                                and report.wait_saved.ready == true then
                                report.waited = true
                            else
                                local waited, waitErr = PresetWaitSavedOnce(entry, entry.uuid)
                                report.wait_attempts = (report.wait_attempts or 1) + 1
                                if waited and waited.result then
                                    report.wait_saved = waited.result
                                    if report.wait_saved.ready == true then
                                        report.waited = true
                                    else
                                        nextPending[#nextPending + 1] = entry
                                    end
                                else
                                    report.waited = false
                                    report.wait_error = tostring(waitErr or "wait_saved failed")
                                    report.warnings[#report.warnings + 1] = report.wait_error
                                end
                            end
                        end
                        pending = nextPending
                        if #pending > 0 then pool.wait(pool, 0.05) end
                    end
                    for _, entry in ipairs(pending) do
                        local report = entry.report
                        report.waited = false
                        report.warnings[#report.warnings + 1] =
                            "wait_saved timed out after " .. tostring(report.wait_attempts or 1)
                            .. " attempts"
                    end
                    reply(make_success(out))
                end)
                if not okStart or started == false then
                    reply(make_error("preset wait worker failed to start: "
                        .. tostring(startError or started), "EXEC_FAILED"))
                end
            end,
        }
    end
    return make_success(out)
end))
M.LoadPresetDef = LoadPresetDef
M.CallRegisteredTool = CallRegisteredTool
