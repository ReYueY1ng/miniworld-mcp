"""Model-facing text rendering for successful tool calls.

The envelope in ``structuredContent`` is the machine contract; the text block
only has to be readable.  Small payloads stay as complete (pretty) JSON, large
ones become a bounded summary with a preview, and ``MINIWORLD_MCP_TEXT=json``
restores the legacy compact envelope for clients that only read text.
"""

from __future__ import annotations

import json

import pytest
from fastmcp import Client, FastMCP

import handler_factory


def _small_envelope() -> dict:
    return {
        "success": True,
        "result": {"uin": 1001, "name": "tester", "owid": 42},
    }


def _large_envelope() -> dict:
    return {
        "success": True,
        "result": {
            "prefabs": [{"uuid": f"p-{index}", "name": "x" * 40} for index in range(200)],
            "total": 200,
            "truncated": True,
        },
    }


def test_small_success_is_complete_pretty_json() -> None:
    text = handler_factory.render_success_text("get_state", _small_envelope())

    assert json.loads(text) == _small_envelope()["result"]
    assert "\n" in text, "small payloads should be pretty-printed, not one line"


def test_large_success_is_a_bounded_summary_with_preview() -> None:
    text = handler_factory.render_success_text("list_prefabs", _large_envelope())

    assert text.startswith("list_prefabs: ok")
    assert "- prefabs: 200 item(s)" in text
    assert "preview:" in text
    assert "full payload: structuredContent" in text
    assert len(text) < handler_factory.TEXT_FULL_LIMIT + handler_factory.TEXT_PREVIEW_LIMIT


def test_string_payload_is_returned_as_prose() -> None:
    text = handler_factory.render_success_text(
        "get_component_code",
        {"success": True, "result": "print('hello')"},
    )

    assert text == "print('hello')"


def test_summary_mode_forces_a_summary_even_for_small_payloads() -> None:
    text = handler_factory.render_success_text("get_state", _small_envelope(), mode="summary")

    assert text.startswith("get_state: ok")
    assert "uin" in text


def test_json_mode_keeps_the_legacy_compact_envelope() -> None:
    text = handler_factory.render_success_text("get_state", _small_envelope(), mode="json")

    assert text == json.dumps(_small_envelope(), ensure_ascii=False, separators=(",", ":"))
    assert "\n" not in text


def test_unknown_mode_falls_back_to_auto(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MINIWORLD_MCP_TEXT", "nonsense")

    text = handler_factory.render_success_text("get_state", _small_envelope())

    assert "\n" in text, "auto mode pretty-prints a small payload"


async def test_middleware_renders_text_but_keeps_structured_content() -> None:
    mcp = FastMCP("render-test")
    mcp.add_middleware(handler_factory.ResultRenderingMiddleware())

    async def big() -> dict:
        return _large_envelope()

    mcp.tool(name="big")(big)

    async with Client(mcp) as client:
        result = await client.call_tool("big", {})

    text = result.content[0].text
    assert text.startswith("big: ok")
    assert "full payload: structuredContent" in text
    assert result.structured_content == _large_envelope()


async def test_middleware_leaves_error_text_alone() -> None:
    mcp = FastMCP("render-test")
    mcp.add_middleware(handler_factory.ResultRenderingMiddleware())

    async def failing() -> dict:
        return {
            "success": False,
            "result": "CONFIRM_REQUIRED: confirm first",
            "error": {"code": "CONFIRM_REQUIRED", "message": "confirm first"},
        }

    mcp.tool(name="failing")(failing)

    async with Client(mcp) as client:
        result = await client.call_tool("failing", {}, raise_on_error=False)

    assert "CONFIRM_REQUIRED: confirm first" in result.content[0].text
    assert "full payload" not in result.content[0].text
