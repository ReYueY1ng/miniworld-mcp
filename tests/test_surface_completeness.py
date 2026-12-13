"""Release gate for the published 2.0 MCP surface.

This test ties the three surface documents together:

* ``tools/list`` must be exactly the 120-tool registry (52 native + 68
  bridged) and ``initialize`` must report the version stored in
  ``manifest.json``;
* ``tests/tool_snapshot.json`` must describe that same live surface;
* ``knowledge/compat-map.md`` must document every folded official name, the
  ``success=false`` -> ``isError=true`` change and the full error-code set,
  while the old folded names never leak into ``tools/list``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import handler_factory  # noqa: E402
import plugin as plugin_mod  # noqa: E402
import tool_defs  # noqa: E402

COMPAT_MAP = ROOT / "knowledge" / "compat-map.md"
SNAPSHOT_PATH = ROOT / "tests" / "tool_snapshot.json"
CATALOG_PATH = ROOT / "contract" / "official_catalog.json"
MANIFEST_PATH = ROOT / "manifest.json"
PYPROJECT_PATH = ROOT / "pyproject.toml"

HINT_KEYS = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")


def _canonical_sha256(value: Any) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _clean_cell(cell: str) -> str:
    return cell.strip().strip("`").strip()


def _markdown_tables(text: str) -> list[list[list[str]]]:
    """Return every markdown table in ``text`` as ``[header, *rows]``."""
    tables: list[list[list[str]]] = []
    current: list[list[str]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            if current:
                tables.append(current)
                current = []
            continue
        cells = [_clean_cell(cell) for cell in stripped.strip("|").split("|")]
        if all(cell == "" or set(cell) <= {"-", ":"} for cell in cells):
            continue
        current.append(cells)
    if current:
        tables.append(current)
    return tables


def _table_with_header(text: str, header: tuple[str, ...]) -> list[list[str]]:
    """Return the rows of the one table whose header is ``header``."""
    for table in _markdown_tables(text):
        if tuple(table[0]) == header:
            return table[1:]
    raise AssertionError(f"compat-map.md has no table with header {list(header)}")


def _fenced_json_blocks(text: str) -> list[Any]:
    return [
        json.loads(body)
        for body in re.findall(
            r"^```json\s*$(.*?)^```\s*$",
            text,
            re.MULTILINE | re.DOTALL,
        )
    ]


@pytest.fixture(scope="module")
def compat_text() -> str:
    return COMPAT_MAP.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def catalog() -> dict[str, Any]:
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def folded_by_name(catalog: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {entry["name"]: entry for entry in catalog["tools"] if entry["surface"] == "folded"}


@pytest.fixture(scope="module")
def plugin() -> Any:
    return plugin_mod.MiniWorldMCPPlugin()


@pytest.fixture(scope="module")
def advertised(plugin: Any) -> tuple[Any, list[Any]]:
    async def _collect() -> tuple[Any, list[Any]]:
        async with Client(plugin._mcp) as client:
            initialize = client.initialize_result
            tools = await client.list_tools()
        return initialize, tools

    return asyncio.run(_collect())


def test_live_tools_list_is_the_merged_registry(advertised: tuple[Any, list[Any]]) -> None:
    _, tools = advertised
    names = [tool.name for tool in tools]

    assert len(names) == 40
    assert len(set(names)) == 40
    assert len(tool_defs.TOOL_DEFS) == 52
    assert len(tool_defs.BRIDGED_TOOL_DEFS) == 68
    assert "create_prefab" in names
    assert "node_component" in names
    assert "delete_asset" in names
    assert "screenshot_prefab" not in names
    assert "set_property" not in names
    assert "open_prefab" not in names


def test_initialize_reports_the_manifest_version(advertised: tuple[Any, list[Any]]) -> None:
    initialize, _ = advertised
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    pyproject = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))

    assert manifest["version"] == "3.2.0"
    assert pyproject["project"]["version"] == "3.2.0"
    assert initialize.serverInfo.version == manifest["version"]


def test_tools_list_matches_the_committed_snapshot(advertised: tuple[Any, list[Any]]) -> None:
    _, tools = advertised
    snapshot = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))

    assert {tool.name for tool in tools} == set(snapshot)
    for tool in tools:
        row = snapshot[tool.name]
        assert row["name"] == tool.name
        assert row["schema_sha256"] == _canonical_sha256(tool.inputSchema)
        assert row["annotations"] == {key: getattr(tool.annotations, key) for key in HINT_KEYS}


def test_compat_map_documents_every_fold(
    compat_text: str,
    folded_by_name: dict[str, dict[str, Any]],
    advertised: tuple[Any, list[Any]],
    plugin: Any,
) -> None:
    _, tools = advertised
    advertised_names = {tool.name for tool in tools}
    facade_targets = {
        entry["target"] for facade in plugin.facades for entry in facade.resolved.values()
    }
    rows = _table_with_header(
        compat_text,
        ("Old name", "New name", "Replacement", "Version", "Adapter mapping"),
    )
    documented = [row[0] for row in rows]

    missing = sorted(set(folded_by_name) - set(documented))
    assert not missing, f"compat-map is missing folded adapter rows: {missing}"
    extra = sorted(set(documented) - set(folded_by_name))
    assert not extra, f"compat-map documents names that are not folded: {extra}"
    duplicates = sorted({name for name in documented if documented.count(name) > 1})
    assert not duplicates, f"compat-map repeats folded rows: {duplicates}"
    assert len(rows) == 14

    for row in rows:
        assert len(row) == 5, f"compat row must have 5 fields: {row}"
        old, new, replacement, version, adapter = row
        assert old, f"compat row is missing an old name: {row}"
        assert new, f"{old}: compat row is missing a new name"
        assert replacement, f"{old}: compat row is missing a replacement"
        assert version, f"{old}: compat row is missing a version"
        assert adapter, f"{old}: compat row is missing the adapter mapping"
        assert version == "2.1.0", f"{old}: expected version 2.1.0, got {version!r}"
        assert new == replacement == folded_by_name[old]["aliases"][0], (
            f"{old}: replacement must be the catalog alias, got {new!r}/{replacement!r}"
        )
        assert old not in advertised_names, f"{old} is folded but was advertised"
        assert new in advertised_names or new in facade_targets, (
            f"{old}: replacement {new!r} is neither advertised nor a facade target"
        )


def test_alias_only_names_never_appear_in_tools_list(
    catalog: dict[str, Any],
    folded_by_name: dict[str, dict[str, Any]],
    advertised: tuple[Any, list[Any]],
) -> None:
    _, tools = advertised
    advertised_names = {tool.name for tool in tools}
    registry = {td.name for td in tool_defs.TOOL_DEFS} | {
        td.name for td in tool_defs.BRIDGED_TOOL_DEFS
    }
    aliases = {alias for entry in catalog["tools"] for alias in (entry.get("aliases") or [])}
    alias_only = (aliases - registry) | set(folded_by_name)

    assert alias_only.isdisjoint(advertised_names), (
        f"alias-only names leaked into tools/list: {sorted(alias_only & advertised_names)}"
    )
    assert set(folded_by_name).isdisjoint(advertised_names)


def test_error_codes_match_the_documented_set(compat_text: str) -> None:
    rows = _table_with_header(compat_text, ("Code", "Meaning"))
    codes = {row[0] for row in rows if re.fullmatch(r"[A-Z][A-Z0-9_]*", row[0])}
    expected = set(handler_factory.ERROR_CODES)

    missing = sorted(expected - codes)
    assert not missing, f"compat-map is missing error codes: {missing}"
    extra = sorted(codes - expected)
    assert not extra, f"compat-map documents unknown error codes: {extra}"
    for row in rows:
        if row[0] in codes:
            assert len(row) >= 2 and row[1], f"{row[0]} has no documented meaning"


def test_behavior_change_contract_is_machine_readable(compat_text: str) -> None:
    tokens = [
        block
        for block in _fenced_json_blocks(compat_text)
        if isinstance(block, dict) and "behavior_change" in block
    ]
    assert len(tokens) == 1, "compat-map must carry exactly one behavior_change block"
    token = tokens[0]
    contract = token["behavior_change"]
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))

    assert token["version"] == manifest["version"]
    assert contract["business_failure"] == {"success": False, "isError": False}
    assert contract["transport_failure"] == {"success": False, "isError": True}
    assert contract["success"] == {"success": True, "isError": False}
    assert contract["error_keys"] == list(
        handler_factory.build_error({"success": False, "result": "boom"})
    )
    assert contract["default_error_code"] == handler_factory.DEFAULT_ERROR_CODE
    assert handler_factory.DEFAULT_ERROR_CODE in handler_factory.ERROR_CODES

    ping = next(td for td in tool_defs.TOOL_DEFS if td.name == "ping")

    class _StubRM:
        def __init__(self, envelope: dict[str, Any]) -> None:
            self.envelope = envelope

        async def send_event(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
            return self.envelope

    failed = asyncio.run(
        handler_factory._invoke(
            _StubRM({"success": False, "result": "boom"}),
            ping,
            {},
        )
    )
    assert failed.is_error is False
    assert failed.structured_content["success"] is False
    assert failed.structured_content["error"]["code"] == "EXEC_FAILED"

    timed_out = asyncio.run(
        handler_factory._invoke(
            _StubRM(
                {
                    "success": False,
                    "result": "TIMEOUT: later",
                    "error": {"code": "TIMEOUT", "message": "later"},
                }
            ),
            ping,
            {},
        )
    )
    assert timed_out.is_error is True
    assert timed_out.structured_content["error"]["code"] == "TIMEOUT"

    succeeded = asyncio.run(
        handler_factory._invoke(
            _StubRM({"success": True, "result": {"pong": True}}),
            ping,
            {},
        )
    )
    assert succeeded == {"success": True, "result": {"pong": True}}
