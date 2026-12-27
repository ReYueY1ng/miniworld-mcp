"""Host file bridge, file-aware code tools and asset bundle round-trips."""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client, FastMCP

import handler_factory
import host_tools
import merged_tools
import tool_defs
from handler_factory import _finish, native_schema


class _RM:
    def __init__(self, replies: list[dict[str, Any]] | None = None) -> None:
        self.replies = list(replies or [{"success": True, "result": {"ok": True}}])
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def send_event(
        self,
        event: str,
        data: dict[str, Any] | None = None,
        timeout: float = 30.0,  # noqa: ASYNC109 - mirrors RequestManager
        **_: Any,
    ) -> dict[str, Any]:
        self.calls.append((event, dict(data or {})))
        return self.replies.pop(0) if self.replies else {"success": True, "result": {}}


class _GameRM:
    def __init__(self, replies: dict[str, Any]) -> None:
        self.replies = replies
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def send_event(
        self,
        event: str,
        data: dict[str, Any] | None = None,
        timeout: float = 30.0,  # noqa: ASYNC109 - mirrors RequestManager
        **_: Any,
    ) -> dict[str, Any]:
        payload = dict(data or {})
        self.calls.append((event, payload))
        reply = self.replies.get(event)
        if callable(reply):
            reply = reply(payload)
        if reply is None:
            return {"success": True, "result": {}}
        return reply


def _facades() -> tuple[Any, ...]:
    facades, _ = merged_tools.build_facades(
        tool_defs.TOOL_DEFS,
        tool_defs.BRIDGED_TOOL_DEFS,
        native_schema,
        tool_defs._UNSET,
        tool_defs.ScriptSourceType,
    )
    return facades


def _facade(name: str) -> Any:
    return next(facade for facade in _facades() if facade.name == name)


def _call_facade(name: str, rm: Any, **arguments: Any) -> Any:
    handler = merged_tools.make_handler(_facade(name), rm, _finish)
    return asyncio.run(handler(**arguments))


def _envelope(result: Any) -> dict[str, Any]:
    return result if isinstance(result, dict) else result.structured_content


def _host_mcp(rm: Any) -> FastMCP:
    mcp = FastMCP("host-tools-test")
    for tool in host_tools.HOST_TOOLS:
        mcp.add_tool(host_tools.make_function_tool(tool, rm, handler_factory._finish))
    return mcp


async def _call_host(rm: Any, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    async with Client(_host_mcp(rm)) as client:
        call = await client.call_tool(tool, arguments, raise_on_error=False)
    data = call.structured_content
    if not isinstance(data, dict):
        data = call.data
    assert isinstance(data, dict), call
    return data


async def test_workspace_file_write_read_stat_list_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MINIWORLD_MCP_FILE_ROOTS", str(tmp_path))
    rm = _GameRM({})
    content = "hello 世界\n"
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()

    written = await _call_host(
        rm,
        "workspace_file",
        {"action": "write", "path": "notes/hello.txt", "content": content, "confirm": True},
    )
    assert written["success"] is True, written
    assert written["result"]["created"] is True
    assert written["result"]["bytes"] == len(content.encode("utf-8"))
    assert written["result"]["sha256"] == digest
    assert (tmp_path / "notes" / "hello.txt").read_text(encoding="utf-8") == content

    read = await _call_host(rm, "workspace_file", {"action": "read", "path": "notes/hello.txt"})
    assert read["success"] is True, read
    assert read["result"]["content"] == content
    assert read["result"]["sha256"] == digest

    stat = await _call_host(rm, "workspace_file", {"action": "stat", "path": "notes/hello.txt"})
    assert stat["result"]["exists"] is True
    assert stat["result"]["type"] == "file"
    assert stat["result"]["sha256"] == digest

    listed = await _call_host(rm, "workspace_file", {"action": "list", "path": "notes"})
    assert listed["success"] is True, listed
    assert listed["result"]["total"] == 1
    assert listed["result"]["entries"][0]["name"] == "hello.txt"
    assert rm.calls == []


async def test_workspace_file_requires_confirm_and_rejects_escape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    (root / "escape-link").symlink_to(outside)
    monkeypatch.setenv("MINIWORLD_MCP_FILE_ROOTS", str(root))
    rm = _GameRM({})

    unconfirmed = await _call_host(
        rm, "workspace_file", {"action": "write", "path": "new.txt", "content": "x"}
    )
    assert unconfirmed["success"] is False
    assert unconfirmed["error"]["code"] == "CONFIRM_REQUIRED"
    assert not (root / "new.txt").exists()

    for path in (str(outside), "../outside.txt", "escape-link"):
        refused = await _call_host(rm, "workspace_file", {"action": "read", "path": path})
        assert refused["success"] is False
        assert refused["error"]["code"] == "INVALID_PARAMS"

    escaped_write = await _call_host(
        rm,
        "workspace_file",
        {"action": "write", "path": "../outside.txt", "content": "overwrite", "confirm": True},
    )
    assert escaped_write["error"]["code"] == "INVALID_PARAMS"
    assert outside.read_text(encoding="utf-8") == "secret"


async def test_workspace_file_enforces_file_max_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MINIWORLD_MCP_FILE_ROOTS", str(tmp_path))
    monkeypatch.setenv("MINIWORLD_MCP_FILE_MAX_BYTES", "8")
    rm = _GameRM({})

    refused = await _call_host(
        rm,
        "workspace_file",
        {"action": "write", "path": "big.txt", "content": "123456789", "confirm": True},
    )
    assert refused["error"]["code"] == "INVALID_PARAMS"
    assert not (tmp_path / "big.txt").exists()

    allowed = await _call_host(
        rm,
        "workspace_file",
        {"action": "write", "path": "ok.txt", "content": "12345678", "confirm": True},
    )
    assert allowed["success"] is True

    (tmp_path / "disk-big.txt").write_text("123456789", encoding="utf-8")
    read_refused = await _call_host(
        rm, "workspace_file", {"action": "read", "path": "disk-big.txt"}
    )
    assert read_refused["error"]["code"] == "INVALID_PARAMS"


def test_component_code_save_reads_file_and_forwards_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MINIWORLD_MCP_FILE_ROOTS", str(tmp_path))
    code = "function hello()\n  return 1\nend\n"
    source = tmp_path / "hello.lua"
    source.write_text(code, encoding="utf-8")
    rm = _RM([{"success": True, "result": {"saved": True, "component_id": "c1"}}])

    result = _call_facade(
        "component_code",
        rm,
        action="save",
        component_id="c1",
        file=str(source),
    )
    envelope = _envelope(result)
    assert envelope["success"] is True, envelope
    assert rm.calls == [
        ("save_component_code", {"component_id": "c1", "content": code, "check": True})
    ]
    body = envelope["result"]
    assert body["source_file"] == str(source.resolve())
    assert body["content_bytes"] == len(code.encode("utf-8"))
    assert body["content_sha256"] == hashlib.sha256(code.encode("utf-8")).hexdigest()

    both = _call_facade(
        "component_code",
        _RM(),
        action="save",
        component_id="c1",
        content="return 1",
        file=str(source),
    )
    assert _envelope(both)["error"]["code"] == "INVALID_PARAMS"

    neither = _call_facade("component_code", _RM(), action="save", component_id="c1")
    assert _envelope(neither)["error"]["message"] == "content or file required"


def test_component_code_get_writes_output_file_only_with_confirm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MINIWORLD_MCP_FILE_ROOTS", str(tmp_path))
    code = "return 42\n"
    target = tmp_path / "out" / "exported.lua"
    rm = _RM([{"success": True, "result": code}])

    refused = _call_facade(
        "component_code",
        rm,
        action="get",
        component_id="c1",
        output_file=str(target),
    )
    assert _envelope(refused)["error"]["code"] == "CONFIRM_REQUIRED"
    assert rm.calls == []

    result = _call_facade(
        "component_code",
        rm,
        action="get",
        component_id="c1",
        output_file=str(target),
        confirm=True,
    )
    envelope = _envelope(result)
    assert envelope["success"] is True, envelope
    assert rm.calls == [("get_component_code", {"component_id": "c1"})]
    assert target.read_text(encoding="utf-8") == code
    body = envelope["result"]
    assert body["component_id"] == "c1"
    assert body["output_file"] == str(target.resolve())
    assert body["bytes"] == len(code.encode("utf-8"))
    assert body["sha256"] == hashlib.sha256(code.encode("utf-8")).hexdigest()


def test_exec_lua_file_replaces_code_and_rejects_mixed_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MINIWORLD_MCP_FILE_ROOTS", str(tmp_path))
    code = "return 7\n"
    source = tmp_path / "chunk.lua"
    source.write_text(code, encoding="utf-8")

    rm = _RM([{"success": True, "result": {"value": 7}}])
    result = _call_facade("exec_lua", rm, mode="ugc", file=str(source))
    envelope = _envelope(result)
    assert envelope["success"] is True, envelope
    assert rm.calls == [
        (
            "exec_ugc_code",
            {
                "code": code,
                "name": "agent_lua",
                "script_source_type": 3,
            },
        )
    ]
    assert envelope["result"]["source_file"] == str(source.resolve())

    mixed = _call_facade("exec_lua", _RM(), mode="ugc", code="return 1", file=str(source))
    assert _envelope(mixed)["error"]["code"] == "INVALID_PARAMS"

    missing = _call_facade("exec_lua", _RM(), mode="ugc")
    assert _envelope(missing)["error"]["message"] == "code or file required"

    outside = _call_facade("exec_lua", _RM(), mode="ugc", file="/etc/passwd")
    assert _envelope(outside)["error"]["code"] == "INVALID_PARAMS"


async def test_asset_io_prefab_export_and_import_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MINIWORLD_MCP_FILE_ROOTS", str(tmp_path))
    tree = {"uuid": "p1", "name": "MyPrefab", "root": {"name": "Root"}, "nodecount": 2}
    rm = _GameRM(
        {
            "get_prefab_tree": {"success": True, "result": {"uuid": "p1", "tree": tree}},
            "list_prefabs": {
                "success": True,
                "result": {"prefabs": [{"uuid": "p1", "name": "MyPrefab"}]},
            },
            "import_prefab_tree": {
                "success": True,
                "result": {"prefab": {"uuid": "p2", "name": "MyPrefab"}, "saved": True},
            },
        }
    )
    bundle_path = tmp_path / "prefab-bundle.json"

    exported = await _call_host(
        rm,
        "asset_io",
        {
            "action": "export",
            "kind": "prefab",
            "uuid": "p1",
            "file": str(bundle_path),
            "confirm": True,
        },
    )
    assert exported["success"] is True, exported
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    assert bundle["format"] == host_tools.ASSET_FORMAT
    assert bundle["version"] == 1
    assert bundle["kind"] == "prefab"
    assert bundle["name"] == "MyPrefab"
    assert bundle["data"]["tree"]["root"]["name"] == "Root"
    assert exported["result"]["sha256"] == hashlib.sha256(bundle_path.read_bytes()).hexdigest()

    import_rm = _GameRM(
        {
            "import_prefab_tree": {
                "success": True,
                "result": {"prefab": {"uuid": "p2", "name": "MyPrefab"}, "saved": True},
            }
        }
    )
    imported = await _call_host(
        import_rm,
        "asset_io",
        {"action": "import", "kind": "prefab", "file": str(bundle_path), "confirm": True},
    )
    assert imported["success"] is True, imported
    assert imported["result"]["created"] is True
    assert imported["result"]["result"]["prefab"]["uuid"] == "p2"
    event, payload = import_rm.calls[0]
    assert event == "import_prefab_tree"
    assert payload["tree"] == tree
    assert payload["name"] == "MyPrefab"


async def test_asset_io_requires_confirm_and_rejects_kind_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MINIWORLD_MCP_FILE_ROOTS", str(tmp_path))
    bundle_path = tmp_path / "bundle.json"
    bundle_path.write_text(
        json.dumps(
            {
                "format": host_tools.ASSET_FORMAT,
                "version": 1,
                "kind": "prefab",
                "name": "X",
                "data": {"tree": {"root": {}}},
            }
        ),
        encoding="utf-8",
    )
    rm = _GameRM({})

    unconfirmed_export = await _call_host(
        rm,
        "asset_io",
        {"action": "export", "kind": "prefab", "uuid": "p1", "file": str(tmp_path / "out.json")},
    )
    assert unconfirmed_export["error"]["code"] == "CONFIRM_REQUIRED"

    unconfirmed_import = await _call_host(
        rm, "asset_io", {"action": "import", "kind": "prefab", "file": str(bundle_path)}
    )
    assert unconfirmed_import["error"]["code"] == "CONFIRM_REQUIRED"

    mismatch = await _call_host(
        rm,
        "asset_io",
        {"action": "import", "kind": "ai_tree", "file": str(bundle_path), "confirm": True},
    )
    assert mismatch["error"]["code"] == "INVALID_PARAMS"
    assert rm.calls == []


async def test_asset_io_ui_project_export_import_and_failure_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MINIWORLD_MCP_FILE_ROOTS", str(tmp_path))
    ui_tree = {
        "uiid": "u1",
        "name": "MyUI",
        "root": {
            "id": "r1",
            "name": "Root",
            "uiType": 1,
            "children": [{"id": "n1", "name": "Btn", "uiType": 2, "children": []}],
        },
    }
    node_attrs = {
        "r1": {"uiType": 1, "uiTypeName": "panel", "name": "Root", "attrs": {"width": 200}},
        "n1": {
            "uiType": 2,
            "uiTypeName": "button",
            "name": "Btn",
            "attrs": {"x": 10, "y": 20, "text": "OK"},
        },
    }
    export_rm = _GameRM(
        {
            "get_ui_tree": {"success": True, "result": ui_tree},
            "get_ui_node": lambda payload: {
                "success": True,
                "result": node_attrs[payload["node_id"]],
            },
        }
    )
    bundle_path = tmp_path / "ui-bundle.json"
    exported = await _call_host(
        export_rm,
        "asset_io",
        {
            "action": "export",
            "kind": "ui_project",
            "uiid": "u1",
            "file": str(bundle_path),
            "confirm": True,
        },
    )
    assert exported["success"] is True, exported
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    root = bundle["data"]["root"]
    assert root["attrs"]["width"] == 200
    assert root["children"][0]["attrs"]["text"] == "OK"
    assert exported["result"]["nodecount"] == 2

    import_rm = _GameRM(
        {
            "create_ui_project": {"success": True, "result": {"ui_project": {"uiid": "u2"}}},
            "get_ui_tree": {
                "success": True,
                "result": {"root": {"id": "r2", "children": [{"id": "tpl1"}]}},
            },
            "set_ui_node_props": {"success": True, "result": {"applied": ["width"], "failed": []}},
            "add_ui_node": {"success": True, "result": {"created": True}},
            "remove_ui_node": {"success": True, "result": {"removed": True}},
            "save_ui_project": {"success": True, "result": {"saved": True}},
            "close_ui_project": {"success": True, "result": {"closed": True}},
        }
    )
    imported = await _call_host(
        import_rm,
        "asset_io",
        {"action": "import", "kind": "ui_project", "file": str(bundle_path), "confirm": True},
    )
    assert imported["success"] is True, imported
    assert imported["result"]["uiid"] == "u2"
    assert imported["result"]["saved"] is True
    events = [event for event, _ in import_rm.calls]
    assert events == [
        "create_ui_project",
        "get_ui_tree",
        "add_ui_node",
        "remove_ui_node",
        "set_ui_node_props",
        "save_ui_project",
        "close_ui_project",
    ]
    assert import_rm.calls[0][1]["template"] == "dialog_panel"
    add_payload = dict(import_rm.calls[2][1])
    assert add_payload["parent_id"] == "r2"
    assert add_payload["ui_type"] == "button"
    assert add_payload["attrs"]["text"] == "OK"
    remove_payload = dict(import_rm.calls[3][1])
    assert remove_payload == {"uiid": "u2", "node_id": "tpl1", "confirm": True}

    failing_rm = _GameRM(
        {
            "create_ui_project": {"success": True, "result": {"ui_project": {"uiid": "u3"}}},
            "get_ui_tree": {
                "success": True,
                "result": {"root": {"id": "r3", "children": [{"id": "tpl3"}]}},
            },
            "add_ui_node": {
                "success": False,
                "result": "VALIDATION_FAILED: bad node",
                "error": {"code": "VALIDATION_FAILED", "message": "bad node"},
            },
            "delete_resource": {"success": True, "result": {"deleted": True}},
        }
    )
    failed = await _call_host(
        failing_rm,
        "asset_io",
        {"action": "import", "kind": "ui_project", "file": str(bundle_path), "confirm": True},
    )
    assert failed["success"] is False
    assert failed["error"]["code"] == "VALIDATION_FAILED"
    cleanup = [payload for event, payload in failing_rm.calls if event == "delete_resource"]
    assert cleanup and cleanup[0]["uuid"] == "u3"
    assert cleanup[0]["asset_kind"] == "ui_project"
    assert cleanup[0]["confirm"] is True


async def test_asset_io_ai_tree_export_and_import_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MINIWORLD_MCP_FILE_ROOTS", str(tmp_path))
    table = {"rootnode": {"uuid": "r1"}, "Name": "MyAI", "topNodeDB": []}
    export_rm = _GameRM(
        {
            "export_ai_tree_table": {
                "success": True,
                "result": {"tree_uuid": "t1", "name": "MyAI", "libdir": "CustomAI", "table": table},
            }
        }
    )
    bundle_path = tmp_path / "ai-bundle.json"
    exported = await _call_host(
        export_rm,
        "asset_io",
        {
            "action": "export",
            "kind": "ai_tree",
            "tree_uuid": "t1",
            "file": str(bundle_path),
            "confirm": True,
        },
    )
    assert exported["success"] is True, exported
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    assert bundle["data"]["table"] == table

    import_rm = _GameRM(
        {
            "import_ai_tree_table": {
                "success": True,
                "result": {"tree_uuid": "t2", "name": "MyAI", "libdir": "CustomAI"},
            }
        }
    )
    imported = await _call_host(
        import_rm,
        "asset_io",
        {"action": "import", "kind": "ai_tree", "file": str(bundle_path), "confirm": True},
    )
    assert imported["success"] is True, imported
    assert imported["result"]["result"]["tree_uuid"] == "t2"
    event, payload = import_rm.calls[0]
    assert event == "import_ai_tree_table"
    assert payload["table"] == table
    assert payload["name"] == "MyAI"
