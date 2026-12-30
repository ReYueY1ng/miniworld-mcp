"""fgui session probe and fgui_shot inline defaults / failure paths."""

from __future__ import annotations

import asyncio
import base64
import hashlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import harness
import pytest
from fastmcp.tools import ToolResult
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


def _install_fake_ui(client: SimpleNamespace) -> None:
    client.lua.execute(
        r"""
        local function make_node(uid, name, text, visible, children)
            local node = {
                uid = uid, name = name, text = text, visible = visible,
                children = children or {},
            }
            for _, child in ipairs(node.children) do child.parent = node end
            function node:getUid() return self.uid end
            function node:getName() return self.name end
            function node:getId() return self.name end
            function node:getText() return self.text end
            function node:isVisible() return self.visible ~= false end
            function node:isTouchable() return true end
            function node:getSize() return { x = 800, y = 600, width = 800, height = 600 } end
            function node:getPosition() return { x = 0, y = 0 } end
            function node:getParent() return self.parent end
            function node:numChildren() return #self.children end
            function node:getChildAt(index)
                return self.children[index + 1]
            end
            function node:getChildIndex(child)
                for i, c in ipairs(self.children) do
                    if c == child then return i - 1 end
                end
                return 0
            end
            return node
        end
        local button = make_node("btn1", "startBtn", "Start", true)
        local label = make_node("lbl1", "title", "Hello", true)
        FGUI_ROOT = make_node("root1", "root", "", true, { button, label })
        GRoot = { getInstance = function() return FGUI_ROOT end }
        FGUI_NODES = { btn1 = button, lbl1 = label }
        """
    )


def _numeric_count(value: Any) -> int:
    count = 0
    for key in value.keys() if hasattr(value, "keys") else []:
        if isinstance(key, int):
            count += 1
    return count


def test_fgui_probe_and_wait_return_stale_ref_and_clear_gone(client: SimpleNamespace) -> None:
    _install_fake_ui(client)

    matched = _dispatch(
        client,
        "fgui_probe",
        {"target": "btn1", "condition": "text", "text": "Sta"},
    )
    assert matched.success is True, matched.result
    assert matched.result.ok is True
    assert matched.result.value == "Start"

    stale_probe = _dispatch(client, "fgui_probe", {"target": "nope", "condition": "visible"})
    assert stale_probe.success is False
    assert stale_probe.error.code == "STALE_REF"
    assert "fgui action=snapshot" in stale_probe.error.message

    stale_wait = _dispatch(
        client, "fgui_wait", {"target": "nope", "condition": "visible", "timeout_ms": 0}
    )
    assert stale_wait.success is False
    assert stale_wait.error.code == "STALE_REF"

    gone_wait = _dispatch(
        client, "fgui_wait", {"target": "btn1", "condition": "gone", "timeout_ms": 0}
    )
    assert gone_wait.success is True
    assert gone_wait.result.ok is False
    assert gone_wait.result.value is False
    assert gone_wait.result.exists is True
    assert gone_wait.result.timed_out is True


def test_fgui_snapshot_diff_marks_scope_changes_instead_of_fake_deltas(
    client: SimpleNamespace,
) -> None:
    _install_fake_ui(client)

    baseline = _dispatch(client, "fgui_snapshot", {"max_nodes": 10, "max_depth": 4})
    assert baseline.success is True
    diff = _dispatch(client, "fgui_snapshot", {"max_nodes": 1, "max_depth": 4, "mode": "diff"})
    assert diff.success is True
    assert diff.result.diff.scope_changed is True
    assert diff.result.diff.comparable is False
    assert _numeric_count(diff.result.diff.added) == 0
    assert _numeric_count(diff.result.diff.removed) == 0
    assert _numeric_count(diff.result.diff.changed) == 0

    same_scope = _dispatch(
        client, "fgui_snapshot", {"max_nodes": 1, "max_depth": 4, "mode": "diff"}
    )
    assert same_scope.result.diff.comparable is True
    client.lua.execute("FGUI_NODES.btn1.text = 'Stop'")
    changed = _dispatch(client, "fgui_snapshot", {"max_nodes": 1, "max_depth": 4, "mode": "diff"})
    assert changed.result.diff.comparable is True
    assert _numeric_count(changed.result.diff.changed) >= 1


def test_fgui_screen_lists_managed_screens_and_checks_existence(
    client: SimpleNamespace,
) -> None:
    _install_fake_ui(client)
    client.lua.execute(
        r"""
        local hud = { uiCfg = { uiName = "hud" }, uiRoot = FGUI_NODES.btn1 }
        local uiOpenList = { HudPanel = hud }
        local fguiMgr = { uiOpenList = uiOpenList }
        local manager = {}
        function manager:GetFGUIMgr() return fguiMgr end
        function manager:GetUIIsOpen(name)
            return name == "HudPanel" and uiOpenList[name] ~= nil
        end
        function manager:GetUIIsShown(name)
            local entry = uiOpenList[name]
            return entry ~= nil and entry.uiRoot:isVisible()
        end
        function manager:CloseUI(name)
            uiOpenList[name] = nil
        end
        function manager:ShowUI(name)
            if uiOpenList[name] then uiOpenList[name].uiRoot.visible = true end
        end
        function manager:HideUI(name)
            if uiOpenList[name] then uiOpenList[name].uiRoot.visible = false end
        end
        FAKE_ENGINE.instances["MiniUIManager"] = manager
        """
    )

    listed = _dispatch(client, "fgui_screen", {"op": "list"})
    assert listed.success is True, listed.result
    screens = [listed.result["screens"][i] for i in range(1, len(listed.result["screens"]) + 1)]
    assert any(entry.name == "hud" for entry in screens)
    assert len(listed.result["strata"]) >= 1

    missing = _dispatch(client, "fgui_screen", {"op": "close", "name": "no-such-screen"})
    assert missing.success is False
    assert missing.error.code == "NOT_FOUND"

    hidden = _dispatch(client, "fgui_screen", {"op": "hide", "name": "hud"})
    assert hidden.success is True, hidden.result
    assert hidden.result.visible is False
    shown = _dispatch(client, "fgui_screen", {"op": "show", "name": "hud"})
    assert shown.success is True, shown.result
    assert shown.result.visible is True

    closed = _dispatch(client, "fgui_screen", {"op": "close", "name": "hud"})
    assert closed.success is True, closed.result
    assert closed.result.closed is True
    after = _dispatch(client, "fgui_screen", {"op": "list"})
    assert len(after.result["screens"]) == 0


def test_fgui_shot_inline_false_exposes_stdio_root_and_host_note(
    client: SimpleNamespace,
) -> None:
    client.lua.execute('LuaInterface = { getStdioRoot = function() return "/game/" end }')
    result = _dispatch(client, "fgui_shot", {"scope": "ui", "inline": False})
    assert result.success is True, result.result
    assert result.result.stdio_root == "/game/"
    assert str(result.result.relative).startswith("data/http/")
    assert result.result.host_access is False
    assert "inline=true" in result.result.path_note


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
    assert "op must be list|open|close|show|hide" in bad_screen.error.message


def test_fgui_wait_invalid_condition_is_an_error(client: SimpleNamespace) -> None:
    client.lua.execute(
        "local root = {} "
        "function root:getUid() return '1' end "
        "function root:numChildren() return 0 end "
        "GRoot = { getInstance = function() return root end }"
    )
    result = _dispatch(client, "fgui_wait", {"target": {"ref": "1"}, "condition": "bogus"})

    assert result.success is False
    assert result.error.code == "INVALID_PARAMS"
    assert "condition must be" in result.error.message


def test_fgui_snapshot_size_reads_width_and_height(client: SimpleNamespace) -> None:
    client.lua.execute(
        "local root = {} "
        "function root:getUid() return 'r1' end "
        "function root:getName() return '' end "
        "function root:getText() return '' end "
        "function root:getSize() return { width = 1505.5, height = 848.25 } end "
        "function root:numChildren() return 0 end "
        "function root:isVisible() return true end "
        "function root:isTouchable() return true end "
        "GRoot = { getInstance = function() return root end }"
    )
    result = _dispatch(client, "fgui_snapshot", {"max_depth": 1})

    assert result.success is True, result.result
    assert result.result.size.w == 1505.5
    assert result.result.size.h == 848.25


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

        result = asyncio.run(handler(action="key", keys=["BackSpace", "1"], text="80", via=via))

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


def _png_result(**extra: Any) -> dict[str, Any]:
    result = {
        "path": "C:/" + PRIMARY_REL,
        "fallback_path": "C:/" + FALLBACK_REL,
        "pending": True,
        "image_mime": "image/png",
        "image_base64": base64.b64encode(PNG).decode("ascii"),
    }
    result.update(extra)
    return {"success": True, "result": result}


def _with_inline(outcome: dict[str, Any] | None = None) -> tuple[Any, dict[str, Any]]:
    seen: dict[str, Any] = {}

    async def handler(**kwargs: Any) -> dict[str, Any]:
        seen.update(kwargs)
        return outcome if outcome is not None else _png_result()

    return plugin_mod._with_inline(handler, selector="action", only="shot"), seen


def _shot(outcome: dict[str, Any] | None = None, **kwargs: Any) -> Any:
    wrapper, _ = _with_inline(outcome)
    return asyncio.run(wrapper(action="shot", **kwargs))


def test_shot_inlines_the_png_returned_by_lua() -> None:
    result = _shot()

    assert isinstance(result, ToolResult)
    blocks = result.content
    assert isinstance(blocks[0], TextContent)
    image = blocks[1]
    assert isinstance(image, ImageContent)
    assert image.mimeType == "image/png"
    assert base64.b64decode(image.data) == PNG
    assert result.structured_content is not None
    summary = result.structured_content["result"]
    assert summary["bytes"] == len(PNG)
    assert summary["pending"] is False
    assert summary["sha256"] == hashlib.sha256(PNG).hexdigest()
    assert "image_base64" not in summary
    assert base64.b64encode(PNG).decode("ascii") not in blocks[0].text


def test_shot_accepts_nested_image_object() -> None:
    outcome = {
        "success": True,
        "result": {
            "image": {"data": base64.b64encode(PNG).decode("ascii"), "mime_type": "image/png"}
        },
    }

    result = _shot(outcome)

    assert isinstance(result, ToolResult)
    assert isinstance(result.content[1], ImageContent)
    assert base64.b64decode(result.content[1].data) == PNG


def test_shot_inline_false_is_forwarded_to_lua() -> None:
    wrapper, seen = _with_inline({"success": True, "result": {"path": "C:/x.png", "pending": True}})

    outcome = asyncio.run(wrapper(action="shot", inline=False))

    assert seen["inline"] is False
    assert isinstance(outcome, dict)
    assert outcome["result"]["pending"] is True
    assert "inline_error" not in outcome["result"]


def test_shot_missing_or_invalid_lua_image_reports_inline_error() -> None:
    cases = [
        ({"success": True, "result": {"pending": True}}, "did not return image data"),
        (
            {"success": True, "result": {"pending": True, "inline_error": "capture timed out"}},
            "capture timed out",
        ),
        (_png_result(image_base64="not base64!!!"), "invalid base64"),
        (_png_result(image_base64=base64.b64encode(b"not a png").decode()), "complete PNG"),
    ]
    for outcome, expected in cases:
        result = _shot(outcome)
        assert isinstance(result, dict)
        assert expected in result["result"]["inline_error"]
        assert "image_base64" not in result["result"]


def _install_shot_runtime(lua: Any, tmp_path: Path, png: bytes | None) -> None:
    lua.globals().TEST_ROOT = str(tmp_path)

    def write_capture(path: str) -> None:
        if png is None:
            return
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(png)

    def delete_capture(path: str) -> None:
        Path(path).unlink(missing_ok=True)

    lua.globals().TEST_WRITE = write_capture
    lua.globals().TEST_DELETE = delete_capture
    lua.execute(
        """
        local root = TEST_ROOT .. "/"
        LuaInterface = { getStdioRoot = function() return root end }
        GFUNC_READ_USED = false
        DELETED = {}
        gFunc_readBinaryFile = function(relative, length)
            GFUNC_READ_USED = true
            return "12345678"
        end
        gFunc_readTxtFile = function(relative)
            GFUNC_READ_USED = true
            return "1234"
        end
        gFunc_isStdioFileExist = function(relative)
            local f = io.open(root .. relative, "rb")
            if f == nil then return false end
            f:close()
            return true
        end
        gFunc_deleteStdioFile = function(relative)
            table.insert(DELETED, "relative:" .. relative)
            TEST_DELETE(root .. relative)
            return true
        end
        gFunc_deleteFileByFullPath = function(full)
            table.insert(DELETED, "full:" .. full)
            TEST_DELETE(full)
            return true
        end
        PENDING = {}
        threadpool = {
            delayed = {},
            running = nil,
            work = function(self, fn)
                local co = coroutine.create(fn)
                table.insert(PENDING, co)
                local previous = self.running
                self.running = co
                local ok, err = coroutine.resume(co)
                self.running = previous
                if not ok then error(err) end
                return true
            end,
            wait = function(self, seconds)
                if type(self) ~= "table" or type(seconds) ~= "number" then
                    error("threadpool:wait must be called as a method with seconds")
                end
                if self.running == nil then
                    return "NOT_IN_THREAD"
                end
                coroutine.yield()
                return true
            end,
            delay = function(self, seconds, fn)
                table.insert(self.delayed, fn)
            end,
        }
        Snapshot = {
            doSnapshotWithCompress = function(self, relative)
                TEST_WRITE(root .. relative)
            end,
        }
        function TEST_PUMP()
            local delayed = threadpool.delayed
            threadpool.delayed = {}
            for _, fn in ipairs(delayed) do fn() end
            local co = table.remove(PENDING, 1)
            if co ~= nil then
                threadpool.running = co
                local ok, err = coroutine.resume(co)
                threadpool.running = nil
                if not ok then error(err) end
                if coroutine.status(co) ~= "dead" then
                    table.insert(PENDING, co)
                end
            end
        end
        """,
    )


def _run_deferred(client: SimpleNamespace, marker: Any, max_pumps: int = 160) -> Any:
    replies: list[Any] = []
    marker["__deferred"](lambda reply: replies.append(reply))
    for _ in range(max_pumps):
        if replies:
            break
        client.lua.execute("TEST_PUMP()")
    assert replies, "deferred fgui_shot never replied"
    return replies[0]


def test_lua_fgui_shot_returns_png_base64_in_deferred_reply(
    client: SimpleNamespace, tmp_path: Path
) -> None:
    png = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) + b"IEND\xaeB`\x82"
    _install_shot_runtime(client.lua, tmp_path, png)

    marker = _dispatch(client, "fgui_shot", {"scope": "ui"})
    assert marker["__deferred"] is not None
    reply = _run_deferred(client, marker)

    assert reply["success"] is True
    result = reply["result"]
    assert result["pending"] is False
    assert result["bytes"] == len(png)
    assert result["image_mime"] == "image/png"
    assert result["cleaned"] is True
    assert not Path(result["path"]).exists()
    assert client.lua.eval("GFUNC_READ_USED") is False
    assert result["relative"].startswith("data/http/") and not result["relative"].startswith("/")
    deleted = client.lua.eval('table.concat(DELETED, "|")').split("|")
    assert f"relative:{result['relative']}" in deleted
    assert base64.b64decode(result["image_base64"]) == png


def test_lua_fgui_shot_uses_native_crypto_codec_base64(
    client: SimpleNamespace, tmp_path: Path
) -> None:
    png = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) + b"IEND\xaeB`\x82"
    _install_shot_runtime(client.lua, tmp_path, png)

    def encode(data: Any) -> str:
        raw = data.encode("latin1") if isinstance(data, str) else bytes(data)
        return base64.b64encode(raw).decode("ascii")

    client.lua.globals().TEST_B64 = encode
    client.lua.execute(
        """
        NATIVE_B64_CALLS = 0
        NATIVE_B64_CHARS = nil
        Rainbow = {
            Crypto = {
                CryptoCodec = {
                    EncodeBase64 = function(self, data, chars)
                        NATIVE_B64_CALLS = NATIVE_B64_CALLS + 1
                        NATIVE_B64_CHARS = chars
                        return true, TEST_B64(data)
                    end,
                },
            },
        }
        """
    )

    marker = _dispatch(client, "fgui_shot", {"scope": "ui"})
    reply = _run_deferred(client, marker)

    result = reply["result"]
    assert client.lua.eval("NATIVE_B64_CALLS") == 1
    assert (
        client.lua.eval("NATIVE_B64_CHARS")
        == "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
    )
    assert base64.b64decode(result["image_base64"]) == png


def test_lua_fgui_shot_falls_back_when_native_codec_fails(
    client: SimpleNamespace, tmp_path: Path
) -> None:
    _install_shot_runtime(client.lua, tmp_path, PNG)
    client.lua.execute(
        """
        NATIVE_B64_CALLS = 0
        Rainbow = {
            Crypto = {
                CryptoCodec = {
                    EncodeBase64 = function(self, data, chars)
                        NATIVE_B64_CALLS = NATIVE_B64_CALLS + 1
                        return false, "codec failed"
                    end,
                },
            },
        }
        """
    )

    marker = _dispatch(client, "fgui_shot", {"scope": "ui"})
    reply = _run_deferred(client, marker)

    assert client.lua.eval("NATIVE_B64_CALLS") == 1
    assert base64.b64decode(reply["result"]["image_base64"]) == PNG


def test_lua_fgui_shot_inline_false_keeps_path_envelope(
    client: SimpleNamespace, tmp_path: Path
) -> None:
    _install_shot_runtime(client.lua, tmp_path, PNG)

    result = _dispatch(client, "fgui_shot", {"scope": "ui", "inline": False})
    for _ in range(3):
        client.lua.execute("TEST_PUMP()")

    assert result["success"] is True
    assert result["result"]["pending"] is True
    assert result["result"]["image_base64"] is None
    assert result["result"]["path"] is not None
    assert Path(result["result"]["path"]).exists()


def test_lua_fgui_shot_timeout_reports_inline_error(
    client: SimpleNamespace, tmp_path: Path
) -> None:
    _install_shot_runtime(client.lua, tmp_path, None)

    marker = _dispatch(client, "fgui_shot", {"scope": "ui"})
    reply = _run_deferred(client, marker)

    assert reply["success"] is True
    assert reply["result"]["pending"] is True
    assert "capture timed out" in reply["result"]["inline_error"]
    assert reply["result"]["image_base64"] is None


def test_lua_fgui_shot_timeout_keeps_the_partial_file(
    client: SimpleNamespace, tmp_path: Path
) -> None:
    _install_shot_runtime(client.lua, tmp_path, PNG[:8])

    marker = _dispatch(client, "fgui_shot", {"scope": "ui"})
    reply = _run_deferred(client, marker)

    result = reply["result"]
    assert "capture timed out" in result["inline_error"]
    assert result["cleaned"] is None
    assert Path(result["path"]).exists()


def test_registry_sends_the_deferred_shot_response_with_its_tag(
    client: SimpleNamespace, tmp_path: Path
) -> None:
    _install_shot_runtime(client.lua, tmp_path, PNG)
    client.lua.globals().MW_UNDER_TEST = client.mw
    client.lua.execute(
        """
        SENT = {}
        local handlers = {}
        MWRCClient = {
            eventMgr = {
                addEvent = function(self, event, fn)
                    handlers[event] = fn
                    return { event = event }
                end,
                removeEvent = function() end,
            },
            sendRemoteEvent = function(self, event, result)
                table.insert(SENT, {
                    event = event,
                    tag = result.tag,
                    success = result.success,
                    image = result.result and result.result.image_base64,
                })
            end,
        }
        MWRCWebSocket = { sendPrintWithTag = function() end }
        threadpool.env = { dumptable = tostring }
        MW_UNDER_TEST:OnEnable()
        REQUEST_HANDLER = handlers["miniworld_mcp_request"]
        REQUEST_HANDLER({ tag = "tag-1", mcp_type = "fgui_shot", data = { scope = "ui" } })
        """
    )
    assert client.lua.eval("#SENT") == 0

    for _ in range(10):
        client.lua.execute("TEST_PUMP()")
        if client.lua.eval("#SENT") > 0:
            break

    assert client.lua.eval("#SENT") == 1
    assert client.lua.eval("SENT[1].event") == "miniworld_mcp_response"
    assert client.lua.eval("SENT[1].tag") == "tag-1"
    assert client.lua.eval("SENT[1].success") is True
    assert base64.b64decode(client.lua.eval("SENT[1].image")) == PNG


def test_lua_fgui_shot_chunks_large_images_before_the_response(
    client: SimpleNamespace, tmp_path: Path
) -> None:
    large_png = b"\x89PNG\r\n\x1a\n" + b"x" * 250_000 + b"IEND\xaeB`\x82"
    _install_shot_runtime(client.lua, tmp_path, large_png)
    client.lua.execute(
        """
        CHUNKS = {}
        MWRCClient = {
            sendRemoteEvent = function(self, event, data)
                table.insert(CHUNKS, {
                    event = event,
                    tag = data.tag,
                    index = data.index,
                    total = data.total,
                    data = data.data,
                })
                return true
            end,
        }
        """
    )
    marker = _dispatch(client, "fgui_shot", {"scope": "ui"})
    replies: list[Any] = []
    marker["__deferred"](lambda reply: replies.append(reply), "tag-big")
    for _ in range(10):
        if replies:
            break
        client.lua.execute("TEST_PUMP()")

    assert len(replies) == 1
    result = replies[0]["result"]
    assert result["image_chunks"] == 2
    assert result["image_base64"] is None
    assert result["cleaned"] is True
    assert not Path(result["path"]).exists()
    assert client.lua.eval("#CHUNKS") == 2
    combined = "".join(client.lua.eval(f"CHUNKS[{index}].data") for index in (1, 2))
    assert base64.b64decode(combined) == large_png
    assert client.lua.eval("CHUNKS[1].event") == "miniworld_mcp_image_chunk"
    assert client.lua.eval("CHUNKS[1].tag") == "tag-big"


def test_request_manager_reassembles_image_chunks(app_context: Any) -> None:
    import request_manager

    app_context.active_client = object()
    rm = request_manager.RequestManager()
    rm.init()

    async def fake_send(event: str, payload: dict) -> None:
        tag = payload["tag"]
        rm._on_image_chunk({"tag": tag, "index": 1, "total": 2, "data": "QUFB"})
        rm._on_image_chunk({"tag": tag, "index": 2, "total": 2, "data": "QkJC"})
        rm._on_response(
            {
                "tag": tag,
                "success": True,
                "result": {"pending": False, "image_chunks": 2, "bytes": 6},
            }
        )

    rm._send_on_host_loop = fake_send  # type: ignore[method-assign]
    reply = asyncio.run(rm.send_event("fgui_shot", {}))

    assert reply["success"] is True
    assert reply["result"]["image_base64"] == "QUFBQkJC"
    assert "image_chunks" not in reply["result"]


def test_request_manager_reports_incomplete_image_chunks(app_context: Any) -> None:
    import request_manager

    app_context.active_client = object()
    rm = request_manager.RequestManager()
    rm.init()

    async def fake_send(event: str, payload: dict) -> None:
        tag = payload["tag"]
        rm._on_image_chunk({"tag": tag, "index": 1, "total": 2, "data": "QUFB"})
        rm._on_response(
            {"tag": tag, "success": True, "result": {"pending": False, "image_chunks": 2}}
        )

    rm._send_on_host_loop = fake_send  # type: ignore[method-assign]
    reply = asyncio.run(rm.send_event("fgui_shot", {}))

    assert reply["success"] is True
    assert "image transfer incomplete" in reply["result"]["inline_error"]
    assert "image_base64" not in reply["result"]


def test_fgui_find_empty_matches_is_marked_as_array(client: SimpleNamespace) -> None:
    _install_fake_ui(client)

    result = _dispatch(client, "fgui_find", {"name": "no-such-node"})

    assert result.success is True, result.result
    assert result.result.matches["__mcp_empty_array"] is True
    assert result.result.count == 0
