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
            local found = false
            if UIProjectLibMgr and UIProjectLibMgr.GetProjcet and UILIBTYPE_MAP then
                local okLookup, projectRef = pcall(function()
                    return UIProjectLibMgr:GetProjcet(UILIBTYPE_MAP, uiid)
                end)
                found = okLookup and projectRef ~= nil
            end
            if not found and modelMgr.LoadMapProject then
                local owid = args.owid or get_current_owid()
                pcall(function() modelMgr:LoadMapProject(owid) end)
                if UIProjectLibMgr and UIProjectLibMgr.GetProjcet and UILIBTYPE_MAP then
                    local okLookup, projectRef = pcall(function()
                        return UIProjectLibMgr:GetProjcet(UILIBTYPE_MAP, uiid)
                    end)
                    found = okLookup and projectRef ~= nil
                end
            end
            if found then
                project.map_library_project_found = true
                if modelMgr.initLibrary and UIEditorDef and UIEditorDef.UIEDITOR_LIB_TYPE then
                    pcall(function()
                        modelMgr:initLibrary(UIEditorDef.UIEDITOR_LIB_TYPE.MAP, UILIBTYPE_MAP)
                    end)
                    project.map_library_refreshed = true
                end
            end
        end
    end
    return result
end))

MiniWorldMCP.register('open_ui_project', with_session(function(args)
    args = args or {}
    if type(args.uiid) ~= "string" or args.uiid == "" then
        return make_error("uiid required", "INVALID_PARAMS")
    end

    local modelMgr, mgrErr = GetUIModelManager()
    if not modelMgr then return make_error(mgrErr, "NOT_SUPPORTED") end

    local called, modelOrErr = pcall(function()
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
        if g_developerUI and g_developerUI.showUiEditorNode then
            local shown = pcall(function()
                g_developerUI:showUiEditorNode({ isNew = false, uiid = args.uiid })
            end)
            openedEditor = shown
        else
            return make_error("g_developerUI.showUiEditorNode not available", "NOT_SUPPORTED")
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
