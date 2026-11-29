"""Optional game modules must degrade to a structured TOOL_UNAVAILABLE (unit 7)."""

from __future__ import annotations

from typing import Any

import harness
import pytest

CLIENT_PATH = harness.PLUGIN_ROOT / "client.lua"


def _install_fake_cjson(lua: Any) -> None:
    """Emulate the game's cjson module so null sentinels round-trip like production."""
    lua.globals().JSON_NULL = lua.eval("function() return newproxy(true) end")()
    lua.execute("package.preload['cjson'] = function() return { null = JSON_NULL } end")


def _load_client(lua: Any) -> Any:
    return lua.execute(CLIENT_PATH.read_text(encoding="utf-8"), name="client.lua")


@pytest.fixture
def client(lua_runtime: Any, fake_engine: Any) -> Any:
    """The generated client.lua on top of the fake engine, with a usable prefab."""
    fake_engine.WorldMgr.world_id = 0
    _install_fake_cjson(lua_runtime)
    lua_runtime.execute(
        """
        TEST_PREFAB = { uuid = 'prefab-1' }
        TEST_NODE = {
            uuid = 'node-1',
            name = 'Node',
            active = true,
            children = {},
            SetName = function(self, name) self.name = name end,
            GetComponentByName = function(self, name) return nil end,
        }
        TEST_PREFAB.root = TEST_NODE
        ScenePrefabMgr.GetPrefabByUUID = function(self, libdir, uuid) return TEST_PREFAB end
        ScenePrefabMgr.GenMapDefaultLibDir = function(self, owid) return 'lib' end
        ScenePrefabMgr.PlugMapDefaultLib = function(self, owid) end
        """
    )
    return _load_client(lua_runtime)


def _request(lua: Any, client: Any, tool: str, args: dict | None = None) -> Any:
    call = lua.eval(
        "function(mcp, tool, args) return mcp:OnRequest({tool_name = tool, args = args or {}}) end"
    )
    return call(client, tool, lua.table_from(args) if args else lua.table())


# -- update_node: omitted / null parameters stay omitted ---------------------


def _update_node(lua: Any, client: Any, mode: str) -> Any:
    call = lua.eval(
        """
        function(mcp, mode)
            local args = {prefab_uuid = 'prefab-1', node_uuid = 'node-1', libdir = 'lib'}
            if mode == 'null' then args.active = require('cjson').null end
            if mode == 'false' then args.active = false end
            return mcp:OnRequest({tool_name = 'update_node', args = args})
        end
        """
    )
    return call(client, mode)


@pytest.mark.parametrize("mode", ["omit", "null"])
def test_update_node_leaves_active_unchanged(lua_runtime: Any, client: Any, mode: str) -> None:
    result = _update_node(lua_runtime, client, mode)

    assert result.success is True
    assert result.result.applied.active is None
    assert lua_runtime.globals().TEST_NODE.active is True


def test_update_node_explicit_false_still_applies(lua_runtime: Any, client: Any) -> None:
    result = _update_node(lua_runtime, client, "false")

    assert result.success is True
    assert result.result.applied.active is False
    assert lua_runtime.globals().TEST_NODE.active is False


def test_update_node_without_position_creates_no_transform(lua_runtime: Any, client: Any) -> None:
    calls: list[str] = []

    def record(component_name: str) -> None:
        calls.append(component_name)

    lua_runtime.globals().TEST_NODE.GetComponentByName = lambda self, name: record(name)
    lua_runtime.globals().TEST_NODE.CreateComponent = lambda self, name: calls.append(
        "create:" + name
    )

    result = _update_node(lua_runtime, client, "omit")

    assert result.success is True
    assert "create:Transform" not in calls


# -- missing modules ---------------------------------------------------------


def _assert_unavailable(result: Any, needle: str | None = None) -> None:
    assert result.success is False
    assert result.result.startswith("TOOL_UNAVAILABLE:")
    if needle is not None:
        assert needle in result.result


def test_missing_dependency_scanner_is_structured(lua_runtime: Any, client: Any) -> None:
    lua_runtime.execute(
        "package.loaded['luascript.ugc.mcp.tools.DependencyScanner'] = nil;"
        "package.preload['luascript.ugc.mcp.tools.DependencyScanner'] = nil"
    )

    result = _request(
        lua_runtime,
        client,
        "get_prefab_dependencies",
        {"prefab_uuid": "prefab-1", "libdir": "lib"},
    )

    _assert_unavailable(result, "DependencyScanner")


def test_missing_ugc_map_resource_mgr_is_structured(
    lua_runtime: Any, fake_engine: Any, client: Any
) -> None:
    fake_engine.instances.UGCMapResourceMgr = None
    fake_engine.classes.UGCMapResourceMgr = None

    result = _request(
        lua_runtime,
        client,
        "get_component_info",
        {"component_id": "cmp-1", "mod_id": "mod-1"},
    )

    _assert_unavailable(result, "UGCMapResourceMgr")


def test_missing_modpacks_manager_is_structured(lua_runtime: Any, client: Any) -> None:
    result = _request(lua_runtime, client, "get_cur_map_mods", {})

    _assert_unavailable(result, "ModPacksDataManager")


def test_missing_script_log_is_structured(lua_runtime: Any, client: Any) -> None:
    result = _request(lua_runtime, client, "read_debug_log", {})

    _assert_unavailable(result, "ScriptLog")


def test_missing_envsetdata_is_structured(lua_runtime: Any, client: Any) -> None:
    lua_runtime.execute(
        "EnvSetData = nil; UgcAssetType = { ENVSET = 7 };"
        "package.loaded['miniui.module.ugc.gameBaseSetting.data.EnvSetData'] = nil"
    )

    result = _request(lua_runtime, client, "create_config_asset", {"asset_kind": "skybox"})

    _assert_unavailable(result, "EnvSetData")


# -- session getter ----------------------------------------------------------


def test_mcp_status_reports_session_through_getter(lua_runtime: Any, client: Any) -> None:
    result = _request(lua_runtime, client, "mcp_status", {})

    assert result.success is True
    assert result.result.session_initialized is False
