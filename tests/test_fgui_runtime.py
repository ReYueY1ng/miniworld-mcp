"""fgui session probe and fgui_shot inline defaults / failure paths."""

from __future__ import annotations

import asyncio
import base64
import json
from types import SimpleNamespace
from typing import Any

import harness
import pytest
from mcp.types import ImageContent, TextContent

import key_input
import merged_tools
import plugin as plugin_mod
import tool_defs
from handler_factory import _finish, native_schema

CLIENT_LUA = harness.PLUGIN_ROOT / "client.lua"
PNG = b"\x89PNG\r\n\x1a\n" + b"payload" + b"IEND\xaeB`\x82"
PRIMARY_REL = "users/test/data/http/fgui_1.png"
FALLBACK_REL = "users/test/data/http/fgui_1_ui.png"


@pytest.fixture
def client(lua_runtime: Any, fake_engine: Any) -> SimpleNamespace:
    fake_engine.install(lua_runtime.globals())
    lua_runtime.globals().FAKE_ENGINE = fake_engine
    mw = lua_runtime.execute(CLIENT_LUA.read_text(encoding="utf-8"), name="client.lua")
    return SimpleNamespace(lua=lua_runtime, mw=mw)


def _dispatch(client: SimpleNamespace, tool: str, args: dict[str, Any] | None = None) -> Any:
    return client.mw.dispatch(tool, client.lua.table_from(args or {}))


def test_fgui_session_is_a_capability_probe(client: SimpleNamespace) -> None:
    result = _dispatch(client, "fgui_session")

    assert result.success is True
    assert result.result.ok is True
    assert result.result.caps is not None
    assert not result.result.caps.fgui


def test_fgui_act_is_not_behind_a_control_session(client: SimpleNamespace) -> None:
    result = _dispatch(client, "fgui_act", {"target": "missing"})

    assert result.success is False
    assert result.error.code == "STALE_REF"
    assert "READ_ONLY" not in result.result


def test_fgui_events_and_screen_take_op(client: SimpleNamespace) -> None:
    cleared = _dispatch(client, "fgui_events", {"op": "clear"})
    assert cleared.success is True
    assert cleared.result.cleared == 0

    subscribed = _dispatch(client, "fgui_events", {"op": "subscribe"})
    assert subscribed.success is True

    bad_events = _dispatch(client, "fgui_events", {"op": "bogus"})
    assert bad_events.success is False
    assert bad_events.error.code == "INVALID_PARAMS"
    assert "op must be" in bad_events.error.message

    client.lua.execute(
        'FAKE_ENGINE.handlers["GetInst"] = function(name) '
        'if name == "MiniUIManager" then return {} end end'
    )
    bad_screen = _dispatch(client, "fgui_screen", {"op": "bogus", "name": "X"})
    assert bad_screen.success is False
    assert bad_screen.error.code == "INVALID_PARAMS"
    assert "unsupported action: bogus" in bad_screen.error.message


class _RM:
    def __init__(self, replies: list[dict[str, Any]] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.replies = list(replies or [])

    async def send_event(
        self,
        event: str,
        data: dict[str, Any] | None = None,
        timeout: float = 30.0,  # noqa: ASYNC109 - mirrors RequestManager
        **_: Any,
    ) -> dict[str, Any]:
        self.calls.append((event, dict(data or {})))
        if self.replies:
            return self.replies.pop(0)
        return {"success": True, "result": {"ok": True}}


def _fgui_facade() -> Any:
    facades, _ = merged_tools.build_facades(
        tool_defs.TOOL_DEFS,
        tool_defs.BRIDGED_TOOL_DEFS,
        native_schema,
        tool_defs._UNSET,
        tool_defs.ScriptSourceType,
    )
    return next(facade for facade in facades if facade.name == "fgui")


def test_fgui_facade_forwards_sub_ops_that_do_not_collide() -> None:
    rm = _RM()
    handler = merged_tools.make_handler(_fgui_facade(), rm, _finish)

    asyncio.run(handler(action="events", op="clear"))
    asyncio.run(handler(action="events", op="subscribe"))
    asyncio.run(handler(action="screen", op="open", name="X", pkgpath="p", classlua="c"))

    assert rm.calls[0] == ("fgui_events", {"op": "clear"})
    assert rm.calls[1] == ("fgui_events", {"op": "subscribe"})
    assert rm.calls[2][0] == "fgui_screen"
    assert rm.calls[2][1]["op"] == "open"


def test_key_plan_normalises_aliases() -> None:
    plan = key_input.build_plan(
        {"keys": ["BackSpace", "escape", "ctrl+z", "1", "period"], "text": "1.8"}
    )

    assert plan["keys"] == ["BackSpace", "Escape", "ctrl+z", "1", "period"]
    assert plan["text"] == "1.8"


def test_key_input_validation_errors() -> None:
    for args in (
        {},
        {"key": "Escape", "bogus": 1},
        {"key": "ctrl+nope+z"},
        {"keys": "180"},
        {"key": "Escape", "delay_ms": 40},
    ):
        with pytest.raises(ValueError):
            key_input.build_plan(args)


def test_fgui_facade_key_action_routes_each_via_to_the_bridge() -> None:
    facade = _fgui_facade()
    props = facade.parameters["properties"]
    assert "key" in props["action"]["enum"]
    assert {"key", "keys", "text", "via"} <= set(props)
    assert "delay_ms" not in props
    assert props["via"]["enum"] == ["engine", "win_post_message", "lua"]
    assert props["via"]["default"] == "engine"
    for via in ("engine", "win_post_message", "lua"):
        rm = _RM([{"success": True, "result": {"via": via}}])
        handler = merged_tools.make_handler(facade, rm, _finish)

        result = asyncio.run(
            handler(action="key", keys=["BackSpace", "1"], text="80", via=via)
        )

        assert rm.calls == [
            (
                "fgui_act",
                {
                    "op": "key",
                    "via": via,
                    "keys": ["BackSpace", "1"],
                    "text": "80",
                },
            )
        ]
        envelope = getattr(result, "structured_content", result)
        assert envelope["success"] is True
        assert envelope["action"] == "key"
        assert envelope["target_tool"] == "fgui_act"
        assert envelope["result"]["via"] == via


def test_fgui_facade_key_action_defaults_to_engine() -> None:
    rm = _RM([{"success": True, "result": {"via": "engine"}}])
    handler = merged_tools.make_handler(_fgui_facade(), rm, _finish)

    result = asyncio.run(handler(action="key", key="Escape"))

    assert rm.calls == [("fgui_act", {"op": "key", "via": "engine", "keys": ["Escape"]})]
    envelope = getattr(result, "structured_content", result)
    assert envelope["success"] is True


def test_fgui_facade_key_action_rejects_unknown_via() -> None:
    rm = _RM()
    handler = merged_tools.make_handler(_fgui_facade(), rm, _finish)

    result = asyncio.run(handler(action="key", key="Escape", via="os"))

    assert rm.calls == []
    envelope = getattr(result, "structured_content", result)
    assert envelope["success"] is False
    assert envelope["error"]["code"] == "INVALID_PARAMS"
    assert "engine|win_post_message|lua" in envelope["error"]["message"]


def test_fgui_facade_key_action_passes_bridge_failure_through() -> None:
    rm = _RM([{"success": False, "result": "TOOL_UNAVAILABLE: user32.dll unavailable"}])
    handler = merged_tools.make_handler(_fgui_facade(), rm, _finish)

    result = asyncio.run(handler(action="key", key="Escape", via="win_post_message"))

    envelope = getattr(result, "structured_content", result)
    assert envelope["success"] is False
    assert envelope["error"]["code"] == "TOOL_UNAVAILABLE"
    assert envelope["result"] == "TOOL_UNAVAILABLE: user32.dll unavailable"


def _with_inline() -> Any:
    async def handler(**kwargs: Any) -> dict[str, Any]:
        return {
            "success": True,
            "result": {
                "path": "C:/" + PRIMARY_REL,
                "fallback_path": "C:/" + FALLBACK_REL,
                "pending": True,
            },
        }

    return plugin_mod._with_inline(handler, selector="action", only="shot")


def _shot(tmp_path: Any, **kwargs: Any) -> Any:
    return asyncio.run(_with_inline()(action="shot", **kwargs))


def test_shot_inlines_the_capture_by_default(tmp_path: Any, monkeypatch: Any) -> None:
    monkeypatch.setenv("MW_WINE_PREFIX", str(tmp_path))
    target = tmp_path / PRIMARY_REL
    target.parent.mkdir(parents=True)
    target.write_bytes(PNG)

    blocks = _shot(tmp_path)

    assert isinstance(blocks, list)
    assert isinstance(blocks[0], TextContent)
    image = blocks[1]
    assert isinstance(image, ImageContent)
    assert image.mimeType == "image/png"
    assert base64.b64decode(image.data) == PNG
    summary = json.loads(blocks[0].text)["result"]
    assert summary["bytes"] == len(PNG)
    assert summary["pending"] is False


def test_shot_falls_back_to_the_secondary_path(tmp_path: Any, monkeypatch: Any) -> None:
    monkeypatch.setenv("MW_WINE_PREFIX", str(tmp_path))
    target = tmp_path / FALLBACK_REL
    target.parent.mkdir(parents=True)
    target.write_bytes(PNG)

    blocks = _shot(tmp_path)

    assert isinstance(blocks, list)
    assert isinstance(blocks[1], ImageContent)


def test_shot_inline_false_keeps_the_path_envelope(tmp_path: Any, monkeypatch: Any) -> None:
    monkeypatch.setenv("MW_WINE_PREFIX", str(tmp_path))
    target = tmp_path / PRIMARY_REL
    target.parent.mkdir(parents=True)
    target.write_bytes(PNG)

    outcome = _shot(tmp_path, inline=False)

    assert isinstance(outcome, dict)
    assert "inline_error" not in outcome["result"]


def test_shot_missing_capture_reports_inline_error(tmp_path: Any, monkeypatch: Any) -> None:
    monkeypatch.setenv("MW_WINE_PREFIX", str(tmp_path))
    monkeypatch.setattr(plugin_mod, "SHOT_INLINE_TIMEOUT_S", 0.05)
    monkeypatch.setattr(plugin_mod, "SHOT_INLINE_STEP_S", 0.01)

    outcome = _shot(tmp_path)

    assert isinstance(outcome, dict)
    assert "capture not found" in outcome["result"]["inline_error"]


def test_shot_partial_png_reports_inline_error(tmp_path: Any, monkeypatch: Any) -> None:
    monkeypatch.setenv("MW_WINE_PREFIX", str(tmp_path))
    monkeypatch.setattr(plugin_mod, "SHOT_INLINE_TIMEOUT_S", 0.05)
    monkeypatch.setattr(plugin_mod, "SHOT_INLINE_STEP_S", 0.01)
    target = tmp_path / PRIMARY_REL
    target.parent.mkdir(parents=True)
    target.write_bytes(PNG[:8])

    outcome = _shot(tmp_path)

    assert isinstance(outcome, dict)
    assert "not a complete PNG" in outcome["result"]["inline_error"]


def test_shot_missing_wine_prefix_fails_fast(tmp_path: Any, monkeypatch: Any) -> None:
    monkeypatch.setenv("MW_WINE_PREFIX", str(tmp_path / "absent"))

    outcome = _shot(tmp_path)

    assert isinstance(outcome, dict)
    assert "wine prefix not found" in outcome["result"]["inline_error"]
