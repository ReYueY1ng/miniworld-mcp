"""Self-checks for the offline test environment (no game client required)."""

from __future__ import annotations

from typing import Any

import harness
import pytest


def test_lupa_runtime_is_luajit(lua_runtime: Any) -> None:
    version = lua_runtime.eval("jit and jit.version")
    assert isinstance(version, str), "LuaJIT must expose the jit global"
    assert version.startswith("LuaJIT")


def test_fake_engine_exposes_engine_stubs(lua_runtime: Any, fake_engine: Any) -> None:
    globals_ = lua_runtime.globals()
    for name in (
        "UGCClassList",
        "GetInst",
        "UGCGetInst",
        "AccountManager",
        "WorldMgr",
        "ScenePrefabMgr",
    ):
        assert globals_[name] is not None, f"fake engine did not install {name}"

    account = fake_engine.GetInst("AccountManager")
    assert account.uin == 10001
    assert account.getUin(account) == 10001
    assert account.getNickName(account) == "FakePlayer"

    world = fake_engine.UGCGetInst("WorldMgr")
    assert world.getFromWorldID(world) == 1001
    assert world.getCurWorldName(world) == "FakeWorld"

    schema_class = fake_engine.UGCClassList.SchemaExporter
    schema = schema_class.GetInst(schema_class)
    assert schema.listComponentTypes(schema)[2].name == "ScriptComponent"

    assert len(fake_engine.calls_for(fake_engine, "GetInst")) == 1
    assert len(fake_engine.calls_for(fake_engine, "UGCGetInst")) == 1


def test_fake_engine_can_inject_and_reset_calls(fake_engine: Any) -> None:
    fake_engine.inject(fake_engine, "GetInst", lambda name: "injected:" + name)
    assert fake_engine.GetInst("Anything") == "injected:Anything"
    assert len(fake_engine.calls_for(fake_engine, "GetInst")) == 0

    fake_engine.reset(fake_engine)
    fake_engine.GetInst("Whatever")
    assert len(fake_engine.calls) == 1
    fake_engine.reset(fake_engine)
    assert len(fake_engine.calls) == 0


def test_fake_engine_prefab_node_factory(lua_runtime: Any, fake_engine: Any) -> None:
    prefab = fake_engine.create_prefab(fake_engine, "House")
    assert prefab.name == "House"
    assert prefab.uuid

    root = fake_engine.add_node(
        fake_engine,
        prefab,
        lua_runtime.table_from({"name": "Root"}),
    )
    child = fake_engine.add_node(
        fake_engine,
        prefab,
        lua_runtime.table_from({"name": "Door", "parent_uuid": root.uuid}),
    )
    assert prefab.root_uuid == root.uuid
    assert child.parent_uuid == root.uuid
    assert root.children[1] == child.uuid

    component = fake_engine.add_component(
        fake_engine,
        prefab,
        child,
        lua_runtime.table_from({"name": "Transform"}),
    )
    assert component.__name == "Transform"
    assert child.components[1].__name == "Transform"

    assert fake_engine.last_call(fake_engine, "add_component").args.name == "Transform"


def test_mwrc_dumps_has_no_implicit_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(harness.DUMPS_ENV, raising=False)
    monkeypatch.delenv(harness.LEGACY_DUMPS_ENV, raising=False)
    with pytest.raises(pytest.skip.Exception):
        harness.resolve_mwrc_dumps()


def test_mwrc_dumps_reads_environment(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
) -> None:
    monkeypatch.delenv(harness.LEGACY_DUMPS_ENV, raising=False)
    monkeypatch.setenv(harness.DUMPS_ENV, str(tmp_path))
    assert harness.resolve_mwrc_dumps() == tmp_path


def test_legacy_mwrc_dumps_env_is_still_read(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
) -> None:
    monkeypatch.delenv(harness.DUMPS_ENV, raising=False)
    monkeypatch.setenv(harness.LEGACY_DUMPS_ENV, str(tmp_path))
    assert harness.resolve_mwrc_dumps() == tmp_path
