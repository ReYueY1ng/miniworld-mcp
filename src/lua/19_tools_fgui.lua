-- 19_tools_fgui.lua — runtime FairyGUI control (fgui_* tools).
-- Dependencies: 00_util (make_success/make_error), 30..37 (M.ui*), 01_registry.
-- Registers: fgui_session, fgui_snapshot, fgui_find, fgui_hit, fgui_act,
--            fgui_wait, fgui_shot, fgui_events, fgui_screen, fgui_probe
--
-- These are the tools that were shipped as the standalone `ui-agent` plugin.
-- They are prefixed `fgui_` because the official surface already owns the plain
-- `ui_*` names (ui_project / ui_node / ui_set facades and the bridged ui tools).

local MiniWorldMCP = M.MiniWorldMCP
local make_success = M.make_success
local make_error = M.make_error
local JsonArray = M.JsonArray

MiniWorldMCP.register("fgui_session", function(args)
    return make_success(M.ui_session.status())
end)

MiniWorldMCP.register("fgui_snapshot", function(args)
    local result = M.ui_snapshot.build(args)
    if result.ok then
        return make_success(result)
    end
    return make_error(result.error, "STALE_REF")
end)

MiniWorldMCP.register("fgui_hit", function(args)
    local x = tonumber(args.x)
    local y = tonumber(args.y)
    if x == nil or y == nil then
        return make_error("fgui_hit requires x and y", "INVALID_PARAMS")
    end
    local node = M.ui.hit(x, y)
    if node == nil then
        return make_success({ hit = false })
    end
    local made = M.ui.make(node)
    local clickable = M.ui.clickable_target(node)
    if clickable ~= nil then
        made.click_ref = clickable.ref
        made.click_path = clickable.path
        made.click_target = {
            ref = clickable.ref,
            path = clickable.path,
            name = clickable.name,
            cls = clickable.cls,
        }
    end
    return make_success({ hit = true, node = made })
end)

MiniWorldMCP.register("fgui_find", function(args)
    local root = nil
    if args.ref ~= nil then
        local err
        root, err = M.ui.resolve(args.ref)
        if root == nil then
            return make_error(err or "ref not found", "STALE_REF")
        end
    end
    local matches = M.ui.find(args, root)
    return make_success({ matches = JsonArray(matches), count = #matches })
end)

MiniWorldMCP.register("fgui_act", function(args)
    return M.ui_act_run(args)
end)

MiniWorldMCP.register("fgui_probe", function(args)
    return M.ui_probe(args)
end)

MiniWorldMCP.register("fgui_wait", function(args)
    return M.ui_wait_run(args)
end)

MiniWorldMCP.register("fgui_shot", function(args)
    return M.ui_shot_run(args)
end)

MiniWorldMCP.register("fgui_events", function(args)
    return M.ui_events.run(args)
end)

MiniWorldMCP.register("fgui_screen", function(args)
    return M.ui_screen_run(args)
end)

-- The event ring buffer only lives while the plugin is enabled, so piggy-back on
-- the registry lifecycle instead of installing at load time.
local base_enable = MiniWorldMCP.OnEnable
function MiniWorldMCP:OnEnable()
    base_enable(self)
    pcall(M.ui_events.install)
end

local base_disable = MiniWorldMCP.OnDisable
function MiniWorldMCP:OnDisable()
    pcall(M.ui_events.remove)
    base_disable(self)
end
