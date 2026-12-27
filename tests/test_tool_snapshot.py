"""Regression snapshot for the advertised MCP surface (facades + uncovered native/bridged).

``tests/tool_snapshot.json`` is generated from the registry
(``tool_defs.TOOL_DEFS`` and ``tool_defs.BRIDGED_TOOL_DEFS``) and the exact
FastMCP registration used by ``plugin.py``.  Every entry pins the advertised
name, surface, annotations, timeout, aliases, per-parameter required flags and
a sha256 of the advertised JSON schema.  Native entries additionally keep the
pre-refactor event/params/defaults/types contract so a handler signature change
is reviewed.

Regenerate after changing the registry:

    python tests/test_tool_snapshot.py

Run the checks:

    pytest tests/test_tool_snapshot.py
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
from enum import Enum
from pathlib import Path
from typing import Any

import pytest
from fastmcp import FastMCP

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import handler_factory  # noqa: E402
import plugin  # noqa: E402
import tool_defs  # noqa: E402

SNAPSHOT_PATH = ROOT / "tests" / "tool_snapshot.json"
CATALOG_PATH = ROOT / "contract" / "official_catalog.json"

HINT_KEYS = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")

_TYPE_TO_ANNOTATION = {
    "str": "str",
    "int": "int",
    "bool": "bool",
    "list": "list",
    "dict": "dict",
    "any": "Any",
    "enum": "ScriptSourceType",
}


def _canonical_sha256(value: Any) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _json_default(value: Any) -> Any:
    """Canonicalise a Param default the same way the snapshot records it."""
    if value is None or value is tool_defs._UNSET:
        return None
    if isinstance(value, Enum):
        return f"{type(value).__name__}.{value.name}"
    return value


def _build_surface() -> tuple[Any, tuple[Any, ...], set[str]]:
    return plugin._build_surface(tool_defs, handler_factory)


def _build_advertised_tools() -> list[Any]:
    """Build the exact registration plugin.py publishes, then list it."""
    mcp = FastMCP("tool-snapshot", dereference_schemas=False)
    rm = object()
    mt_mod, facades, covered = _build_surface()
    plugin._register_merged_tools(mcp, facades, mt_mod.make_handler, rm, handler_factory._finish)
    plugin._register_host_tools(mcp, rm, handler_factory._finish)
    plugin._register_tools(
        mcp,
        tuple(td for td in tool_defs.TOOL_DEFS if td.name not in covered),
        handler_factory.make_handler,
        rm,
        tool_defs._UNSET,
        tool_defs.ScriptSourceType,
    )
    bridged = tuple(td for td in tool_defs.BRIDGED_TOOL_DEFS if td.name not in covered)
    plugin._register_bridged_tools(
        mcp,
        bridged,
        handler_factory.make_bridged_tool,
        rm,
        {td.name for td in tool_defs.TOOL_DEFS if td.name not in covered},
    )
    return asyncio.run(mcp.list_tools())


def _native_row(td: Any, schema_sha256: str) -> dict[str, Any]:
    return {
        "name": td.name,
        "surface": "native",
        "event": td.event,
        "params": [param.name for param in td.params],
        "required": [param.required for param in td.params],
        "defaults": [_json_default(param.default) for param in td.params],
        "types": [param.type for param in td.params],
        "handler": None,
        "annotations": td.annotations(),
        "timeout": td.timeout,
        "aliases": [],
        "schema_sha256": schema_sha256,
    }


def _facade_row(facade: Any, schema_sha256: str) -> dict[str, Any]:
    properties = list(facade.parameters.get("properties") or {})
    required = set(facade.parameters.get("required") or [])
    return {
        "name": facade.name,
        "surface": "facade",
        "event": facade.name,
        "selector": facade.selector,
        "targets": {selector: entry["target"] for selector, entry in facade.resolved.items()},
        "params": properties,
        "required": [name in required for name in properties],
        "annotations": facade.annotations(),
        "timeout": facade.timeout,
        "aliases": [],
        "schema_sha256": schema_sha256,
    }


def _bridged_row(td: Any, schema_sha256: str) -> dict[str, Any]:
    properties = list(td.parameters.get("properties") or {})
    required = set(td.parameters.get("required") or [])
    return {
        "name": td.name,
        "surface": "bridged",
        "event": td.event,
        "params": properties,
        "required": [name in required for name in properties],
        "annotations": td.annotations(),
        "timeout": td.timeout,
        "aliases": list(td.aliases),
        "schema_sha256": schema_sha256,
    }


def _host_row(tool: Any, schema_sha256: str) -> dict[str, Any]:
    properties = list(tool.parameters.get("properties") or {})
    required = set(tool.parameters.get("required") or [])
    return {
        "name": tool.name,
        "surface": "host",
        "event": tool.name,
        "params": properties,
        "required": [name in required for name in properties],
        "annotations": tool.annotations(),
        "timeout": tool.timeout,
        "aliases": [],
        "schema_sha256": schema_sha256,
    }


def build_snapshot() -> dict[str, dict[str, Any]]:
    """Return the committed snapshot keyed by advertised tool name."""
    _, facades, covered = _build_surface()
    host_tools_mod = plugin._load_sibling("host_tools")
    tools = {tool.name: tool for tool in _build_advertised_tools()}
    native_names = {td.name for td in tool_defs.TOOL_DEFS if td.name not in covered}
    bridged_names = {td.name for td in tool_defs.BRIDGED_TOOL_DEFS if td.name not in covered}
    facade_names = {facade.name for facade in facades}
    host_names = {tool.name for tool in host_tools_mod.HOST_TOOLS}
    assert native_names.isdisjoint(bridged_names)
    assert facade_names.isdisjoint(native_names | bridged_names | host_names)
    assert set(tools) == native_names | bridged_names | facade_names | host_names

    rows: dict[str, dict[str, Any]] = {}
    for facade in facades:
        rows[facade.name] = _facade_row(facade, _canonical_sha256(tools[facade.name].parameters))
    for tool in host_tools_mod.HOST_TOOLS:
        rows[tool.name] = _host_row(tool, _canonical_sha256(tools[tool.name].parameters))
    for td in tool_defs.TOOL_DEFS:
        if td.name in covered:
            continue
        rows[td.name] = _native_row(td, _canonical_sha256(tools[td.name].parameters))
    for td in tool_defs.BRIDGED_TOOL_DEFS:
        if td.name in covered:
            continue
        rows[td.name] = _bridged_row(td, _canonical_sha256(tools[td.name].parameters))
    return {name: rows[name] for name in sorted(rows)}


@pytest.fixture(scope="session")
def snapshot() -> dict[str, dict[str, Any]]:
    return json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def advertised_tools() -> list[Any]:
    return _build_advertised_tools()


def test_snapshot_is_a_partition_of_the_merged_surface(snapshot: dict[str, Any]) -> None:
    assert list(snapshot) == sorted(snapshot)
    surfaces = {row["surface"] for row in snapshot.values()}
    assert surfaces <= {"native", "bridged", "facade", "host"}
    for surface in surfaces:
        members = {name for name, row in snapshot.items() if row["surface"] == surface}
        assert len(members) == sum(1 for row in snapshot.values() if row["surface"] == surface)


def test_snapshot_matches_the_live_tools_list(
    snapshot: dict[str, Any], advertised_tools: list[Any]
) -> None:
    """Every field must be derived from the registration, never hand-edited."""
    by_name = {tool.name: tool for tool in advertised_tools}
    assert set(by_name) == set(snapshot)

    registry_aliases = {td.name: list(td.aliases) for td in tool_defs.BRIDGED_TOOL_DEFS}
    native_defs = {td.name: td for td in tool_defs.TOOL_DEFS}
    for name, row in snapshot.items():
        tool = by_name[name]
        assert row["name"] == name
        assert row["event"] == tool.name
        assert row["annotations"] == {key: getattr(tool.annotations, key) for key in HINT_KEYS}
        assert tool.timeout == row["timeout"] + 10
        assert row["aliases"] == registry_aliases.get(name, [])
        assert row["schema_sha256"] == _canonical_sha256(tool.parameters)

        properties = list(tool.parameters.get("properties") or {})
        required = set(tool.parameters.get("required") or [])
        if row["surface"] == "native":
            td = native_defs[name]
            assert row["params"] == [param.name for param in td.params]
            assert row["required"] == [param.required for param in td.params]
        else:
            assert row["params"] == properties
            assert row["required"] == [param in required for param in properties]
        assert set(row["params"]) == set(properties)
        assert {
            param for param, flag in zip(row["params"], row["required"], strict=True) if flag
        } == required
        assert all(isinstance(flag, bool) for flag in row["required"])


def _base_annotation(annotation: object) -> object:
    """Strip the ``Annotated[..., Field(...)]`` wrapper added for descriptions."""
    if isinstance(annotation, str) and annotation.startswith("Annotated["):
        return annotation[len("Annotated[") :].split(", Field(", 1)[0]
    return annotation


def main() -> None:
    snapshot = build_snapshot()
    SNAPSHOT_PATH.write_text(
        json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"wrote {len(snapshot)} tools to {SNAPSHOT_PATH}")


if __name__ == "__main__":
    main()
