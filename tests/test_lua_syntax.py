"""Compile every ``src/lua/*.lua`` module with lupa (compile-only, no execution).

This catches syntax errors in the real sources even when ``luac`` is not
installed, without running the modules against an engine or touching game
state.
"""

from __future__ import annotations

from pathlib import Path

import harness
import pytest

LUA_DIR = harness.PLUGIN_ROOT / "src" / "lua"
MODULES = sorted(LUA_DIR.glob("*.lua"))


def test_source_modules_exist() -> None:
    assert MODULES, f"no Lua modules found under {LUA_DIR}"


@pytest.mark.parametrize("path", MODULES, ids=lambda p: p.name)
def test_module_compiles(lua_runtime, path: Path) -> None:
    source = path.read_text(encoding="utf-8")
    compiled = lua_runtime.compile(source, name=path.name)
    assert compiled is not None


def test_syntax_error_is_reported(lua_runtime) -> None:
    """Negative control: compile() really rejects broken Lua."""
    with pytest.raises(Exception, match=r"unexpected symbol|near"):
        lua_runtime.compile("local x = ", name="broken.lua")
