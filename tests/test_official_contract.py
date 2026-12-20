"""Tests for the official catalog generator and its ``--check`` contract.

The committed JSON is the offline source of truth.  These tests cover the
expensive/destructive paths without the game dump by using a synthetic
two-tool dump: deterministic fresh-process extraction, canonical JSON, the
generated Lua mirror, malformed modules and ``--check`` drift detection.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import harness
import pytest

PLUGIN_ROOT = harness.PLUGIN_ROOT
GENERATOR_PATH = PLUGIN_ROOT / "tools" / "gen_official_contract.py"
CATALOG_PATH = PLUGIN_ROOT / "contract" / "official_catalog.json"
LUA_PATH = PLUGIN_ROOT / "src" / "lua" / "21_tool_contract.lua"

ORIGINAL_DATE = b'"extraction_date": "2026-10-31"'
EDITED_DATE = b'"extraction_date": "2026-11-01"'

MCP_SERVER = """\
local FakeTools = require("luascript.ugc.mcp.tools.FakeTools")

local McpServer = {}
McpServer.__index = McpServer

function McpServer:Register(tool)
    self.tools[#self.tools + 1] = tool
end

function McpServer:RegisterAll()
    local reg = self
    reg:Register(FakeTools.alpha)
    reg:Register(FakeTools.beta)
end

return McpServer
"""

FAKE_TOOLS = """\
local FakeTools = {}

FakeTools.alpha = {
    name = "alpha",
    description = "Read a value.",
    inputSchema = {
        type = "object",
        properties = {
            name = { type = "string" }
        },
        required = {}
    },
    run = function(_args) end
}

FakeTools.beta = {
    name = "beta",
    description = "Set a value.",
    inputSchema = {
        type = "object",
        properties = {
            name = { type = "string" },
            value = { type = "integer" }
        },
        required = { "name" }
    },
    run = function(_args) end
}

return FakeTools
"""


def _load_generator() -> Any:
    spec = importlib.util.spec_from_file_location("gen_official_contract", GENERATOR_PATH)
    assert spec is not None and spec.loader is not None, f"missing {GENERATOR_PATH}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _run_generator(
    *args: str,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    run_env = os.environ.copy()
    run_env.pop("MINIWORLD_MCP_DUMPS", None)
    run_env.pop("MWRC_DUMPS", None)
    if env:
        run_env.update(env)
    return subprocess.run(
        [sys.executable, str(GENERATOR_PATH), *args],
        cwd=PLUGIN_ROOT,
        env=run_env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )


def _write_fake_tools(dump: Path, source: str = FAKE_TOOLS) -> None:
    path = dump / "luascript" / "ugc" / "mcp" / "tools" / "faketools.lua"
    path.write_text(source, encoding="utf-8")


@pytest.fixture
def synthetic_dump(tmp_path: Path) -> Path:
    dump = tmp_path / "dump"
    tools_dir = dump / "luascript" / "ugc" / "mcp" / "tools"
    tools_dir.mkdir(parents=True)
    (dump / "luascript" / "ugc" / "mcp" / "mcpserver.lua").write_text(MCP_SERVER, encoding="utf-8")
    _write_fake_tools(dump)
    return dump


def _generate(dump: Path, output_dir: Path) -> subprocess.CompletedProcess[str]:
    return _run_generator(
        "--dump",
        str(dump),
        "--catalog",
        str(output_dir / "official_catalog.json"),
        "--lua-output",
        str(output_dir / "21_tool_contract.lua"),
    )


def test_synthetic_extraction_is_deterministic_across_processes(
    tmp_path: Path, synthetic_dump: Path
) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    first_run = _generate(synthetic_dump, first)
    second_run = _generate(synthetic_dump, second)
    assert first_run.returncode == 0, first_run.stderr
    assert second_run.returncode == 0, second_run.stderr

    for name in ("official_catalog.json", "21_tool_contract.lua"):
        assert (first / name).read_bytes() == (second / name).read_bytes()

    catalog = json.loads((first / "official_catalog.json").read_text(encoding="utf-8"))
    assert catalog["tool_count"] == 2
    assert catalog["provenance"]["extraction_date"] == "2026-10-31"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", catalog["provenance"]["extraction_date"])

    alpha = next(tool for tool in catalog["tools"] if tool["name"] == "alpha")
    assert alpha["inputSchema"]["required"] == []
    assert alpha["inputSchema"]["properties"] == {"name": {"type": "string"}}
    assert alpha["file"] == "luascript/ugc/mcp/tools/faketools.lua"
    assert alpha["line"] == 3
    assert alpha["surface"] == "bridged"

    beta = next(tool for tool in catalog["tools"] if tool["name"] == "beta")
    assert beta["inputSchema"]["required"] == ["name"]
    assert beta["inputSchema"]["properties"]["value"] == {"type": "integer"}


def test_committed_catalog_is_canonical_json() -> None:
    generator = _load_generator()
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    assert generator.serialize_catalog(catalog) == CATALOG_PATH.read_bytes()


def test_generated_lua_is_a_pure_rederivation_of_the_json() -> None:
    generator = _load_generator()
    catalog_bytes = CATALOG_PATH.read_bytes()
    catalog = json.loads(catalog_bytes)
    assert generator.render_lua(catalog, catalog_bytes) == LUA_PATH.read_bytes()


def test_check_rejects_an_edited_json(tmp_path: Path) -> None:
    edited_catalog = tmp_path / "official_catalog.json"
    lua_copy = tmp_path / "21_tool_contract.lua"
    original = CATALOG_PATH.read_bytes()
    edited = original.replace(ORIGINAL_DATE, EDITED_DATE, 1)
    assert edited != original
    edited_catalog.write_bytes(edited)
    lua_copy.write_bytes(LUA_PATH.read_bytes())

    result = _run_generator(
        "--check",
        "--catalog",
        str(edited_catalog),
        "--lua-output",
        str(lua_copy),
    )
    assert result.returncode == 1
    assert "stale" in result.stderr
    assert "up to date" not in result.stdout


def test_check_rejects_an_edited_lua(tmp_path: Path) -> None:
    catalog_copy = tmp_path / "official_catalog.json"
    lua_copy = tmp_path / "21_tool_contract.lua"
    catalog_copy.write_bytes(CATALOG_PATH.read_bytes())
    lua_copy.write_bytes(LUA_PATH.read_bytes() + b"\n-- hand edit\n")

    result = _run_generator(
        "--check",
        "--catalog",
        str(catalog_copy),
        "--lua-output",
        str(lua_copy),
    )
    assert result.returncode == 1
    assert "stale or was edited" in result.stderr


def test_malformed_module_reports_file_and_tool_without_writing(
    tmp_path: Path, synthetic_dump: Path
) -> None:
    output = tmp_path / "out"
    output.mkdir()
    catalog_path = output / "official_catalog.json"
    lua_path = output / "21_tool_contract.lua"
    catalog_path.write_bytes(b"SENTINEL-JSON")
    lua_path.write_bytes(b"SENTINEL-LUA")
    _write_fake_tools(synthetic_dump, 'error("boom")\n\n' + FAKE_TOOLS)

    result = _generate(synthetic_dump, output)
    assert result.returncode == 1
    assert "faketools.lua" in result.stderr
    assert "alpha" in result.stderr
    assert "boom" in result.stderr
    assert "wrote" not in result.stdout
    assert catalog_path.read_bytes() == b"SENTINEL-JSON"
    assert lua_path.read_bytes() == b"SENTINEL-LUA"
    assert list(output.glob(".*.tmp")) == []


def test_real_dump_reproduces_the_committed_catalog(mwrc_dumps: Path) -> None:
    generator = _load_generator()
    assert (
        generator.serialize_catalog(generator.build_catalog(mwrc_dumps))
        == CATALOG_PATH.read_bytes()
    )
