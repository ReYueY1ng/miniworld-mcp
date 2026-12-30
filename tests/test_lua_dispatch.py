"""Behaviour of the hand-written bridge dispatcher (unit 13).

The generated contract is consumed as data; these tests drive the dispatcher
against stub official modules so malformed input, missing modules, session
gates and ``__rpc_error`` mapping are observable without the game.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import harness
import pytest

ROOT = harness.PLUGIN_ROOT
CLIENT_LUA = ROOT / "client.lua"
LUA_DIR = ROOT / "src" / "lua"
CATALOG_PATH = ROOT / "contract" / "official_catalog.json"

STUB_SOURCE = r"""
RECEIVED = {}
CALLS = {}
SKILL_SESSION_OK = true
SKILL_CALLS = 0

local function record(name, args)
    RECEIVED[name] = args
    CALLS[#CALLS + 1] = name
end

package.preload["luascript.ugc.mcp.tools.UINodeTools"] = function()
    return {
        get_ui_tree = {
            name = "get_ui_tree",
            run = function(args)
                record("get_ui_tree", args)
                return { uiid = args.uiid }
            end,
        },
        get_ui_node = {
            name = "get_ui_node",
            run = function(args)
                record("get_ui_node", args)
                if args.uiid == "missing-ui" then
                    return {
                        __rpc_error = {
                            code = -32000,
                            message = "UI project not resolvable: missing-ui",
                        },
                    }
                end
                return { uiid = args.uiid, node_id = args.node_id }
            end,
        },
        add_ui_node = {
            name = "add_ui_node",
            run = function(args)
                record("add_ui_node", args)
                return { created = true, uiid = args.uiid }
            end,
        },
    }
end

package.preload["luascript.ugc.mcp.tools.PrefabTools"] = function()
    return {
        open_prefab = {
            name = "open_prefab",
            run = function(args)
                record("open_prefab", args)
                if args.uuid == "raise" then
                    error("open_prefab exploded")
                end
                return { uuid = args.uuid, owid = args.owid }
            end,
        },
        close_prefab = {
            name = "close_prefab",
            run = function(args)
                record("close_prefab", args)
                return { ok = true }
            end,
        },
        wait_prefab_saved = {
            name = "wait_prefab_saved",
            run = function(args)
                record("wait_prefab_saved", args)
                return {
                    ready = true,
                    prefab = { uuid = args.uuid, libdir = "lib", nodecount = 0 },
                }
            end,
        },
    }
end

package.preload["luascript.ugc.mcp.tools.SessionTools"] = function()
    return {
        init_session = {
            name = "init_session",
            run = function(args)
                record("init_session", args)
                if args.uin == 777 then
                    return {
                        __rpc_error = {
                            code = -32000,
                            message = "SkillConfigAssetService is not registered",
                        },
                    }
                end
                return { ok = true }
            end,
        },
    }
end

package.preload["luascript.ugc.mcp.tools.VarTools"] = function()
    return {
        create_table_var = {
            name = "create_table_var",
            run = function(args)
                record("create_table_var", args)
                if args.id == "upstream" then
                    return {
                        success = true,
                        __rpc_error = {
                            code = -32000,
                            message = "variable backend failed",
                            data = { code = "VAR_BROKEN" },
                        },
                    }
                end
                if args.id == "session" then
                    return {
                        __rpc_error = {
                            code = -32000,
                            message = "session gone",
                            data = { code = "SKILL_SESSION_UNAVAILABLE" },
                        },
                    }
                end
                return { id = args.id }
            end,
        },
    }
end

package.preload["luascript.ugc.mcp.tools.AITreeTools"] = function()
    return {
        add_ai_node = {
            name = "add_ai_node",
            run = function(args)
                record("add_ai_node", args)
                return {
                    __rpc_error = {
                        code = -32000,
                        message = "stale tree revision",
                        data = { code = "AI_REVISION_MISMATCH" },
                    },
                }
            end,
        },
        accept_ai_tree = {
            name = "accept_ai_tree",
            run = function(args)
                record("accept_ai_tree", args)
                return {
                    __rpc_error = {
                        code = -32602,
                        message = "bad tree",
                        data = { code = "INVALID_PARAMS" },
                    },
                }
            end,
        },
    }
end

package.preload["luascript.ugc.mcp.tools.SkillConfigBridge"] = function()
    return {
        GetStatus = function()
            if SKILL_SESSION_OK then
                return { ok = true, owid = 1001 }
            end
            return {
                ok = false,
                code = "SKILL_SESSION_UNAVAILABLE",
                message = "not initialized",
            }
        end,
    }
end

package.preload["luascript.ugc.mcp.tools.SkillTools"] = function()
    return {
        list_skill_capabilities = {
            name = "list_skill_capabilities",
            run = function(args)
                SKILL_CALLS = SKILL_CALLS + 1
                record("list_skill_capabilities", args)
                return { capabilities = {} }
            end,
        },
        list_skill_assets = {
            name = "list_skill_assets",
            run = function(args)
                SKILL_CALLS = SKILL_CALLS + 1
                record("list_skill_assets", args)
                return { assets = {} }
            end,
        },
    }
end
"""


def _prepare_engine(lua: Any, engine: Any) -> None:
    engine.WorldMgr.world_id = 1001
    engine.install(lua.globals())
    lua.globals().FAKE_ENGINE = engine
    lua.execute(STUB_SOURCE, name="bridge_stubs")
    lua.execute("FAKE_ENGINE.ScenePrefabMgr.PlugMapDefaultLib = function(self, owid) end")


@pytest.fixture
def client(lua_runtime: Any, fake_engine: Any) -> SimpleNamespace:
    _prepare_engine(lua_runtime, fake_engine)
    mw = lua_runtime.execute(CLIENT_LUA.read_text(encoding="utf-8"), name="client.lua")
    return SimpleNamespace(lua=lua_runtime, mw=mw, engine=fake_engine)


def _dispatch(
    client: SimpleNamespace,
    tool: str,
    args: dict[str, Any] | None = None,
    *,
    raw: Any = None,
) -> Any:
    payload = raw if raw is not None else client.lua.table_from(args or {})
    return client.mw.dispatch(tool, payload)


def _registered(client: SimpleNamespace) -> set[str]:
    return {name for name, _ in client.mw.bridge.registered.items()}


def _catalog_bridged() -> set[str]:
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    return {entry["name"] for entry in catalog["tools"] if entry["surface"] == "bridged"}


def test_registers_only_the_bridged_surface(client: SimpleNamespace) -> None:
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    folded = {entry["name"] for entry in catalog["tools"] if entry["surface"] == "folded"}

    assert _registered(client) == _catalog_bridged()
    assert len(_registered(client)) == 68
    assert list(client.mw.bridge.shadowed.items()) == []
    for name in folded:
        assert client.mw.tools[name] is not None, name
        assert client.mw.bridge.folded_aliases[name] is not None, name
    assert client.mw.bridge.contract.accept_ai_tree.surface == "bridged"


def test_ui_tool_dispatches_with_caller_args(client: SimpleNamespace) -> None:
    result = _dispatch(client, "get_ui_tree", {"uiid": "ui-1"})

    assert result.success is True
    assert result.result.uiid == "ui-1"
    received = client.lua.globals().RECEIVED.get_ui_tree
    assert received.uiid == "ui-1"
    # If def.run had been called as def.run(def, args), this field would hold
    # the tool definition table instead of the caller's argument table.
    assert received.name is None


def test_prefab_tool_injects_owid_without_mutating_the_caller(
    client: SimpleNamespace,
) -> None:
    raw = client.lua.table_from({"uuid": "p-1"})

    result = client.mw.dispatch("open_prefab", raw)

    assert result.success is True
    received = client.lua.globals().RECEIVED.open_prefab
    assert received.uuid == "p-1"
    assert received.owid == 1001
    assert raw.owid is None


def test_unknown_and_missing_keys_are_invalid_params(client: SimpleNamespace) -> None:
    unknown = _dispatch(client, "get_ui_tree", {"uiid": "u", "extra": 1})
    assert unknown.success is False
    assert unknown.error.code == "INVALID_PARAMS"
    assert unknown.result.startswith("INVALID_PARAMS: unknown parameter: extra")

    missing = _dispatch(client, "get_ui_tree", {})
    assert missing.success is False
    assert missing.error.code == "INVALID_PARAMS"
    assert missing.result.startswith("INVALID_PARAMS: uiid required")

    not_a_table = client.mw.dispatch("get_ui_tree", "not-a-table")
    assert not_a_table.success is False
    assert not_a_table.error.code == "INVALID_PARAMS"


def test_cjson_null_is_dropped_before_validation(client: SimpleNamespace) -> None:
    client.lua.execute(
        "JSON_NULL = newproxy(true);"
        "package.preload['cjson'] = function() return { null = JSON_NULL } end"
    )
    prefab_args = client.lua.table_from({"uuid": "p-1"})
    prefab_args.libdir = client.lua.globals().JSON_NULL
    prefab = client.mw.dispatch("open_prefab", prefab_args)

    assert prefab.success is True
    received = client.lua.globals().RECEIVED.open_prefab
    assert received.libdir is None
    assert not any(key == "libdir" for key, _ in received.items())

    ui_args = client.lua.table_from({"uiid": client.lua.globals().JSON_NULL})
    ui = client.mw.dispatch("get_ui_tree", ui_args)
    assert ui.success is False
    assert ui.error.code == "INVALID_PARAMS"


def test_rpc_error_codes_map_to_the_closed_set(client: SimpleNamespace) -> None:
    invalid = _dispatch(client, "accept_ai_tree", {"tree_uuid": "tree-1"})
    assert invalid.success is False
    assert invalid.error.code == "INVALID_PARAMS"
    assert invalid.result.startswith("INVALID_PARAMS: bad tree")

    revision = _dispatch(
        client,
        "add_ai_node",
        {
            "tree_uuid": "tree-1",
            "expected_revision": 3,
            "node_type_id": "task",
            "relation": "child",
        },
    )
    assert revision.success is False
    assert revision.error.code == "REVISION_MISMATCH"
    assert revision.result.startswith("REVISION_MISMATCH: stale tree revision")
    assert client.lua.globals().RECEIVED.add_ai_node.expected_revision == 3

    upstream = _dispatch(client, "create_table_var", {"id": "upstream"})
    assert upstream.success is False, "an __rpc_error table is never a success"
    assert upstream.error.code == "UPSTREAM_ERROR"
    assert upstream.error.upstream_code == "VAR_BROKEN"
    assert upstream.error.upstream_message == "variable backend failed"

    missing_session = _dispatch(client, "create_table_var", {"id": "session"})
    assert missing_session.success is False
    assert missing_session.error.code == "SESSION_UNAVAILABLE"


def test_run_failure_is_exec_failed(client: SimpleNamespace) -> None:
    result = _dispatch(client, "open_prefab", {"uuid": "raise"})

    assert result.success is False
    assert result.error.code == "EXEC_FAILED"
    assert result.result.startswith("EXEC_FAILED: tool error:")
    assert "open_prefab exploded" in result.result


def test_missing_module_is_tool_unavailable_and_recorded(
    client: SimpleNamespace,
) -> None:
    result = _dispatch(client, "get_node", {"prefab_uuid": "p", "node_uuid": "n"})

    assert result.success is False
    assert result.error.code == "TOOL_UNAVAILABLE"
    assert result.result.startswith("TOOL_UNAVAILABLE: module ")
    assert client.mw.bridge.unavailable["get_node"] is not None
    assert _dispatch(client, "get_ui_tree", {"uiid": "u"}).success is True


def test_module_raising_on_require_leaves_other_tools_working(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        "package.preload['luascript.ugc.mcp.tools.NodeTools'] = function()"
        " error('NodeTools exploded') end"
    )

    result = _dispatch(client, "get_node", {"prefab_uuid": "p", "node_uuid": "n"})

    assert result.success is False
    assert result.error.code == "TOOL_UNAVAILABLE"
    assert "NodeTools exploded" in result.result
    assert client.mw.bridge.unavailable["get_node"] is not None
    assert _dispatch(client, "get_ui_tree", {"uiid": "u"}).success is True


def test_session_gate_blocks_prefab_tools_but_not_ui_or_init_session(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        "FAKE_ENGINE.instances.ScenePrefabMgr = nil;FAKE_ENGINE.classes.ScenePrefabMgr = nil"
    )

    blocked = _dispatch(client, "open_prefab", {"uuid": "p"})
    assert blocked.success is False
    assert blocked.error.code == "SESSION_UNAVAILABLE"

    assert _dispatch(client, "get_ui_tree", {"uiid": "u"}).success is True

    initialized = _dispatch(client, "init_session", {"owid": 1001, "uin": 10001})
    assert initialized.success is True
    assert client.lua.globals().RECEIVED.init_session.owid == 1001


def test_ui_mutation_guard_refuses_unresolvable_project(client: SimpleNamespace) -> None:
    result = _dispatch(client, "add_ui_node", {"uiid": "ui-missing", "ui_type": "label"})

    assert result.success is False
    assert result.error.code == "NOT_FOUND"
    assert client.lua.globals().RECEIVED.add_ui_node is None


def test_ui_mutation_guard_refuses_uneditable_model(client: SimpleNamespace) -> None:
    client.lua.execute(
        "local model = { getUINodeData = function() return {} end } "
        "FAKE_ENGINE.instances.UIEditorModelManager = { "
        "  getEditorModel = function(_self, uiid) return model end }"
    )
    result = _dispatch(client, "add_ui_node", {"uiid": "ui-1", "ui_type": "label"})

    assert result.success is False
    assert result.error.code == "SESSION_UNAVAILABLE"
    assert client.lua.globals().RECEIVED.add_ui_node is None


def test_ui_mutation_guard_refuses_headless_model_without_editor_ui(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        "local model = { getUINodeData = function() return { pDevUINode = {} } end } "
        "FAKE_ENGINE.instances.UIEditorModelManager = { "
        "  getEditorModel = function(_self, uiid) return model end }"
    )
    result = _dispatch(client, "add_ui_node", {"uiid": "ui-1", "ui_type": "label"})

    assert result.success is False
    assert result.error.code == "SESSION_UNAVAILABLE"
    assert "UI editor is not open" in result.error.message
    assert client.lua.globals().RECEIVED.add_ui_node is None


def test_ui_mutation_guard_allows_editable_model_with_editor_ui(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        "local model = { getUINodeData = function() "
        "  return { pDevUINode = {}, children = { {} } } end } "
        "FAKE_ENGINE.instances.UIEditorModelManager = { "
        "  getEditorModel = function(_self, uiid) return model end } "
        "local editor = {} "
        "function editor:getName() return 'UIEditorNode' end "
        "function editor:isVisible() return true end "
        "function editor:numChildren() return 0 end "
        "local root = {} "
        "function root:getName() return '' end "
        "function root:numChildren() return 1 end "
        "function root:getChildAt(i) if i == 0 then return editor end end "
        "GRoot = { getInstance = function() return root end }"
    )
    result = _dispatch(client, "add_ui_node", {"uiid": "ui-1", "ui_type": "label"})

    assert result.success is True, result.result
    assert client.lua.globals().RECEIVED.add_ui_node.uiid == "ui-1"


def test_ui_mutation_guard_refuses_add_to_empty_root(client: SimpleNamespace) -> None:
    client.lua.execute(
        "local model = { getUINodeData = function() "
        "  return { pDevUINode = {}, children = {} } end } "
        "FAKE_ENGINE.instances.UIEditorModelManager = { "
        "  getEditorModel = function(_self, uiid) return model end } "
        "local editor = {} "
        "function editor:getName() return 'UIEditorNode' end "
        "function editor:isVisible() return true end "
        "function editor:numChildren() return 0 end "
        "local root = {} "
        "function root:getName() return '' end "
        "function root:numChildren() return 1 end "
        "function root:getChildAt(i) if i == 0 then return editor end end "
        "GRoot = { getInstance = function() return root end }"
    )
    result = _dispatch(client, "add_ui_node", {"uiid": "ui-1", "ui_type": "label"})

    assert result.success is False
    assert result.error.code == "SESSION_UNAVAILABLE"
    assert "root is empty" in result.error.message
    assert client.lua.globals().RECEIVED.add_ui_node is None


def test_rpc_error_not_resolvable_maps_to_not_found(client: SimpleNamespace) -> None:
    result = _dispatch(client, "get_ui_node", {"uiid": "missing-ui", "node_id": "n-1"})

    assert result.success is False
    assert result.error.code == "NOT_FOUND"
    assert "not resolvable" in result.error.message


def test_skill_session_error_includes_bridge_reason(client: SimpleNamespace) -> None:
    client.lua.execute("SKILL_SESSION_OK = false")
    result = _dispatch(client, "list_skill_assets", {})

    assert result.success is False
    assert result.error.code == "SESSION_UNAVAILABLE"
    assert "not initialized" in result.error.message


def test_init_session_partial_success_when_only_skill_fails(client: SimpleNamespace) -> None:
    result = _dispatch(client, "init_session", {"owid": 1001, "uin": 777})

    assert result.success is True, result.result
    assert result.result.partial is True
    assert result.result.skill_session.ok is False
    assert "skillconfig" in result.result.skill_session_error.lower()
    assert result.result.official_error is None
    assert client.lua.globals().RECEIVED.init_session.uin == 777


def test_wait_prefab_saved_nodecount_is_recalculated(client: SimpleNamespace) -> None:
    client.lua.execute(
        "PREFAB_TREE = { uuid = 'p-1', root = { uuid = 'n-root', children = { "
        "  { uuid = 'n-1', children = {} } } } } "
        "FAKE_ENGINE.ScenePrefabMgr.GetPrefabByUUID = function() return PREFAB_TREE end"
    )
    result = _dispatch(client, "wait_prefab_saved", {"uuid": "p-1"})

    assert result.success is True, result.result
    assert result.result.prefab.nodecount == 2


def test_skill_session_gate_runs_before_dispatch(client: SimpleNamespace) -> None:
    client.lua.execute("SKILL_SESSION_OK = false")
    blocked = _dispatch(client, "list_skill_assets", {})

    assert blocked.success is False
    assert blocked.error.code == "SESSION_UNAVAILABLE"
    assert client.lua.globals().SKILL_CALLS == 0

    client.lua.execute("SKILL_SESSION_OK = true")
    allowed = _dispatch(client, "list_skill_assets", {})
    assert allowed.success is True
    assert client.lua.globals().SKILL_CALLS == 1


def test_skill_catalog_queries_bypass_the_session_gate(client: SimpleNamespace) -> None:
    client.lua.execute("SKILL_SESSION_OK = false")
    result = _dispatch(client, "list_skill_capabilities", {})
    assert result.success is True
    assert client.lua.globals().SKILL_CALLS == 1


def test_folded_official_names_reach_their_replacements(client: SimpleNamespace) -> None:
    assert client.mw.bridge.folded_aliases["set_transform"] == "update_node"
    assert client.mw.bridge.folded_aliases["create_prefab_from_preset"] == "create_from_preset"

    result = _dispatch(
        client,
        "set_transform",
        {"prefab_uuid": "p", "node_uuid": "n", "name": "renamed"},
    )
    assert result.error.code != "UNKNOWN_TOOL"

    client.mw.tools.array_op = client.lua.eval(
        "function(args) FOLDED_ARGS = args; return { success = true, result = {} } end"
    )
    injected = _dispatch(client, "array_add_item", {"value": 5})

    assert injected.success is True, injected.result
    assert client.lua.globals().FOLDED_ARGS.action == "add"
    assert client.lua.globals().FOLDED_ARGS.value == 5


def _load_minimal_bridge(lua: Any) -> Any:
    """Load the module stack so the contract can be adjusted before dispatch."""
    lua.globals().M = lua.table()
    for filename in ("00_util.lua", "01_registry.lua"):
        lua.execute((LUA_DIR / filename).read_text(encoding="utf-8"), name=filename)
        if filename == "00_util.lua":
            lua.execute("setmetatable(_G, { __index = M })")
        if filename == "01_registry.lua":
            lua.globals().MiniWorldMCP = lua.globals().M.MiniWorldMCP
    lua.execute((LUA_DIR / "02_session.lua").read_text(encoding="utf-8"), name="02_session.lua")
    lua.execute(
        (LUA_DIR / "21_tool_contract.lua").read_text(encoding="utf-8"),
        name="21_tool_contract.lua",
    )
    return lua.globals().M.MiniWorldMCP


def test_alias_resolution_and_native_collision(lua_runtime: Any, fake_engine: Any) -> None:
    _prepare_engine(lua_runtime, fake_engine)
    mw = _load_minimal_bridge(lua_runtime)
    lua_runtime.execute(
        "MiniWorldMCP.register('get_ui_tree', function(args)"
        " return { success = true, result = { native = true } } end)"
    )
    lua_runtime.execute("M.tool_contract.tools.get_ui_node.aliases = { 'ui_node_alias' }")
    lua_runtime.execute(
        (LUA_DIR / "21_bridge_dispatch.lua").read_text(encoding="utf-8"),
        name="21_bridge_dispatch.lua",
    )

    assert mw.bridge.shadowed["get_ui_tree"] is True
    native = mw.dispatch("get_ui_tree", lua_runtime.table_from({"uiid": "u"}))
    assert native.result.native is True

    assert mw.bridge.aliases["ui_node_alias"] == "get_ui_node"
    aliased = mw.dispatch(
        "ui_node_alias",
        lua_runtime.table_from({"uiid": "u", "node_id": "n"}),
    )
    assert aliased.success is True
    received = lua_runtime.globals().RECEIVED.get_ui_node
    assert received.uiid == "u"
    assert received.node_id == "n"
