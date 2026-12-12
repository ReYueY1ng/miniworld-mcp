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

    -- Built-in layouts (shop_panel, hud_status_panel, ...) exist only in the
    -- official module, so a templated create is delegated wholesale instead of
    -- duplicating the template catalog here.
    if args.template ~= nil and args.template ~= "" then
        return M.official_tool(
            "luascript.ugc.mcp.tools.EditorProjectAssetTools",
            "create_ui_project",
            args
        )
    end

    local modelMgr, mgrErr = GetUIModelManager()
    if not modelMgr then return make_error(mgrErr) end

    local ok, uiidOrErr = pcall(function()
        return modelMgr:addEditorModel()
    end)
    if not ok then return make_error(tostring(uiidOrErr)) end

    local uiid = uiidOrErr
    if not uiid or uiid == "" then
        return make_error("UIEditorModelManager:addEditorModel returned nil")
    end

    local editorModel = modelMgr:getEditorModel(uiid)

    if editorModel and args.name and args.name ~= "" and editorModel.setProjectName then
        pcall(function() editorModel:setProjectName(args.name) end)
    end

    -- Save the project
    if editorModel and editorModel.saveProject then
        pcall(function() editorModel:saveProject() end)
    elseif modelMgr.saveEditorProject then
        pcall(function() modelMgr:saveEditorProject() end)
    end

    -- Open editor if requested
    local openedEditor = false
    if args.open_editor == true then
        if g_developerUI and g_developerUI.showUiEditorNode then
            if UIEditorDef and UIEditorDef.SetResumeFlag then
                UIEditorDef:SetResumeFlag(false)
                UIEditorDef.last_open_id = uiid
            end
            g_developerUI:showUiEditorNode({ isNew = true, uiid = uiid })
            openedEditor = true

            if args.auto_add_trigger ~= false and UIEditorDef and UIEditorDef.autoAddTrigger then
                pcall(function() UIEditorDef:autoAddTrigger(uiid) end)
            end
        end
    end

    local resource, source = ReloadResource(uiid)

    -- Close after create if not opening editor
    local closedAfterCreate = false
    if args.close_after_create == true or (args.open_editor ~= true and args.keep_open ~= true) then
        if modelMgr.closeEditorProject then
            local closeOk = pcall(function() modelMgr:closeEditorProject() end)
            closedAfterCreate = closeOk
        end
    end

    return make_success({
        ui_project = {
            assetType = "PREFAB",
            uiid = uiid,
            uuid = uiid,
            id = uiid,
            name = editorModel and editorModel.getName and editorModel:getName() or args.name,
            folderIdx = args.folderIdx or 150,
            opened_editor = openedEditor,
            closed_after_create = closedAfterCreate,
            resource = resource,
            resource_source = source,
        },
        resource_found = resource ~= nil,
    })
end))
