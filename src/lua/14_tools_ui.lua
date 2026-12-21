-- 14_tools_ui.lua — UI project creation
-- Dependencies: 00_util (make_success, make_error), 02_session (with_session,
--               get_current_owid), 14_tools_asset (ReloadResource),
--               01_registry (MiniWorldMCP)
-- Registers: create_ui_project

local MiniWorldMCP = M.MiniWorldMCP
local make_success = M.make_success
local make_error = M.make_error
local with_session = M.with_session
local get_current_owid = M.get_current_owid
local ReloadResource = M.ReloadResource
local safe_instance = M.safe_instance

-- Tools: create_ui_project
---------------------------------------------------------------------------

local function GetUIModelManager()
    pcall(require, "miniui.module.ugc.uieditor.base.UIEditorDef")
    pcall(require, "miniui.module.ugc.uieditor.base.UIEditorModelManager")

    local mgr = GetInst and GetInst("UIEditorModelManager")
    if not mgr or not mgr.addEditorModel then
        return nil, "UIEditorModelManager not available"
    end

    if UIEditorDef and UIEditorDef.UIEDITOR_LIB_TYPE then
        local mapType = UIEditorDef.UIEDITOR_LIB_TYPE.MAP
        local hasMapLibrary = mgr.data and mgr.data.num and mgr.data.num[mapType] ~= nil

        if not hasMapLibrary then
            local owid = get_current_owid()
            local ok, loadErr = pcall(function()
                if mgr.LoadMapProject and owid then
                    mgr:LoadMapProject(owid)
                elseif mgr.initMapLibrary then
                    mgr:initMapLibrary()
                end
            end)
            if not ok then
                return nil, "UIEditorModelManager map library init failed: " .. tostring(loadErr)
            end
        end

        if not mgr.data or not mgr.data.num or mgr.data.num[mapType] == nil then
            return nil, "UIEditorModelManager map library not initialized"
        end
    end

    return mgr
end

MiniWorldMCP.register('create_ui_project', with_session(function(args)
    args = args or {}
    if args.keep_open == true and args.open_editor ~= true then
        return make_error(
            "keep_open requires open_editor=true; headless UI node editing is not supported",
            "INVALID_PARAMS"
        )
    end

    local result = M.official_tool(
        "luascript.ugc.mcp.tools.EditorProjectAssetTools",
        "create_ui_project",
        args
    )
    local body = type(result) == "table" and result.success == true and result.result or nil
    local project = type(body) == "table" and body.ui_project or nil
    if type(project) == "table" and project.assetType == "PREFAB" then
        project.assetType = "UI"
    end
    local uiid = type(project) == "table" and project.uiid or nil
    if uiid then
        local modelMgr = GetUIModelManager()
        if modelMgr then
            local resource, source = ReloadResource(uiid)
            body.resource_found = resource ~= nil
            if body.resource == nil and resource ~= nil then body.resource = resource end
            body.resource_source = body.resource_source or source

            local function LookupProject()
                if UIProjectLibMgr and UIProjectLibMgr.GetProjcet and UILIBTYPE_MAP then
                    local okLookup, projectRef = pcall(function()
                        return UIProjectLibMgr:GetProjcet(UILIBTYPE_MAP, uiid)
                    end)
                    return okLookup and projectRef ~= nil
                end
                return false
            end

            local function ModelResolvable(found)
                if type(modelMgr.getMapModel) == "function" then
                    local okModel, model = pcall(function()
                        return modelMgr:getMapModel(uiid)
                    end)
                    return okModel and model ~= nil
                end
                return found
            end

            local canValidate = (UIProjectLibMgr and UIProjectLibMgr.GetProjcet and UILIBTYPE_MAP)
                or type(modelMgr.getMapModel) == "function"
            if canValidate then
                local found = LookupProject()
                local resolvable = ModelResolvable(found) and found
                local refreshError = project.map_library_refresh_error
                local attempts = 0
                local maxAttempts = 3
                while not resolvable and attempts < maxAttempts do
                    attempts = attempts + 1
                    if not found then
                        local owid = args.owid or get_current_owid()
                        local okLoad, loadErr = pcall(function()
                            if modelMgr.LoadMapProject and owid then
                                modelMgr:LoadMapProject(owid)
                            elseif modelMgr.initMapLibrary then
                                modelMgr:initMapLibrary()
                            end
                        end)
                        if not okLoad then refreshError = tostring(loadErr) end
                        found = LookupProject()
                    end
                    if found and type(modelMgr.initLibrary) == "function"
                        and UIEditorDef and UIEditorDef.UIEDITOR_LIB_TYPE then
                        local okInit, initErr = pcall(function()
                            modelMgr:initLibrary(
                                UIEditorDef.UIEDITOR_LIB_TYPE.MAP, UILIBTYPE_MAP)
                        end)
                        if not okInit then refreshError = tostring(initErr) end
                    elseif not found and attempts > 1 and modelMgr.LoadMapProject then
                        local owid = args.owid or get_current_owid()
                        pcall(function() modelMgr:LoadMapProject(owid) end)
                        found = LookupProject()
                    end
                    resolvable = ModelResolvable(found) and found
                end
                if resolvable then
                    project.map_library_project_found = true
                    project.map_library_refreshed = true
                    project.map_library_refresh_error = nil
                    project.model_resolvable = true
                    project.map_library_refresh_attempts = attempts
                else
                    local reason = refreshError
                        or project.map_library_refresh_error
                        or "UIEditorModelManager did not index the UI project in MAP library"
                    return make_error(
                        "UI project created but is not resolvable: " .. tostring(uiid)
                            .. " (" .. tostring(reason) .. ")",
                        "EXEC_FAILED")
                end
            end
        end
    end
    return result
end))

local function UiEditorView()
    local dev = rawget(_G, "g_developerUI")
    if type(dev) == "table" then
        local node = dev.uiEditorNode
        if type(node) == "table" and node._exited ~= true then
            return node, dev
        end
    end
    return nil, dev
end

local function UiEditorBusy(modelMgr)
    if modelMgr then
        if type(modelMgr.finishPendingProjectClose) == "function" then
            local ok, finished = pcall(function() return modelMgr:finishPendingProjectClose() end)
            if ok and finished == false then return true end
        end
        if modelMgr.isWaitingClose == true or modelMgr._pendingProjectClose ~= nil then
            return true
        end
    end
    local uiMgr = safe_instance("UIEditorMgr", "UIEditorMgr not available")
    if type(uiMgr) == "table" and type(uiMgr.GetIsSaving) == "function" then
        local ok, saving = pcall(function() return uiMgr:GetIsSaving() end)
        if ok and saving == true then return true end
    end
    return false
end

MiniWorldMCP.register('open_ui_project', with_session(function(args)
    args = args or {}
    if type(args.uiid) ~= "string" or args.uiid == "" then
        return make_error("uiid required", "INVALID_PARAMS")
    end

    local modelMgr, mgrErr = GetUIModelManager()
    if not modelMgr then return make_error(mgrErr, "NOT_SUPPORTED") end

    local uiDef = rawget(_G, "UIEditorDef")
    if type(uiDef) == "table" then
        if type(uiDef.checkCondition) == "function" then
            local condOk, cond = pcall(function() return uiDef:checkCondition() end)
            if condOk and cond == false then
                return make_error("UIEditorDef.checkCondition failed", "SESSION_UNAVAILABLE")
            end
        end
        if uiDef.projectOpening == true then
            return make_error(
                "UI editor is already opening a project; retry shortly", "SESSION_UNAVAILABLE")
        end
    end

    local view, dev = UiEditorView()
    if view ~= nil and args.open_editor ~= true then
        return make_error(
            "UI editor window is open; close it or pass open_editor=true",
            "INVALID_PARAMS")
    end
    if args.open_editor == true
        and (type(dev) ~= "table" or type(dev.showUiEditorNode) ~= "function") then
        return make_error("g_developerUI.showUiEditorNode not available", "NOT_SUPPORTED")
    end
    if UiEditorBusy(modelMgr) then
        return make_error(
            "UI editor is saving or closing a project; retry shortly", "SESSION_UNAVAILABLE")
    end

    local previousProjectOpening
    if type(uiDef) == "table" then
        previousProjectOpening = uiDef.projectOpening
        uiDef.projectOpening = true
    end
    local function restoreOpening()
        if type(uiDef) == "table" then uiDef.projectOpening = previousProjectOpening end
    end

    local called, modelOrErr = pcall(function()
        if args.open_editor == true then
            local uiFunction = safe_instance("UIEditorFunction")
            if type(uiFunction) == "table" and type(uiFunction.ReloadFile) == "function" then
                pcall(function() uiFunction:ReloadFile() end)
            end
            local visualCode = safe_instance("VisualCodeInterface")
            if type(visualCode) == "table" and type(visualCode.SetUIParam) == "function" then
                pcall(function() visualCode:SetUIParam({ uiid = args.uiid }) end)
            end
            local dataCenter = safe_instance("SceneEditorUIDataCenter")
            if type(dataCenter) == "table"
                and type(dataCenter.SetLastOpenCustomUIId) == "function" then
                pcall(function() dataCenter:SetLastOpenCustomUIId(nil) end)
            end
            if type(dev) == "table" and type(dev.closeOldNode) == "function" then
                pcall(function() dev:closeOldNode() end)
            end
        end
        if modelMgr.openMapAndModModel then
            return modelMgr:openMapAndModModel(args.uiid)
        end
        if modelMgr.openMapModel then
            return modelMgr:openMapModel(args.uiid)
        end
        if modelMgr.openModel and UIEditorDef and UIEditorDef.UIEDITOR_LIB_TYPE then
            return modelMgr:openModel(UIEditorDef.UIEDITOR_LIB_TYPE.MAP, args.uiid)
        end
    end)
    restoreOpening()
    if not called then
        return make_error("open UI project failed: " .. tostring(modelOrErr), "EXEC_FAILED")
    end

    local model = modelOrErr
    if not model then
        if modelMgr.getModModel then
            local ok, value = pcall(function() return modelMgr:getModModel(args.uiid) end)
            if ok and value then model = value end
        end
        if not model and modelMgr.getMapModel then
            local ok, value = pcall(function() return modelMgr:getMapModel(args.uiid) end)
            if ok and value then model = value end
        end
        if not model and modelMgr.getEditorModel then
            local ok, value = pcall(function() return modelMgr:getEditorModel(args.uiid) end)
            if ok and value then model = value end
        end
    end
    if not model then
        return make_error("UI project not found: " .. tostring(args.uiid), "NOT_FOUND")
    end

    local openedEditor = false
    if args.open_editor == true then
        if type(uiDef) == "table" then
            if type(uiDef.SetResumeFlag) == "function" then
                pcall(function() uiDef:SetResumeFlag(false) end)
            end
            uiDef.last_open_id = args.uiid
        end
        local shown, showErr = pcall(function()
            dev:showUiEditorNode({ isNew = false, uiid = args.uiid })
        end)
        if not shown then
            return make_error("failed to open UI editor: " .. tostring(showErr), "EXEC_FAILED")
        end
        openedEditor = true
        local editorMsg = rawget(_G, "UIEditorMsg")
        if type(uiDef) == "table" and type(editorMsg) == "table"
            and type(editorMsg.UIEDITOR_MSG) == "table" and type(uiDef.UIEDITOR_STATUS) == "table" then
            local normal = uiDef.UIEDITOR_STATUS.normal
            local info = safe_instance("UIEditorInfo")
            if type(info) == "table" and type(info.changeEditorModel) == "function" then
                pcall(function() info:changeEditorModel(normal) end)
            end
            if type(dev.dispatcher) == "function" then
                pcall(function()
                    dev:dispatcher(editorMsg.UIEDITOR_MSG.change_editor_mode, normal)
                end)
            end
        end
    end

    local resource, source = ReloadResource(args.uiid)
    return make_success({
        ui_project = {
            assetType = "UI",
            uiid = args.uiid,
            uuid = args.uiid,
            id = args.uiid,
            name = model.getName and model:getName() or args.name,
            opened_editor = openedEditor,
            kept_open = true,
            resource = resource,
            resource_source = source,
        },
        opened = true,
        resource_found = resource ~= nil,
    })
end))
