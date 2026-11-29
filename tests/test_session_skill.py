"""Skill session bootstrap during ensure_session (unit 14).

The official SkillTools module owns a session separate from the prefab one.
It must be started exactly once, from ensure_session, and a failing bootstrap
must leave the prefab session usable while skill tools stay gated.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import harness
import pytest

ROOT = harness.PLUGIN_ROOT
CLIENT_LUA = ROOT / "client.lua"
LUA_DIR = ROOT / "src" / "lua"

SKILL_BRIDGE = "luascript.ugc.mcp.tools.SkillConfigBridge"


def _load_session_modules(lua: Any) -> Any:
    """Load 00/01/02 individually so M.ensure_session is callable directly."""
    lua.globals().M = lua.table()
    for filename in ("00_util.lua", "01_registry.lua", "02_session.lua"):
        lua.execute((LUA_DIR / filename).read_text(encoding="utf-8"), name=filename)
        if filename == "00_util.lua":
            lua.execute("setmetatable(_G, { __index = M })")
    return lua.globals().M


@pytest.fixture
def session(lua_runtime: Any, fake_engine: Any) -> SimpleNamespace:
    fake_engine.WorldMgr.world_id = 1001
    fake_engine.install(lua_runtime.globals())
    lua_runtime.execute(
        """
        SCENE_OWIDS = {}
        ScenePrefabMgr.PlugMapDefaultLib = function(self, owid)
            SCENE_OWIDS[#SCENE_OWIDS + 1] = owid
        end
        LOGS = {}
        print = function(line) LOGS[#LOGS + 1] = tostring(line) end
        SKILL_BEGIN_CALLS = 0
        SKILL_BEGIN_OWID = nil
        """
    )
    m = _load_session_modules(lua_runtime)
    return SimpleNamespace(lua=lua_runtime, m=m, engine=fake_engine)


def _stub_bridge(lua: Any, body: str) -> None:
    lua.execute(f"package.preload['{SKILL_BRIDGE}'] = function() return {body} end")


def test_begin_session_runs_exactly_once_across_two_ensure_session_calls(
    session: SimpleNamespace,
) -> None:
    _stub_bridge(
        session.lua,
        """
        {
            BeginSession = function(owid)
                SKILL_BEGIN_CALLS = SKILL_BEGIN_CALLS + 1
                SKILL_BEGIN_OWID = owid
                return { ok = true }
            end,
        }
        """,
    )

    assert session.m.ensure_session() is True
    assert session.m.ensure_session() is True

    globals_ = session.lua.globals()
    assert globals_.SKILL_BEGIN_CALLS == 1
    assert globals_.SKILL_BEGIN_OWID == 1001
    # PlugMapDefaultLib still runs once, before the skill bootstrap.
    assert list(globals_.SCENE_OWIDS.values()) == [1001]

    status = session.m.get_skill_session_status()
    assert status.skill_session is True
    assert status.skill_session_error is None


def test_raising_bridge_leaves_the_session_usable(
    session: SimpleNamespace,
) -> None:
    _stub_bridge(
        session.lua,
        """
        {
            BeginSession = function(owid)
                SKILL_BEGIN_CALLS = SKILL_BEGIN_CALLS + 1
                error("skill backend exploded")
            end,
        }
        """,
    )

    assert session.m.ensure_session() is True
    status = session.m.get_skill_session_status()
    assert status.skill_session is False
    assert "skill backend exploded" in str(status.skill_session_error)

    logs = [str(line) for line in session.lua.globals().LOGS.values()]
    assert any("skill session bootstrap failed" in line and "exploded" in line for line in logs), (
        logs
    )

    # The recorded failure is final for this session: no retry per request.
    assert session.m.ensure_session() is True
    assert session.lua.globals().SKILL_BEGIN_CALLS == 1


def test_missing_bridge_keeps_skill_tools_gated(lua_runtime: Any, fake_engine: Any) -> None:
    fake_engine.WorldMgr.world_id = 1001
    fake_engine.install(lua_runtime.globals())
    lua_runtime.execute(
        """
        ScenePrefabMgr.PlugMapDefaultLib = function(self, owid) end
        print = function() end
        """
    )
    client = lua_runtime.execute(CLIENT_LUA.read_text(encoding="utf-8"), name="client.lua")

    # A non-skill tool still works and starts the prefab session.
    native = client.dispatch("list_prefabs", lua_runtime.table_from({"libdir": "lib"}))
    assert native.success is True

    status = client.dispatch("mcp_status", lua_runtime.table())
    assert status.success is True
    assert status.result.skill_session is False
    assert "SkillConfigBridge" in str(status.result.skill_session_error)

    skill = client.dispatch("list_skill_capabilities", lua_runtime.table())
    assert skill.success is False
    assert skill.error.code == "SESSION_UNAVAILABLE"
