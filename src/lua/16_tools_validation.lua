-- 16_tools_validation.lua — validation + acceptance tools
-- Dependencies: 00_util (make_success, make_error), 02_session (Resolver, with_session), 01_registry (MiniWorldMCP)
-- Registers: validate_prefab, accept_prefab, accept_resources_by_prefix, run_acceptance_batch

 ---------------------------------------------------------------------------
-- Tools: validate_prefab
---------------------------------------------------------------------------

local MiniWorldMCP = M.MiniWorldMCP
local make_success = M.make_success
local make_error = M.make_error
local with_session = M.with_session
local Resolver = M.Resolver
local error_code_for = M.error_code_for
local LoadPresetDef = M.LoadPresetDef
local CallRegisteredTool = M.CallRegisteredTool
local JsonArray = M.JsonArray

MiniWorldMCP.register('validate_prefab', with_session(function(args)
    args = args or {}
    local prefab, err, libdir = Resolver.ResolvePrefab(args)
    if not prefab then return make_error(err, error_code_for(err)) end

    local mgr = Resolver.GetPrefabMgr()

    local report = { errors = {}, warnings = {}, info = {} }

    local function pushIssue(bucket, code, path, message)
        bucket[#bucket + 1] = { code = code, path = path, message = message }
    end

    local knownComponents = {}
    local SchemaExporter = UGCGetInst("SchemaExporter")
    if SchemaExporter and type(SchemaExporter.BuildComponentCatalog) == "function" then
        local catalog = SchemaExporter:BuildComponentCatalog()
        if catalog then
            for name in pairs(catalog) do knownComponents[name] = true end
        end
    end

    local knownDataTypes = {}
    if SceneTreeDefine and SceneTreeDefine.DataType then
        for _, cfg in pairs(SceneTreeDefine.DataType) do
            if cfg and cfg.type then knownDataTypes[cfg.type] = true end
        end
    end

    if not prefab.root then
        pushIssue(report.warnings, "no_root", "/", "prefab has no root node")
    end
    if not prefab.uuid or prefab.uuid == "" then
        pushIssue(report.errors, "missing_prefab_uuid", "/", "prefab.uuid is empty")
    end
    if not prefab.classType then
        pushIssue(report.warnings, "missing_classType", "/", "prefab.classType is nil")
    end

    local seenUUID = {}
    local nodeCount = 0
    local componentCount = 0
    local referCount = 0

    local function walk(node, path)
        if not node then return end
        nodeCount = nodeCount + 1
        local nodePath = path .. "/" .. (node.name or "?") .. "[" .. tostring(node.uuid or "?") .. "]"

        if node.uuid then
            if seenUUID[node.uuid] then
                pushIssue(report.errors, "duplicate_node_uuid", nodePath,
                    "node uuid appears more than once: " .. tostring(node.uuid))
            end
            seenUUID[node.uuid] = true
        else
            pushIssue(report.errors, "missing_node_uuid", nodePath, "node has no uuid")
        end

        if node.components then
            for i = 1, #node.components do
                local comp = node.components[i]
                componentCount = componentCount + 1
                local compPath = nodePath .. "/components[" .. (comp.__name__ or comp.name or "?") .. "]"
                local compName = comp.__name__ or comp.name
                if not compName or compName == "" then
                    pushIssue(report.errors, "missing_component_name", compPath, "component has no name")
                elseif next(knownComponents) ~= nil and not knownComponents[compName] then
                    pushIssue(report.warnings, "unknown_component", compPath,
                        "component name not in runtime whitelist: " .. compName)
                end
                if comp.properties then
                    for j = 1, #comp.properties do
                        local p = comp.properties[j]
                        local propPath = compPath .. "/" .. (p.name or "?")
                        if not p.__type__ then
                            pushIssue(report.warnings, "missing_property_type", propPath,
                                "property has no __type__")
                        elseif next(knownDataTypes) ~= nil and not knownDataTypes[p.__type__] then
                            pushIssue(report.errors, "illegal_property_type", propPath,
                                "unknown SceneData type: " .. tostring(p.__type__))
                        end
                    end
                end
            end
        end

        if node.prefabrefer then
            referCount = referCount + 1
            local referPath = nodePath .. "/prefabrefer"
            local target = node.prefabrefer.PrefabUUID
            if not target or target == "" then
                pushIssue(report.errors, "refer_no_target", referPath, "PrefabRefer has no PrefabUUID")
            else
                if target == prefab.uuid then
                    pushIssue(report.errors, "self_refer", referPath,
                        "PrefabRefer points to current prefab itself")
                end
                if libdir and mgr then
                    local tgt = mgr:GetPrefabByUUID(libdir, target)
                    if not tgt then
                        pushIssue(report.errors, "dangling_refer", referPath,
                            "target prefab not found in lib: " .. target)
                    elseif tgt.IsReferPrefab and tgt:IsReferPrefab(prefab.uuid) then
                        pushIssue(report.errors, "cyclic_refer", referPath,
                            "cycle: target prefab references current prefab")
                    end
                end
            end
        end

        if node.children then
            for i = 1, #node.children do walk(node.children[i], nodePath) end
        end
    end

    walk(prefab.root, "")

    report.info[#report.info + 1] = string.format(
        "scanned %d nodes, %d components, %d refers; %d errors, %d warnings",
        nodeCount, componentCount, referCount, #report.errors, #report.warnings)

    return make_success({
        ok = #report.errors == 0,
        counts = {
            nodes = nodeCount,
            components = componentCount,
            refers = referCount,
            errors = #report.errors,
            warnings = #report.warnings,
        },
        errors = JsonArray(report.errors),
        warnings = JsonArray(report.warnings),
        info = JsonArray(report.info),
    })
end))

 ---------------------------------------------------------------------------
-- Tools: accept (unified accept_prefab / accept_resources_by_prefix / run_acceptance_batch)
---------------------------------------------------------------------------

local function AcceptPrefabCheck(args)
    args = args or {}
    local report = {
        ok = true, failed_checks = 0, passed_checks = 0,
        kind = "prefab", uuid = args.uuid, name = args.name,
        checks = {}, errors = {}, warnings = {}
    }

    local expected = args.expected or {}
    if args.preset_id and args.preset_id ~= "" then
        local PresetDef = LoadPresetDef()
        local preset = PresetDef and PresetDef.Find(args.preset_id)
        if preset and type(preset.acceptance) == "table" then
            expected.ui_hint = expected.ui_hint or preset.acceptance.ui_hint
            expected.components = expected.components or preset.acceptance.expected_components
            expected.assetType = expected.assetType or preset.acceptance.expected_assetType
        end
    end

    local function addCheck(name, ok, detail)
        local check = { name = name, ok = ok == true }
        if type(detail) == "table" then
            for k, v in pairs(detail) do check[k] = v end
        elseif detail ~= nil then
            check.message = tostring(detail)
        end
        report.checks[#report.checks + 1] = check
        if check.ok then
            report.passed_checks = report.passed_checks + 1
        else
            report.failed_checks = report.failed_checks + 1
            report.errors[#report.errors + 1] = { check = name, message = check.message or "failed" }
        end
    end

    if (not report.uuid or report.uuid == "") and args.name and args.name ~= "" then
        local listResult = CallRegisteredTool("list_resources", {
            name = args.name, limit = 5
        })
        if listResult and listResult.result and listResult.result.resources then
            local res = listResult.result.resources[1]
            if res then
                report.uuid = res.uuid
                addCheck("list_resources_by_name", true, { total = listResult.result.total })
            else
                addCheck("list_resources_by_name", false, "not found")
            end
        end
    end

    if not report.uuid or report.uuid == "" then
        addCheck("prefab_identity", false, "uuid or resolvable name required")
        report.ok = false
        report.checks = JsonArray(report.checks)
        report.errors = JsonArray(report.errors)
        report.warnings = JsonArray(report.warnings)
        return report
    end

    local valResult, valErr = CallRegisteredTool("validate_prefab", {
        owid = args.owid, libdir = args.libdir, prefab_uuid = report.uuid
    })
    if valResult and valResult.result then
        local vr = valResult.result
        report.validation = vr
        addCheck("validate_prefab", vr.ok == true, {
            errors = vr.counts and vr.counts.errors,
            warnings = vr.counts and vr.counts.warnings
        })
    else
        addCheck("validate_prefab", false, valErr)
    end

    local waitResult, waitErr = CallRegisteredTool("wait_saved", {
        uuid = report.uuid
    })
    if waitResult and waitResult.result then
        addCheck("wait_saved", waitResult.result.ready == true, {
            ready = waitResult.result.ready, found = waitResult.result.found
        })
    else
        addCheck("wait_saved", false, waitErr)
    end

    local refersResult, refersErr = CallRegisteredTool("find_prefab_refers", {
        owid = args.owid, libdir = args.libdir, prefab_uuid = report.uuid
    })
    if refersResult and refersResult.result then
        local rr = refersResult.result
        local dangling = 0
        for _, ref in ipairs(rr.refers or {}) do
            if ref.dangling then dangling = dangling + 1 end
        end
        addCheck("find_prefab_refers", dangling == 0, {
            total = rr.total, dangling = dangling
        })
    else
        report.manual_required = true
        addCheck("find_prefab_refers", false, refersErr)
    end

    if args.include_components ~= false then
        local nodesResult, nodesErr = CallRegisteredTool("list_nodes", {
            owid = args.owid, libdir = args.libdir, prefab_uuid = report.uuid
        })
        if nodesResult and nodesResult.result then
            local nr = nodesResult.result
            report.root_uuid = nr.root_uuid
            addCheck("list_nodes", (nr.total or 0) > 0, {
                total = nr.total, root_uuid = nr.root_uuid
            })
            if nr.root_uuid then
                local compsResult, compsErr = CallRegisteredTool("list_node_components", {
                    owid = args.owid, libdir = args.libdir,
                    prefab_uuid = report.uuid,
                    node_uuid = nr.root_uuid
                })
                if compsResult and compsResult.result then
                    local cr = compsResult.result
                    report.components = cr.components
                    local compSet = {}
                    for _, c in ipairs(cr.components or {}) do
                        if c.name then compSet[c.name] = true end
                    end
                    local missing = {}
                    for _, name in ipairs(expected.components or {}) do
                        if not compSet[name] then missing[#missing + 1] = name end
                    end
                    addCheck("expected_components", #missing == 0, {
                        total = cr.total, missing = missing
                    })
                else
                    addCheck("list_node_components", false, compsErr)
                end
            end
        else
            addCheck("list_nodes", false, nodesErr)
        end
    end

    report.expected = expected
    report.ok = #report.errors == 0
    report.checks = JsonArray(report.checks)
    report.errors = JsonArray(report.errors)
    report.warnings = JsonArray(report.warnings)
    return report
end

local function AcceptResourceCheck(args, item)
    item = item or {}
    local report = {
        ok = true, failed_checks = 0, passed_checks = 0,
        kind = "resource", uuid = item.uuid, name = item.name,
        assetType = item.assetType, checks = {}, errors = {}, warnings = {}
    }

    local function addCheck(name, ok, detail)
        local check = { name = name, ok = ok == true }
        if type(detail) == "table" then
            for k, v in pairs(detail) do check[k] = v end
        elseif detail ~= nil then
            check.message = tostring(detail)
        end
        report.checks[#report.checks + 1] = check
        if check.ok then
            report.passed_checks = report.passed_checks + 1
        else
            report.failed_checks = report.failed_checks + 1
            report.errors[#report.errors + 1] = { check = name, message = check.message or "failed" }
        end
    end

    if item.uuid and item.uuid ~= "" then
        local waitResult = CallRegisteredTool("wait_saved", { uuid = item.uuid })
        if waitResult and waitResult.result then
            addCheck("wait_saved", waitResult.result.ready == true or waitResult.result.found == true, {
                ready = waitResult.result.ready, found = waitResult.result.found
            })
        else
            addCheck("wait_saved", false, "resource not found")
        end
    end

    report.ok = #report.errors == 0
    report.checks = JsonArray(report.checks)
    report.errors = JsonArray(report.errors)
    report.warnings = JsonArray(report.warnings)
    return report
end

MiniWorldMCP.register('accept_prefab', with_session(function(args)
    return make_success(AcceptPrefabCheck(args or {}))
end))

MiniWorldMCP.register('accept_resources_by_prefix', with_session(function(args)
    args = args or {}
    if not args.name_prefix or args.name_prefix == "" then
        return make_error("name_prefix required")
    end

    local listResult, listErr = CallRegisteredTool("list_resources", {
        name_prefix = args.name_prefix,
        asset_kind = args.asset_kind,
        dedupe = args.dedupe,
        limit = args.limit or 100
    })
    if not listResult then
        return make_error("list_resources failed: " .. tostring(listErr))
    end

    local resources = listResult.result and listResult.result.resources or {}
    local out = {
        ok = true,
        name_prefix = args.name_prefix,
        total = #resources,
        summary = { passed = 0, failed = 0, manual_required = 0, total = 0 },
        resources = {}
    }

    for _, resource in ipairs(resources) do
        local itemReport
        local assetType = resource.assetType or ""
        local assetTypeId = resource.assetTypeId
        local uiTypeId = _G.UgcAssetType and (_G.UgcAssetType.UITEPLATE or _G.UgcAssetType.UITEMPLATE)
        local isUiProject = assetTypeId ~= nil and uiTypeId ~= nil and assetTypeId == uiTypeId
            or resource.firstClassify == 5

        if assetType == "PREFAB" and not isUiProject and args.include_prefabs ~= false then
            itemReport = AcceptPrefabCheck({
                owid = args.owid, libdir = args.libdir,
                uuid = resource.uuid, name = resource.name
            })
        elseif (assetType ~= "PREFAB" or isUiProject) and args.include_non_prefabs ~= false then
            itemReport = AcceptResourceCheck(args, {
                uuid = resource.uuid, name = resource.name, assetType = assetType
            })
        else
            itemReport = { ok = true, skipped = true, uuid = resource.uuid, name = resource.name,
                assetType = assetType, checks = {}, errors = {}, warnings = { "skipped" } }
        end

        out.summary.total = out.summary.total + 1
        if itemReport.manual_required then
            out.summary.manual_required = out.summary.manual_required + 1
        end
        if itemReport.ok then
            out.summary.passed = out.summary.passed + 1
        else
            out.summary.failed = out.summary.failed + 1
            out.ok = false
        end
        out.resources[#out.resources + 1] = itemReport
    end

    if args.strict == true and out.summary.manual_required > 0 then
        out.ok = false
    end
    out.resources = JsonArray(out.resources)
    return make_success(out)
end))

MiniWorldMCP.register('run_acceptance_batch', with_session(function(args)
    args = args or {}
    if type(args.items) ~= "table" then
        return make_error("items array required")
    end

    local out = {
        ok = true,
        summary = { passed = 0, failed = 0, total = 0 },
        items = {}
    }

    for _, item in ipairs(args.items) do
        item = item or {}
        item.owid = item.owid or args.owid
        item.libdir = item.libdir or args.libdir

        local report
        if item.kind == "prefab" or item.assetType == "PREFAB" then
            report = AcceptPrefabCheck(item)
        else
            report = AcceptResourceCheck(args, item)
        end

        out.summary.total = out.summary.total + 1
        if report.ok then
            out.summary.passed = out.summary.passed + 1
        else
            out.summary.failed = out.summary.failed + 1
            out.ok = false
        end

        if args.include_details == false then
            out.items[#out.items + 1] = {
                ok = report.ok, uuid = report.uuid, name = report.name,
                assetType = report.assetType, errors = report.errors,
                warnings = report.warnings
            }
        else
            out.items[#out.items + 1] = report
        end
    end

    if args.strict == true then
        for _, item in ipairs(out.items) do
            if item.manual_required then out.ok = false end
        end
    end
    out.items = JsonArray(out.items)
    return make_success(out)
end))
