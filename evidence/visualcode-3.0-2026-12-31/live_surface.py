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
        out["projects"] = await call("visualcode", {"action": "projects"})
        out["catalog"] = {
            branch: await call("visualcode", {"action": "catalog", "branch": branch, "limit": 1})
            for branch in ("event", "condition", "action")
        }
        out["workspace"] = await call("visualcode", {"action": "workspace", "op": "list", **base})
        out["comments"] = await call("visualcode", {"action": "comments", "op": "list", **base})
        out["validate"] = await call("visualcode", {"action": "validate", **base})
        out["component_code"] = await call(
            "component_code", {"action": "get", "component_id": UIID}
        )
        code = out["component_code"].get("result") or ""
        out["component_code_checks"] = {
            "has_mcp_marker": "MCP_" in code,
            "has_none_ghost": "(none)" in code,
            "has_bad_sethours_call": "World:SetHours()" in code,
            "has_component_header": "local Component = {}" in code,
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
