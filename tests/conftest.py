"""Pytest fixtures for the offline miniworld-mcp harness."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import harness
import pytest


@pytest.fixture(autouse=True)
def isolated_audit_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MINIWORLD_MCP_AUDIT_FILE", str(tmp_path / "audit.jsonl"))
    monkeypatch.delenv("MINIWORLD_MCP_AUDIT_CONSOLE", raising=False)
    monkeypatch.delenv("MWRC_MCP_AUDIT_FILE", raising=False)
    monkeypatch.delenv("MWRC_MCP_AUDIT_CONSOLE", raising=False)


@pytest.fixture(autouse=True)
def app_context(tmp_path: Path) -> Iterator[Any]:
    """Install a real ``mwrc.context.AppContext``: ``mwrc.api`` reads it globally."""
    # Standard harness setup, not plugin production code: the facade needs a live context.
    from mwrc.config import AppConfig
    from mwrc.context import init_context, reset_context
    from mwrc.paths import AppPaths

    root = tmp_path / "mwrc-root"
    paths = AppPaths(
        root=root,
        config_file=root / "config.json",
        log_dir=root / "logs",
        plugin_dir=root / "plugins",
        state_file=root / "pluginstate.json",
    )
    context = init_context(AppConfig(token="test-token", port=0), paths)
    try:
        yield context
    finally:
        reset_context()


@pytest.fixture(scope="session")
def mwrc_dumps() -> Path:
    """Decompiled dump directory; skips when MINIWORLD_MCP_DUMPS is unset."""
    return harness.resolve_mwrc_dumps()


@pytest.fixture
def lua_runtime() -> Any:
    """A fresh LuaJIT runtime (the game's Lua flavour)."""
    return harness.new_lua_runtime()


@pytest.fixture
def fake_engine_library(lua_runtime: Any) -> Any:
    """The FakeEngine module loaded from tests/lua/fake_engine.lua."""
    return harness.load_fake_engine_library(lua_runtime)


@pytest.fixture
def fake_engine(lua_runtime: Any, fake_engine_library: Any) -> Iterator[Any]:
    """A fake engine with UGCClassList/GetInst/AccountManager/... installed."""
    engine = fake_engine_library.new()
    engine.install(engine)
    yield engine
    engine.uninstall(engine)
