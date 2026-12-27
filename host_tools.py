"""Host-side MCP tools: workspace file access and asset bundles.

These tools execute in the plugin process.  ``workspace_file`` never talks to
the game; ``asset_io`` reads or writes a host file and calls the editor's
existing MCP events for the asset payload itself.
"""

import importlib.util
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastmcp.tools import FunctionTool
from mcp.types import ToolAnnotations

ASSET_FORMAT = "miniworld-mcp-asset"
ASSET_VERSION = 1
ASSET_KINDS = ("prefab", "ui_project", "ai_tree")

_workspace_cache: Any = None


def _workspace() -> Any:
    global _workspace_cache
    if _workspace_cache is None:
        path = Path(__file__).with_name("workspace.py")
        spec = importlib.util.spec_from_file_location("miniworld_mcp_workspace", path)
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load {path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _workspace_cache = module
    return _workspace_cache


@dataclass(frozen=True)
class HostTool:
    name: str
    description: str
    parameters: dict[str, Any]
    timeout: int = 30
    read_only: bool = False
    destructive: bool = False
    idempotent: bool = False
    open_world: bool = False

    def annotations(self) -> dict[str, bool]:
        return {
            "readOnlyHint": self.read_only,
            "destructiveHint": self.destructive,
            "idempotentHint": self.idempotent,
            "openWorldHint": self.open_world,
        }


WORKSPACE_FILE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": ["read", "write", "list", "stat"],
            "description": "Host-side file operation.",
        },
        "path": {
            "type": "string",
            "description": (
                "File or directory path. Must resolve inside file_roots (default: home); "
                "relative paths start at the first root. Required for read/write/stat."
            ),
        },
        "content": {
            "type": "string",
            "description": "UTF-8 text for action=write.",
        },
        "confirm": {
            "type": "boolean",
            "description": "Must be true for action=write.",
        },
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": 1000,
            "description": "Max directory entries for action=list (default 200).",
        },
    },
    "required": ["action"],
    "additionalProperties": False,
}

ASSET_IO_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": ["export", "import"],
            "description": (
                "export writes a bundle JSON to a host file; import creates a new asset from it."
            ),
        },
        "kind": {
            "type": "string",
            "enum": list(ASSET_KINDS),
            "description": "Asset kind: prefab, ui_project or ai_tree.",
        },
        "file": {
            "type": "string",
            "description": "Host bundle file path inside file_roots.",
        },
        "uuid": {
            "type": "string",
            "description": (
                "Asset id for export (prefab uuid / uiid / tree_uuid; aliases accepted)."
            ),
        },
        "uiid": {"type": "string", "description": "UI project id for export."},
        "tree_uuid": {"type": "string", "description": "AI tree uuid for export."},
        "name": {"type": "string", "description": "Optional name for the imported asset."},
        "owid": {"type": "integer", "description": "Optional owner world id passed to the game."},
        "libdir": {
            "type": "string",
            "description": "Optional explicit library directory passed to the game.",
        },
        "confirm": {
            "type": "boolean",
            "description": "Must be true for export (host write) and import (creates an asset).",
        },
    },
    "required": ["action", "kind", "file"],
    "additionalProperties": False,
}

WORKSPACE_FILE_TOOL = HostTool(
    name="workspace_file",
    description=(
        "Host-side file access limited to configured file_roots (default: the user's home). "
        "action=read|write|list|stat; write and list are UTF-8/size-limited and write requires "
        "confirm=true. The game client is not involved; use component_code or asset_io to move "
        "content into or out of the editor."
    ),
    parameters=WORKSPACE_FILE_SCHEMA,
    timeout=30,
)

ASSET_IO_TOOL = HostTool(
    name="asset_io",
    description=(
        "Import/export whole editor assets through host bundle files (format miniworld-mcp-asset, "
        "version 1): action=export|import, kind=prefab|ui_project|ai_tree. Export snapshots the "
        "asset to JSON; import creates a new asset with a new id from the bundle. Both actions "
        "require confirm=true."
    ),
    parameters=ASSET_IO_SCHEMA,
    timeout=180,
)

HOST_TOOLS: tuple[HostTool, ...] = (WORKSPACE_FILE_TOOL, ASSET_IO_TOOL)


def _ok(result: Any) -> dict[str, Any]:
    return {"success": True, "result": result}


def _err(code: str, message: str, outcome: str = "not_started") -> dict[str, Any]:
    return {
        "success": False,
        "result": f"{code}: {message}",
        "error": {
            "code": code,
            "message": message,
            "outcome": outcome,
            "retryable": False,
        },
    }


def _workspace_error(exc: Any) -> dict[str, Any]:
    outcome = (
        "failed" if exc.code in {"EXEC_FAILED", "TIMEOUT", "UPSTREAM_ERROR"} else "not_started"
    )
    return _err(exc.code, exc.message, outcome)


async def _game_ok(
    rm: Any,
    event: str,
    payload: dict[str, Any],
    *,
    timeout: float = 30.0,  # noqa: ASYNC109 - mirrors RequestManager
    mutating: bool = False,
) -> Any:
    try:
        envelope = await rm.send_event(event, payload, timeout=timeout, mutating=mutating)
    except Exception as exc:  # transport boundary of the host tool
        raise _workspace().WorkspaceError("EXEC_FAILED", f"{event} failed: {exc}") from exc
    if isinstance(envelope, dict) and envelope.get("success") is True:
        return envelope.get("result")
    error = envelope.get("error") if isinstance(envelope, dict) else None
    error = error if isinstance(error, dict) else {}
    code = str(error.get("code") or "EXEC_FAILED")
    raw = envelope.get("result") if isinstance(envelope, dict) else "game call failed"
    message = str(error.get("message") or raw or f"{event} failed")
    raise _workspace().WorkspaceError(code, message)


def _handle_workspace_file(args: dict[str, Any]) -> dict[str, Any]:
    ws = _workspace()
    action = args.get("action")
    if action == "read":
        return _ok(ws.read_text(args.get("path")))
    if action == "write":
        ws.require_confirm(args.get("confirm"), "workspace_file write requires confirm=true")
        return _ok(ws.write_text(args.get("path"), args.get("content")))
    if action == "list":
        return _ok(ws.list_directory(args.get("path"), args.get("limit", 200)))
    if action == "stat":
        return _ok(ws.stat_path(args.get("path")))
    return _err("INVALID_PARAMS", "action must be read|write|list|stat")


def _asset_id(args: dict[str, Any], kind: str) -> str:
    if kind == "prefab":
        value = args.get("uuid")
    elif kind == "ui_project":
        value = args.get("uiid") or args.get("uuid")
    else:
        value = args.get("tree_uuid") or args.get("uuid")
    if not isinstance(value, str) or not value.strip():
        field = {"prefab": "uuid", "ui_project": "uiid", "ai_tree": "tree_uuid"}[kind]
        raise _workspace().WorkspaceError("INVALID_PARAMS", f"{field} required for export")
    return value.strip()


def _bundle(kind: str, name: Any, source: dict[str, Any], data: Any) -> dict[str, Any]:
    return {
        "format": ASSET_FORMAT,
        "version": ASSET_VERSION,
        "kind": kind,
        "name": name if isinstance(name, str) and name else None,
        "source": source,
        "exported_at": int(time.time()),
        "data": data,
    }


async def _export_ui_node(
    rm: Any, uiid: str, node: dict[str, Any], depth: int = 0
) -> dict[str, Any]:
    if depth > 32:
        raise _workspace().WorkspaceError("INVALID_PARAMS", "UI tree exceeds depth limit")
    node_id = node.get("id")
    if not isinstance(node_id, str) or not node_id:
        raise _workspace().WorkspaceError("EXEC_FAILED", "UI tree node is missing id")
    full = await _game_ok(
        rm,
        "get_ui_node",
        {"uiid": uiid, "node_id": node_id},
        timeout=15.0,
    )
    if not isinstance(full, dict):
        full = {}
    attrs = full.get("attrs")
    attrs = dict(attrs) if isinstance(attrs, dict) else {}
    children = []
    raw_children = node.get("children") or []
    if isinstance(raw_children, list):
        for child in raw_children:
            if isinstance(child, dict):
                children.append(await _export_ui_node(rm, uiid, child, depth + 1))
    return {
        "uiType": full.get("uiType") if full.get("uiType") is not None else node.get("uiType"),
        "uiTypeName": full.get("uiTypeName") or node.get("uiTypeName"),
        "name": full.get("name") or node.get("name"),
        "attrs": attrs,
        "children": children,
    }


async def _find_prefab_name(rm: Any, uid: str, args: dict[str, Any]) -> str | None:
    payload: dict[str, Any] = {"include_unsaved": True, "limit": 1000}
    if args.get("owid") is not None:
        payload["owid"] = args["owid"]
    if args.get("libdir"):
        payload["libdir"] = args["libdir"]
    try:
        body = await _game_ok(rm, "list_prefabs", payload, timeout=30.0)
    except Exception:
        return None
    if not isinstance(body, dict):
        return None
    for list_key in ("prefabs",):
        rows = body.get(list_key)
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict) and str(row.get("uuid")) == uid:
                    name = row.get("name")
                    return name if isinstance(name, str) else None
    return None


async def _export_asset(args: dict[str, Any], rm: Any) -> dict[str, Any]:
    ws = _workspace()
    kind = args.get("kind")
    if kind not in ASSET_KINDS:
        raise ws.WorkspaceError("INVALID_PARAMS", "kind must be prefab|ui_project|ai_tree")
    ws.require_confirm(args.get("confirm"), "asset_io export requires confirm=true")
    file_arg = args.get("file")
    ws.check_writable(file_arg)
    uid = _asset_id(args, kind)
    source: dict[str, Any] = {"uuid": uid}
    if args.get("owid") is not None:
        source["owid"] = args["owid"]

    if kind == "prefab":
        payload: dict[str, Any] = {"uuid": uid}
        for key in ("owid", "libdir"):
            if args.get(key) is not None:
                payload[key] = args[key]
        data = await _game_ok(rm, "get_prefab_tree", payload, timeout=30.0)
        if not isinstance(data, dict) or not isinstance(data.get("tree"), dict):
            raise ws.WorkspaceError("EXEC_FAILED", "get_prefab_tree returned no tree")
        name = await _find_prefab_name(rm, uid, args)
        if not name and isinstance(data.get("tree", {}).get("name"), str):
            name = data["tree"]["name"]
        bundle = _bundle(kind, name, source, {"uuid": uid, "tree": data["tree"]})
        written = ws.write_json(file_arg, bundle)
        return _ok(
            {
                "action": "export",
                "kind": kind,
                "uuid": uid,
                "name": name,
                "file": written["path"],
                "bytes": written["bytes"],
                "sha256": written["sha256"],
                "nodecount": data["tree"].get("nodecount"),
            }
        )

    if kind == "ui_project":
        tree_body = await _game_ok(rm, "get_ui_tree", {"uiid": uid}, timeout=30.0)
        if not isinstance(tree_body, dict) or not isinstance(tree_body.get("root"), dict):
            raise ws.WorkspaceError("EXEC_FAILED", "get_ui_tree returned no root")
        plain_root = await _export_ui_node(rm, uid, tree_body["root"])
        name = tree_body.get("name")
        bundle = _bundle(kind, name, source, {"uiid": uid, "name": name, "root": plain_root})
        written = ws.write_json(file_arg, bundle)
        return _ok(
            {
                "action": "export",
                "kind": kind,
                "uiid": uid,
                "name": name,
                "file": written["path"],
                "bytes": written["bytes"],
                "sha256": written["sha256"],
                "nodecount": _ui_node_count(plain_root),
            }
        )

    payload = {"tree_uuid": uid}
    for key in ("owid", "libdir"):
        if args.get(key) is not None:
            payload[key] = args[key]
    table_body = await _game_ok(rm, "export_ai_tree_table", payload, timeout=30.0)
    if not isinstance(table_body, dict) or not isinstance(table_body.get("table"), dict):
        raise ws.WorkspaceError("EXEC_FAILED", "export_ai_tree_table returned no table")
    name = table_body.get("name")
    bundle = _bundle(kind, name, source, table_body)
    written = ws.write_json(file_arg, bundle)
    return _ok(
        {
            "action": "export",
            "kind": kind,
            "tree_uuid": uid,
            "name": name,
            "file": written["path"],
            "bytes": written["bytes"],
            "sha256": written["sha256"],
        }
    )


def _ui_node_count(node: dict[str, Any]) -> int:
    count = 1
    children = node.get("children")
    if isinstance(children, list):
        count += sum(_ui_node_count(child) for child in children if isinstance(child, dict))
    return count


def _ui_add_spec(node: Any) -> dict[str, Any]:
    ws = _workspace()
    if not isinstance(node, dict):
        raise ws.WorkspaceError("INVALID_PARAMS", "bundle contains a non-object UI node")
    ui_type = node.get("ui_type")
    if not isinstance(ui_type, str) or not ui_type:
        ui_type = node.get("uiTypeName")
    if not isinstance(ui_type, str) or not ui_type:
        ui_type = node.get("uiType")
    if isinstance(ui_type, (int, float)) and not isinstance(ui_type, bool):
        ui_type = str(ui_type)
    if not isinstance(ui_type, str) or not ui_type:
        raise ws.WorkspaceError("INVALID_PARAMS", "bundle UI node is missing uiType/uiTypeName")
    spec: dict[str, Any] = {
        "ui_type": ui_type,
        "attrs": node.get("attrs") if isinstance(node.get("attrs"), dict) else {},
    }
    name = node.get("name")
    if isinstance(name, str) and name:
        spec["name"] = name
    children = node.get("children")
    if children is not None:
        if not isinstance(children, list):
            raise ws.WorkspaceError("INVALID_PARAMS", "bundle UI node children must be an array")
        if children:
            spec["children"] = [_ui_add_spec(child) for child in children]
    return spec


async def _cleanup_ui(rm: Any, uiid: str) -> None:
    try:
        await rm.send_event(
            "delete_resource",
            {"uuid": uiid, "confirm": True, "asset_kind": "ui_project", "allow_prefab": True},
            timeout=30.0,
            mutating=True,
        )
    except Exception:
        return


async def _import_ui_bundle(
    ws: Any,
    args: dict[str, Any],
    rm: Any,
    name: Any,
    data: Any,
    file_path: str,
) -> dict[str, Any]:
    if not isinstance(data, dict) or not isinstance(data.get("root"), dict):
        raise ws.WorkspaceError("INVALID_PARAMS", "UI bundle is missing data.root")
    root = data["root"]
    children = root.get("children") or []
    if not isinstance(children, list):
        raise ws.WorkspaceError("INVALID_PARAMS", "UI bundle root.children must be an array")
    specs = [_ui_add_spec(child) for child in children]
    create_args: dict[str, Any] = {
        "name": name or "imported_ui",
        "template": "dialog_panel",
        "open_editor": True,
        "keep_open": True,
        "auto_add_trigger": False,
    }
    if args.get("owid") is not None:
        create_args["owid"] = args["owid"]
    uiid: str | None = None
    try:
        created = await _game_ok(rm, "create_ui_project", create_args, timeout=60.0, mutating=True)
        project = created.get("ui_project") if isinstance(created, dict) else None
        uiid = (
            project.get("uiid")
            if isinstance(project, dict)
            else (created.get("uiid") if isinstance(created, dict) else None)
        )
        if not isinstance(uiid, str) or not uiid:
            raise ws.WorkspaceError("EXEC_FAILED", "create_ui_project returned no uiid")
        tree_body = await _game_ok(rm, "get_ui_tree", {"uiid": uiid}, timeout=30.0)
        root_node: Any = tree_body.get("root") if isinstance(tree_body, dict) else None
        if not isinstance(root_node, dict):
            raise ws.WorkspaceError("EXEC_FAILED", "imported UI project has no root node")
        root_id = root_node.get("id")
        if not isinstance(root_id, str) or not root_id:
            raise ws.WorkspaceError("EXEC_FAILED", "imported UI project has no root id")
        template_children: list[str] = []
        raw_children = root_node.get("children")
        if isinstance(raw_children, list):
            for child in raw_children:
                if isinstance(child, dict):
                    child_id = child.get("id")
                    if isinstance(child_id, str):
                        template_children.append(child_id)
        warnings: list[str] = []
        created_nodes = 0
        for spec in specs:
            payload = {"uiid": uiid, "parent_id": root_id, **spec}
            await _game_ok(rm, "add_ui_node", payload, timeout=60.0, mutating=True)
            created_nodes += _ui_node_count(spec)
        for child_id in template_children:
            await _game_ok(
                rm,
                "remove_ui_node",
                {"uiid": uiid, "node_id": child_id, "confirm": True},
                timeout=30.0,
                mutating=True,
            )
        allowed_root_props = {
            "x",
            "y",
            "width",
            "height",
            "scale",
            "rotation",
            "alpha",
            "visible",
            "name",
        }
        root_attrs = root.get("attrs") if isinstance(root.get("attrs"), dict) else {}
        props = {key: value for key, value in root_attrs.items() if key in allowed_root_props}
        if isinstance(root.get("name"), str) and root["name"]:
            props.setdefault("name", root["name"])
        if props:
            try:
                applied = await _game_ok(
                    rm,
                    "set_ui_node_props",
                    {"uiid": uiid, "node_id": root_id, "props": props},
                    timeout=30.0,
                    mutating=True,
                )
                failed = applied.get("failed") if isinstance(applied, dict) else None
                if isinstance(failed, list) and failed:
                    warnings.append(f"root props not applied: {failed}")
            except ws.WorkspaceError as exc:
                warnings.append(f"root props failed: {exc.message}")
        await _game_ok(rm, "save_ui_project", {"uiid": uiid}, timeout=60.0, mutating=True)
        closed = False
        try:
            close_body = await _game_ok(
                rm, "close_ui_project", {"uiid": uiid}, timeout=60.0, mutating=True
            )
            closed = not (isinstance(close_body, dict) and close_body.get("closed") is False)
        except ws.WorkspaceError as exc:
            warnings.append(f"close_ui_project failed: {exc.message}")
        return {
            "action": "import",
            "kind": "ui_project",
            "created": True,
            "uiid": uiid,
            "name": name,
            "file": file_path,
            "nodecount": created_nodes + 1,
            "saved": True,
            "closed": closed,
            "warnings": warnings,
        }
    except Exception:
        if uiid:
            await _cleanup_ui(rm, uiid)
        raise


async def _import_asset(args: dict[str, Any], rm: Any) -> dict[str, Any]:
    ws = _workspace()
    kind = args.get("kind")
    if kind not in ASSET_KINDS:
        raise ws.WorkspaceError("INVALID_PARAMS", "kind must be prefab|ui_project|ai_tree")
    ws.require_confirm(args.get("confirm"), "asset_io import requires confirm=true")
    loaded = ws.read_json(args.get("file"))
    bundle = loaded["data"]
    if not isinstance(bundle, dict):
        raise ws.WorkspaceError("INVALID_PARAMS", "bundle must be a JSON object")
    if bundle.get("format") != ASSET_FORMAT:
        raise ws.WorkspaceError("INVALID_PARAMS", f"bundle format must be {ASSET_FORMAT}")
    if bundle.get("version") != ASSET_VERSION:
        raise ws.WorkspaceError(
            "INVALID_PARAMS", f"unsupported bundle version: {bundle.get('version')!r}"
        )
    if bundle.get("kind") != kind:
        raise ws.WorkspaceError(
            "INVALID_PARAMS",
            f"bundle kind {bundle.get('kind')!r} does not match requested kind {kind!r}",
        )
    name = args.get("name") or bundle.get("name")
    if not isinstance(name, str) or not name:
        name = f"imported_{kind}"

    if kind == "prefab":
        data = bundle.get("data")
        tree = data.get("tree") if isinstance(data, dict) else None
        if not isinstance(tree, dict) or not isinstance(tree.get("root"), dict):
            raise ws.WorkspaceError("INVALID_PARAMS", "prefab bundle is missing data.tree.root")
        payload: dict[str, Any] = {"tree": tree, "name": name}
        for key in ("owid", "libdir"):
            if args.get(key) is not None:
                payload[key] = args[key]
        body = await _game_ok(rm, "import_prefab_tree", payload, timeout=60.0, mutating=True)
        return _ok(
            {
                "action": "import",
                "kind": kind,
                "created": True,
                "file": loaded["path"],
                "source_uuid": data.get("uuid") if isinstance(data, dict) else None,
                "result": body,
            }
        )

    if kind == "ui_project":
        data = bundle.get("data")
        body = await _import_ui_bundle(ws, args, rm, name, data, loaded["path"])
        return _ok(body)

    data = bundle.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("table"), dict):
        raise ws.WorkspaceError("INVALID_PARAMS", "ai_tree bundle is missing data.table")
    payload = {"table": data["table"], "name": name}
    for key in ("owid", "libdir"):
        if args.get(key) is not None:
            payload[key] = args[key]
    body = await _game_ok(rm, "import_ai_tree_table", payload, timeout=60.0, mutating=True)
    return _ok(
        {
            "action": "import",
            "kind": kind,
            "created": True,
            "file": loaded["path"],
            "source_uuid": data.get("tree_uuid") or data.get("uuid"),
            "result": body,
        }
    )


async def _dispatch(tool: HostTool, args: dict[str, Any], rm: Any) -> dict[str, Any]:
    if tool.name == "workspace_file":
        return _handle_workspace_file(args)
    if tool.name == "asset_io":
        action = args.get("action")
        if action == "export":
            return await _export_asset(args, rm)
        if action == "import":
            return await _import_asset(args, rm)
        return _err("INVALID_PARAMS", "action must be export|import")
    return _err("UNKNOWN_TOOL", f"unknown host tool: {tool.name}")


def make_handler(tool: HostTool, rm: Any, finish: Any) -> Any:
    async def handler(**kwargs: Any) -> Any:
        started = time.perf_counter()
        payload = {key: value for key, value in kwargs.items() if value is not None}
        allowed = set((tool.parameters.get("properties") or {}).keys())
        unknown = sorted(key for key in kwargs if key not in allowed)
        if unknown:
            result = _err("INVALID_PARAMS", f"unknown parameter: {', '.join(unknown)}")
        else:
            missing = [
                key for key in tool.parameters.get("required") or [] if kwargs.get(key) is None
            ]
            if missing:
                result = _err("INVALID_PARAMS", f"{missing[0]} required")
            else:
                try:
                    result = await _dispatch(tool, payload, rm)
                except _workspace().WorkspaceError as exc:
                    result = _workspace_error(exc)
        return finish(rm, SimpleNamespace(name=tool.name), payload, result, started)

    handler.__name__ = tool.name
    handler.__qualname__ = f"MiniWorldMCPPlugin.{tool.name}"
    handler.__doc__ = tool.description
    return handler


def make_function_tool(tool: HostTool, rm: Any, finish: Any) -> FunctionTool:
    return FunctionTool(
        fn=make_handler(tool, rm, finish),
        name=tool.name,
        description=tool.description,
        parameters=tool.parameters,
        annotations=ToolAnnotations(
            readOnlyHint=tool.read_only,
            destructiveHint=tool.destructive,
            idempotentHint=tool.idempotent,
            openWorldHint=tool.open_world,
        ),
        timeout=tool.timeout + 10,
    )
