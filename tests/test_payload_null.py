"""Outbound payloads must never encode unset optional params as JSON null (unit 7)."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import request_manager  # noqa: E402


def _none_paths(value: Any, path: str = "$") -> list[str]:
    """Every location holding a Python None inside a nested payload."""
    if value is None:
        return [path]
    found: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            found.extend(_none_paths(item, f"{path}.{key}"))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.extend(_none_paths(item, f"{path}[{index}]"))
    return found


def _run_send(monkeypatch: pytest.MonkeyPatch, data: dict | None, app_context: Any) -> dict:
    captured: dict[str, Any] = {}
    app_context.active_client = object()  # truthy stand-in; the transport is patched out
    rm = request_manager.RequestManager()

    async def fake_send(event: str, payload: dict) -> None:
        captured["event"] = event
        captured["payload"] = payload
        rm._on_response({"tag": payload["tag"], "success": True, "result": "ok"})

    monkeypatch.setattr(request_manager, "send_remote_event", fake_send)

    async def run() -> dict:
        return await rm.send_event("update_node", data)

    assert asyncio.run(run()) == {"success": True, "result": "ok"}
    assert captured["event"] == "miniworld_mcp_request"
    return captured["payload"]


def test_outbound_payload_has_no_none_values(
    monkeypatch: pytest.MonkeyPatch,
    app_context: Any,
) -> None:
    payload = _run_send(
        monkeypatch,
        {
            "prefab_uuid": "prefab-1",
            "node_uuid": "node-1",
            "active": None,
            "nested": {"name": None, "keep": 2},
            "list": [1, None, 3],
        },
        app_context,
    )

    assert _none_paths(payload) == []
    assert "active" not in payload["data"]
    assert "name" not in payload["data"]["nested"]
    assert payload["data"]["nested"]["keep"] == 2
    assert payload["data"]["list"] == [1, 3]


def test_outbound_strip_does_not_mutate_the_caller_data(
    monkeypatch: pytest.MonkeyPatch,
    app_context: Any,
) -> None:
    data = {"active": None, "name": "kept"}
    _run_send(monkeypatch, data, app_context)

    assert data == {"active": None, "name": "kept"}


def test_none_data_is_omitted_from_the_payload(
    monkeypatch: pytest.MonkeyPatch,
    app_context: Any,
) -> None:
    payload = _run_send(monkeypatch, None, app_context)

    assert "data" not in payload
    assert payload["mcp_type"] == "update_node"
