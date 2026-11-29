"""Parameter descriptions from ``tool_defs.Param`` must reach ``tools/list``.

The failure this guards against is a schema that looks complete but silently
drops every ``Param.description`` (the pre-refactor state).  There is no second
description table: the assertions read the one declaration the Lua dispatcher
and the audit already use.
"""

from __future__ import annotations

import importlib.util
import sys
from dataclasses import replace
from typing import Any

import harness
import pytest
from fastmcp import Client, FastMCP

ROOT = harness.PLUGIN_ROOT
TOOL_DEFS_PATH = ROOT / "tool_defs.py"


def _load_module(name: str, filename: str) -> Any:
    path = ROOT / filename
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None, f"missing {path}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def td_mod() -> Any:
    return _load_module("tool_defs_schema_fidelity", "tool_defs.py")


@pytest.fixture(scope="module")
def server_mod() -> Any:
    return _load_module("plugin_schema_fidelity", "plugin.py")


class _StubRM:
    async def send_event(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"success": True, "result": {}}


def _register(mcp: FastMCP, td_mod: Any, server_mod: Any, defs: list[Any] | None = None) -> None:
    import handler_factory

    server_mod._register_tools(
        mcp,
        defs if defs is not None else td_mod.TOOL_DEFS,
        handler_factory.make_handler,
        _StubRM(),
        td_mod._UNSET,
        td_mod.ScriptSourceType,
    )


def _property(schema: dict[str, Any], name: str) -> dict[str, Any]:
    properties = schema.get("properties") or {}
    assert name in properties, f"{name} missing from {sorted(properties)}"
    return properties[name]


async def test_every_parameter_description_reaches_tools_list(td_mod: Any, server_mod: Any) -> None:
    mcp = FastMCP("schema-fidelity")
    _register(mcp, td_mod, server_mod)

    async with Client(mcp) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}

    assert set(tools) == {td.name for td in td_mod.TOOL_DEFS}
    for td in td_mod.TOOL_DEFS:
        schema = tools[td.name].inputSchema
        for param in td.params:
            actual = _property(schema, param.name).get("description")
            assert actual == param.description, (
                f"{td.name}.{param.name}: tools/list description {actual!r} "
                f"!= Param.description {param.description!r}"
            )


async def test_list_prefabs_owid_carries_its_description(
    td_mod: Any,
    server_mod: Any,
) -> None:
    """Acceptance: ``list_prefabs`` advertises what ``owid`` means."""
    td = next(item for item in td_mod.TOOL_DEFS if item.name == "list_prefabs")
    owid = next(param for param in td.params if param.name == "owid")

    mcp = FastMCP("schema-fidelity-list-prefabs")
    _register(mcp, td_mod, server_mod, defs=[td])

    async with Client(mcp) as client:
        tool = next(item for item in await client.list_tools() if item.name == "list_prefabs")

    description = _property(tool.inputSchema, "owid").get("description")
    assert description == owid.description
    assert description and "world id" in description.lower()


async def test_descriptions_come_from_param_description_not_a_second_table(
    td_mod: Any,
    server_mod: Any,
) -> None:
    """Change the declaration and the wire schema must follow it."""
    original = next(item for item in td_mod.TOOL_DEFS if item.name == "list_prefabs")
    sentinel = "sentinel-description-7f3c (declared on Param)"
    changed_param = replace(original.params[0], description=sentinel)
    changed = replace(original, params=(changed_param, *original.params[1:]))

    mcp = FastMCP("schema-fidelity-source")
    _register(mcp, td_mod, server_mod, defs=[changed])

    async with Client(mcp) as client:
        tool = next(item for item in await client.list_tools() if item.name == "list_prefabs")

    assert _property(tool.inputSchema, "owid")["description"] == sentinel
