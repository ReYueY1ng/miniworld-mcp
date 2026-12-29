#!/usr/bin/env python3
"""Replay the trigger editing happy path against the offline fake runtime.

Prints one JSON document per step: the tool result plus the RESET_WORKSPACE
message the open editor page receives. Run from the repository root:

    python evidence/trigger-edit-2026-12-29/happy_path.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import test_trigger_edit as suite  # noqa: E402
from lupa import luajit21  # noqa: E402


def normalize(value):
    if isinstance(value, dict):
        if value.get("__mcp_empty_array"):
            return []
        if value and all(isinstance(key, int) for key in value):
            return [normalize(value[key]) for key in sorted(value)]
        return {str(key): normalize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [normalize(item) for item in value]
    return value


def main() -> int:
    lua = luajit21.LuaRuntime(unpack_returned_tuples=True)
    fake = lua.execute((ROOT / "tests" / "lua" / "fake_engine.lua").read_text(encoding="utf-8"))
    engine = fake.new()
    engine.install(lua.globals())
    fixture = lua.execute(suite.FIXTURE_LUA)
    fixture.install(engine)
    lua.execute(
        "package.loaded['cjson'] = { encode = function() return '{}' end,"
        " decode = function() return {} end }"
    )
    mw = lua.execute((ROOT / "client.lua").read_text(encoding="utf-8"), name="client.lua")

    fixture.set_editor(True)

    def call(tool: str, args: dict) -> dict:
        result = mw.dispatch(tool, suite._tbl(lua, args))
        assert result["success"] is True, result["result"]
        last = fixture.last_dispatch()
        return {
            "tool": tool,
            "args": args,
            "result": normalize(suite.to_py(result["result"])),
            "editor_dispatch": {
                "event": "resetWorkSpace",
                "param": normalize(suite.to_py(last["param"])),
            }
            if last
            else None,
        }

    created = call("create_trigger", {"name": "演示触发器"})
    trigger_id = created["result"]["trigger"]["id"]

    event = call(
        "add_trigger_block",
        {"trigger_id": trigger_id, "branch": "event", "message": "当游戏创建"},
    )
    action = call(
        "add_trigger_block",
        {
            "trigger_id": trigger_id,
            "branch": "action",
            "block_type": "action_output_log",
            "params": ['你好 "世界"\n第二行'],
        },
    )
    condition = call(
        "add_trigger_block",
        {
            "trigger_id": trigger_id,
            "branch": "condition",
            "block_type": "math_equal",
            "params": [1, 2],
        },
    )
    listed = call("list_triggers", {})
    saved = call("save_trigger", {"focus_block_id": action["result"]["block"]["id"]})

    document = {
        "steps": [created, event, action, condition, listed, saved],
        "counts": {
            "actor_save": fixture.count("actor_save"),
            "workspace_save": fixture.count("workspace_save"),
            "code_gen": fixture.count("code_gen"),
        },
        "block_count": fixture.block_count(),
    }
    out = Path(__file__).with_name("happy-path.json")
    out.write_text(json.dumps(document, ensure_ascii=False, indent=2, default=str), "utf-8")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
