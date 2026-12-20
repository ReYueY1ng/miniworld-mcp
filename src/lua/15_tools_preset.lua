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

    if type(args.overrides) == "table" then
        preset = CopyPresetValue(preset)
        preset.root = preset.root or {}
        if type(args.overrides.required_components) == "table" then
            preset.root.required_components = preset.root.required_components or {}
            for _, comp in ipairs(args.overrides.required_components) do
                preset.root.required_components[#preset.root.required_components + 1] = comp
            end
        end
        if type(args.overrides.properties) == "table" then
            preset.root.properties = preset.root.properties or {}
            for compName, compProps in pairs(args.overrides.properties) do
                preset.root.properties[compName] = preset.root.properties[compName] or {}
                for propName, propVal in pairs(compProps or {}) do
                    preset.root.properties[compName][propName] = CopyPresetValue(propVal)
                end
            end
        end
        if type(args.overrides.transform) == "table" then
            preset.root.transform = preset.root.transform or {}
            for k, v in pairs(args.overrides.transform) do
                preset.root.transform[k] = CopyPresetValue(v)
            end
        end
    end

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
        arrays_ok = 0, arrays_failed = 0,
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
        saved = saved,
        acceptance = acceptance,
        wait_saved = waitResult,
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

    for index, item in ipairs(args.items) do
        item = CopyPresetValue(item or {})
        item.owid = item.owid or args.owid
        item.libdir = item.libdir or args.libdir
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

    out.items = JsonArray(out.items)
    out.warnings = JsonArray(out.warnings)
    return make_success(out)
end))
M.LoadPresetDef = LoadPresetDef
M.CallRegisteredTool = CallRegisteredTool
