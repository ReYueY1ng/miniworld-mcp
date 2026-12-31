import asyncio
import json

from fastmcp import Client

BASE = "http://127.0.0.1:11460/mcp"
UIID = "s77199794506372125579328"
ACTOR_TYPE = 1003
NAME = "MCP_VISUALCODE_E2E"


async def main() -> int:
    out = {"uiid": UIID, "actor_type": ACTOR_TYPE, "steps": []}
    async with Client(BASE, timeout=120) as client:

        async def call(**args):
            result = await client.call_tool("visualcode", args)
            payload = result.structured_content or {}
            out["steps"].append({"args": args, "success": payload.get("success")})
            if not payload.get("success"):
                out["error"] = payload
                print(json.dumps(out, ensure_ascii=False, indent=2))
                return None
            return payload

        base = {"uiid": UIID, "actor_type": ACTOR_TYPE}
        created = await call(action="create", name=NAME, **base)
        if not created:
            return 1
        trigger_id = created["result"]["trigger"]["id"]
        out["trigger_id"] = trigger_id

        event = await call(
            action="add", trigger_id=trigger_id, branch="event", def_id=1020001, **base
        )
        if not event:
            return 1
        action = await call(
            action="add",
            trigger_id=trigger_id,
            branch="action",
            def_id=60300001,
            params=[
                {"index": 1, "message": 1, "enumid": 4140001},
                {"index": 2, "message": 1, "value": "VISUALCODE_E2E"},
            ],
            **base,
        )
        if not action:
            return 1
        condition = await call(
            action="add",
            trigger_id=trigger_id,
            branch="condition",
            def_id=60516002,
            params=[0, 0],
            **base,
        )
        if not condition:
            return 1
        time_action = await call(
            action="add",
            trigger_id=trigger_id,
            branch="action",
            def_id=3010002,
            params=[7],
            **base,
        )
        if not time_action:
            return 1

        tree = await call(action="get", detail="all", **base)
        generated = await call(action="generate", **base)
        saved = await call(action="save", focus_block_id=trigger_id, **base)
        validated = await call(action="validate", **base)
        if not all((tree, generated, saved, validated)):
            return 1

        out["event_id"] = event["result"]["block"]["id"]
        out["action_id"] = action["result"]["block"]["id"]
        out["condition_id"] = condition["result"]["block"]["id"]
        out["time_action_id"] = time_action["result"]["block"]["id"]
        out["tree_triggers"] = tree["result"]["triggers"]
        out["generate_code"] = generated["result"]["code"]
        out["saved"] = saved["result"]["saved"]
        out["saved_code"] = saved["result"]["code"]
        out["component_script_path"] = saved["result"].get("component_script_path")
        out["validate"] = validated["result"]

        removed = await call(action="remove", block_id=trigger_id, confirm=True, save=True, **base)
        if not removed:
            return 1
        after = await call(action="get", detail="triggers", **base)
        out["cleanup_removed"] = removed["result"]["removed"]
        out["cleanup_triggers"] = after["result"]["triggers"]
        print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
