#!/usr/bin/env python3
"""Vendor the official Mini World MCP tool catalog as a deterministic JSON file.

The game ships its own MCP server (``luascript/ugc/mcp/mcpserver.lua``).  Every
registered tool module exports tables of the shape::

    ToolName = {
        name = "tool_name",
        description = "...",
        inputSchema = { type = "object", properties = ..., required = ... },
    }

This script loads every registered module in a sandboxed LuaJIT runtime (the
game's Lua flavour), copies ``name`` / ``description`` / ``inputSchema``
verbatim, and writes:

    contract/official_catalog.json      machine-readable contract
    src/lua/21_tool_contract.lua        data-only Lua mirror for the dispatcher

The extraction is intentionally independent of the live game: ``require``,
``UGCClass``, ``GetInst`` and friends are stubbed, so a module must build its
schemas from local literals/helpers to be extracted.  A module that raises on
load aborts the whole run before either output file is touched.

Usage:
    python tools/gen_official_contract.py            # regenerate both files
    python tools/gen_official_contract.py --check    # verify, never write

``--check`` always verifies that the Lua file is a pure re-derivation of the
committed JSON.  When ``MINIWORLD_MCP_DUMPS`` (or legacy ``MWRC_DUMPS``) points
at the decompiled client dump it also re-extracts the JSON and compares bytes;
when it is unset the dump check is skipped explicitly, so an offline checkout
can still verify the pair.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import os
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lupa import luajit21

PLUGIN_DIR = Path(__file__).resolve().parent.parent
CATALOG_PATH = PLUGIN_DIR / "contract" / "official_catalog.json"
LUA_OUTPUT_PATH = PLUGIN_DIR / "src" / "lua" / "21_tool_contract.lua"
TOOL_DEFS_PATH = PLUGIN_DIR / "tool_defs.py"

DUMP_ENV = "MINIWORLD_MCP_DUMPS"
LEGACY_DUMP_ENV = "MWRC_DUMPS"
SOURCE_MANIFEST = "luascript/ugc/mcp/mcpserver.lua"
EXTRACTION_DATE = "2026-10-31"
CATALOG_SCHEMA_VERSION = 1

SCHEMA_ENCODING_NOTE = (
    "JSON Schema is copied verbatim from the official Lua tables except for "
    "unresolvable nodes: an empty anyOf/oneOf/allOf matches no value, so it is "
    "dropped and the node keeps the permissive object shape the Lua dispatcher "
    "actually accepts; $defs entries nothing references are dropped. Remaining "
    "empty required/enum arrays are encoded as []."
)
MAX_SCHEMA_DEPTH = 200

# Official UI tools that the plugin already advertises under the same names.
# They keep their names but move from hand-written schemas to the official
# ones (todo 13).  The twelfth UINodeTools tool (create_ui_template_from_node)
# has no native counterpart, so it ships as an ordinary bridged tool with its
# official schema.
UI_BRIDGED = frozenset(
    {
        "get_ui_tree",
        "get_ui_node",
        "add_ui_node",
        "set_ui_node_props",
        "set_ui_component_property",
        "remove_ui_node",
        "move_ui_node",
        "save_ui_project",
        "close_ui_project",
        "list_ui_component_types",
        "list_ui_images",
    }
)

# Official tools whose behaviour is already folded into one published plugin
# tool.  The mapped name is advertised once and covers every official verb
# listed here, so the official name itself is not registered a second time.
FOLDED_CONTAINERS: dict[str, str] = {
    "set_node_props": "update_node",
    "set_transform": "update_node",
    "list_array_items": "array_op",
    "array_add_item": "array_op",
    "array_set_item_member": "array_op",
    "array_remove_item": "array_op",
    "array_clear": "array_op",
    "list_map_resources": "list_resources",
    "get_resource_info": "list_resources",
    "wait_resource_saved": "wait_saved",
    "delete_resource_asset": "delete_resource",
    "list_prefab_presets": "list_presets",
    "get_prefab_preset": "get_preset",
    "create_prefab_from_preset": "create_from_preset",
}

# Bridged tools: annotations are per tool (worst case), never per argument.
BRIDGED_DESTRUCTIVE = frozenset(
    {
        "remove_ai_node",
        "delete_ai_blackboard_variable",
        "finalize_ai_tree",
        "accept_ai_tree",
        "delete_skill_bundle",
        "delete_timeline_asset",
        "remove_timeline_node",
        "accept_skill_bundle",
        "create_asset_from_preset",
        "remove_ui_node",
    }
)
_READ_ONLY_EXACT = frozenset({"ai_status"})
_READ_ONLY_PREFIXES = ("list_", "get_", "validate_", "wait_", "screenshot_")
_IDEMPOTENT_PREFIXES = ("set_", "bind_", "unbind_", "update_", "save_", "init_", "open_", "close_")
_IDEMPOTENT_EXCEPTIONS = frozenset({"bind_item_skills"})

_ARRAY_KEYWORDS = frozenset(
    {
        "required",
        "enum",
        "anyOf",
        "oneOf",
        "allOf",
        "prefixItems",
        "examples",
    }
)

_LUA_KEYWORDS = frozenset(
    {
        "and",
        "break",
        "do",
        "else",
        "elseif",
        "end",
        "false",
        "for",
        "function",
        "goto",
        "if",
        "in",
        "local",
        "nil",
        "not",
        "or",
        "repeat",
        "return",
        "then",
        "true",
        "until",
        "while",
    }
)

_SANDBOX_BOOTSTRAP = r"""
local function stub(name)
    local t = {}
    return setmetatable(t, {
        __index = function(tbl, key)
            local value = stub(name .. "." .. tostring(key))
            rawset(tbl, key, value)
            return value
        end,
        __call = function()
            return stub(name .. "()")
        end,
    })
end

function require(name)
    return stub(tostring(name))
end

function UGCClass(name)
    return stub(tostring(name))
end

function UGCGetInst(_name)
    return nil
end

function GetInst(_name)
    return nil
end

UGCClassList = stub("UGCClassList")
Router = stub("Router")
JsonRpcRouter = stub("JsonRpcRouter")
ClassList = {}
LuaInterface = stub("LuaInterface")
Logger = stub("Logger")

-- Keep the runtime inert: no file, package or process access is needed to
-- build a schema, and an official module must not depend on it at load time.
io = nil
package = nil
dofile = nil
loadfile = nil
if os then
    os.execute = nil
    os.exit = nil
    os.getenv = nil
    os.remove = nil
    os.rename = nil
    os.tmpname = nil
end
"""

_REQUIRE_RE = re.compile(r'^\s*local\s+(\w+)\s*=\s*require\("([^"]+)"\)', re.MULTILINE)
_REGISTER_RE = re.compile(r"^\s*reg:Register\(\s*(\w+)\.(\w+)\s*\)", re.MULTILINE)


class ContractError(RuntimeError):
    """Raised when the dump cannot be turned into a complete catalog."""


@dataclass(frozen=True)
class Registration:
    module: str
    symbol: str
    line: int


def _line_of(text: str, position: int) -> int:
    return text.count("\n", 0, position) + 1


def _parse_registrations(manifest_text: str) -> list[Registration]:
    module_by_var = {
        match.group(1): match.group(2) for match in _REQUIRE_RE.finditer(manifest_text)
    }
    registrations: list[Registration] = []
    for match in _REGISTER_RE.finditer(manifest_text):
        var, symbol = match.group(1), match.group(2)
        line = _line_of(manifest_text, match.start())
        module = module_by_var.get(var)
        if module is None:
            raise ContractError(
                f"{SOURCE_MANIFEST}:{line}: cannot resolve module variable {var!r} "
                f"for tool {symbol!r}"
            )
        registrations.append(Registration(module, symbol, line))
    if not registrations:
        raise ContractError(f"{SOURCE_MANIFEST}: no reg:Register(...) calls found")

    seen: dict[str, Registration] = {}
    for registration in registrations:
        previous = seen.get(registration.symbol)
        if previous is not None:
            raise ContractError(
                f"{SOURCE_MANIFEST}:{registration.line}: duplicate tool "
                f"{registration.symbol!r} (also line {previous.line})"
            )
        seen[registration.symbol] = registration
    return registrations


def _find_child(directory: Path, name: str) -> Path | None:
    """Resolve one path component case-insensitively (dump files are lowercase)."""
    exact = directory / name
    if exact.exists():
        return exact
    matches = sorted(child for child in directory.iterdir() if child.name.lower() == name.lower())
    if len(matches) > 1:
        raise ContractError(
            f"ambiguous case-insensitive path {name!r} in {directory}: "
            + ", ".join(child.name for child in matches)
        )
    return matches[0] if matches else None


def _resolve_module_file(dump: Path, module: str) -> Path:
    separator = "/" if module.endswith(".lua") or "/" in module else "."
    parts = module.split(separator)
    current = dump
    for part in parts[:-1]:
        child = _find_child(current, part)
        if child is None or not child.is_dir():
            raise ContractError(f"module {module!r}: directory {part!r} not found in dump")
        current = child
    filename = parts[-1] if parts[-1].endswith(".lua") else parts[-1] + ".lua"
    found = _find_child(current, filename)
    if found is None or not found.is_file():
        raise ContractError(f"module {module!r}: file {filename!r} not found in dump")
    return found


def _load_tool_defs(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ContractError(f"tool definitions not found: {path.name}")
    spec = importlib.util.spec_from_file_location("_contract_tool_defs", path)
    if spec is None or spec.loader is None:
        raise ContractError(f"cannot import tool definitions from {path.name}")
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        raise ContractError(f"cannot import {path.name}: {exc}") from exc
    defs = getattr(module, "TOOL_DEFS", None)
    if defs is None:
        raise ContractError(f"{path.name}: TOOL_DEFS is missing")
    return {tool.name: tool for tool in defs}


def _new_lua_runtime() -> Any:
    runtime = luajit21.LuaRuntime(unpack_returned_tuples=True)
    runtime.execute(_SANDBOX_BOOTSTRAP)
    return runtime


def _convert_lua_value(value: Any, key: str | None, path: str, depth: int = 0) -> Any:
    if depth > MAX_SCHEMA_DEPTH:
        raise ContractError(f"{path}: schema nesting exceeds {MAX_SCHEMA_DEPTH} levels")
    kind = luajit21.lua_type(value)
    if kind == "table":
        try:
            items = list(value.items())
        except Exception as exc:
            raise ContractError(f"{path}: cannot read Lua table: {exc}") from exc
        if not items:
            # Lua cannot distinguish {} (object) from [] (array).  JSON Schema
            # fixes the meaning for these keywords, so use it to disambiguate.
            return [] if key in _ARRAY_KEYWORDS else {}
        if all(isinstance(k, int) and 1 <= k <= len(items) for k, _ in items):
            return [
                _convert_lua_value(item, None, f"{path}[{index}]", depth + 1)
                for index, (_, item) in enumerate(sorted(items), start=1)
            ]
        if any(not isinstance(k, str) for k, _ in items):
            bad = next(k for k, _ in items if not isinstance(k, str))
            raise ContractError(f"{path}: non-string object key {bad!r}")
        return {
            item_key: _convert_lua_value(
                item_value,
                item_key,
                f"{path}.{item_key}",
                depth + 1,
            )
            for item_key, item_value in items
        }
    if kind in {"function", "userdata", "thread", "none"}:
        raise ContractError(f"{path}: unsupported Lua value of type {kind}")
    if isinstance(value, bytes):
        return value.decode("utf-8")
    if isinstance(value, float) and not math.isfinite(value):
        raise ContractError(f"{path}: non-finite number {value!r}")
    return value


def _find_symbol_line(source: str, symbol: str, where: str) -> int:
    pattern = re.compile(rf"^[A-Za-z_][\w.]*\.{re.escape(symbol)}\s*=", re.MULTILINE)
    match = pattern.search(source)
    if match is None:
        raise ContractError(f"{where}: cannot locate the table assignment for {symbol!r}")
    return _line_of(source, match.start())


_UNSATISFIABLE_UNIONS = ("anyOf", "oneOf", "allOf")


def _relax_schema_node(node: Any) -> Any:
    if isinstance(node, list):
        return [_relax_schema_node(item) for item in node]
    if not isinstance(node, dict):
        return node

    relaxed: dict[str, Any] = {}
    for key, value in node.items():
        if key in _UNSATISFIABLE_UNIONS and value == []:
            continue
        relaxed[key] = _relax_schema_node(value)

    if (
        relaxed.get("type") == "object"
        and not relaxed.get("properties")
        and relaxed.get("additionalProperties") is False
    ):
        # additionalProperties: false with no declared properties forbids every
        # field, which no official module enforces.
        relaxed["additionalProperties"] = True
    return relaxed


def _collect_ref_targets(node: Any, found: set[str] | None = None) -> set[str]:
    if found is None:
        found = set()
    if isinstance(node, list):
        for item in node:
            _collect_ref_targets(item, found)
    elif isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/$defs/"):
            found.add(ref.removeprefix("#/$defs/"))
        for value in node.values():
            _collect_ref_targets(value, found)
    return found


def sanitize_input_schema(schema: Any) -> Any:
    """Return the schema a client should actually see.

    Official modules ship ``anyOf: []`` / ``oneOf: []`` placeholders where the
    extractor could not resolve a union, plus ``$defs`` blocks nothing points
    at. Published verbatim an empty union tells a schema-aware client that no
    value is valid, so the tool looks uncallable. The Lua dispatcher only
    checks top-level names and required keys, so the permissive object is the
    truthful encoding of what a call accepts.
    """
    relaxed = _relax_schema_node(schema)
    if not isinstance(relaxed, dict):
        return relaxed

    definitions = relaxed.get("$defs")
    if isinstance(definitions, dict):
        referenced = _collect_ref_targets(
            {key: value for key, value in relaxed.items() if key != "$defs"}
        )
        kept = {name: value for name, value in definitions.items() if name in referenced}
        if kept:
            relaxed["$defs"] = kept
        else:
            relaxed.pop("$defs", None)
    return relaxed


def _extract_module(
    dump: Path,
    registration: Registration,
    symbol: str,
) -> dict[str, Any]:
    path = _resolve_module_file(dump, registration.module)
    relative = path.relative_to(dump).as_posix()
    source = path.read_text(encoding="utf-8-sig")
    where = f"{relative} ({symbol})"
    line = _find_symbol_line(source, symbol, where)
    runtime = _new_lua_runtime()
    try:
        module_table = runtime.execute(source, name=relative)
    except Exception as exc:
        raise ContractError(f"{where}: module failed to load: {exc}") from exc
    if module_table is None:
        raise ContractError(f"{where}: module returned no table")
    try:
        tool = module_table[symbol]
    except Exception as exc:
        raise ContractError(f"{where}: cannot read exported tool: {exc}") from exc
    if tool is None:
        raise ContractError(f"{where}: registered tool is not exported")
    if luajit21.lua_type(tool) != "table":
        raise ContractError(f"{where}: exported tool is not a table")
    try:
        name = tool["name"]
        description = tool["description"]
        schema = tool["inputSchema"]
    except Exception as exc:
        raise ContractError(f"{where}: cannot read tool fields: {exc}") from exc
    if name != symbol:
        raise ContractError(f"{where}: exported name is {name!r}, expected {symbol!r}")
    if not isinstance(description, str):
        raise ContractError(f"{where}: description is not a string")
    if luajit21.lua_type(schema) != "table":
        raise ContractError(f"{where}: inputSchema is not a table")
    converted = _convert_lua_value(schema, "inputSchema", f"{relative} ({symbol}): inputSchema")
    if not isinstance(converted, dict):
        raise ContractError(f"{where}: inputSchema did not convert to an object")
    converted = sanitize_input_schema(converted)
    return {
        "name": symbol,
        "module": registration.module,
        "symbol": symbol,
        "file": relative,
        "line": line,
        "description": description,
        "inputSchema": converted,
    }


def _bridged_read_only(name: str) -> bool:
    return name in _READ_ONLY_EXACT or name.startswith(_READ_ONLY_PREFIXES)


def _bridged_annotations(name: str) -> dict[str, bool]:
    read_only = _bridged_read_only(name)
    if read_only:
        idempotent = True
    elif name in _IDEMPOTENT_EXCEPTIONS:
        idempotent = False
    else:
        idempotent = name.startswith(_IDEMPOTENT_PREFIXES)
    return {
        "readOnlyHint": read_only,
        "destructiveHint": name in BRIDGED_DESTRUCTIVE,
        "idempotentHint": idempotent,
        "openWorldHint": False,
    }


def _bridged_timeout(name: str) -> int:
    if name.startswith("accept_"):
        return 120
    if name.startswith(
        (
            "save_",
            "wait_",
            "screenshot_",
            "init_",
            "create_",
            "validate_",
            "finalize_",
            "arrange_",
        )
    ):
        return 60
    return 10 if _bridged_read_only(name) else 30


def _surface_for(name: str, plugin_defs: dict[str, Any]) -> str:
    if name in FOLDED_CONTAINERS:
        return "folded"
    if name in UI_BRIDGED:
        return "bridged"
    if name in plugin_defs:
        return "native"
    return "bridged"


def _apply_policy(entry: dict[str, Any], plugin_defs: dict[str, Any]) -> None:
    name = entry["name"]
    surface = _surface_for(name, plugin_defs)
    entry["surface"] = surface
    if surface == "native":
        definition = plugin_defs[name]
        entry["timeout"] = int(definition.timeout)
        entry["annotations"] = dict(definition.annotations())
        entry["aliases"] = []
    elif surface == "folded":
        container = FOLDED_CONTAINERS[name]
        definition = plugin_defs.get(container)
        if definition is None:
            raise ContractError(
                f"{entry['file']} ({name}): folded container {container!r} "
                f"is not defined in tool_defs.py"
            )
        entry["timeout"] = int(definition.timeout)
        entry["annotations"] = dict(definition.annotations())
        entry["aliases"] = [container]
    else:
        entry["timeout"] = _bridged_timeout(name)
        entry["annotations"] = _bridged_annotations(name)
        entry["aliases"] = []


def _canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _entry_digest(entry: dict[str, Any]) -> str:
    payload = {key: value for key, value in entry.items() if key != "sha256"}
    return hashlib.sha256(_canonical_json_bytes(payload)).hexdigest()


def serialize_catalog(catalog: dict[str, Any]) -> bytes:
    """Serialize with a stable key order, separators and trailing newline."""
    text = json.dumps(
        catalog,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        separators=(",", ": "),
        allow_nan=False,
    )
    return (text + "\n").encode("utf-8")


def build_catalog(dump: Path, tool_defs_path: Path = TOOL_DEFS_PATH) -> dict[str, Any]:
    if not dump.is_dir():
        raise ContractError(f"{DUMP_ENV} does not point at a directory: {dump}")
    manifest_path = _resolve_module_file(dump, SOURCE_MANIFEST.removesuffix(".lua"))
    if not manifest_path.is_file():
        raise ContractError(f"source manifest not found: {SOURCE_MANIFEST}")
    manifest_text = manifest_path.read_text(encoding="utf-8-sig")
    registrations = _parse_registrations(manifest_text)
    plugin_defs = _load_tool_defs(tool_defs_path)

    entries: list[dict[str, Any]] = []
    for registration in registrations:
        entry = _extract_module(dump, registration, registration.symbol)
        _apply_policy(entry, plugin_defs)
        entry["sha256"] = _entry_digest(entry)
        entries.append(entry)

    entries.sort(key=lambda item: item["name"])
    registration_lines = [match.start() for match in _REGISTER_RE.finditer(manifest_text)]
    return {
        "provenance": {
            "catalog_schema_version": CATALOG_SCHEMA_VERSION,
            "extraction_date": EXTRACTION_DATE,
            "generator": "tools/gen_official_contract.py",
            "private_repo_note": (
                "Private repository: official schemas extracted from the "
                "decompiled Mini World client are committed in full; source "
                "and extraction date are recorded here."
            ),
            "schema_encoding": SCHEMA_ENCODING_NOTE,
            "source_dump": (
                "Mini World decompiled client Lua dump, resolved from "
                "MINIWORLD_MCP_DUMPS at extraction time (formerly MWRC_DUMPS; "
                "the absolute path is never committed)"
            ),
            "source_manifest": SOURCE_MANIFEST,
            "source_registration_lines": [
                _line_of(manifest_text, min(registration_lines)),
                _line_of(manifest_text, max(registration_lines)),
            ],
            "tool_count": len(entries),
        },
        "tool_count": len(entries),
        "tools": entries,
    }


def _is_lua_identifier(value: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value)) and value not in _LUA_KEYWORDS


_LUA_ESCAPES = {
    "\\": "\\\\",
    '"': '\\"',
    "\n": "\\n",
    "\r": "\\r",
    "\t": "\\t",
    "\b": "\\b",
    "\f": "\\f",
}


def _lua_quote(value: str) -> str:
    out = ['"']
    for character in value:
        escaped = _LUA_ESCAPES.get(character)
        if escaped is not None:
            out.append(escaped)
        elif ord(character) < 32 or ord(character) == 127:
            out.append(f"\\{ord(character):03d}")
        else:
            out.append(character)
    out.append('"')
    return "".join(out)


def _lua_number(value: int | float) -> str:
    if isinstance(value, int):
        return str(value)
    if not math.isfinite(value):
        raise ContractError(f"cannot emit non-finite number {value!r} to Lua")
    return repr(value)


def _lua_value(value: Any, indent: int = 0) -> str:
    pad = "    " * indent
    child_pad = "    " * (indent + 1)
    if isinstance(value, dict):
        if not value:
            return "{}"
        lines = ["{"]
        for key in sorted(value):
            rendered = _lua_value(value[key], indent + 1)
            if _is_lua_identifier(key):
                lines.append(f"{child_pad}{key} = {rendered},")
            else:
                lines.append(f"{child_pad}[{_lua_quote(key)}] = {rendered},")
        lines.append(f"{pad}}}")
        return "\n".join(lines)
    if isinstance(value, list):
        if not value:
            return "{}"
        lines = ["{"]
        for item in value:
            lines.append(f"{child_pad}{_lua_value(item, indent + 1)},")
        lines.append(f"{pad}}}")
        return "\n".join(lines)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return _lua_number(value)
    if isinstance(value, str):
        return _lua_quote(value)
    if value is None:
        return "nil"
    raise ContractError(f"cannot emit {type(value).__name__} to Lua")


def render_lua(catalog: dict[str, Any], catalog_bytes: bytes) -> bytes:
    tools = {entry["name"]: entry for entry in catalog["tools"]}
    counts: dict[str, int] = {}
    for entry in catalog["tools"]:
        counts[entry["surface"]] = counts.get(entry["surface"], 0) + 1
    payload = {
        "schema_version": CATALOG_SCHEMA_VERSION,
        "catalog_sha256": hashlib.sha256(catalog_bytes).hexdigest(),
        "extraction_date": catalog["provenance"]["extraction_date"],
        "tool_count": catalog["tool_count"],
        "tools": tools,
    }
    header = (
        "-- 21_tool_contract.lua (generated by tools/gen_official_contract.py; "
        "DO NOT EDIT)\n"
        "-- Source: contract/official_catalog.json\n"
        f"-- Extraction date: {catalog['provenance']['extraction_date']}\n"
        f"-- Catalog sha256: {payload['catalog_sha256']}\n"
        f"-- Official tools: {catalog['tool_count']} "
        f"(native {counts.get('native', 0)}, bridged {counts.get('bridged', 0)}, "
        f"folded {counts.get('folded', 0)}, implicit {counts.get('implicit', 0)})\n"
        "-- Data only: the bridge dispatcher reads M.tool_contract.tools.\n\n"
    )
    return (header + "M.tool_contract = " + _lua_value(payload) + "\n").encode("utf-8")


def _validate_catalog(catalog: Any) -> None:
    if not isinstance(catalog, dict):
        raise ContractError("catalog root is not an object")
    tools = catalog.get("tools")
    count = catalog.get("tool_count")
    if not isinstance(tools, list) or not isinstance(count, int):
        raise ContractError("catalog must contain a tools array and an integer tool_count")
    if count != len(tools):
        raise ContractError(f"tool_count is {count}, but tools has {len(tools)} entries")
    provenance = catalog.get("provenance")
    if not isinstance(provenance, dict):
        raise ContractError("catalog provenance is missing")
    names: set[str] = set()
    for entry in tools:
        if not isinstance(entry, dict):
            raise ContractError("catalog tool entry is not an object")
        name = entry.get("name")
        if not isinstance(name, str) or not name:
            raise ContractError(f"catalog entry has an invalid name: {name!r}")
        if name in names:
            raise ContractError(f"duplicate catalog entry: {name}")
        names.add(name)
        if entry.get("surface") not in {"native", "bridged", "folded", "implicit"}:
            raise ContractError(f"{name}: unknown surface {entry.get('surface')!r}")
        if entry.get("timeout") not in {10, 30, 60, 120}:
            raise ContractError(f"{name}: invalid timeout {entry.get('timeout')!r}")
        annotations = entry.get("annotations")
        if not isinstance(annotations, dict) or set(annotations) != {
            "readOnlyHint",
            "destructiveHint",
            "idempotentHint",
            "openWorldHint",
        }:
            raise ContractError(f"{name}: annotations must contain exactly the four hints")
        if not isinstance(entry.get("aliases"), list):
            raise ContractError(f"{name}: aliases must be an array")
        if entry.get("sha256") != _entry_digest(entry):
            raise ContractError(f"{name}: sha256 does not match the entry content")


def _env_dump(explicit: str | None) -> Path | None:
    name = next(
        (
            candidate
            for candidate in (DUMP_ENV, LEGACY_DUMP_ENV)
            if os.environ.get(candidate, "").strip()
        ),
        DUMP_ENV,
    )
    raw = explicit if explicit is not None else os.environ.get(name, "")
    raw = raw.strip()
    if not raw:
        return None
    path = Path(raw).expanduser()
    if not path.is_dir():
        raise ContractError(f"{name} does not point at a directory: {path}")
    return path


def _write_atomic(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise


def _compile_check(lua_source: bytes, name: str) -> None:
    try:
        luajit21.LuaRuntime().compile(lua_source, name=name)
    except Exception as exc:
        raise ContractError(f"generated {name} does not compile: {exc}") from exc


def _check(catalog_path: Path, lua_path: Path, dump: Path | None) -> int:
    try:
        catalog_bytes = catalog_path.read_bytes()
    except FileNotFoundError:
        print(f"ERROR: catalog does not exist: {catalog_path}", file=sys.stderr)
        return 1
    try:
        catalog = json.loads(catalog_bytes)
        _validate_catalog(catalog)
        expected_lua = render_lua(catalog, catalog_bytes)
    except (ContractError, json.JSONDecodeError) as exc:
        print(f"ERROR: {catalog_path.name}: {exc}", file=sys.stderr)
        return 1

    try:
        actual_lua = lua_path.read_bytes()
    except FileNotFoundError:
        print(f"ERROR: generated Lua does not exist: {lua_path}", file=sys.stderr)
        return 1
    if actual_lua != expected_lua:
        print(
            f"ERROR: {lua_path.name} is stale or was edited by hand; "
            "run python tools/gen_official_contract.py",
            file=sys.stderr,
        )
        return 1
    print(f"OK: {lua_path.name} re-derives byte-identically from {catalog_path.name}")

    if dump is None:
        print(
            f"SKIP: {DUMP_ENV} is unset; the catalog was not re-extracted from "
            "the game dump (offline check passed)"
        )
        return 0

    try:
        expected_catalog = serialize_catalog(build_catalog(dump))
    except ContractError as exc:
        print(f"ERROR: re-extraction failed: {exc}", file=sys.stderr)
        return 1
    if expected_catalog != catalog_bytes:
        print(
            f"ERROR: {catalog_path.name} is stale or was edited by hand; "
            f"re-extracting from {DUMP_ENV} produces different bytes",
            file=sys.stderr,
        )
        return 1
    print(f"OK: {catalog_path.name} re-extracts byte-identically from {DUMP_ENV}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="verify without writing; also re-extract when the dump env is set",
    )
    parser.add_argument(
        "--dump",
        metavar="PATH",
        help=f"decompiled client dump (overrides {DUMP_ENV}; used for tests)",
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        default=CATALOG_PATH,
        help="catalog JSON path (default: contract/official_catalog.json)",
    )
    parser.add_argument(
        "--lua-output",
        type=Path,
        default=LUA_OUTPUT_PATH,
        help="generated Lua path (default: src/lua/21_tool_contract.lua)",
    )
    args = parser.parse_args(argv)

    try:
        dump = _env_dump(args.dump)
    except ContractError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.check:
        return _check(args.catalog, args.lua_output, dump)

    if dump is None:
        print(
            f"ERROR: {DUMP_ENV} is not set and --dump was not given; "
            "the absolute dump path is never hardcoded",
            file=sys.stderr,
        )
        return 1
    try:
        catalog = build_catalog(dump)
        catalog_bytes = serialize_catalog(catalog)
        lua_bytes = render_lua(catalog, catalog_bytes)
        _compile_check(lua_bytes, args.lua_output.name)
    except ContractError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    _write_atomic(args.catalog, catalog_bytes)
    _write_atomic(args.lua_output, lua_bytes)
    counts: dict[str, int] = {}
    for entry in catalog["tools"]:
        counts[entry["surface"]] = counts.get(entry["surface"], 0) + 1
    print(
        f"wrote {args.catalog} ({len(catalog_bytes)} bytes) and {args.lua_output} "
        f"({len(lua_bytes)} bytes): {catalog['tool_count']} tools "
        f"(native {counts.get('native', 0)}, bridged {counts.get('bridged', 0)}, "
        f"folded {counts.get('folded', 0)}, implicit {counts.get('implicit', 0)})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
