import asyncio
import json

from fastmcp import Client

BASE = "http://127.0.0.1:11460/mcp"
UIID = "s77199794506372125579328"
ACTOR_TYPE = 1003
NAME = "MCP_VISUALCODE_EDGE"


async def main() -> int:
    out = {"uiid": UIID, "actor_type": ACTOR_TYPE, "checks": {}}
    async with Client(BASE, timeout=120) as client:

        async def call(**args):
            result = await client.call_tool("visualcode", args)
            return result.structured_content or {}

        base = {"uiid": UIID, "actor_type": ACTOR_TYPE}

        created = await call(action="create", name=NAME, **base)
        assert created.get("success"), created
        trigger_id = created["result"]["trigger"]["id"]
        out["trigger_id"] = trigger_id

        event = await call(
            action="add", trigger_id=trigger_id, branch="event", def_id=1020001, **base
        )
        assert event.get("success"), event

        bad = await call(
            action="add",
            trigger_id=trigger_id,
            branch="action",
            def_id=60300001,
            params=[
                {"index": 1, "message": 1, "enumid": 4140001},
                {"index": 2, "message": 1, "value": "a"},
                {"index": 3, "message": 1, "value": "extra"},
            ],
            **base,
        )
        after_bad = await call(action="get", detail="triggers", **base)
        out["checks"]["extra_param_rollback"] = {
            "success": bad.get("success"),
            "error": bad.get("error"),
            "triggers": after_bad["result"]["triggers"],
        }

        action = await call(
            action="add",
            trigger_id=trigger_id,
            branch="action",
            def_id=60300001,
            params=[
                {"index": 1, "message": 1, "enumid": 4140001},
                {"index": 2, "message": 1, "value": "EDGE"},
            ],
            **base,
        )
        assert action.get("success"), action
        action_id = action["result"]["block"]["id"]
        removed = await call(action="remove", block_id=action_id, confirm=True, **base)
        after_remove = await call(action="get", detail="all", **base)
        out["checks"]["remove_unplug"] = {
            "success": removed.get("success"),
            "removed": removed.get("result", {}).get("removed"),
            "triggers": after_remove["result"]["triggers"],
            "code": after_remove["result"].get("code"),
        }

        legacy = await call(action="get", uiid=UIID, actor_type=8, detail="triggers")
        missing = await call(action="get", uiid=UIID, detail="triggers")
        wrong = await call(action="get", uiid=UIID, actor_type=999, detail="triggers")
        out["checks"]["lane_guards"] = {
            "legacy": legacy.get("error"),
            "missing": missing.get("error"),
            "wrong": wrong.get("error"),
        }

        ws_created = await call(action="workspace", op="create", name="MCP_VC_WS", **base)
        assert ws_created.get("success"), ws_created
        ws_id = ws_created["result"]["workspace"]["id"]
        ws_renamed = await call(
            action="workspace", op="rename", workspace_id=ws_id, name="MCP_VC_WS_RENAMED", **base
        )
        ws_selected = await call(action="workspace", op="select", workspace_id=ws_id, **base)
        ws_list = await call(action="workspace", op="list", **base)
        out["checks"]["workspace"] = {
            "created": ws_created.get("result"),
            "renamed": ws_renamed.get("result"),
            "selected": ws_selected.get("result"),
            "list_total": ws_list.get("result", {}).get("total"),
        }

        comment = await call(
            action="comments", op="add", comment_id="MCP_VC_COMMENT", text="edge", **base
        )
        comments = await call(action="comments", op="list", **base)
        deleted_comment = await call(
            action="comments", op="delete", comment_id="MCP_VC_COMMENT", confirm=True, **base
        )
        out["checks"]["comments"] = {
            "added": comment.get("result", {}).get("comment"),
            "list": comments.get("result", {}).get("comments"),
            "deleted": deleted_comment.get("success"),
        }

        valid = await call(action="validate", **base)
        out["checks"]["validate"] = valid.get("result")

        ws_deleted = await call(
            action="workspace", op="delete", workspace_id=ws_id, confirm=True, **base
        )
        out["checks"]["workspace"]["deleted"] = ws_deleted.get("result")
        final_ws = await call(action="workspace", op="list", **base)
        out["checks"]["workspace"]["final_total"] = final_ws.get("result", {}).get("total")

        cleaned = await call(action="remove", block_id=trigger_id, confirm=True, save=True, **base)
        final = await call(action="get", detail="triggers", **base)
        out["checks"]["cleanup"] = {
            "removed": cleaned.get("result", {}).get("removed"),
            "triggers": final.get("result", {}).get("triggers"),
        }

        opened = await call(action="open", **base)
        await asyncio.sleep(2)
        open_get = await call(action="get", detail="triggers")
        out["checks"]["open_editor"] = {
            "open_result": opened,
            "get_without_context": {
                "success": open_get.get("success"),
                "error": open_get.get("error"),
                "editor_open": open_get.get("result", {}).get("editor_open"),
            },
        }

        print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
