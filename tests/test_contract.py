"""Registration parity for the native and bridged tool surfaces.

Native handlers are registered by literal ``MiniWorldMCP.register`` calls.
The bridged half is registered by ``21_bridge_dispatch.lua`` from the generated
contract, so it must stay disjoint from the native names and cover every
``surface == "bridged"`` catalog entry exactly once.
"""

from __future__ import annotations

import importlib.util
import json
import re
from dataclasses import dataclass

import harness
import pytest

LUA_DIR = harness.PLUGIN_ROOT / "src" / "lua"
TOOL_DEFS_PATH = harness.PLUGIN_ROOT / "tool_defs.py"
CATALOG_PATH = harness.PLUGIN_ROOT / "contract" / "official_catalog.json"

DIRECT_REGISTER_RE = re.compile(r"MiniWorldMCP\.register\(\s*(['\"])(?P<name>[A-Za-z0-9_]+)\1")

UI_TOOL_NAMES = {
    "get_ui_tree",
    "get_ui_node",
    "add_ui_node",
    "set_ui_node_props",
    "set_ui_component_property",
    "remove_ui_node",
    "move_ui_node",
    "save_ui_project",
    "close_ui_project",
    "list_ui_images",
    "list_ui_component_types",
}


@dataclass(frozen=True)
class Registration:
    name: str
    file: str
    line: int

    def where(self) -> str:
        return f"{self.file}:{self.line}"


def _load_tool_defs():
    spec = importlib.util.spec_from_file_location("tool_defs_contract", TOOL_DEFS_PATH)
    assert spec is not None and spec.loader is not None, f"missing {TOOL_DEFS_PATH}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _parse_registrations() -> list[Registration]:
    registrations: list[Registration] = []
    for path in sorted(LUA_DIR.glob("*.lua")):
        text = path.read_text(encoding="utf-8")
        for match in DIRECT_REGISTER_RE.finditer(text):
            registrations.append(
                Registration(match.group("name"), path.name, _line_of(text, match.start()))
            )
    return registrations


@pytest.fixture(scope="module")
def tool_defs_module():
    return _load_tool_defs()


@pytest.fixture(scope="module")
def native_defs(tool_defs_module):
    return tool_defs_module.TOOL_DEFS


@pytest.fixture(scope="module")
def bridged_defs(tool_defs_module):
    return tool_defs_module.BRIDGED_TOOL_DEFS


@pytest.fixture(scope="module")
def catalog() -> dict:
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def registrations() -> list[Registration]:
    return _parse_registrations()


def _by_name(registrations: list[Registration]) -> dict[str, Registration]:
    out: dict[str, Registration] = {}
    for reg in registrations:
        out.setdefault(reg.name, reg)
    return out


def test_registrations_have_no_duplicates(registrations: list[Registration]) -> None:
    seen: dict[str, Registration] = {}
    duplicates = []
    for reg in registrations:
        if reg.name in seen:
            duplicates.append(
                f"{reg.name} registered twice ({seen[reg.name].where()}, {reg.where()})"
            )
        else:
            seen[reg.name] = reg
    assert not duplicates, "; ".join(duplicates)


def test_native_registration_set_matches_tool_defs(
    registrations: list[Registration], native_defs
) -> None:
    lua_names = {reg.name for reg in registrations}
    defs_names = {td.name for td in native_defs}
    by_name = _by_name(registrations)

    missing_in_lua = sorted(defs_names - lua_names)
    missing_in_defs = sorted(lua_names - defs_names)
    details = []
    if missing_in_lua:
        details.append(f"advertised native but not registered in Lua: {missing_in_lua}")
    if missing_in_defs:
        locations = ", ".join(f"{name} ({by_name[name].where()})" for name in missing_in_defs)
        details.append(f"registered in Lua but not advertised as native: {locations}")
    assert not details, "; ".join(details)
    assert len(defs_names) == 52


def test_bridged_surface_is_owned_by_the_generated_contract(
    bridged_defs, catalog: dict, registrations: list[Registration]
) -> None:
    catalog_bridged = {entry["name"] for entry in catalog["tools"] if entry["surface"] == "bridged"}
    bridged_names = {td.name for td in bridged_defs}
    lua_names = {reg.name for reg in registrations}

    assert bridged_names == catalog_bridged
    assert len(bridged_names) == 68
    assert bridged_names.isdisjoint(lua_names), (
        "bridged tools must be registered by the dispatcher, not by hand: "
        f"{sorted(bridged_names & lua_names)}"
    )


def test_every_ui_tool_has_exactly_one_owner(
    bridged_defs, native_defs, registrations: list[Registration], catalog: dict
) -> None:
    bridged_names = {td.name for td in bridged_defs}
    native_names = {td.name for td in native_defs}
    lua_names = {reg.name for reg in registrations}
    by_catalog = {entry["name"]: entry for entry in catalog["tools"]}

    for name in UI_TOOL_NAMES:
        assert name in by_catalog, f"{name} is missing from the catalog"
        assert by_catalog[name]["surface"] == "bridged", (
            f"{name} must be owned by the generated bridged surface"
        )
    assert bridged_names >= UI_TOOL_NAMES
    assert UI_TOOL_NAMES.isdisjoint(native_names)
    assert UI_TOOL_NAMES.isdisjoint(lua_names)


def test_underlying_registry_is_120_unique_names(native_defs, bridged_defs) -> None:
    native_names = {td.name for td in native_defs}
    bridged_names = {td.name for td in bridged_defs}

    assert len(native_names) == 52
    assert len(bridged_names) == 68
    assert native_names.isdisjoint(bridged_names)
    assert len(native_names | bridged_names) == 120


def test_every_native_event_dispatches_to_a_lua_handler(
    registrations: list[Registration], native_defs
) -> None:
    lua_names = {reg.name for reg in registrations}
    broken = [
        f"{td.name} -> event {td.event!r} has no Lua registration"
        for td in native_defs
        if td.event not in lua_names
    ]
    assert not broken, "; ".join(broken)


def test_every_bridged_event_is_its_catalog_name(bridged_defs) -> None:
    assert all(td.event == td.name for td in bridged_defs)
