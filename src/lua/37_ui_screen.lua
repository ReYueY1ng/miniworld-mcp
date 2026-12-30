-- 37_ui_screen.lua — ported from ui-agent 17_ui_screen.lua; registered as fgui_* tools by 19_tools_fgui.lua.
-- Dependencies: 00_util (make_success/make_error), 30_ui_ref for M.ui.
-- Exports via M: ui_screen_run

local ui = M.ui

---@return any|nil
local function ui_manager()
    local getInst = rawget(_G, "GetInst")
    if type(getInst) ~= "function" then
        return nil
    end
    local ok, manager = pcall(getInst, "MiniUIManager")
    if ok then
        return manager
    end
    return nil
end

local function screen_name_of(className, info)
    if type(info) == "table" then
        local cfg = info.uiCfg or info.cfg
        if type(cfg) == "table" then
            local name = cfg.uiName or cfg.fgui_fix_ui_name
            if type(name) == "string" and name ~= "" then return name end
        end
    end
    return tostring(className):gsub("AutoGen$", "")
end

local function open_lists(manager)
    local lists = {}
    if type(manager.GetFGUIMgr) == "function" then
        local ok, fgui = pcall(function() return manager:GetFGUIMgr() end)
        if ok and type(fgui) == "table" and type(fgui.uiOpenList) == "table" then
            lists[#lists + 1] = { source = "fgui", map = fgui.uiOpenList }
        end
    end
    if type(manager.GetLegacyUIMgr) == "function" then
        local ok, legacy = pcall(function() return manager:GetLegacyUIMgr() end)
        if ok and type(legacy) == "table" and type(legacy.uiOpenList) == "table" then
            lists[#lists + 1] = { source = "legacy", map = legacy.uiOpenList }
        end
    end
    return lists
end

local function find_screen(manager, name)
    if type(name) ~= "string" or name == "" then return nil end
    local wanted = tostring(name)
    for _, item in ipairs(open_lists(manager)) do
        for className, info in pairs(item.map) do
            if tostring(className) == wanted or screen_name_of(className, info) == wanted then
                return className, info, item.source
            end
        end
    end
    return nil
end

local function is_open(manager, name)
    if type(manager.GetUIIsOpen) == "function" then
        local ok, value = pcall(function() return manager:GetUIIsOpen(name) end)
        if ok then return value == true end
    end
    return find_screen(manager, name) ~= nil
end

local function is_shown(manager, name)
    if type(manager.GetUIIsShown) == "function" then
        local ok, value = pcall(function() return manager:GetUIIsShown(name) end)
        if ok then return value == true end
    end
    local _, info = find_screen(manager, name)
    if type(info) == "table" and info.uiRoot ~= nil then
        local ok, visible = pcall(function() return info.uiRoot:isVisible() end)
        if ok then return visible ~= false end
    end
    return nil
end

local function collect_managed(manager)
    local screens = {}
    for _, item in ipairs(open_lists(manager)) do
        for className, info in pairs(item.map) do
            local root = type(info) == "table" and info.uiRoot or nil
            local entry = {
                name = screen_name_of(className, info),
                classlua = className,
                source = item.source,
                visible = nil,
            }
            if root ~= nil then
                pcall(function() entry.visible = root:isVisible() ~= false end)
                local live = ui.make(root, ui.groot())
                if live ~= nil then
                    entry.ref = live.ref
                    entry.path = live.path
                    entry.rect = live.rect
                    entry.children = live.children
                end
            end
            screens[#screens + 1] = entry
        end
    end
    table.sort(screens, function(a, b)
        return tostring(a.name) < tostring(b.name)
    end)
    return screens
end

---@param action string
---@param args table
---@return table
local function mutate(action, args)
    local manager = ui_manager()
    if manager == nil then
        return M.make_error("MiniUIManager unavailable", "NOT_SUPPORTED")
    end
    local name = args.name
    if type(name) ~= "string" or name == "" then
        return M.make_error("name is required", "INVALID_PARAMS")
    end
    if action == "open" then
        local pkgpath = args.pkgpath
        local classlua = args.classlua
        if type(pkgpath) ~= "string" or type(classlua) ~= "string" then
            return M.make_error("open requires pkgpath and classlua (see MiniUIManager:OpenUI)", "INVALID_PARAMS")
        end
        local ok, err = pcall(manager.OpenUI, manager, name, pkgpath, classlua, args.param)
        if not ok then
            return M.make_error("OpenUI failed: " .. tostring(err), "XPCALL_FAILED")
        end
        return M.make_success({
            action = "open",
            name = name,
            opened = true,
            visible = is_shown(manager, classlua),
        })
    end
    local method = ({ close = "CloseUI", show = "ShowUI", hide = "HideUI" })[action]
    if method == nil or type(manager[method]) ~= "function" then
        return M.make_error("unsupported action: " .. tostring(action), "INVALID_PARAMS")
    end

    local foundName, _, source = find_screen(manager, name)
    local knownLists = #open_lists(manager) > 0
    if knownLists then
        if not foundName then
            return M.make_error("screen not found: " .. tostring(name), "NOT_FOUND")
        end
        name = foundName
    elseif action ~= "open" and type(manager.GetUIIsOpen) == "function" then
        if not is_open(manager, name) then
            return M.make_error("screen not found: " .. tostring(name), "NOT_FOUND")
        end
    end

    local ok, result, err = pcall(manager[method], manager, name)
    if not ok then
        return M.make_error(method .. " failed: " .. tostring(result), "XPCALL_FAILED")
    end
    if result == false then
        return M.make_error(method .. " returned false for " .. tostring(name), "EXEC_FAILED")
    end

    local outcome = { action = action, name = name, source = source }
    if action == "close" then
        local closed = not is_open(manager, name)
        outcome.closed = closed
        outcome.visible = false
        if knownLists and closed == false then
            return M.make_error("screen is still open after CloseUI: " .. tostring(name), "EXEC_FAILED")
        end
    elseif action == "show" or action == "hide" then
        local visible = is_shown(manager, name)
        outcome.visible = visible
        local expected = action == "show"
        if visible ~= nil and visible ~= expected then
            return M.make_error(method .. " did not change visibility for " .. tostring(name),
                "EXEC_FAILED")
        end
    end
    return M.make_success(outcome)
end

---@param args table
---@return table
function M.ui_screen_run(args)
    args = args or {}
    local action = args.op or args.action or "list"
    if action ~= "list" and action ~= "open" and action ~= "close"
        and action ~= "show" and action ~= "hide" then
        return M.make_error("op must be list|open|close|show|hide", "INVALID_PARAMS")
    end
    if action ~= "list" then
        return mutate(action, args)
    end
    local root = ui.groot()
    if root == nil then
        return M.make_error("no GRoot", "NOT_SUPPORTED")
    end
    local strata = {}
    local count = ui.call(root, "numChildren") or 0
    for index = 0, count - 1 do
        local child = ui.call(root, "getChildAt", index)
        if child ~= nil then
            local entry = ui.make(child, root)
            if entry ~= nil then
                entry.index = index
                strata[#strata + 1] = entry
            end
        end
    end
    local manager = ui_manager()
    local screens = manager ~= nil and collect_managed(manager) or {}
    return M.make_success({
        screens = M.JsonArray(screens),
        strata = M.JsonArray(strata),
        count = #screens,
        strata_count = #strata,
    })
end
