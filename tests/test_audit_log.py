"""Every tool call must write exactly one audit line with seven fields.

The line is the only after-the-fact record of what an agent asked the game to
do, so it must exist for successes, failures and unexpected handler crashes,
and it must never be duplicated.  Its keys are ``tool``, ``tag``, ``args``,
``success``, ``outcome``, ``error_code`` and ``duration_ms``.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from typing import Any

import harness
import pytest
from fastmcp.tools import ToolResult
from loguru import logger

import handler_factory

ROOT = harness.PLUGIN_ROOT
TOOL_DEFS_PATH = ROOT / "tool_defs.py"
DEADLOCK_GUARD_S = 5.0
AUDIT_PREFIX = "AUDIT "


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
    return _load_module("tool_defs_audit_log", "tool_defs.py")


@pytest.fixture
def audit_lines() -> Any:
    lines: list[str] = []
    handler_id = logger.add(
        lambda message: lines.append(str(message).rstrip("\n")),
        format="{message}",
        level="INFO",
    )
    try:
        yield lines
    finally:
        logger.remove(handler_id)


class _FakeRM:
    def __init__(self, result: dict[str, Any] | None = None, exc: Exception | None = None) -> None:
        self.result = result if result is not None else {"success": True, "result": "ok"}
        self.exc = exc

    async def send_event(
        self,
        event: str,
        data: Any = None,
        timeout: float = 30.0,  # noqa: ASYNC109 - mirrors RequestManager.send_event
        **_: Any,
    ) -> Any:
        if self.exc is not None:
            raise self.exc
        return self.result


def _tool(td_mod: Any, name: str) -> Any:
    return next(td for td in td_mod.TOOL_DEFS if td.name == name)


def _handler(td_mod: Any, td: Any, rm: Any) -> Any:
    return handler_factory.make_handler(td, rm, td_mod._UNSET, td_mod.ScriptSourceType)


def _audit_records(lines: list[str]) -> list[dict[str, Any]]:
    return [
        json.loads(line[len(AUDIT_PREFIX) :]) for line in lines if line.startswith(AUDIT_PREFIX)
    ]


async def test_one_successful_call_writes_one_audit_line_with_seven_fields(
    td_mod: Any,
    audit_lines: list[str],
) -> None:
    rm = _FakeRM({"success": True, "result": {"pong": True}})
    handler = _handler(td_mod, _tool(td_mod, "update_node"), rm)

    await asyncio.wait_for(
        handler(prefab_uuid="prefab-1", node_uuid="node-1", name="Renamed"),
        DEADLOCK_GUARD_S,
    )

    records = _audit_records(audit_lines)
    assert len(records) == 1, f"expected exactly one audit line, got {records}"
    record = records[0]
    assert set(record) == {
        "tool",
        "tag",
        "args",
        "success",
        "outcome",
        "error_code",
        "duration_ms",
    }
    assert record["tool"] == "update_node"
    assert record["outcome"] == "success"
    assert record["error_code"] is None
    assert record["args"] == {"prefab_uuid": "prefab-1", "node_uuid": "node-1", "name": "Renamed"}
    assert isinstance(record["duration_ms"], (int, float))
    assert record["duration_ms"] >= 0


async def test_failed_call_records_the_error_code(
    td_mod: Any,
    audit_lines: list[str],
) -> None:
    rm = _FakeRM(
        {"success": False, "result": "CONFIRM_REQUIRED: delete_prefab requires confirm=true"},
    )
    handler = _handler(td_mod, _tool(td_mod, "delete_prefab"), rm)

    result = await asyncio.wait_for(handler(uuid="p1", confirm=True), DEADLOCK_GUARD_S)

    assert isinstance(result, ToolResult) and result.is_error is False
    records = _audit_records(audit_lines)
    assert len(records) == 1
    assert records[0]["tool"] == "delete_prefab"
    assert records[0]["outcome"] == "error"
    assert records[0]["error_code"] == "CONFIRM_REQUIRED"
    assert records[0]["args"] == {"uuid": "p1", "confirm": True}


async def test_one_line_per_call_not_one_per_sink_or_per_attempt(
    td_mod: Any,
    audit_lines: list[str],
) -> None:
    rm = _FakeRM({"success": True, "result": "ok"})
    handler = _handler(td_mod, _tool(td_mod, "list_prefabs"), rm)

    for _ in range(3):
        await asyncio.wait_for(handler(owid=1001), DEADLOCK_GUARD_S)

    records = _audit_records(audit_lines)
    assert len(records) == 3
    assert [record["args"] for record in records] == [
        {"owid": 1001, "limit": 200, "include_unsaved": False}
    ] * 3


async def test_unexpected_handler_exception_still_writes_one_audit_line(
    td_mod: Any,
    audit_lines: list[str],
) -> None:
    rm = _FakeRM(exc=RuntimeError("socket exploded"))
    handler = _handler(td_mod, _tool(td_mod, "ping"), rm)

    result = await asyncio.wait_for(handler(), DEADLOCK_GUARD_S)

    assert isinstance(result, ToolResult) and result.is_error is True
    records = _audit_records(audit_lines)
    assert len(records) == 1
    assert records[0]["outcome"] == "error"
    assert records[0]["error_code"] == "INTERNAL_ERROR"
