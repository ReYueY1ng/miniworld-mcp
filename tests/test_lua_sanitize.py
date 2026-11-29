"""Lua serialization, JSON-null normalization and availability helpers (plan unit 7)."""

from __future__ import annotations

from typing import Any

import harness
import pytest


@pytest.fixture
def util(lua_runtime: Any) -> Any:
    """The 00_util module table loaded in a fresh LuaJIT runtime."""
    return harness.load_plugin_module(lua_runtime, "00_util.lua")


def _install_fake_cjson(lua: Any) -> None:
    """Emulate the game's cjson module (the harness runtime has no C module)."""
    lua.globals().JSON_NULL = lua.eval("function() return newproxy(true) end")()
    lua.execute("package.preload['cjson'] = function() return { null = JSON_NULL } end")


# -- SanitizeForJson ---------------------------------------------------------


def test_sanitize_keeps_numeric_and_string_keys(lua_runtime: Any, util: Any) -> None:
    value = lua_runtime.eval("function() return {a = 1, [1] = 'x'} end")()
    result = util.SanitizeForJson(value)

    assert result.a == 1
    assert result[1] == "x"


def test_sanitize_shared_subtable_is_not_reported_as_circular(lua_runtime: Any, util: Any) -> None:
    value = lua_runtime.eval("function() local s = {x = 1}; return {a = s, b = s} end")()
    result = util.SanitizeForJson(value)

    assert result.a.x == 1
    assert result.b.x == 1


def test_sanitize_still_detects_a_real_cycle(lua_runtime: Any, util: Any) -> None:
    value = lua_runtime.eval("function() local t = {}; t.self = t; return t end")()
    result = util.SanitizeForJson(value)

    assert result.self == "[circular]"


def test_sanitize_stringifies_non_string_keys(lua_runtime: Any, util: Any) -> None:
    value = lua_runtime.eval("function() return {[true] = 'yes'} end")()
    result = util.SanitizeForJson(value)

    assert result["true"] == "yes"


def test_sanitize_drops_json_null(lua_runtime: Any, util: Any) -> None:
    _install_fake_cjson(lua_runtime)
    value = lua_runtime.eval("function() return {a = require('cjson').null, b = 1} end")()
    result = util.SanitizeForJson(value)

    assert result.a is None
    assert result.b == 1


# -- DeepNullToNil -----------------------------------------------------------


def test_deep_null_to_nil_removes_nested_nulls(lua_runtime: Any, util: Any) -> None:
    _install_fake_cjson(lua_runtime)
    value = lua_runtime.eval(
        "function() local n = require('cjson').null;"
        " return {a = n, b = {c = n, d = 1}, list = {1, n}} end"
    )()
    util.DeepNullToNil(value)

    assert value.a is None
    assert value.b.c is None
    assert value.b.d == 1
    assert list(value.list.values()) == [1]


def test_deep_null_to_nil_keeps_false_and_zero(lua_runtime: Any, util: Any) -> None:
    _install_fake_cjson(lua_runtime)
    value = lua_runtime.eval("function() return {a = false, b = 0} end")()
    util.DeepNullToNil(value)

    assert value.a is False
    assert value.b == 0


# -- Availability helpers ----------------------------------------------------


def test_safe_require_missing_module_returns_structured_error(util: Any) -> None:
    mod, err = util.safe_require("no.such.optional.module", "DependencyScanner not available")

    assert mod is None
    assert err == "DependencyScanner not available"


def test_tool_unavailable_marks_the_error_code(util: Any) -> None:
    result = util.tool_unavailable("ScriptLog not available")

    assert result.success is False
    assert result.result.startswith("TOOL_UNAVAILABLE:")
