"""Hot reload of this plugin's client bundle, built from ``src/lua``.

This is the end-to-end version against the real ``tools/build_client.py`` (the
core repo carries the unit version against a stub; both must exist and neither
replaces the other).  A temporary plugin directory holds a copy of this
plugin's sources, so an edit to ``src/lua`` must produce exactly one rebuilt
bundle handed to the client plugin manager, and a broken source must leave the
previous bundle in place.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import harness
import pytest
from loguru import logger

PLUGIN_ROOT = harness.PLUGIN_ROOT
BUILD = PLUGIN_ROOT / "tools" / "build_client.py"
LUA_SRC = PLUGIN_ROOT / "src" / "lua"


def _make_plugin(plugins_dir: Path, name: str = "LuaFolder") -> Path:
    folder = plugins_dir / name
    (folder / "tools").mkdir(parents=True)
    shutil.copytree(LUA_SRC, folder / "src" / "lua")
    shutil.copy2(BUILD, folder / "tools" / "build_client.py")
    (folder / "manifest.json").write_text(
        json.dumps({"name": name, "type": "both", "enabled": True}),
        encoding="utf-8",
    )
    subprocess.run(
        [sys.executable, str(folder / "tools" / "build_client.py")],
        cwd=folder,
        check=True,
        capture_output=True,
        timeout=120,
    )
    return folder


class _ClientRecorder:
    """Stand-in for ``ClientPluginManager``: records what the host would send."""

    def __init__(self) -> None:
        self.loads: list[dict[str, Any]] = []
        self.unloads: list[str] = []

    def reset(self) -> None:
        self.loads.clear()

    async def load(self, name: str, *, folder_path: str | Path | None = None) -> bool:
        return True

    async def reload(self, name: str, *, folder_path: str | Path | None = None) -> bool:
        assert folder_path is not None, "the host always names the plugin folder"
        content = (Path(folder_path) / "client.lua").read_bytes()
        self.loads.append({"name": name, "content": content})
        return True

    async def unload(self, name: str) -> bool:
        self.unloads.append(name)
        return True


@pytest.fixture
def hotreload_mod() -> Any:
    # 内部集成测试: mwrc.api 没有注入 watch 事件的接缝, 所以直接触达核心内部。
    from mwrc import hotreload

    hotreload._debounce.clear()
    with hotreload._self_written_lock:
        hotreload._self_written_client.clear()
    yield hotreload
    with hotreload._self_written_lock:
        hotreload._self_written_client.clear()
    hotreload._debounce.clear()


@pytest.fixture
def plugin_dir(tmp_path: Path, app_context: Any) -> Path:
    plugins_dir = tmp_path / "plugins"
    plugins_dir.mkdir()
    app_context.paths = dataclasses.replace(app_context.paths, plugin_dir=plugins_dir)
    if app_context.plugins is None:
        app_context.plugins = SimpleNamespace(
            is_enabled=lambda name, manifest: True,
            loaded={},
        )
    return plugins_dir


@pytest.fixture
def plugin(plugin_dir: Path) -> Path:
    """Temp folder plugin, fully built before any reload is driven."""
    return _make_plugin(plugin_dir)


@pytest.fixture
def client(app_context: Any) -> _ClientRecorder:
    recorder = _ClientRecorder()
    app_context.client_plugins = recorder
    return recorder


def _edit(hotreload: Any, path: Path) -> None:
    from watchfiles import Change

    asyncio.run(hotreload._handle_change(Change.modified, str(path)))


def test_classifier_recognizes_lua_sources(plugin: Path, hotreload_mod: Any) -> None:
    folder = plugin
    source = folder / "src" / "lua" / "00_util.lua"
    nested = folder / "src" / "lua" / "nested" / "extra.lua"
    nested.parent.mkdir()
    nested.write_text("-- nested\n", encoding="utf-8")

    assert hotreload_mod._identify_plugin(str(source)) == ("LuaFolder", "lua_src")
    assert hotreload_mod._identify_plugin(str(nested)) == ("LuaFolder", "lua_src")
    assert hotreload_mod._identify_plugin(str(folder / "client.lua")) == ("LuaFolder", "folder")
    assert hotreload_mod._identify_plugin(str(folder / "src" / "lua" / "notes.txt")) == (
        None,
        None,
    )


def test_plugin_without_build_script_ignores_src_lua(plugin_dir: Path, hotreload_mod: Any) -> None:
    folder = plugin_dir / "PlainPlugin"
    (folder / "src" / "lua").mkdir(parents=True)
    source = folder / "src" / "lua" / "thing.lua"
    source.write_text("return 1\n", encoding="utf-8")

    assert hotreload_mod._identify_plugin(str(source)) == (None, None)


def test_src_edit_rebuilds_and_sends_once(
    plugin: Path, hotreload_mod: Any, client: _ClientRecorder
) -> None:
    source = plugin / "src" / "lua" / "00_util.lua"
    marker = b"-- rebuilt marker 5f0c1e\n"
    source.write_bytes(source.read_bytes() + marker)

    _edit(hotreload_mod, source)

    assert len(client.loads) == 1, client.loads
    assert client.loads[0]["name"] == "LuaFolder"
    assert marker in client.loads[0]["content"]
    assert client.unloads == []
    assert hotreload_mod._suppress_count == 0


def test_build_runs_when_the_plugin_folder_is_relative(
    plugin: Path, tmp_path: Path, hotreload_mod: Any
) -> None:
    """The host passes a relative folder while the child runs with ``cwd=<folder>``."""
    relative = plugin.relative_to(tmp_path)
    client_lua = plugin / "client.lua"
    before = client_lua.read_bytes()
    source = plugin / "src" / "lua" / "00_util.lua"
    source.write_bytes(source.read_bytes() + b"-- relative path probe\n")

    with contextlib.chdir(tmp_path):
        assert hotreload_mod._build_client_bundle("LuaFolder", str(relative)) is True

    assert client_lua.read_bytes() != before


def test_build_failure_keeps_old_client_and_sends_nothing(
    plugin: Path, hotreload_mod: Any, client: _ClientRecorder
) -> None:
    client_lua = plugin / "client.lua"
    old = client_lua.read_bytes()
    source = plugin / "src" / "lua" / "00_util.lua"
    messages: list[str] = []

    def sink(message: object) -> None:
        messages.append(str(message))

    handler_id = logger.add(sink, level="ERROR")
    try:
        source.write_text("local = = broken\n", encoding="utf-8")
        _edit(hotreload_mod, source)
    finally:
        logger.remove(handler_id)

    assert client_lua.read_bytes() == old
    assert client.loads == []
    assert any("Build failed" in message for message in messages), messages


def test_missing_build_script_is_reported_without_a_traceback(
    tmp_path: Path, hotreload_mod: Any
) -> None:
    folder = tmp_path / "plugins" / "NoBuild"
    (folder / "src" / "lua").mkdir(parents=True)
    messages: list[str] = []

    def sink(message: object) -> None:
        text = str(message)
        if "Build script not found" in text:
            messages.append(text)

    handler_id = logger.add(sink, level="ERROR")
    try:
        assert hotreload_mod._build_client_bundle("NoBuild", str(folder)) is False
    finally:
        logger.remove(handler_id)

    assert messages, "missing build script must be logged"
    assert "build_client.py" in messages[0]


def test_self_written_bundle_is_ignored(hotreload_mod: Any, plugin: Path) -> None:
    """The bundle this plugin just wrote must not trigger another reload."""
    before = hotreload_mod._suppress_count
    client_lua = plugin / "client.lua"
    with hotreload_mod.suppression():
        client_lua.write_bytes(client_lua.read_bytes() + b"-- suppression probe\n")

    assert hotreload_mod._suppress_count == before
