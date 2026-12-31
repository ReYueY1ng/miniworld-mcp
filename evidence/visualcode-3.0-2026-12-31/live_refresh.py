import asyncio
import json

from fastmcp import Client

BASE = "http://127.0.0.1:11460/mcp"
UIID = "s77199794506372125579328"
ACTOR_TYPE = 1003


async def main() -> int:
    out = {}
    async with Client(BASE, timeout=120) as client:

        async def call(tool, args):
            result = await client.call_tool(tool, args)
            return result.structured_content or {}

        base = {"uiid": UIID, "actor_type": ACTOR_TYPE}
        out["open"] = await call("visualcode", {"action": "open", **base})
        created = await call("visualcode", {"action": "create", "name": "MCP_VC_REFRESH", **base})
        out["create"] = created
        trigger_id = (created.get("result") or {}).get("trigger", {}).get("id")
        if trigger_id:
            out["remove"] = await call(
                "visualcode", {"action": "remove", "block_id": trigger_id, "confirm": True, **base}
            )
        out["close"] = await call(
            "exec_lua",
            {
                "mode": "global",
                "confirm": True,
                "name": "visualcode_close_after_refresh",
                "code": (
                    "local ok,err=pcall(function() "
                    "GetInst('VisualCodeInterface'):ExitVisualCode(true) end); "
                    "return {ok=ok,err=tostring(err)}"
                ),
            },
        )
        print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
