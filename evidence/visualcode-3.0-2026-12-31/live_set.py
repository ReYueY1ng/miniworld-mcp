import asyncio
import json

from fastmcp import Client

BASE = "http://127.0.0.1:11460/mcp"
UIID = "s77199794506372125579328"
ACTOR_TYPE = 1003
NAME = "MCP_VISUALCODE_SET"


async def main() -> int:
    out = {"checks": {}}
    async with Client(BASE, timeout=120) as client:

        async def call(**args):
            result = await client.call_tool("visualcode", args)
            return result.structured_content or {}

        base = {"uiid": UIID, "actor_type": ACTOR_TYPE}
        created = await call(action="create", name=NAME, **base)
        assert created.get("success"), created
        trigger_id = created["result"]["trigger"]["id"]
        added = await call(
            action="add",
            trigger_id=trigger_id,
            branch="action",
            def_id=60300001,
            params=[
                {"index": 1, "message": 1, "enumid": 4140001},
                {"index": 2, "message": 1, "value": "OLD"},
            ],
            **base,
        )
        assert added.get("success"), added
        action_id = added["result"]["block"]["id"]

        renamed = await call(action="set", block_id=trigger_id, name="MCP_VC_SET_RENAMED", **base)
        set_args = await call(
            action="set",
            block_id=action_id,
            params=[
                {"index": 1, "message": 1, "enumid": 4140001},
                {"index": 2, "message": 1, "value": "NEW"},
            ],
            **base,
        )
        disabled = await call(action="set", block_id=action_id, enabled=False, **base)
        generated = await call(action="generate", **base)
        out["checks"] = {
            "created": created.get("result"),
            "added": added.get("result"),
            "renamed": renamed.get("result"),
            "set_args": set_args.get("result"),
            "disabled": disabled.get("result"),
            "generated": generated.get("result"),
        }
        removed = await call(action="remove", block_id=trigger_id, confirm=True, save=True, **base)
        out["checks"]["cleanup"] = removed.get("result")
        out["checks"]["final"] = (await call(action="get", detail="triggers", **base)).get("result")
        print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
