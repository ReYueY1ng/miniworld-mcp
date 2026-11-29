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


def test_generated_lua_is_data_only() -> None:
    text = LUA_PATH.read_text(encoding="utf-8")
    assert text.startswith("-- 21_tool_contract.lua (generated by")
    assert "M.tool_contract = {" in text
    for code_marker in ("MiniWorldMCP.register", "require(", "pcall(", "function("):
        assert code_marker not in text


def test_client_bundle_includes_the_generated_contract() -> None:
    assert "M.tool_contract = {" in (PLUGIN_ROOT / "client.lua").read_text(encoding="utf-8")


def test_check_passes_offline_and_logs_the_dump_skip() -> None:
    result = _run_generator("--check")
    assert result.returncode == 0, result.stderr
    assert "SKIP" in result.stdout
    assert "MWRC_DUMPS" in result.stdout

    repeated = _run_generator("--check")
    assert repeated.returncode == 0, repeated.stderr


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


def test_check_with_dump_re_extracts_the_catalog(tmp_path: Path, synthetic_dump: Path) -> None:
    output = tmp_path / "out"
    generated = _generate(synthetic_dump, output)
    assert generated.returncode == 0, generated.stderr

    checked = _run_generator(
        "--check",
        "--dump",
        str(synthetic_dump),
        "--catalog",
        str(output / "official_catalog.json"),
        "--lua-output",
        str(output / "21_tool_contract.lua"),
    )
    assert checked.returncode == 0, checked.stderr
    assert "re-extracts byte-identically" in checked.stdout


def test_check_with_dump_rejects_json_drift(tmp_path: Path, synthetic_dump: Path) -> None:
    output = tmp_path / "out"
    assert _generate(synthetic_dump, output).returncode == 0
    catalog_path = output / "official_catalog.json"
    catalog_path.write_bytes(catalog_path.read_bytes().replace(ORIGINAL_DATE, EDITED_DATE, 1))

    checked = _run_generator(
        "--check",
        "--dump",
        str(synthetic_dump),
        "--catalog",
        str(catalog_path),
        "--lua-output",
        str(output / "21_tool_contract.lua"),
    )
    assert checked.returncode == 1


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


def test_unparsable_module_reports_file_and_tool(tmp_path: Path, synthetic_dump: Path) -> None:
    output = tmp_path / "out"
    _write_fake_tools(synthetic_dump, "FakeTools.alpha = {\n")

    result = _generate(synthetic_dump, output)
    assert result.returncode == 1
    assert "faketools.lua" in result.stderr
    assert "alpha" in result.stderr
    assert not (output / "official_catalog.json").exists()
    assert not (output / "21_tool_contract.lua").exists()


def test_missing_symbol_reports_file_and_tool(tmp_path: Path, synthetic_dump: Path) -> None:
    output = tmp_path / "out"
    _write_fake_tools(synthetic_dump, FAKE_TOOLS.replace("FakeTools.beta", "FakeTools.gamma"))

    result = _generate(synthetic_dump, output)
    assert result.returncode == 1
    assert "faketools.lua" in result.stderr
    assert "beta" in result.stderr
    assert not (output / "official_catalog.json").exists()


def test_missing_module_reports_its_path(tmp_path: Path, synthetic_dump: Path) -> None:
    output = tmp_path / "out"
    (synthetic_dump / "luascript" / "ugc" / "mcp" / "tools" / "faketools.lua").unlink()

    result = _generate(synthetic_dump, output)
    assert result.returncode == 1
    assert "faketools" in result.stderr.lower()
    assert not (output / "official_catalog.json").exists()


def test_write_requires_an_explicit_dump(tmp_path: Path) -> None:
    result = _run_generator(
        "--catalog",
        str(tmp_path / "official_catalog.json"),
        "--lua-output",
        str(tmp_path / "21_tool_contract.lua"),
    )
    assert result.returncode == 1
    assert "MWRC_DUMPS" in result.stderr


def test_invalid_dump_is_rejected(tmp_path: Path) -> None:
    result = _run_generator(
        "--dump",
        str(tmp_path / "does-not-exist"),
        "--catalog",
        str(tmp_path / "official_catalog.json"),
        "--lua-output",
        str(tmp_path / "21_tool_contract.lua"),
    )
    assert result.returncode == 1
    assert "does not point at a directory" in result.stderr


def test_committed_catalog_has_no_absolute_paths() -> None:
    text = CATALOG_PATH.read_text(encoding="utf-8")
    for marker in ("/data/", "/home/", "/Users/", "C:\\\\", "F:/"):
        assert marker not in text


def test_real_dump_reproduces_the_committed_catalog(mwrc_dumps: Path) -> None:
    generator = _load_generator()
    assert (
        generator.serialize_catalog(generator.build_catalog(mwrc_dumps))
        == CATALOG_PATH.read_bytes()
    )
