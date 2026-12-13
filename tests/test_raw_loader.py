"""The raw-loader chain: exec tools must compile with a loader 1.61 left alive.

1.61 replaces ``_G.loadstring`` with a policy layer that refuses real code, so
``exec_code``/``exec_ugc_code`` compiled every body with a loader that rejects
it.  ``M.rawLoadstring`` walks ``MWRCClient.rawLoadstring`` →
``MWRC.loadstring`` → ``SecurityMgr.native.loadstring`` → ``_G.loadstring`` and
returns the first that is a function, and it must do so per call: MWRCClient
publishes its loader after plugins may already have loaded, so an eager capture
would freeze the policy layer in place with no compile-time signal.
"""

from __future__ import annotations

from types import SimpleNamespace

import harness
import pytest

CLIENT_LUA = harness.PLUGIN_ROOT / "client.lua"
EXACT_MISSING = (
    "no raw loader available (tried MWRCClient.rawLoadstring, MWRC.loadstring, "
    "SecurityMgr.native.loadstring, _G.loadstring)"
)
POLICY_MESSAGE = "policy layer: only literal data payloads are accepted"

# The 1.61 swap, reproduced: the original compiler survives as NATIVE_LOADSTRING
# and the global name now points at a policy function that returns nil + error.
POLICY_161 = f"""
NATIVE_LOADSTRING = loadstring
POLICY_CALLS = 0
_G.loadstring = function(code, name)
    POLICY_CALLS = POLICY_CALLS + 1
    return nil, "{POLICY_MESSAGE}"
end
"""


def raw(util, code):
    """``M.rawLoadstring`` returns whatever the chosen loader returned."""
    returns = util.rawLoadstring(code)
    values = list(returns) if isinstance(returns, tuple) else [returns]
    return values[0], (values[1] if len(values) > 1 else None)


@pytest.fixture
def util(lua_runtime):
    """``00_util.lua`` loaded while ``_G.loadstring`` is already the policy layer."""
    lua_runtime.execute(POLICY_161, name="policy_161")
    return harness.load_plugin_module(lua_runtime, "00_util.lua")


def test_no_candidate_at_all_reports_the_exact_chain(util, lua_runtime) -> None:
    lua_runtime.execute("_G.loadstring = nil")

    chunk, errorlog = raw(util, "return 1+1")

    assert chunk is None
    assert errorlog == EXACT_MISSING
    assert util.RAW_LOADER_MISSING == EXACT_MISSING


def test_policy_loader_is_the_last_resort_and_its_error_survives(util, lua_runtime) -> None:
    chunk, errorlog = raw(util, "return 1+1")

    assert chunk is None
    assert errorlog == POLICY_MESSAGE
    assert errorlog != EXACT_MISSING
    assert lua_runtime.eval("POLICY_CALLS") == 1


def test_bare_loadstring_cannot_compile_under_the_policy(lua_runtime) -> None:
    """The control: the global this replaced really does refuse the body."""
    lua_runtime.execute(POLICY_161, name="policy_161")

    compiled_nothing = lua_runtime.eval(
        "(function() local chunk = loadstring('return 1+1') return chunk == nil end)()"
    )

    assert compiled_nothing is True


def test_loader_published_after_load_is_picked_up_per_call(util, lua_runtime) -> None:
    assert raw(util, "return 1")[0] is None

    lua_runtime.execute(
        """
        MWRCClient = {}
        MWRCClient.rawLoadstring = function(code, name) return NATIVE_LOADSTRING(code, name) end
        """
    )
    chunk, errorlog = raw(util, "return 1+1")

    assert errorlog is None
    assert chunk() == 2


def test_candidate_order_prefers_the_client_loader(util, lua_runtime) -> None:
    lua_runtime.execute(
        """
        MWRC = { loadstring = function() return "from_MWRC" end }
        SecurityMgr = { native = { loadstring = function() return "from_SecurityMgr" end } }
        MWRCClient = { rawLoadstring = function() return "from_MWRCClient" end }
        """
    )

    chunk, errorlog = raw(util, "anything")

    assert errorlog is None
    assert chunk == "from_MWRCClient"


def test_mwrc_loadstring_beats_the_policy_layer(util, lua_runtime) -> None:
    lua_runtime.execute('MWRC = { loadstring = function() return "from_MWRC" end }')

    chunk, errorlog = raw(util, "anything")

    assert errorlog is None
    assert chunk == "from_MWRC"


def test_security_mgr_native_loader_is_used_when_the_client_has_none(util, lua_runtime) -> None:
    lua_runtime.execute(
        """
        MWRC = {}
        SecurityMgr = { native = { loadstring = function() return "from_SecurityMgr" end } }
        """
    )

    chunk, errorlog = raw(util, "anything")

    assert errorlog is None
    assert chunk == "from_SecurityMgr"


def _client_with_policy(lua_runtime, fake_engine) -> SimpleNamespace:
    """The real bundle, executed with a 1.61 policy loader already installed."""
    fake_engine.install(lua_runtime.globals())
    lua_runtime.execute(POLICY_161, name="policy_161")
    lua_runtime.execute(
        """
        MWRCClient = {
            rawLoadstring = function(code, name) return NATIVE_LOADSTRING(code, name) end,
        }
        SecurityMgr = { native = { loadstring = NATIVE_LOADSTRING } }
        """,
        name="client_loader_161",
    )
    mw = lua_runtime.execute(CLIENT_LUA.read_text(encoding="utf-8"), name="client.lua")
    return SimpleNamespace(lua=lua_runtime, mw=mw)


def test_exec_code_compiles_through_the_raw_loader(lua_runtime, fake_engine) -> None:
    client = _client_with_policy(lua_runtime, fake_engine)

    result = client.mw.dispatch("exec_code", client.lua.table_from({"code": "return 6*7"}))

    assert result["success"] is True
    assert list(result["result"]["returns"].values()) == [42]


def test_exec_ugc_code_compiles_through_the_raw_loader(lua_runtime, fake_engine) -> None:
    client = _client_with_policy(lua_runtime, fake_engine)
    lua_runtime.execute(
        """
        ModScriptSourceType = { Official = 1, DevTrigger = 2, DevScript = 3 }
        CmpLogType = { System = 1 }
        CmpEnvEnum = { LogLevel = { Error = 1 } }
        Service = { Log = { PrintDevLog = function() end } }
        UGCGetInst = (function(original)
            return function(name)
                if name == "ScriptEnvMgr" then
                    return { GetScriptFenv = function() return {} end }
                end
                return original(name)
            end
        end)(UGCGetInst)
        """
    )

    result = client.mw.dispatch("exec_ugc_code", client.lua.table_from({"code": "return 1, 'two'"}))

    assert result["success"] is True
    assert list(result["result"]["returns"].values()) == [1, "two"]


def test_policy_only_environment_fails_but_the_published_loader_compiles(
    lua_runtime, fake_engine
) -> None:
    """1.61 swaps loadstring; MWRCClient publishes its loader afterwards.

    With only the policy layer present the tool fails, and the same call
    compiles once MWRCClient publishes a loader — which proves the fallback is
    what carries ``exec_code`` and that resolving it per call lets a
    later-published loader take effect.
    """
    fake_engine.install(lua_runtime.globals())
    lua_runtime.execute(POLICY_161, name="policy_161")
    mw = lua_runtime.execute(CLIENT_LUA.read_text(encoding="utf-8"), name="client.lua")

    before = mw.dispatch("exec_code", lua_runtime.table_from({"code": "return 1+1"}))

    assert before["success"] is False
    assert before["result"] == f"loadstring failed: {POLICY_MESSAGE}"

    lua_runtime.execute(
        """
        MWRCClient = {}
        MWRCClient.rawLoadstring = function(code, name) return NATIVE_LOADSTRING(code, name) end
        """
    )
    after = mw.dispatch("exec_code", lua_runtime.table_from({"code": "return 1+1"}))

    assert after["success"] is True
    assert list(after["result"]["returns"].values()) == [2]


def test_exec_code_reports_the_coded_error_when_no_loader_exists(lua_runtime, fake_engine) -> None:
    client = _client_with_policy(lua_runtime, fake_engine)
    lua_runtime.execute("MWRCClient = nil; SecurityMgr = nil; _G.loadstring = nil")

    result = client.mw.dispatch("exec_code", client.lua.table_from({"code": "return 1"}))

    assert result["success"] is False
    assert result["error"]["code"] == "RAW_LOADER_MISSING"
    assert result["error"]["message"] == EXACT_MISSING
    assert result["result"] == f"RAW_LOADER_MISSING: {EXACT_MISSING}"
