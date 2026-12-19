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
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def send_event(
        self,
        event: str,
        data: dict[str, Any] | None = None,
        timeout: float = 30.0,  # noqa: ASYNC109 - mirrors RequestManager
        **_: Any,
    ) -> dict[str, Any]:
        self.calls.append((event, dict(data or {})))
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
    plan = key_input._build_plan(
        {"keys": ["BackSpace", "escape", "ctrl+z", "1", "period"], "delay_ms": 40}
    )

    assert plan["keys"] == ["BackSpace", "Escape", "ctrl+z", "1", "period"]
    assert plan["delay_ms"] == 40


def test_key_input_validation_errors() -> None:
    assert key_input.press({})["error"]["code"] == "INVALID_PARAMS"
    assert key_input.press({"key": "Escape", "bogus": 1})["error"]["code"] == "INVALID_PARAMS"
    assert key_input.press({"key": "ctrl+nope+z"})["error"]["code"] == "INVALID_PARAMS"
    assert key_input.press({"keys": "180"})["error"]["code"] == "INVALID_PARAMS"


def test_key_press_dispatches_taps_and_text(monkeypatch: Any) -> None:
    taps: list[tuple[str, int]] = []
    typed: list[tuple[str, int]] = []
    monkeypatch.setattr(key_input.shutil, "which", lambda name: "/usr/bin/xdotool")
    monkeypatch.setattr(key_input, "_display", lambda: ":1")
    monkeypatch.setattr(key_input, "_find_window", lambda binary, display: 42)
    monkeypatch.setattr(key_input, "_ensure_focus", lambda binary, display, window: None)
    monkeypatch.setattr(
        key_input, "_tap", lambda binary, display, key, delay: taps.append((key, delay))
    )
    monkeypatch.setattr(
        key_input,
        "_type_text",
        lambda binary, display, text, delay: typed.append((text, delay)),
    )

    outcome = key_input.press({"keys": ["BackSpace", "1"], "text": "80", "delay_ms": 30})

    assert outcome["success"] is True
    assert outcome["result"]["window"] == 42
    assert taps == [("BackSpace", 30), ("1", 30)]
    assert typed == [("80", 30)]


def test_key_press_without_xdotool_is_unavailable(monkeypatch: Any) -> None:
    monkeypatch.setattr(key_input.shutil, "which", lambda name: None)

    outcome = key_input.press({"key": "Escape"})

    assert outcome["success"] is False
    assert outcome["error"]["code"] == "TOOL_UNAVAILABLE"


class _StubKeyInput:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def press(self, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(dict(args))
        return {"success": True, "result": {"via": "xdotool"}}


def test_fgui_facade_key_action_stays_host_side(monkeypatch: Any) -> None:
    facade = _fgui_facade()
    assert "key" in facade.parameters["properties"]["action"]["enum"]
    assert {"key", "keys", "delay_ms"} <= set(facade.parameters["properties"])
    stub = _StubKeyInput()
    monkeypatch.setattr(merged_tools, "_key_input", lambda: stub)
    rm = _RM()
    handler = merged_tools.make_handler(facade, rm, _finish)

    result = asyncio.run(handler(action="key", keys=["BackSpace", "1"], delay_ms=30))

    assert stub.calls == [{"keys": ["BackSpace", "1"], "delay_ms": 30}]
    assert rm.calls == []
    envelope = getattr(result, "structured_content", result)
    assert envelope["success"] is True
    assert envelope["action"] == "key"
    assert envelope["target_tool"] == "fgui_act"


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
