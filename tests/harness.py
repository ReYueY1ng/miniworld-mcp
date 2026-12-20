"""Shared helpers for the offline Lua test harness.

The game runs LuaJIT, so every runtime created here is ``lupa.luajit21`` rather
than lupa's default (newest plain Lua).  Tests should use these helpers instead
of building their own runtime or loading ``fake_engine.lua`` by hand.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = PLUGIN_ROOT.parent.parent
LUA_DIR = Path(__file__).resolve().parent / "lua"
FAKE_ENGINE_PATH = LUA_DIR / "fake_engine.lua"

DUMPS_ENV = "MINIWORLD_MCP_DUMPS"
LEGACY_DUMPS_ENV = "MWRC_DUMPS"

# Builders in tools/ regenerate these from the Lua contract; dispatch must
# never rewrite them as a side effect of serving a call.
GENERATED_ARTIFACTS = (
    PLUGIN_ROOT / "client.lua",
    PLUGIN_ROOT / "contract" / "official_catalog.json",
    PLUGIN_ROOT / "src" / "lua" / "21_tool_contract.lua",
    PLUGIN_ROOT / "tests" / "tool_snapshot.json",
)


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@contextlib.contextmanager
def generated_artifacts_unchanged(
    paths: tuple[Path, ...] = GENERATED_ARTIFACTS,
) -> Iterator[None]:
    """Fail if running the body rewrites any generated artifact."""
    before = {path: file_sha256(path) for path in paths}
    yield
    changed = sorted(str(path) for path in paths if file_sha256(path) != before[path])
    assert not changed, f"dispatch rewrote generated artifacts: {changed}"


def dump_env_name() -> str:
    for name in (DUMPS_ENV, LEGACY_DUMPS_ENV):
        if os.environ.get(name, "").strip():
            return name
    return DUMPS_ENV


def resolve_mwrc_dumps() -> Path:
    """Return the decompiled dump directory from ``MINIWORLD_MCP_DUMPS``.

    There is deliberately no machine-specific default: tests that need the
    dump skip cleanly when the variable is unset or does not point at a
    directory.  The legacy ``MWRC_DUMPS`` name is still accepted.
    """
    name = dump_env_name()
    raw = os.environ.get(name, "").strip()
    if not raw:
        pytest.skip(f"{DUMPS_ENV} is unset; tests needing the game dump are skipped")
    path = Path(raw).expanduser()
    if not path.is_dir():
        pytest.skip(f"{name}={raw!r} is not a directory")
    return path


def new_lua_runtime() -> Any:
    """Create a LuaJIT runtime matching the game's Lua semantics."""
    from lupa import luajit21

    return luajit21.LuaRuntime(unpack_returned_tuples=True)


def load_fake_engine_library(lua: Any) -> Any:
    """Load ``tests/lua/fake_engine.lua`` and return its FakeEngine table."""
    return lua.execute(FAKE_ENGINE_PATH.read_text(encoding="utf-8"))


def new_fake_engine(lua: Any, opts: dict | None = None) -> Any:
    """Create and install a fake engine on ``lua``'s globals."""
    lib = load_fake_engine_library(lua)
    engine = lib.new(opts) if opts else lib.new()
    engine.install(engine)
    return engine


def load_plugin_module(lua: Any, filename: str) -> Any:
    """Execute ``src/lua/<filename>`` and return the shared ``M`` table.

    The modules are normally concatenated into one chunk where ``M`` is a
    local; when loaded individually for tests they share a global ``M`` so
    dependencies built by earlier modules stay visible.
    """
    path = PLUGIN_ROOT / "src" / "lua" / filename
    if not path.is_file():
        raise FileNotFoundError(path)
    lua.globals().M = lua.table()
    lua.execute(path.read_text(encoding="utf-8"), name=filename)
    return lua.globals().M
