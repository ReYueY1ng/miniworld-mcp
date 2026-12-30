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
local JsonArray = M.JsonArray

local contract = M.tool_contract or { tools = {} }
local tools = contract.tools or {}

-- SkillTools owns a Skill session that is separate from the prefab session.
local SKILL_MODULES = {
    ["luascript.ugc.mcp.tools.SkillTools"] = true,
}

-- Read-only catalog queries that never touch the Skill config backend.
local SKILL_SESSION_EXEMPT = {
    list_skill_capabilities = true,
    list_timeline_node_types = true,
    get_timeline_node_schema = true,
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

local load_tool

local function mapped_with_upstream(message, mapped, business_code, code)
    local out = make_error(message, mapped)
    out.error.upstream_code = business_code ~= nil and business_code or code
    out.error.upstream_message = message
    return out
end

local function map_business_failure(upper_business, lower_message)
    if contains(upper_business, "CHILD_CAPACITY") or contains(lower_message, "no available slot") then
        return "VALIDATION_FAILED"
    end
    if contains(lower_message, "create prefab returned nil") then
        return "NOT_FOUND"
    end
    if contains(upper_business, "REVISION") or contains(lower_message, "revision") then
        return "REVISION_MISMATCH"
    end
    if contains(upper_business, "CONFIRM") or contains(lower_message, "requires confirm=true") then
        return "CONFIRM_REQUIRED"
    end
    if contains(upper_business, "SESSION") and contains(upper_business, "UNAVAILABLE") then
        return "SESSION_UNAVAILABLE"
    end
    if contains(lower_message, "skill session") or contains(lower_message, "session is not initialized") then
        return "SESSION_UNAVAILABLE"
    end
    if contains(upper_business, "NOT_FOUND") or contains(upper_business, "NOT_PRESENT") then
        return "NOT_FOUND"
    end
    if contains(lower_message, "not found") or contains(lower_message, "not present in the catalog")
        or contains(lower_message, "not resolvable") or contains(lower_message, "does not exist") then
        return "NOT_FOUND"
    end
    if upper_business == "AI_MODULE_UNAVAILABLE" then
        return "EXEC_FAILED"
    end
    if contains(upper_business, "AI_TREE_EDITOR_")
        or contains(lower_message, "not open in the editor")
        or contains(lower_message, "editor conflict")
        or contains(lower_message, "project_is_dirty")
        or contains(lower_message, "project is dirty") then
        return "VALIDATION_FAILED"
    end
    if contains(upper_business, "VALIDATION_FAILED") or contains(lower_message, "validation failed") then
        return "VALIDATION_FAILED"
    end
    if contains(upper_business, "UNSUPPORTED") or contains(lower_message, "not supported") then
        return "NOT_SUPPORTED"
    end
    if contains(upper_business, "INVALID") or contains(upper_business, "EXISTS")
        or contains(upper_business, "REQUIRED") or contains(upper_business, "MISSING")
        or contains(upper_business, "MISMATCH") then
        return "INVALID_PARAMS"
    end
    if contains(lower_message, "unknown ui_type") or contains(lower_message, "unsupported property")
        or contains(lower_message, "unknown parameter") or contains(lower_message, "unknown action")
        or contains(lower_message, "must be a ") or contains(lower_message, "must be an ")
        or contains(lower_message, "is not allowed") then
        return "INVALID_PARAMS"
    end
    return nil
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

    local raw_code = code == nil and "" or tostring(code)
    local business_text = business_code == nil and "" or tostring(business_code)
    local upper_business = string.upper(business_text)
    local lower_message = string.lower(message)
    if contains(upper_business, "CHILD_CAPACITY") or contains(lower_message, "no available slot") then
        local details = {}
        if type(data) == "table" then
            for key, value in pairs(data) do
                if key ~= "code" and key ~= "message"
                    and (type(value) == "number" or type(value) == "string" or type(value) == "boolean") then
                    details[#details + 1] = tostring(key) .. "=" .. tostring(value)
                end
            end
        end
        if #details > 0 then
            table.sort(details)
            message = message .. " (" .. table.concat(details, ", ") .. ")"
        end
    end
    if contains(lower_message, "node_uuid not found")
        or contains(lower_message, "node not found") then
        return mapped_with_upstream(message, "NOT_FOUND", business_code, code)
    end

    local mapped = RPC_CODE_MAP[raw_code] or RPC_CODE_MAP[business_text]
    if mapped ~= nil then
        return mapped_with_upstream(message, mapped, business_code, code)
    end

    local upper_code = string.upper(raw_code)
    local revision = contains(upper_code, "REVISION")
        or contains(upper_business, "REVISION")
        or contains(lower_message, "revision")
    if revision then
        return mapped_with_upstream(message, "REVISION_MISMATCH", business_code, code)
    end
    local session_missing = contains(upper_code, "SESSION_UNAVAILABLE")
        or contains(upper_business, "SESSION_UNAVAILABLE")
        or contains(lower_message, "skill session")
        or contains(lower_message, "session is not initialized")
        or contains(lower_message, "already opening a project")
    if session_missing then
        return mapped_with_upstream(message, "SESSION_UNAVAILABLE", business_code, code)
    end
    local business_mapped = map_business_failure(upper_business, lower_message)
    if business_mapped ~= nil then
        return mapped_with_upstream(message, business_mapped, business_code, code)
    end
    if contains(lower_message, "not resolvable")
        or contains(lower_message, "not found")
        or contains(lower_message, "does not exist") then
        return make_error(message, "NOT_FOUND")
    end

    local out = make_error(message, "UPSTREAM_ERROR")
    out.error.upstream_code = business_code ~= nil and business_code or code
    out.error.upstream_message = message
    return out
end

local AI_VAR_TYPE_ALIASES = {
    number = 1005, num = 1005, int = 1005, integer = 1005, float = 1005,
    string = 1010, str = 1010, text = 1010,
    bool = 1014, boolean = 1014,
    vector3 = 1002, vec3 = 1002, position = 1002,
    area = 1001, effect = 1045, block = 1025, item = 1028,
    mobtype = 1032, mob = 1031, player = 1018, sound = 1046,
    arraynumber = 1064, arraystring = 1065, arraybool = 1066,
    arrayblock = 1067, arrayitem = 1068, arraymobtype = 1069, arraysound = 3078,
}

local function normalize_ai_var_type(args)
    if type(args) ~= "table" or args.var_type == nil then return args end
    local raw = args.var_type
    local value = raw
    if type(raw) == "string" then
        local key = string.lower(string.gsub(raw, "[%s_%-]", ""))
        value = AI_VAR_TYPE_ALIASES[key] or tonumber(raw)
    end
    if type(value) ~= "number" or value ~= math.floor(value) then
        return nil, "var_type must be a numeric AIDefine.VarDatacfg key or a type name (number, string, bool, ...)"
    end
    local define = rawget(_G, "AIDefine")
    local catalog = type(define) == "table" and define.VarDatacfg or nil
    if type(catalog) == "table" and catalog[value] == nil then
        return nil, string.format(
            "var_type %s is not defined by AIDefine.VarDatacfg; use e.g. 1005 (number), 1010 (string), 1014 (bool)",
            tostring(value))
    end
    local copy = {}
    for key, item in pairs(args) do copy[key] = item end
    copy.var_type = value
    return copy
end

local function resolve_ai_project(args)
    local okResolver, resolver = pcall(require, "luascript.ugc.mcp.tools.AITreeResolver")
    if okResolver and type(resolver) == "table" and type(resolver.ResolveProject) == "function" then
        local ok, project = pcall(resolver.ResolveProject, {}, {
            project_uuid = args.tree_uuid,
            owid = args.owid,
            write = true,
        })
        if ok and project then return project end
    end
    local getter = rawget(_G, "GetInst")
    if type(getter) ~= "function" then return nil end
    local okMgr, mgr = pcall(getter, "AIProjectManager")
    if not okMgr or type(mgr) ~= "table" then return nil end
    local libdir = args.libdir
    if (not libdir or libdir == "") and type(mgr.LibDB) == "table" then
        for dir, libs in pairs(mgr.LibDB) do
            if type(libs) == "table" then
                for _, project in pairs(libs) do
                    local uuid = type(project) == "table"
                        and (project.uuid or (project.GetUUID and project:GetUUID())) or nil
                    if uuid ~= nil and tostring(uuid) == tostring(args.tree_uuid) then
                        libdir = dir
                        break
                    end
                end
            end
            if libdir and libdir ~= "" then break end
        end
    end
    libdir = libdir or mgr.curLibdir
    if libdir and type(mgr.GetProjectByUUID) == "function" then
        local ok, project = pcall(function() return mgr:GetProjectByUUID(libdir, args.tree_uuid) end)
        if ok and project then return project end
    end
    return nil
end

local function build_tool3_blackboard_property(bb, varType, name, defaultValue, uuid)
    local property
    local getter = rawget(_G, "GetInst")
    local ok = false
    if type(getter) == "function" then
        ok = pcall(function()
            local selectorData = getter("VisualCodeSelectorVarlibData")
            local templetCfg = selectorData and selectorData.GetCheckTypeByNameID
                and selectorData:GetCheckTypeByNameID(varType)
            if templetCfg == nil then error("check type missing") end
            local attrDef = rawget(_G, "UGCAttributeEditorDef")
            local paramMgr = getter("UGCAttributeEditorParamMgr")
            local paramHelper = rawget(_G, "ParamHelper")
            if not attrDef or not paramMgr or not paramHelper then error("param helpers missing") end
            property = paramMgr:NewDataByEnum(
                paramHelper.CheckTypeToEnum(templetCfg), attrDef.scene.AI)
            if type(property) ~= "table" then error("property unavailable") end
            if paramMgr.FillParamConfig then
                local typeDef = rawget(_G, "ParamTypeDef")
                local preview = typeDef and typeDef.PropertyType and typeDef.PropertyType.TriggerPreview or 1
                paramMgr:FillParamConfig(property, {}, preview)
            end
        end)
    end
    bb.propertys = bb.propertys or {}
    if not ok or type(property) ~= "table" then
        local id = 1
        while bb.propertys[id] ~= nil do id = id + 1 end
        local define = rawget(_G, "AIDefine")
        local cfg = type(define) == "table" and define.VarDatacfg and define.VarDatacfg[varType] or nil
        property = {
            propertyId = id,
            type = (cfg and (cfg.checktype or cfg.type)) or 6,
            varType = varType,
            displayName = name,
            default = defaultValue,
            uuid = uuid,
        }
    end
    property.displayName = name
    property.default = defaultValue
    property.uuid = uuid
    property.varType = varType
    if property.propertyId == nil then
        local id = 1
        while bb.propertys[id] ~= nil do id = id + 1 end
        property.propertyId = id
    end
    bb.propertys[property.propertyId] = property
    return property.propertyId
end

local function compute_ai_revision(project)
    local okMod, mod = pcall(require, "luascript.ugc.mcp.tools.AITreeEditingAdapter")
    if okMod and type(mod) == "table" and type(mod.new) == "function" then
        local ok, revision = pcall(function()
            local adapter = mod.new({ project = project, catalog = { nodes = {} } })
            return adapter:GetRevision()
        end)
        if ok then return revision end
    end
    return nil
end

local function fallback_blackboard_create(args, err)
    local message = type(err) == "table" and tostring(err.message or "") or tostring(err or "")
    local lower = string.lower(message)
    if not (contains(lower, "blackboard rejected")
        or contains(lower, "tool3 blackboard property")
        or contains(lower, "blackboard creation api")
        or contains(lower, "blackboard did not persist")) then
        return nil
    end
    local project = resolve_ai_project(args)
    if not project or type(project.blackboard) ~= "table" then return nil end
    local bb = project.blackboard
    if type(bb.CreateVariable) ~= "function" then return nil end
    local called, uuid = pcall(function()
        return bb:CreateVariable(args.var_type, args.name, args.default_value, args.uuid)
    end)
    if not called or uuid == nil or uuid == false or uuid == "" then return nil end

    local tool3 = false
    local getter = rawget(_G, "UGCGetInst")
    if type(getter) == "function" then
        local okMgr, mgr = pcall(getter, "UGCMgr")
        if okMgr and type(mgr) == "table" and type(mgr.CurWorldIsTool3) == "function" then
            local ok, value = pcall(function() return mgr:CurWorldIsTool3() end)
            tool3 = ok and value == true
        end
    end
    if tool3 then
        build_tool3_blackboard_property(bb, args.var_type, args.name, args.default_value, uuid)
    end
    local revision = compute_ai_revision(project) or args.expected_revision
    pcall(function()
        project.dirty = true
        if type(project.SetDirty) == "function" then project:SetDirty(true) end
    end)
    return {
        ok = true,
        variable_uuid = uuid,
        tree_uuid = args.tree_uuid,
        previous_revision = args.expected_revision,
        revision = revision,
        dirty = true,
        saved = false,
        changed_node_uuids = {},
        warnings = {},
        fallback = "direct_blackboard_create",
    }
end

local function fallback_arrange_to_finalize(name, args, result)
    if name ~= "arrange_ai_tree" or type(result) ~= "table" or result.__rpc_error == nil then
        return nil
    end
    local err = result.__rpc_error
    local data = type(err.data) == "table" and err.data or {}
    local code = data.code ~= nil and tostring(data.code) or ""
    local message = tostring(err.message or "")
    if code ~= "AI_TREE_EDITOR_NOT_READY" and not contains(string.lower(message), "not open in the editor") then
        return nil
    end
    local entry = tools["finalize_ai_tree"]
    if type(entry) ~= "table" then return nil end
    local def = load_tool(entry, "finalize_ai_tree")
    if not def then return nil end
    local finalizeArgs = {
        tree_uuid = args.tree_uuid,
        expected_revision = args.expected_revision,
        layout_mode = "headless_exact",
        save = false,
    }
    if args.owid ~= nil then finalizeArgs.owid = args.owid end
    local ok, finalized = pcall(def.run, finalizeArgs)
    if not ok or type(finalized) ~= "table" or finalized.__rpc_error ~= nil then
        return nil
    end
    finalized.fallback = "headless_finalize"
    finalized.arrange_fallback = true
    finalized.original_error = message
    return finalized
end

local function NormalizeUiTreeNode(node)
    if type(node) ~= "table" then return end
    if type(node.children) == "table" then
        for _, child in ipairs(node.children) do
            NormalizeUiTreeNode(child)
        end
        node.children = JsonArray(node.children)
    end
    if type(node.child_ids) == "table" then
        node.child_ids = JsonArray(node.child_ids)
    end
end

local function NormalizeUiTreeResult(result)
    if type(result) ~= "table" then return end
    NormalizeUiTreeNode(result.root)
end

local function NormalizeUiNodePayload(result)
    if type(result) ~= "table" then return end
    if type(result.root) == "table" then NormalizeUiTreeNode(result.root) end
    if type(result.node) == "table" then NormalizeUiTreeNode(result.node) end
    if result.child_ids ~= nil or result.children ~= nil then NormalizeUiTreeNode(result) end
end

local function NormalizeSetUiNodePropsResult(result)
    if type(result) ~= "table" then return result end
    local applied = result.applied
    local failed = result.failed
    if (type(applied) ~= "table" or next(applied) == nil)
        and type(failed) == "table" and next(failed) ~= nil then
        local first = failed[1]
        local detail = type(first) == "table"
            and tostring(first.error or first.property) or tostring(first)
        return make_error("no UI properties applied: " .. detail, "INVALID_PARAMS")
    end
    return result
end

local function ProbeEmitterRuntime()
    local ok, EmitterEdit = pcall(require, "luascript.ugc.framework.mod.emmiter.EmitterEdit")
    if not ok or type(EmitterEdit) ~= "table"
        or type(EmitterEdit.GetDefaultData) ~= "function" then
        return false, "EmitterEdit.GetDefaultData not available"
    end
    return true, nil
end

local function ProbeSkillService()
    local service = rawget(_G, "SkillConfigAssetService")
    if type(service) == "table" and type(service.GetInstancePtr) == "function" then
        local okInst, instance = pcall(function() return service:GetInstancePtr() end)
        if okInst then service = instance end
    end
    if service == nil then
        return false, "SkillConfigAssetService is not registered"
    end
    local okBridge, bridge = pcall(require, SKILL_CONFIG_BRIDGE)
    if not okBridge or type(bridge) ~= "table" or type(bridge.GetStatus) ~= "function" then
        return false, "SkillConfigBridge unavailable"
    end
    local okStatus, status = pcall(bridge.GetStatus)
    if okStatus and type(status) == "table" and status.ok == true then
        return true, nil
    end
    local reason = nil
    if okStatus and type(status) == "table" then
        reason = status.message or status.code
    elseif not okStatus then
        reason = tostring(status)
    end
    return false, reason or "Skill session is not initialized"
end

local function SkillCapabilityUnavailable(rpcError)
    local available, reason = ProbeSkillService()
    if not available and (type(reason) ~= "string" or reason == "") then
        reason = "Skill session is unavailable"
    end
    local detail = reason
    if detail == nil and type(rpcError) == "table" then
        local data = type(rpcError.data) == "table" and rpcError.data or nil
        detail = (data and (data.message or data.code)) or rpcError.message
    end
    detail = tostring(detail or "Skill session is unavailable")
    local entry = { available = false, status = "unavailable", reason = detail }
    return make_success({
        available = false,
        status = "unavailable",
        reason = detail,
        capabilities = {
            skill = entry,
            timeline = { available = false, status = "unavailable", reason = detail },
        },
    })
end

local UI_IMAGE_CATEGORY_NAME = {
    "icon", "label", "button", "panel", "background", "text", "border",
    "skybox", "filter", "blocktex", "fxtex",
}
local UI_IMAGE_CATEGORY_ALIAS = {
    ["边框"] = 7, ["文字"] = 6, ["背景图"] = 5, ["背景"] = 5,
    ["底板"] = 4, ["按钮"] = 3, ["标签"] = 2, ["图标"] = 1,
    fxtex = 11, blocktex = 10, filter = 9, skybox = 8, border = 7,
    text = 6, background = 5, panel = 4, button = 3, label = 2, icon = 1,
}

local function ListUiImagesWithOffset(args)
    local getter = rawget(_G, "GetDevUIResourceCsvCfg")
    if type(getter) ~= "function" then
        return make_error("GetDevUIResourceCsvCfg not available")
    end
    local cfg = getter()
    if not cfg or not cfg.getNum then
        return make_error("DevUIResource cfg not available")
    end
    local function field(def, ...)
        for _, key in ipairs({ ... }) do
            local value = def[key]
            if value ~= nil then return value end
        end
        return nil
    end
    local wantType = nil
    if args.category ~= nil and args.category ~= "" then
        if type(args.category) == "number" then
            wantType = args.category
        else
            wantType = UI_IMAGE_CATEGORY_ALIAS[tostring(args.category):lower()]
                or tonumber(args.category)
        end
        if not wantType then
            return make_error("unknown category: " .. tostring(args.category), "INVALID_PARAMS")
        end
    end
    local limit = tonumber(args.limit) or 100
    limit = math.max(1, math.min(limit, 500))
    local offset = tonumber(args.offset) or 0
    if offset < 0 then offset = 0 end
    offset = math.floor(offset)
    local nameFilter = args.name_contains and tostring(args.name_contains):lower() or nil
    local okDesc, descMap = pcall(require, "luascript.ugc.mcp.tools.UIImageDescriptions")
    if not okDesc or type(descMap) ~= "table" then descMap = nil end
    local list, total = {}, 0
    local num = cfg:getNum()
    for i = 0, num - 1 do
        local def = cfg:getByIndex(i)
        if def then
            local open = field(def, "Open", "open")
            local closed = open == 0 or open == "0" or open == false
            local typ = tonumber(field(def, "Type", "type"))
            if not closed and typ and (not wantType or typ == wantType) then
                local nm = tostring(field(def, "Name", "name") or "")
                local rid = tostring(field(def, "ID", "Id", "id"))
                local dd = descMap and descMap[rid]
                local hay = nm
                if dd then
                    hay = hay .. " " .. (dd.file or "") .. " " .. (dd.desc or "")
                end
                if not nameFilter or hay:lower():find(nameFilter, 1, true) then
                    total = total + 1
                    if total > offset and #list < limit then
                        list[#list + 1] = {
                            resId = rid,
                            name = nm,
                            file = dd and dd.file or field(def, "Resource", "resource"),
                            desc = dd and dd.desc or nil,
                            category = typ,
                            category_name = UI_IMAGE_CATEGORY_NAME[typ] or tostring(typ),
                        }
                    end
                end
            end
        end
    end
    return make_success({
        images = JsonArray(list),
        returned = #list,
        total = total,
        category = args.category,
        offset = offset,
        limit = limit,
    })
end

local CAPABILITY_TOOL_RENAMES = {
    list_map_resources = "list_resources",
    get_resource_info = "list_resources",
    wait_resource_saved = "wait_saved",
    delete_resource_asset = "delete_asset",
    create_ui_project = "ui_project",
    create_ai_tree = "ai_tree",
    create_script_component = "create_component",
    create_trigger_component = "create_component",
}

local function NormalizeCapabilityEntry(item)
    if type(item) ~= "table" then return end
    if type(item.name) == "string" and CAPABILITY_TOOL_RENAMES[item.name] then
        if item.name == "get_resource_info" then
            item.display = "Get one resource by uuid (list_resources uuid=...)"
        end
        item.name = CAPABILITY_TOOL_RENAMES[item.name]
    end
    if type(item.tool) == "string" and CAPABILITY_TOOL_RENAMES[item.tool] then
        item.tool = CAPABILITY_TOOL_RENAMES[item.tool]
    end
    if item.kind == "ui_project" then
        item.assetType = "UI"
    end
end

local function NormalizeCapabilityPayload(result)
    if type(result) ~= "table" then return end
    for _, field in ipairs({ "resource_tools", "editor_project_assets", "component_assets" }) do
        local list = result[field]
        if type(list) == "table" then
            for _, item in ipairs(list) do NormalizeCapabilityEntry(item) end
        end
    end
    local emitterOk, emitterErr = ProbeEmitterRuntime()
    result.runtime_probes = type(result.runtime_probes) == "table" and result.runtime_probes or {}
    result.runtime_probes.emitter = {
        available = emitterOk,
        reason = emitterOk and nil or emitterErr,
    }
    if type(result.config_assets) == "table" then
        for _, item in ipairs(result.config_assets) do
            if type(item) == "table" and item.kind == "emitter" then
                item.available = emitterOk
                item.status = emitterOk and "available" or "unavailable"
                item.reason = emitterOk and nil or emitterErr
                item.runtime_verified = true
            end
        end
    end
    if type(result.notes) == "table" then
        for i, note in ipairs(result.notes) do
            if type(note) == "string" then
                result.notes[i] = string.gsub(note, "wait_resource_saved", "wait_saved")
            end
        end
    end
end

local function LocalizeAiText(value)
    local numeric = nil
    if type(value) == "number" then
        numeric = value
    elseif type(value) == "string" and value:match("^%-?%d+$") then
        numeric = tonumber(value)
    end
    if numeric == nil then return value end
    local gets = rawget(_G, "GetS")
    if type(gets) ~= "function" then return value end
    local ok, text = pcall(gets, numeric)
    if ok and type(text) == "string" and text ~= "" then
        if text:find("\\n", 1, true) then
            text = text:gsub("\\n", "\n")
        end
        return text
    end
    return value
end

local function AiNodeCfg(node_type_id)
    if node_type_id == nil then return nil end
    local mgr = nil
    local getter = rawget(_G, "GetInst")
    if type(getter) == "function" then
        local ok, value = pcall(getter, "AIBlockCfgMgr")
        if ok then mgr = value end
    end
    if not mgr then
        local ugcGetter = rawget(_G, "UGCGetInst")
        if type(ugcGetter) == "function" then
            local ok, value = pcall(ugcGetter, "AIBlockCfgMgr")
            if ok then mgr = value end
        end
    end
    if type(mgr) ~= "table" or type(mgr.GetBlocDataByID) ~= "function" then return nil end
    local ok, cfg = pcall(function() return mgr:GetBlocDataByID(node_type_id) end)
    if ok and type(cfg) == "table" then return cfg end
    return nil
end

local function LocalizeAiNodeEntry(entry)
    if type(entry) ~= "table" then return end
    local raw_name = entry.name
    if type(raw_name) == "number"
        or (type(raw_name) == "string" and raw_name:match("^%-?%d+$")) then
        local translated = LocalizeAiText(raw_name)
        local name_text = type(translated) == "string" and translated ~= "" and translated or nil
        if not name_text then
            local cfg = AiNodeCfg(entry.node_type_id)
            if type(cfg) == "table" then
                for _, key in ipairs({ "defName", "name", "Name" }) do
                    local value = cfg[key]
                    if type(value) == "string" and value ~= "" then
                        name_text = value
                        break
                    end
                end
            end
        end
        if name_text then entry.name = name_text end
    end
    if entry.description ~= nil then
        entry.description = LocalizeAiText(entry.description)
    end
    local descText = entry.description
    local descIsZero = descText == nil or descText == 0 or descText == "0"
        or (type(descText) == "string" and descText:match("^%s*$"))
    if descIsZero then
        local cfg = AiNodeCfg(entry.node_type_id)
        local candidate = nil
        if type(cfg) == "table" then
            for _, key in ipairs({ "Notes", "Desc", "description", "SimpleDisplay" }) do
                local value = cfg[key]
                if type(value) == "string" and value ~= "" and value ~= "0" then
                    candidate = value
                    break
                end
            end
        end
        if candidate ~= nil then
            entry.description = LocalizeAiText(candidate)
        elseif type(entry.name) == "string" and entry.name ~= "" then
            entry.description = "AI 节点：" .. entry.name
        else
            entry.description = "AI 节点"
        end
    end
    if type(entry.parameters) == "table" then
        for _, parameter in ipairs(entry.parameters) do
            if type(parameter) == "table" then
                if parameter.name ~= nil then parameter.name = LocalizeAiText(parameter.name) end
                if parameter.description ~= nil then
                    parameter.description = LocalizeAiText(parameter.description)
                end
            end
        end
    end
end

local function LocalizeAiCatalogResult(name, result)
    if type(result) ~= "table" then return end
    if name == "list_ai_node_types" then
        for _, entry in ipairs(result.node_types or {}) do LocalizeAiNodeEntry(entry) end
    elseif name == "get_ai_node_schema" then
        LocalizeAiNodeEntry(result.schema)
    elseif name == "get_ai_tree" and type(result.schemas) == "table" then
        for _, schema in pairs(result.schemas) do LocalizeAiNodeEntry(schema) end
    end
end

local PREFAB_TEMPLATE_MODULE = "luascript.ugc.mcp.tools.PrefabTemplateTools"
local VALIDATION_TOOLS_MODULE = "luascript.ugc.mcp.tools.ValidationTools"
local PREFAB_VALIDATION_TOOLS = {
    create_prefab_from_template = true,
    create_block_prefab = true,
    create_item_prefab = true,
    create_object_prefab = true,
    create_official_prefab_copy = true,
}

local function NativeValidatePrefab(args)
    local native = MiniWorldMCP.tools and MiniWorldMCP.tools.validate_prefab
    if type(native) ~= "function" then return nil end
    local ok, envelope = pcall(native, args or {})
    if ok and type(envelope) == "table" and envelope.success == true
        and type(envelope.result) == "table" then
        return envelope.result
    end
    return nil
end

local function InstallNativePrefabValidation()
    local okModule, module = pcall(require, VALIDATION_TOOLS_MODULE)
    if not okModule or type(module) ~= "table"
        or type(module.validate_prefab) ~= "table" then
        return nil
    end
    local descriptor = module.validate_prefab
    local originalRun = descriptor.run
    if type(originalRun) ~= "function" then return nil end
    descriptor.run = function(args)
        local validation = NativeValidatePrefab(args)
        if validation ~= nil then return validation end
        return originalRun(args)
    end
    return function()
        descriptor.run = originalRun
    end
end

local function RecomputePrefabValidation(result, args)
    local uuid = type(result.prefab) == "table" and result.prefab.uuid or nil
    if uuid == nil then return result end
    local validation = NativeValidatePrefab({
        prefab_uuid = uuid,
        owid = args and args.owid,
        libdir = args and args.libdir,
    })
    if validation == nil then return result end
    result.validation = validation
    if validation.ok == false and result.saved == true then
        result.saved = false
        result.save = nil
        if result.note == nil then
            result.note = "validation failed; prefab was created in memory but was not saved"
        end
    end
    return result
end

local function AiParentInfo(treeUuid, parentUuid)
    local ok, module = pcall(require, "luascript.ugc.mcp.tools.AITreeTools")
    if not ok or type(module) ~= "table" then return nil end
    local def = module.get_ai_tree
    if type(def) ~= "table" or type(def.run) ~= "function" then return nil end
    local okRun, res = pcall(def.run, { tree_uuid = treeUuid })
    if not okRun or type(res) ~= "table" then return nil end
    local snapshot = type(res.snapshot) == "table" and res.snapshot or res
    local rootUuid = nil
    if type(snapshot.project) == "table" and type(snapshot.project.rootnode) == "table" then
        rootUuid = snapshot.project.rootnode.uuid
    end
    local node = nil
    if type(snapshot.node_db) == "table" then
        for _, entry in ipairs(snapshot.node_db) do
            local uuid = type(entry) == "table"
                and (entry.uuid or (type(entry.node) == "table" and entry.node.uuid)) or nil
            if uuid == parentUuid then
                node = type(entry.node) == "table" and entry.node or entry
                break
            end
        end
    end
    return node, rootUuid, snapshot, module
end

local function AiNodeTypeId(node)
    if type(node) ~= "table" then return nil end
    for _, key in ipairs({ "node_type_id", "Type", "ID", "id" }) do
        local value = node[key]
        if type(value) == "number" then return value end
    end
    return nil
end

local function AiCapacityMaxChildren(args)
    if type(args) ~= "table" or args.relation ~= "child" then return nil end
    local parentUuid = args.parent_uuid
    local treeUuid = args.tree_uuid
    if parentUuid == nil or treeUuid == nil then return nil end
    local node, rootUuid, _snapshot, module = AiParentInfo(treeUuid, parentUuid)
    if node == nil and rootUuid == nil then return nil end
    local nodeType = AiNodeTypeId(node)
    local cfg = AiNodeCfg(nodeType)
    if type(cfg) == "table" and cfg.allow_multiple_children == true then
        local max = cfg.max_children or cfg.maxChildren or cfg.ChildCapacity
        if type(max) == "number" then return max end
    end
    if rootUuid ~= nil and tostring(parentUuid) == tostring(rootUuid) then
        return 1
    end
    if nodeType == nil then return nil end
    if type(module) == "table" and type(module.get_ai_node_schema) == "table"
        and type(module.get_ai_node_schema.run) == "function" then
        local okS, schemaRes = pcall(module.get_ai_node_schema.run, {
            node_type_id = nodeType,
        })
        if okS and type(schemaRes) == "table" then
            local schema = type(schemaRes.schema) == "table" and schemaRes.schema or schemaRes
            if type(schema.max_children) == "number" then return schema.max_children end
        end
    end
    if type(cfg) == "table" then
        local max = cfg.max_children or cfg.maxChildren or cfg.ChildCapacity
        if type(max) == "number" then return max end
    end
    return nil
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
                if not (key == "offset" and entry.name == "list_ui_images") then
                    return false, "unknown parameter: " .. tostring(key)
                end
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

local function skill_failure_reason(base, status)
    local details = {}
    local function add(text)
        if type(text) ~= "string" or text == "" then return end
        for _, existing in ipairs(details) do
            if existing == text then return end
        end
        details[#details + 1] = text
    end
    if type(status) == "table" then
        add(status.message)
        add(status.code)
    end
    if type(M.get_skill_session_status) == "function" then
        local ok, recorded = pcall(M.get_skill_session_status)
        if ok and type(recorded) == "table" then
            add(recorded.skill_session_error)
        end
    end
    if #details > 0 then
        return table.concat(details, " | ")
    end
    return base
end

local UI_TOOL_MODULE = "luascript.ugc.mcp.tools.UINodeTools"
local UI_MUTATION_TOOLS = {
    add_ui_node = true,
    remove_ui_node = true,
    move_ui_node = true,
    set_ui_node_props = true,
    set_ui_component_property = true,
}

local function ui_editor_visible()
    local ui = M.ui
    if not ui or type(ui.groot) ~= "function" or type(ui.call) ~= "function" then
        return false
    end
    local root = ui.groot()
    if not root then return false end
    local stack = { { node = root, depth = 0 } }
    while #stack > 0 do
        local item = table.remove(stack)
        if item.depth <= 5 then
            if ui.name(item.node) == "UIEditorNode" then
                return ui.call(item.node, "isVisible") ~= false
            end
            local count = ui.call(item.node, "numChildren") or 0
            if count > 0 and count <= 500 then
                for index = 0, count - 1 do
                    local child = ui.call(item.node, "getChildAt", index)
                    if child then
                        stack[#stack + 1] = { node = child, depth = item.depth + 1 }
                    end
                end
            end
        end
    end
    return false
end

local function ensure_ui_editable(uiid, tool_name)
    if type(uiid) ~= "string" or uiid == "" then
        return true
    end
    local ok_def, ui_editor_def = pcall(require, "miniui.module.ugc.uieditor.base.UIEditorDef")
    if ok_def and type(ui_editor_def) == "table" and ui_editor_def.projectOpening == true then
        return false, "UI project is opening; retry shortly", "SESSION_UNAVAILABLE"
    end
    local get_inst = rawget(_G, "GetInst")
    local model = nil
    local mgr = type(get_inst) == "function" and get_inst("UIEditorModelManager") or nil
    if mgr then
        if type(mgr.getEditorModel) == "function" then
            local ok, value = pcall(mgr.getEditorModel, mgr, uiid)
            if ok then model = value end
        end
        if model == nil and type(mgr.getMapModel) == "function" then
            local ok, value = pcall(mgr.getMapModel, mgr, uiid)
            if ok then model = value end
        end
    end
    if model == nil then
        local ok_resolver, resolver = pcall(require, "luascript.ugc.mcp.tools.UIEditorResolver")
        if ok_resolver and type(resolver) == "table" and type(resolver.ResolveModel) == "function" then
            local ok_resolve, value = pcall(resolver.ResolveModel, uiid)
            if ok_resolve then model = value end
        end
    end
    if model == nil then
        return false, "UI project not resolvable or not open: " .. tostring(uiid), "NOT_FOUND"
    end
    local has_dev_root = false
    local root = nil
    if type(model.getUINodeData) == "function" then
        local ok_root, value = pcall(model.getUINodeData, model)
        if ok_root and value ~= nil and value.pDevUINode ~= nil then
            has_dev_root = true
            root = value
        end
    end
    if not has_dev_root then
        return false,
            "UI project is not open for editing; create it with open_editor=true before ui_node writes",
            "SESSION_UNAVAILABLE"
    end
    if not ui_editor_visible() then
        return false,
            "UI editor is not open; create the project with open_editor=true before ui_node writes",
            "SESSION_UNAVAILABLE"
    end
    if tool_name == "add_ui_node" then
        if type(root.children) ~= "table" or #root.children == 0 then
            return false,
                "UI project root is empty; create the project with a non-empty template (e.g. dialog_panel) before ui_node add",
                "SESSION_UNAVAILABLE"
        end
    end
    return true
end

local function first_line(text)
    local value = tostring(text)
    return value:match("^[^\n]*") or value
end

local function skill_session_ready()
    local ok, bridge = pcall(require, SKILL_CONFIG_BRIDGE)
    if not ok or type(bridge) ~= "table" or type(bridge.GetStatus) ~= "function" then
        return false, "Skill session is not initialized: " .. first_line(tostring(bridge))
    end
    local status_ok, status = pcall(bridge.GetStatus)
    if not (status_ok and type(status) == "table" and status.ok == true)
        and type(M.ensure_session) == "function" then
        pcall(M.ensure_session)
        status_ok, status = pcall(bridge.GetStatus)
    end
    if not status_ok or type(status) ~= "table" or status.ok ~= true then
        return false, skill_failure_reason("Skill session is not initialized", status)
    end
    return true
end

function load_tool(entry, name)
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

local function refresh_prefab_nodecount(result, args)
    local meta = result.prefab
    local uuid = meta.uuid or (args and args.uuid)
    if type(uuid) ~= "string" or uuid == "" then return end
    local get_inst = rawget(_G, "GetInst")
    local mgr = type(get_inst) == "function" and get_inst("ScenePrefabMgr") or nil
    if not mgr or type(mgr.GetPrefabByUUID) ~= "function" then return end
    local libdir = meta.libdir or (args and args.libdir)
    if not libdir and type(mgr.GenMapDefaultLibDir) == "function" then
        local owid = type(M.get_current_owid) == "function" and M.get_current_owid() or nil
        if owid and owid ~= 0 then
            local ok_dir, value = pcall(mgr.GenMapDefaultLibDir, mgr, owid)
            if ok_dir then libdir = value end
        end
    end
    if not libdir then return end
    local ok_prefab, prefab = pcall(mgr.GetPrefabByUUID, mgr, libdir, uuid)
    if not ok_prefab or not prefab or type(M.count_nodes) ~= "function" then return end
    local ok_count, count = pcall(M.count_nodes, prefab.root)
    if ok_count and type(count) == "number" then meta.nodecount = count end
end

local function init_session_payload(fallback_owid)
    local mgr = GetInst("ScenePrefabMgr")
    local owid = type(M.get_current_owid) == "function" and M.get_current_owid() or fallback_owid
    local libdir = nil
    local count = 0
    if mgr then
        if type(mgr.GenMapDefaultLibDir) == "function" and owid and owid ~= 0 then
            local ok_dir, value = pcall(mgr.GenMapDefaultLibDir, mgr, owid)
            if ok_dir then libdir = value end
        end
        if libdir and type(mgr.LibDB) == "table" and type(mgr.LibDB[libdir]) == "table" then
            for _ in pairs(mgr.LibDB[libdir]) do count = count + 1 end
        end
    end
    local skill_status = type(M.get_skill_session_status) == "function"
        and M.get_skill_session_status() or {}
    return {
        uin = mgr and mgr.uin or nil,
        owid = owid,
        libdir = libdir,
        prefab_count = count,
        skill_session = {
            ok = skill_status.skill_session == true,
            error = skill_status.skill_session_error,
        },
        skill_session_error = skill_status.skill_session_error,
    }
end

local function ui_editor_view()
    local dev = rawget(_G, "g_developerUI")
    if type(dev) == "table" then
        local node = dev.uiEditorNode
        if type(node) == "table" and node._exited ~= true then
            return node, dev
        end
    end
    return nil, dev
end

local function ui_model_manager()
    local getter = rawget(_G, "GetInst")
    if type(getter) ~= "function" then return nil end
    local ok, mgr = pcall(getter, "UIEditorModelManager")
    if ok and type(mgr) == "table" then return mgr end
    return nil
end

local function ui_close_pending()
    local mgr = ui_model_manager()
    if not mgr then return false end
    return mgr.isWaitingClose == true or mgr._pendingProjectClose ~= nil
end

local function ui_tree_node_count(node)
    if type(node) ~= "table" then return 0 end
    local count = 1
    for _, child in ipairs(node.children or {}) do
        count = count + ui_tree_node_count(child)
    end
    return count
end

local function ui_resolve_editor_model(uiid)
    if type(uiid) ~= "string" or uiid == "" then return nil end
    local okResolver, resolver = pcall(require, "luascript.ugc.mcp.tools.UIEditorResolver")
    if okResolver and type(resolver) == "table" and type(resolver.ResolveModel) == "function" then
        local ok, model = pcall(resolver.ResolveModel, uiid)
        if ok and type(model) == "table" then return model end
    end
    local mgr = ui_model_manager()
    if mgr and type(mgr.getEditorModel) == "function" then
        local ok, model = pcall(mgr.getEditorModel, mgr, uiid)
        if ok and type(model) == "table" then return model end
    end
    local view = ui_editor_view()
    if view and type(view.editCtr) == "table" and type(view.editCtr.model) == "table" then
        return view.editCtr.model
    end
    return nil
end

local function ui_exit_component_tree(compNode)
    if type(compNode) ~= "table" then return end
    local nodeData = compNode.nodeData
    if nodeData and type(nodeData.children) == "table" then
        for _, childData in ipairs(nodeData.children) do
            if childData and childData.pComponentNode then
                ui_exit_component_tree(childData.pComponentNode)
            end
        end
    end
    if type(compNode.baseOnExit) == "function" then
        pcall(compNode.baseOnExit, compNode)
    elseif type(compNode.OnExit) == "function" then
        pcall(compNode.OnExit, compNode)
    end
end

-- Rebuild the open UI editor canvas from the authoritative model data so MCP
-- mutations show up immediately instead of waiting for save/close/open.
local function ui_refresh_canvas(uiid)
    local view = ui_editor_view()
    if view == nil then
        return { refreshed = false, reason = "editor_not_open" }
    end
    local targetUiid = uiid or view.uiid
    if targetUiid ~= nil and view.uiid ~= nil
        and tostring(view.uiid) ~= tostring(targetUiid) then
        return { refreshed = false, reason = "different_project" }
    end
    local model = ui_resolve_editor_model(tostring(targetUiid or ""))
    if model == nil then
        return { refreshed = false, reason = "no_model" }
    end
    if type(view.editCtr) == "table" then view.editCtr.model = model end
    for _, field in ipairs({ "bg", "quickBtns", "setNodes" }) do
        local child = view[field]
        if type(child) == "table" and child.model ~= nil then child.model = model end
    end
    local rootData = nil
    if type(model.getUINodeData) == "function" then
        local okRoot, value = pcall(model.getUINodeData, model)
        if okRoot then rootData = value end
    end
    if type(rootData) ~= "table" then
        return { refreshed = false, reason = "no_tree" }
    end
    local old = view.comNodes
    if old ~= nil then
        if type(old.baseOnExit) == "function" or type(old.OnExit) == "function" then
            ui_exit_component_tree(old)
        end
        if type(old.rootNode) == "table" and type(old.rootNode.removeFromParent) == "function" then
            pcall(function() old.rootNode:removeFromParent() end)
        end
    end
    local count = ui_tree_node_count(rootData)
    local okNew, newNodes = pcall(function()
        return ClassList.UIEditorComponentNode.new({
            parent = view.uiRoot,
            nodeData = rootData,
        })
    end)
    if okNew and type(newNodes) == "table" then
        view.comNodes = newNodes
        if type(newNodes.CalGlobalRect) == "function" then
            pcall(function() newNodes:CalGlobalRect() end)
        end
    elseif old ~= nil and type(old.ReSetRootNodeData) == "function" then
        pcall(function() old:ReSetRootNodeData() end)
    end
    if type(model.data) == "table" then model.data.nodeCount = count end
    return { refreshed = okNew == true, node_count = count }
end

local function ui_sync_model_nodecount(uiid, treeRoot)
    if type(uiid) ~= "string" or uiid == "" then return nil end
    local count = ui_tree_node_count(treeRoot)
    if count <= 0 then return nil end
    local model = ui_resolve_editor_model(uiid)
    if type(model) == "table" and type(model.data) == "table" then
        model.data.nodeCount = count
    end
    return count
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
        if SKILL_MODULES[entry.module] and not SKILL_SESSION_EXEMPT[name] then
            local ready, err = skill_session_ready()
            if not ready then
                return make_error(err, "SESSION_UNAVAILABLE")
            end
        end
        if entry.module == UI_TOOL_MODULE and UI_MUTATION_TOOLS[name] then
            local ready, err, code = ensure_ui_editable(args.uiid, name)
            if not ready then
                return make_error(err, code or "SESSION_UNAVAILABLE")
            end
        end


        if name == "create_ai_blackboard_variable" or name == "update_ai_blackboard_variable" then
            local normalized, typeErr = normalize_ai_var_type(args)
            if not normalized then
                return make_error(typeErr, "INVALID_PARAMS")
            end
            args = normalized
        end

        local def, load_error = load_tool(entry, name)
        if not def then
            return tool_unavailable(load_error)
        end
        if name == "list_ui_images" and args.offset ~= nil then
            if type(args.offset) ~= "number" or args.offset < 0
                or args.offset ~= math.floor(args.offset) then
                return make_error("offset must be a non-negative integer", "INVALID_PARAMS")
            end
            return ListUiImagesWithOffset(args)
        end

        if name == "add_ui_node" then
            local parentOk, parentErr = validate_ui_parent(args)
            if not parentOk then
                return make_error(parentErr, "NOT_FOUND")
            end
        end

        if name == "save_ui_project" then
            local view = ui_editor_view()
            if view ~= nil then
                -- Calling model:saveProject() on the MCP side while the UI
                -- editor view is open corrupts native editor state (the next
                -- node edit/delete/save crashes). Use the editor manager's
                -- own save path for the open project instead.
                local mgr = ui_model_manager()
                local current = mgr and type(mgr.data) == "table"
                    and mgr.data.currentOpenUiid or nil
                if mgr and type(mgr.saveEditorProject) == "function"
                    and (current == nil or tostring(current) == tostring(args.uiid)) then
                    local okSave, saveErr = pcall(function() mgr:saveEditorProject() end)
                    if okSave then
                        return make_success({
                            uiid = args.uiid,
                            saved = true,
                            via = "UIEditorModelManager.saveEditorProject",
                        })
                    end
                    return make_error("save_ui_project failed: " .. tostring(saveErr), "EXEC_FAILED")
                end
            end
        end

        if name == "close_ui_project" then
            local view = ui_editor_view()
            local pool = rawget(_G, "threadpool")
            local hasWorker = type(pool) == "table" and type(pool.work) == "function"
                and type(pool.wait) == "function"
            if view ~= nil then
                if not hasWorker then
                    return make_error(
                        "UI editor window is open; close the editor window before releasing the model",
                        "NOT_SUPPORTED")
                end
                return {
                    __deferred = function(reply)
                        local okStart, started, startError = pcall(pool.work, pool, function()
                            local okWork, failure = pcall(function()
                                if type(view.closeNode) ~= "function" then
                                    error("UIEditorNode.closeNode unavailable")
                                end
                                view:closeNode({ ok = true })
                                local deadline = os.time() + 12
                                while os.time() < deadline do
                                    if ui_editor_view() ~= view and not ui_close_pending() then break end
                                    pool.wait(pool, 0.05)
                                end
                                if ui_editor_view() == view or ui_close_pending() then
                                    reply(make_error(
                                        "UI editor close did not finish before timeout", "TIMEOUT"))
                                    return
                                end
                                reply(make_success({
                                    closed = true,
                                    saved = true,
                                    editor_closed = true,
                                    pending_close = false,
                                    waited_for_close = true,
                                    uiid = args.uiid,
                                }))
                            end)
                            if not okWork then
                                reply(make_error("close_ui_project failed: " .. tostring(failure),
                                    "EXEC_FAILED"))
                            end
                        end)
                        if not okStart or started == false then
                            reply(make_error("close worker failed to start: "
                                .. tostring(startError or started), "EXEC_FAILED"))
                        end
                    end,
                }
            end
        end

        local restorePrefabValidation = nil
        if entry.module == PREFAB_TEMPLATE_MODULE and PREFAB_VALIDATION_TOOLS[name] then
            restorePrefabValidation = InstallNativePrefabValidation()
        end
        local ok, result = pcall(def.run, args)
        if restorePrefabValidation then restorePrefabValidation() end
        if not ok then
            return make_error("tool error: " .. tostring(result), "EXEC_FAILED")
        end
        if type(result) == "table" and result.__rpc_error == nil then
            if name == "set_ui_node_props" then
                local checked = NormalizeSetUiNodePropsResult(result)
                if checked ~= result then return checked end
            elseif name == "list_prefab_capabilities" then
                NormalizeCapabilityPayload(result)
            end
            if name == "list_ai_node_types" or name == "get_ai_node_schema"
                or name == "get_ai_tree" then
                LocalizeAiCatalogResult(name, result)
            end
            if name == "wait_prefab_saved" and result.found == nil then
                result.found = result.memory_ready == true
                    or result.resource_data_ready == true
                    or result.ready == true
            end
            if PREFAB_VALIDATION_TOOLS[name] and type(result.validation) == "table" then
                RecomputePrefabValidation(result, args)
            end
            if entry.module == UI_TOOL_MODULE and name ~= "get_ui_tree" then
                NormalizeUiNodePayload(result)
            end
        end
        if type(result) == "table" and type(result.prefab) == "table"
            and result.prefab.uuid ~= nil and result.prefab.nodecount ~= nil then
            refresh_prefab_nodecount(result, args)
        end
        if name == "get_ui_tree" and type(result) == "table" and result.__rpc_error == nil then
            local root = type(result.root) == "table" and result.root or nil
            local children = root and (root.children or root.nodes) or nil
            if type(root) == "table" and (type(children) ~= "table" or next(children) == nil) then
                local mgr = ui_model_manager()
                if mgr and type(mgr.openMapAndModModel) == "function" then
                    local okOpen, model = pcall(function() return mgr:openMapAndModModel(args.uiid) end)
                    if okOpen and model then
                        local okRetry, retried = pcall(def.run, args)
                        if okRetry and type(retried) == "table" and retried.__rpc_error == nil then
                            local retriedRoot = type(retried.root) == "table" and retried.root or nil
                            local retriedChildren = retriedRoot
                                and (retriedRoot.children or retriedRoot.nodes) or nil
                            if type(retriedChildren) == "table" and next(retriedChildren) ~= nil then
                                NormalizeUiTreeResult(retried)
                                retried.reopened = true
                                return make_success(retried)
                            end
                        end
                    end
                end
            end
        end
        if name == "get_ui_tree" and type(result) == "table" and result.__rpc_error == nil then
            NormalizeUiTreeResult(result)
            local count = ui_sync_model_nodecount(args.uiid, result.root)
            if count ~= nil then result.nodecount = count end
        end
        if entry.module == UI_TOOL_MODULE and UI_MUTATION_TOOLS[name]
            and type(result) == "table" and result.__rpc_error == nil then
            local canvas = ui_refresh_canvas(args.uiid)
            result.editor_canvas = canvas
            if type(canvas) == "table" and canvas.node_count ~= nil then
                result.nodecount = canvas.node_count
            end
        end
        if name == "accept_ai_tree" and type(result) == "table" and result.__rpc_error == nil
            and result.accepted == false and result.reason == "project_is_dirty" then
            if result.next_action == nil then result.next_action = "finalize" end
            if result.hint == nil then
                result.hint = "The AI tree has unsaved changes; call ai_tree action=finalize "
                    .. "(save=true) first, then accept again."
            end
        end

        if name == "close_ui_project" and type(result) == "table" and result.__rpc_error == nil
            and ui_close_pending() then
            local pool = rawget(_G, "threadpool")
            local hasWorker = type(pool) == "table" and type(pool.work) == "function"
                and type(pool.wait) == "function"
            if hasWorker then
                return {
                    __deferred = function(reply)
                        local okStart, started, startError = pcall(pool.work, pool, function()
                            local deadline = os.time() + 12
                            while os.time() < deadline and ui_close_pending() do
                                pool.wait(pool, 0.05)
                            end
                            if ui_close_pending() then
                                reply(make_error(
                                    "UI project close did not finish before timeout", "TIMEOUT"))
                                return
                            end
                            local body = type(result) == "table" and result or {}
                            local base = type(body.result) == "table" and body.result or body
                            local merged = {}
                            if type(base) == "table" then
                                for key, value in pairs(base) do merged[key] = value end
                            end
                            merged.closed = true
                            merged.pending_close = false
                            merged.waited_for_close = true
                            if merged.saved == nil then merged.saved = true end
                            if merged.editor_closed == nil then merged.editor_closed = false end
                            if merged.uiid == nil then merged.uiid = args.uiid end
                            reply(make_success(merged))
                        end)
                        if not okStart or started == false then
                            reply(make_error("close worker failed to start: "
                                .. tostring(startError or started), "EXEC_FAILED"))
                        end
                    end,
                }
            end
            if type(result) == "table" then
                local resultTable = type(result.result) == "table" and result.result or result
                resultTable.closed = false
                resultTable.pending_close = true
                resultTable.waited_for_close = false
                if resultTable.saved == nil then resultTable.saved = true end
                if resultTable.editor_closed == nil then resultTable.editor_closed = false end
                if resultTable.uiid == nil then resultTable.uiid = args.uiid end
            end
        end
        if type(result) == "table" and result.__rpc_error ~= nil then
            if name == "list_skill_capabilities" then
                return SkillCapabilityUnavailable(result.__rpc_error)
            end
            if name == "init_session" then
                local skill_error = tostring((result.__rpc_error and result.__rpc_error.message) or "")
                if contains(string.lower(skill_error), "skill")
                    and ensure_prefab_session() then
                    local payload = init_session_payload(args.owid)
                    payload.partial = true
                    return make_success(payload)

                end
            end
            local arranged = fallback_arrange_to_finalize(name, args, result)
            if arranged ~= nil then
                return make_success(arranged)
            end
            if name == "create_ai_blackboard_variable" then
                local fallback = fallback_blackboard_create(args, result.__rpc_error)
                if fallback ~= nil then
                    return make_success(fallback)
                end
            end
            if name == "add_ai_node" and type(result.__rpc_error) == "table" then
                local err = result.__rpc_error
                local data = type(err.data) == "table" and err.data or nil
                local codeText = data and tostring(data.code or "") or ""
                local msgText = tostring(err.message or "")
                if data ~= nil and data.max_children == nil
                    and (contains(string.upper(codeText), "CHILD_CAPACITY")
                        or contains(string.lower(msgText), "no available slot"))
                    and not contains(string.lower(msgText), "max_children=") then
                    local maxChildren = AiCapacityMaxChildren(args)
                    if maxChildren ~= nil then data.max_children = maxChildren end
                end
            end
            local mapped = rpc_error_result(result.__rpc_error)
            if name == "create_official_prefab_copy" and type(mapped) == "table"
                and type(mapped.error) == "table" and mapped.error.code == "NOT_FOUND"
                and contains(string.lower(mapped.error.message or ""), "create prefab returned nil") then
                local resource_name = tostring(args and args.resource_name or "")
                local customize = make_error("official prefab not found: " .. resource_name, "NOT_FOUND")
                customize.error.upstream_code = mapped.error.upstream_code or "APP_ERROR"
                customize.error.upstream_message = mapped.error.message
                mapped = customize
            end
            if name == "finalize_ai_tree" and type(mapped) == "table" then
                local message = tostring(mapped.result or "")
                if string.find(string.lower(message), "ai tree validation failed", 1, true) then
                    local ventry = tools["validate_ai_tree"]
                    local vdef = type(ventry) == "table"
                        and load_tool(ventry, "validate_ai_tree") or nil
                    if vdef then
                        local vok, validation = pcall(vdef.run, {
                            tree_uuid = args.tree_uuid,
                            revision = args.expected_revision,
                            strict = args.strict,
                            owid = args.owid,
                        })
                        if vok and type(validation) == "table"
                            and validation.__rpc_error == nil then
                            mapped.validation = validation
                            local details = {}
                            if type(validation.errors) == "table" then
                                for i = 1, math.min(#validation.errors, 2) do
                                    local item = validation.errors[i]
                                    details[#details + 1] = type(item) == "table"
                                        and tostring(item.message or item.code or item)
                                        or tostring(item)
                                end
                            end
                            if #details > 0 then
                                local suffix = " | validation: " .. table.concat(details, "; ")
                                mapped.result = message .. suffix
                                if type(mapped.error) == "table" then
                                    mapped.error.message = tostring(mapped.error.message or "") .. suffix
                                end
                            end
                        end
                    end
                end
            end
            return mapped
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
