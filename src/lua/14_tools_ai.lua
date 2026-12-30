-- 14_tools_ai.lua — AI behaviour-tree project creation
-- Dependencies: 00_util (make_success, make_error), 02_session (with_session,
--               get_current_owid), 14_tools_asset (EnsureGlobals,
--               GetResourceDataMgrLocal, FindResourceByIdLocal, ToResourceMeta),
--               01_registry (MiniWorldMCP)
-- Registers: create_ai_tree

local MiniWorldMCP = M.MiniWorldMCP
local make_success = M.make_success
local make_error = M.make_error
local with_session = M.with_session
local get_current_owid = M.get_current_owid
local EnsureGlobals = M.EnsureGlobals
local GetResourceDataMgrLocal = M.GetResourceDataMgrLocal
local FindResourceByIdLocal = M.FindResourceByIdLocal
local ToResourceMeta = M.ToResourceMeta

-- Tools: create_ai_tree
---------------------------------------------------------------------------

local function CurrentMapAILibDir()
    local owid = get_current_owid()
    if not owid or owid == 0 then return nil end
    return "data/w" .. tostring(owid) .. "/CustomAI"
end

MiniWorldMCP.register('create_ai_tree', with_session(function(args)
    args = args or {}

    EnsureGlobals()

    pcall(require, "miniui.module.ugc.aieditor.common.AIEditorInterface")
    pcall(require, "miniui.module.ugc.aieditor.view.AIEditorUIHelper")
    pcall(require, "miniui.module.ugc.aieditor.project.AIProjectManager")

    local interface = GetInst and GetInst("AIEditorInterface")
    local helper = GetInst and GetInst("AIEditorUIHelper")
    local projectMgr = GetInst and GetInst("AIProjectManager")

    if not projectMgr or not projectMgr.CreateProject then
        return make_error("AIProjectManager not available")
    end

    -- Ensure AI world / libdir
    local libdir = args.libdir
    local uin = AccountManager and AccountManager.getUin and AccountManager:getUin()

    if interface and interface.EnterWorld then
        pcall(function() interface:EnterWorld(uin, libdir) end)
    elseif projectMgr.LogOn and uin and projectMgr.uin ~= uin then
        pcall(function() projectMgr:LogOn(uin) end)
    end

    if (not libdir or libdir == "") and interface and interface.GetEnterLib then
        libdir = interface:GetEnterLib()
    end
    if not libdir or libdir == "" then
        libdir = CurrentMapAILibDir()
    end
    if not libdir or libdir == "" then
        return make_error("AI libdir not available")
    end

    if projectMgr.PlugLib then
        pcall(function() projectMgr:PlugLib(libdir) end)
    end

    local ok, projectOrErr = pcall(function()
        return projectMgr:CreateProject(libdir, true)
    end)
    if not ok then return make_error(tostring(projectOrErr)) end

    local project = projectOrErr
    if not project or not project.GetUUID then
        return make_error("AIProjectManager:CreateProject returned nil")
    end

    local uuid = project:GetUUID()

    if args.name and args.name ~= "" then
        if projectMgr.SetProjectName then
            pcall(function() projectMgr:SetProjectName(libdir, uuid, args.name) end)
        elseif project.SetName then
            pcall(function()
                project:SetName(args.name)
                projectMgr:SaveProject(project)
            end)
        end
    end

    local openedEditor = false
    if args.open_editor == true then
        if interface and interface.EnterWorldAiTree then
            local openOk, openErr = pcall(function()
                interface:EnterWorldAiTree({ uuid = uuid, fromId = args.fromId or 1 })
            end)
            if not openOk then return make_error(tostring(openErr)) end
            openedEditor = true
        elseif helper and helper.ChooseProject then
            pcall(function() helper:ChooseProject(uuid) end)
            openedEditor = true
        else
            return make_error("AI editor open entry not available")
        end
    end

    -- Reload AI resource
    local dataMgr = GetResourceDataMgrLocal()
    if dataMgr and dataMgr.LoadAiTreeData then
        pcall(function() dataMgr:LoadAiTreeData() end)
    end
    local resource, source = FindResourceByIdLocal(uuid)

    -- Official shape (editorprojectassettools.lua:1854-1901): expose the tree
    -- revision the AI editing tools expect and the follow-up tool names.
    local revision
    local adapterOk, adapter = pcall(require, "luascript.ugc.mcp.tools.AITreeEditingAdapter")
    if adapterOk and adapter and adapter.new then
        local revisionOk, revisionValue = pcall(function()
            return adapter.new({
                project = project,
                catalog = { nodes = {} },
            }):GetRevision()
        end)
        if revisionOk then revision = revisionValue end
    end

    local nextActions = {
        "ai_tree",
        "list_editor_catalog",
        "ai_node",
    }

    return make_success({
        tree_uuid = uuid,
        revision = revision,
        next_actions = nextActions,
        ai_tree = {
            assetType = "AI",
            uuid = uuid,
            tree_uuid = uuid,
            id = uuid,
            revision = revision,
            name = project.GetName and project:GetName() or args.name,
            libdir = libdir,
            projectDir = project.GetProjectDir and project:GetProjectDir() or nil,
            assetTypeId = UgcAssetType and UgcAssetType.AI or 100,
            opened_editor = openedEditor,
            resource = ToResourceMeta(resource, source),
            resource_source = source,
            next_actions = nextActions,
        },
        resource_found = resource ~= nil,
    })
end))

local function ResolveAiProjectContext(args)
    EnsureGlobals()

    pcall(require, "miniui.module.ugc.aieditor.common.AIEditorInterface")
    pcall(require, "miniui.module.ugc.aieditor.project.AIProjectManager")

    local interface = GetInst and GetInst("AIEditorInterface")
    local projectMgr = GetInst and GetInst("AIProjectManager")

    if not projectMgr then
        return nil, nil, interface, "AIProjectManager not available"
    end

    local uin = AccountManager and AccountManager.getUin and AccountManager:getUin()

    if interface and interface.EnterWorld then
        pcall(function() interface:EnterWorld(uin, args.libdir) end)
    elseif projectMgr.LogOn and uin and projectMgr.uin ~= uin then
        pcall(function() projectMgr:LogOn(uin) end)
    end

    local libdir = args.libdir

    if type(libdir) ~= "string" or libdir == "" then libdir = nil end

    if not libdir and interface and interface.GetEnterLib then
        local ok, entered = pcall(function() return interface:GetEnterLib() end)
        if ok and type(entered) == "string" and entered ~= "" then libdir = entered end
    end

    if not libdir or libdir == "" then libdir = CurrentMapAILibDir() end

    if not libdir or libdir == "" then
        return nil, projectMgr, interface, "AI libdir not available"
    end

    if projectMgr.PlugLib then
        pcall(function() projectMgr:PlugLib(libdir) end)
    end

    return libdir, projectMgr, interface, nil
end

MiniWorldMCP.register('export_ai_tree_table', with_session(function(args)
    args = args or {}

    if type(args.tree_uuid) ~= "string" or args.tree_uuid == "" then
        return make_error("tree_uuid required", "INVALID_PARAMS")
    end

    local libdir, projectMgr, _, ctxErr = ResolveAiProjectContext(args)

    if not projectMgr then
        return make_error(ctxErr or "AIProjectManager not available", "TOOL_UNAVAILABLE")
    end
    if not libdir then
        return make_error(ctxErr or "AI libdir not available", "NOT_FOUND")
    end
    if type(projectMgr.GetProjectByUUID) ~= "function" then
        return make_error("AIProjectManager:GetProjectByUUID not available", "TOOL_UNAVAILABLE")
    end

    local ok, project = pcall(function()
        return projectMgr:GetProjectByUUID(libdir, args.tree_uuid)
    end)
    if not ok then return make_error(tostring(project), "EXEC_FAILED") end
    if not project then
        return make_error("AI project not found: " .. args.tree_uuid, "NOT_FOUND")
    end
    if type(project.ToTable) ~= "function" then
        return make_error("AIProject:ToTable not available", "TOOL_UNAVAILABLE")
    end

    local okTable, tableCfg = pcall(function() return project:ToTable() end)
    if not okTable then return make_error(tostring(tableCfg), "EXEC_FAILED") end
    if type(tableCfg) ~= "table" then
        return make_error("AIProject:ToTable returned nil", "EXEC_FAILED")
    end

    local name
    if type(project.GetName) == "function" then
        local okName, value = pcall(function() return project:GetName() end)
        if okName and type(value) == "string" then name = value end
    end

    return make_success({
        tree_uuid = args.tree_uuid,
        name = name,
        libdir = libdir,
        table = tableCfg,
    })
end))

MiniWorldMCP.register('import_ai_tree_table', with_session(function(args)
    args = args or {}

    local tableCfg = args.table
    if type(tableCfg) ~= "table" or type(tableCfg.rootnode) ~= "table" then
        return make_error("table.rootnode required", "INVALID_PARAMS")
    end

    local libdir, projectMgr, _, ctxErr = ResolveAiProjectContext(args)

    if not projectMgr then
        return make_error(ctxErr or "AIProjectManager not available", "TOOL_UNAVAILABLE")
    end
    if not libdir then
        return make_error(ctxErr or "AI libdir not available", "NOT_FOUND")
    end
    if type(projectMgr.CreateProjectFromTable) ~= "function" then
        return make_error("AIProjectManager:CreateProjectFromTable not available", "TOOL_UNAVAILABLE")
    end

    local ok, project = pcall(function()
        return projectMgr:CreateProjectFromTable(libdir, tableCfg)
    end)
    if not ok then return make_error(tostring(project), "EXEC_FAILED") end
    if not project then
        return make_error("CreateProjectFromTable returned nil", "EXEC_FAILED")
    end

    local uuid = project.GetUUID and project:GetUUID() or project.uuid
    if type(args.name) == "string" and args.name ~= "" then
        if projectMgr.SetProjectName then
            pcall(function() projectMgr:SetProjectName(libdir, uuid, args.name) end)
        elseif project.SetName then
            pcall(function()
                project:SetName(args.name)
                projectMgr:SaveProject(project)
            end)
        end
    end

    local dataMgr = GetResourceDataMgrLocal()
    if dataMgr and dataMgr.LoadAiTreeData then
        pcall(function() dataMgr:LoadAiTreeData() end)
    end

    local name
    if type(project.GetName) == "function" then
        local okName, value = pcall(function() return project:GetName() end)
        if okName and type(value) == "string" then name = value end
    end

    return make_success({
        tree_uuid = uuid,
        name = name or args.name,
        libdir = libdir,
    })
end))
