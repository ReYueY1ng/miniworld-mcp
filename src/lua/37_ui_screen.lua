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
        return M.make_success({ action = "open", name = name })
    end
    local method = ({ close = "CloseUI", show = "ShowUI", hide = "HideUI" })[action]
    if method == nil or type(manager[method]) ~= "function" then
        return M.make_error("unsupported action: " .. tostring(action), "INVALID_PARAMS")
    end
    local ok, err = pcall(manager[method], manager, name)
    if not ok then
        return M.make_error(method .. " failed: " .. tostring(err), "XPCALL_FAILED")
    end
    return M.make_success({ action = action, name = name })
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
    local screens = {}
    local count = ui.call(root, "numChildren") or 0
    for index = 0, count - 1 do
        local child = ui.call(root, "getChildAt", index)
        if child ~= nil then
            local entry = ui.make(child, root)
            if entry ~= nil then
                entry.index = index
                screens[#screens + 1] = entry
            end
        end
    end
    return M.make_success({ screens = screens, count = #screens })
end