-- 14_tools_ui.lua — UI project creation
-- Dependencies: 01_registry (MiniWorldMCP), 02_session (with_session),
--               21_bridge_dispatch (M.official_tool)
-- Registers: create_ui_project
--
-- The official EditorProjectAssetTools.create_ui_project owns the complete
-- flow: globals/schema setup, editor guards, templates, resource registration,
-- map library refresh and editor state.  A second native implementation
-- created projects that UINodeTools could not edit (C++ exception) or that
-- wedged the client on add_ui_node, so every create call is delegated.

local MiniWorldMCP = M.MiniWorldMCP
local make_error = M.make_error
local with_session = M.with_session

MiniWorldMCP.register('create_ui_project', with_session(function(args)
    args = args or {}
    if args.keep_open == true and args.open_editor ~= true then
        return make_error(
            "keep_open requires open_editor=true; headless UI node editing is not supported",
            "INVALID_PARAMS"
        )
    end
    return M.official_tool(
        "luascript.ugc.mcp.tools.EditorProjectAssetTools",
        "create_ui_project",
        args
    )
end))
