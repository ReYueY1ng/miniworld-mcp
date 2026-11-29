"""Regression snapshot for the 120 advertised MCP tools (52 native + 68 bridged).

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
import inspect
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


def _build_advertised_tools() -> list[Any]:
    """Build the exact registration plugin.py publishes, then list it."""
    mcp = FastMCP("tool-snapshot", dereference_schemas=False)
    rm = object()
    plugin._register_tools(
        mcp,
        tool_defs.TOOL_DEFS,
        handler_factory.make_handler,
        rm,
        tool_defs._UNSET,
        tool_defs.ScriptSourceType,
    )
    plugin._register_bridged_tools(
        mcp,
        tool_defs.BRIDGED_TOOL_DEFS,
        handler_factory.make_bridged_tool,
        rm,
        {td.name for td in tool_defs.TOOL_DEFS},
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


def build_snapshot() -> dict[str, dict[str, Any]]:
    """Return the committed snapshot keyed by advertised tool name."""
    tools = {tool.name: tool for tool in _build_advertised_tools()}
    native_names = {td.name for td in tool_defs.TOOL_DEFS}
    bridged_names = {td.name for td in tool_defs.BRIDGED_TOOL_DEFS}
    assert native_names.isdisjoint(bridged_names)
    assert set(tools) == native_names | bridged_names

    rows: dict[str, dict[str, Any]] = {}
    for td in tool_defs.TOOL_DEFS:
        rows[td.name] = _native_row(td, _canonical_sha256(tools[td.name].parameters))
    for td in tool_defs.BRIDGED_TOOL_DEFS:
        rows[td.name] = _bridged_row(td, _canonical_sha256(tools[td.name].parameters))
    return {name: rows[name] for name in sorted(rows)}


@pytest.fixture(scope="session")
def snapshot() -> dict[str, dict[str, Any]]:
    return json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def advertised_tools() -> list[Any]:
    return _build_advertised_tools()


def test_snapshot_covers_the_120_tool_surface(snapshot: dict[str, Any]) -> None:
    assert len(snapshot) == 120
    assert list(snapshot) == sorted(snapshot)
    assert len(set(snapshot)) == 120

    native = {name for name, row in snapshot.items() if row["surface"] == "native"}
    bridged = {name for name, row in snapshot.items() if row["surface"] == "bridged"}
    assert len(native) == 52
    assert len(bridged) == 68
    assert native.isdisjoint(bridged)
    assert native | bridged == set(snapshot)


def test_snapshot_names_match_the_registry(snapshot: dict[str, Any]) -> None:
    registry = {td.name for td in tool_defs.TOOL_DEFS} | {
        td.name for td in tool_defs.BRIDGED_TOOL_DEFS
    }
    assert set(snapshot) == registry
    assert len(registry) == 120


def test_snapshot_matches_the_live_tools_list(
    snapshot: dict[str, Any], advertised_tools: list[Any]
) -> None:
    """Every field must be derived from the registration, never hand-edited."""
    assert len(advertised_tools) == 120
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


def test_native_snapshot_keeps_the_legacy_contract(
    snapshot: dict[str, Any],
) -> None:
    for td in tool_defs.TOOL_DEFS:
        row = snapshot[td.name]
        assert row["surface"] == "native"
        assert row["event"] == td.event
        assert row["params"] == [param.name for param in td.params]
        assert row["required"] == [param.required for param in td.params]
        assert row["defaults"] == [_json_default(param.default) for param in td.params]
        assert row["types"] == [param.type for param in td.params]
        assert row["handler"] is None


def test_folded_names_are_never_in_the_snapshot(snapshot: dict[str, Any]) -> None:
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    folded = {entry["name"] for entry in catalog["tools"] if entry["surface"] == "folded"}
    assert len(folded) == 14
    assert folded.isdisjoint(snapshot)
    assert not any(name in snapshot for name in folded)


def test_snapshot_records_real_defaults(snapshot: dict[str, Any]) -> None:
    """Guard the baseline itself: defaults must not silently be all null again."""
    save_defaults = snapshot["save_component_code"]["defaults"]
    assert save_defaults[-1] is True
    assert snapshot["save_component_code"]["params"] == [
        "component_id",
        "content",
        "select_type",
        "display_name",
        "check",
    ]
    assert "uuid" in snapshot["list_resources"]["params"]
    assert "include_fileData" in snapshot["list_resources"]["params"]
    assert "template" not in snapshot["create_ui_project"]["params"]
    assert snapshot["exec_ugc_code"]["defaults"][-1] == "ScriptSourceType.DevScript"
    assert snapshot["exec_ugc_code"]["types"][-1] == "enum"
    non_null = sum(
        1 for tool in snapshot.values() for value in tool.get("defaults", []) if value is not None
    )
    assert non_null > 40, f"snapshot only records {non_null} real defaults"


def _base_annotation(annotation: object) -> object:
    """Strip the ``Annotated[..., Field(...)]`` wrapper added for descriptions."""
    if isinstance(annotation, str) and annotation.startswith("Annotated["):
        return annotation[len("Annotated[") :].split(", Field(", 1)[0]
    return annotation


def test_handler_signature_defaults_and_annotations() -> None:
    """The real factory must render the snapshot's types/defaults into signatures."""
    rm = object()
    for td in tool_defs.TOOL_DEFS:
        handler = handler_factory.make_handler(td, rm, tool_defs._UNSET, tool_defs.ScriptSourceType)
        sig = inspect.signature(handler)
        assert list(sig.parameters) == [param.name for param in td.params]
        for pdef in td.params:
            rendered = sig.parameters[pdef.name]
            annotation = _TYPE_TO_ANNOTATION[pdef.type]
            expected_annotation = annotation if pdef.required else f"Optional[{annotation}]"
            assert _base_annotation(rendered.annotation) == expected_annotation, (
                f"tool {td.name}: param {pdef.name} annotation {rendered.annotation!r} "
                f"!= {expected_annotation!r}"
            )
            if pdef.required:
                assert rendered.default is inspect.Parameter.empty, (
                    f"tool {td.name}: required param {pdef.name} has a default"
                )
            elif pdef.default is tool_defs._UNSET:
                assert rendered.default is None, (
                    f"tool {td.name}: param {pdef.name} should default to None, "
                    f"got {rendered.default!r}"
                )
            else:
                assert rendered.default is pdef.default, (
                    f"tool {td.name}: param {pdef.name} default {rendered.default!r} "
                    f"!= {pdef.default!r}"
                )


def main() -> None:
    snapshot = build_snapshot()
    SNAPSHOT_PATH.write_text(
        json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"wrote {len(snapshot)} tools to {SNAPSHOT_PATH}")


if __name__ == "__main__":
    main()
