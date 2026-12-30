"""ToolDef -> async handler factory shared by ``plugin.py`` and the tests.

``make_handler`` builds a real async function via ``exec`` so FastMCP can infer
the JSON schema from an ``inspect``-able signature.  Keeping it in its own
importable module means the tests exercise the exact factory the server uses
instead of a copy that can drift.

Every parameter description from ``tool_defs.Param`` is rendered as
``Annotated[T, Field(description=...)]`` so it reaches ``tools/list``; there is
no second description table to fall out of sync.

Bridged tools take the other path: ``make_bridged_tool`` hands FastMCP the
official ``inputSchema`` from the catalog verbatim, and the handler keeps a
``**kwargs`` body so no generated Python signature can drift from it.

Every handler call also funnels through ``_invoke``:

* arguments are checked against the advertised schema before anything is
  sent, so a typo costs no game round trip and a missing required argument
  never reaches the editor as JSON ``null``;
* a refused call and a failed envelope (``success`` is not ``True``) both
  become a FastMCP ``ToolResult(is_error=True)`` carrying the text result and
  the structured envelope, with an additive machine-readable ``error`` object;
* exactly one ``AUDIT`` line is written per call with the tool name, the
  request tag when the request manager exposes one, a summary of the
  caller's arguments, whether it succeeded, the outcome, the error code and
  the duration.
"""

from __future__ import annotations

import importlib.util
import json
import re
import threading
import time
from collections.abc import Callable
from enum import Enum
from pathlib import Path
from typing import Annotated, Any, Optional

from fastmcp.exceptions import ValidationError
from fastmcp.server.middleware import Middleware
from fastmcp.tools import FunctionTool, ToolResult
from loguru import logger
from mcp.types import TextContent, ToolAnnotations
from pydantic import Field

_TYPE_MAP = {
    "str": "str",
    "int": "int",
    "bool": "bool",
    "list": "list",
    "dict": "dict",
    "any": "Any",
    "enum": "ScriptSourceType",
}

# The closed set of machine-readable codes exposed to MCP clients.  A code
# outside this set is reported as ``UPSTREAM_ERROR`` and preserved verbatim in
# ``error.upstream_code``.  The set and its transport/business split live in
# ``contract/error_codes.json`` so Python, tests and docs read one source.
ERROR_CONTRACT_PATH = Path(__file__).with_name("contract") / "error_codes.json"


def _load_error_contract() -> tuple[frozenset[str], str, frozenset[str]]:
    data = json.loads(ERROR_CONTRACT_PATH.read_text(encoding="utf-8"))
    codes = frozenset(str(code) for code in data["codes"])
    default = str(data["default"])
    transport = frozenset(str(code) for code in data["transport"])
    if default not in codes:
        raise ValueError(f"default error code {default} is not in the closed set")
    if not transport <= codes:
        raise ValueError(f"transport codes outside the closed set: {sorted(transport - codes)}")
    return codes, default, transport


ERROR_CODES, DEFAULT_ERROR_CODE, TRANSPORT_ERROR_CODES = _load_error_contract()


_settings_cache: Any = None


def _settings() -> Any:
    global _settings_cache
    if _settings_cache is None:
        path = Path(__file__).with_name("settings.py")
        spec = importlib.util.spec_from_file_location("miniworld_mcp_settings", path)
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load {path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _settings_cache = module
    return _settings_cache


# Lua errors carry their code as a ``CODE: message`` prefix because the
# response bridge forwards only ``success``/``result``.
_CODE_PREFIX_RE = re.compile(r"^([A-Z][A-Z0-9_]*):\s*(.*)$", re.DOTALL)


def param_type_str(param: Any) -> str:
    return _TYPE_MAP.get(param.type, "Any")


def handler_default(param: Any, unset: Any) -> Any:
    """Return the default value for a handler signature.

    The ``_UNSET`` sentinel becomes ``None`` so the Lua side receives ``nil``.
    """
    return None if param.default is unset else param.default


def _infer_code(message: str) -> str | None:
    """Recognise legacy game messages that predate coded errors."""
    lowered = message.lower()
    if lowered.startswith("unknown tool"):
        return "UNKNOWN_TOOL"
    if "requires confirm=true" in lowered:
        return "CONFIRM_REQUIRED"
    return None


def build_error(envelope: dict[str, Any]) -> dict[str, Any]:
    """Return the additive, closed-set ``error`` object for a failed call.

    The object always has the same six keys.  ``upstream_code``/
    ``upstream_message`` preserve what the game (or transport) reported before
    normalization, and stay ``None`` when the error was produced locally.
    """
    existing = envelope.get("error")
    existing = existing if isinstance(existing, dict) else {}
    raw_result = envelope.get("result")

    upstream_code = existing.get("upstream_code")
    upstream_message = existing.get("upstream_message")
    retryable = bool(existing.get("retryable", False))
    outcome = str(existing.get("outcome") or "failed")

    supplied_code = existing.get("code")
    if supplied_code:
        code = str(supplied_code)
        message = str(existing.get("message") or raw_result or code)
    else:
        if isinstance(raw_result, str):
            text = raw_result
        elif raw_result is None:
            text = "tool call failed"
        else:
            text = json.dumps(raw_result, ensure_ascii=False, default=str)
        message = text
        match = _CODE_PREFIX_RE.match(text)
        if match:
            code = match.group(1)
            upstream_code = upstream_code or code
            upstream_message = upstream_message or text
            message = match.group(2) or text
        else:
            code = _infer_code(text) or DEFAULT_ERROR_CODE
            upstream_message = upstream_message or text

    if code not in ERROR_CODES:
        upstream_code = upstream_code or code
        code = "UPSTREAM_ERROR"

    return {
        "code": code,
        "message": message,
        "outcome": outcome,
        "retryable": retryable,
        "upstream_code": upstream_code,
        "upstream_message": upstream_message,
    }


AUDIT_VALUE_LIMIT = 160
_audit_lock = threading.Lock()


def _audit_target() -> tuple[Path | None, bool]:
    """Return (audit file path, console flag) from current settings."""
    module = _settings()
    base = Path(__file__).resolve().parent
    settings = module.load_settings(base)
    raw = settings.audit_file
    if not raw:
        return None, bool(settings.audit_console)
    path = Path(raw).expanduser()
    return (path if path.is_absolute() else base / path), bool(settings.audit_console)


def emit_audit(line: str) -> None:
    """Write one audit line to the configured JSONL file (console is opt-in)."""
    try:
        path, console = _audit_target()
    except Exception:
        path, console = None, False
    if console:
        logger.info(line)
    if path is None:
        return
    try:
        with _audit_lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
    except OSError as exc:
        logger.warning("miniworld-mcp: cannot write audit file {}: {}", path, exc)


def _audit_args(args: dict[str, Any]) -> dict[str, Any]:
    """Keep audit lines bounded without dropping which fields were used.

    A full Lua source blob or a large property object is not useful in the
    one-line trail and can leak user code into logs; keep a size marker
    instead.  Short scalar arguments are recorded verbatim.
    """
    out: dict[str, Any] = {}
    for key, value in (args or {}).items():
        if value is None:
            continue
        if isinstance(value, str) and len(value) > AUDIT_VALUE_LIMIT:
            out[key] = f"<str len={len(value)}>"
            continue
        if isinstance(value, (dict, list, tuple)):
            try:
                size = len(json.dumps(value, ensure_ascii=False, default=str))
            except Exception:  # pragma: no cover - defensive only
                size = -1
            if size > AUDIT_VALUE_LIMIT:
                out[key] = f"<{type(value).__name__} bytes={size}>"
                continue
        out[key] = value
    return out


def format_audit_line(
    tool: str,
    args: dict[str, Any],
    envelope: dict[str, Any],
    duration_ms: float,
    tag: str | None = None,
) -> str:
    """Render the single audit line for one call (machine-parseable JSON).

    ``tag`` is the request tag the transport actually used, or ``None`` when
    the call failed before one was assigned.  ``success`` mirrors the
    envelope's boolean so a reader does not have to infer it from
    ``outcome``/``error_code``.
    """
    success = envelope.get("success") is True
    raw_error = envelope.get("error")
    error = raw_error if isinstance(raw_error, dict) else {}
    record = {
        "tool": tool,
        "tag": tag,
        "args": _audit_args(args),
        "success": success,
        "outcome": "success" if success else "error",
        "error_code": None if success else error.get("code"),
        "duration_ms": round(duration_ms, 3),
    }
    return "AUDIT " + json.dumps(record, sort_keys=True, default=str)


# The model-facing text block is a rendering of structured_content, never a
# replacement for it.  ``auto`` pretty-prints small results and summarizes
# large ones; ``json`` restores the compact one-line envelope; ``summary``
# always summarizes.  ``structuredContent`` is authoritative in every mode.
TEXT_FULL_LIMIT = 4000
TEXT_PREVIEW_LIMIT = 1200
TEXT_MODES = ("auto", "summary", "json")


def _text_mode() -> str:
    try:
        return str(_settings().text_mode())
    except Exception:
        return "auto"


def _short_value(value: Any, limit: int = 80) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    text = text.replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _summary_lines(tool: str, payload: Any) -> list[str]:
    lines = [f"{tool}: ok"]
    if isinstance(payload, dict):
        for key, value in payload.items():
            if isinstance(value, list):
                lines.append(f"- {key}: {len(value)} item(s)")
            elif isinstance(value, dict):
                keys = ", ".join(str(k) for k in list(value)[:8])
                lines.append(f"- {key}: object ({len(value)} key(s): {keys})")
            else:
                lines.append(f"- {key}: {_short_value(value)}")
    elif isinstance(payload, list):
        lines.append(f"- {len(payload)} item(s)")
        if payload and isinstance(payload[0], dict):
            keys = ", ".join(str(k) for k in list(payload[0])[:8])
            lines.append(f"- item fields: {keys}")
    else:
        lines.append(f"- {_short_value(payload)}")
    return lines


def render_success_text(
    tool: str,
    envelope: dict[str, Any],
    mode: str | None = None,
) -> str:
    """Render the model-facing text for a successful call.

    ``structured_content`` stays the authoritative envelope; this only makes
    the text block readable.  A string payload is returned as-is because it is
    already prose (for example component source code).
    """
    payload = envelope.get("result")
    chosen = (mode or _text_mode()).lower()
    if chosen == "json":
        return json.dumps(envelope, ensure_ascii=False, separators=(",", ":"), default=str)
    if isinstance(payload, str):
        return payload
    if payload is None:
        return f"{tool}: ok"

    pretty = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    if chosen != "summary" and len(pretty) <= TEXT_FULL_LIMIT:
        return pretty

    lines = _summary_lines(tool, payload)
    preview = pretty
    if len(pretty) > TEXT_PREVIEW_LIMIT:
        preview = pretty[:TEXT_PREVIEW_LIMIT].rstrip() + "…"
    lines.extend(("", "preview:", preview))
    if len(pretty) > TEXT_PREVIEW_LIMIT:
        lines.append("full payload: structuredContent")
    return "\n".join(lines)


def _request_tag(rm: Any) -> str | None:
    """Read the tag the request manager assigned to this task's last call."""
    getter = getattr(rm, "current_request_tag", None)
    return getter() if callable(getter) else None


def _failure_result(envelope: dict[str, Any]) -> tuple[ToolResult, dict[str, Any]]:
    """Wrap a failed envelope in a ``ToolResult``.

    Only transport/execution failures are marked ``isError=true``.  Business
    failures (missing prefab, bad arguments, confirmation required, revision
    mismatch...) stay normal tool results with ``success=false`` and the
    structured ``error`` object, matching the official MCP's ``success:false``
    contract and preventing agents from retrying a business rejection as if the
    server had crashed.
    """
    out = dict(envelope)
    out["error"] = build_error(out)
    error = out["error"]

    text = out.get("result")
    if not isinstance(text, str):
        if text is None:
            text = error["message"]
        else:
            text = json.dumps(text, ensure_ascii=False, default=str)

    return (
        ToolResult(
            content=text,
            structured_content=out,
            is_error=error["code"] in TRANSPORT_ERROR_CODES,
        ),
        out,
    )


def _describe(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (list, tuple)):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _matches_type(expected: str, value: Any) -> bool:
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "string":
        return isinstance(value, str)
    if expected == "array":
        return isinstance(value, (list, tuple))
    if expected == "object":
        return isinstance(value, dict)
    return True


def validate_arguments(schema: Any, args: Any) -> list[str]:
    """Return the problems that would otherwise fail after a game round trip.

    The messages mirror ``src/lua/21_bridge_dispatch.lua`` so a caller reads the
    same wording whether the call was refused here or inside the game. Only the
    top level is checked, because the Lua dispatcher enforces exactly that.
    """
    if not isinstance(args, dict):
        return ["arguments must be an object"]
    if not isinstance(schema, dict):
        return []

    problems: list[str] = []
    properties = schema.get("properties")
    if isinstance(properties, dict):
        for key in args:
            if key not in properties:
                problems.append(f"unknown parameter: {key}")

    required = schema.get("required")
    if isinstance(required, list):
        for key in required:
            if args.get(key) is None:
                problems.append(f"{key} required")

    if isinstance(properties, dict):
        for key, value in args.items():
            declared = properties.get(key)
            if not isinstance(declared, dict) or value is None:
                continue
            expected = declared.get("type")
            if isinstance(expected, str) and not _matches_type(expected, value):
                problems.append(f"{key} must be a {expected} (got {_describe(value)})")
    return problems


def _error_envelope(code: str, message: str, outcome: str = "not_started") -> dict[str, Any]:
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


def _finish(
    rm: Any,
    td: Any,
    payload: dict[str, Any],
    result: Any,
    started: float,
) -> Any:
    tag = _request_tag(rm)

    if not isinstance(result, dict):
        result = {"success": True, "result": result}

    if result.get("success") is True:
        outcome: Any = result
        audit_envelope = result
    else:
        outcome, audit_envelope = _failure_result(result)

    duration_ms = (time.perf_counter() - started) * 1000
    emit_audit(format_audit_line(td.name, payload, audit_envelope, duration_ms, tag))
    return outcome


def _missing_required(td: Any, payload: dict[str, Any]) -> str | None:
    for param in getattr(td, "params", ()):
        if param.required and payload.get(param.name) is None:
            return f"{param.name} required"
    return None


def _refuse(rm: Any, td: Any, payload: dict[str, Any], message: str) -> Any:
    logger.warning("{}: refused before dispatch: {}", td.name, message)
    return _finish(
        rm,
        td,
        payload,
        _error_envelope("INVALID_PARAMS", message),
        time.perf_counter(),
    )


async def _invoke(rm: Any, td: Any, payload: dict[str, Any]) -> Any:
    """Run one tool call, audit it once, and map failures to MCP errors."""
    started = time.perf_counter()

    missing = _missing_required(td, payload)
    if missing is not None:
        return _refuse(rm, td, payload, missing)

    try:
        result = await rm.send_event(
            td.event,
            payload,
            timeout=float(td.timeout),
            mutating=not td.read_only,
        )
    except Exception as exc:  # never let a traceback become a silent success
        logger.opt(exception=exc).error("{}: handler raised before responding", td.name)
        result = {
            "success": False,
            "result": f"INTERNAL_ERROR: {exc}",
            "error": {
                "code": "INTERNAL_ERROR",
                "message": str(exc),
                "outcome": "failed",
                "retryable": False,
            },
        }

    return _finish(rm, td, payload, result, started)


def _annotated(base: str, description: str) -> str:
    """Wrap a rendered type so FastMCP forwards its description to clients."""
    if not description:
        return base
    return f"Annotated[{base}, Field(description={description!r})]"


_JSON_TYPES = {
    "str": "string",
    "int": "integer",
    "bool": "boolean",
    "list": "array",
    "dict": "object",
}


def native_schema(td: Any, unset: Any, script_source_type: type[Enum]) -> dict[str, Any]:
    """Advertise a native tool with omission, not a ``null`` union, for optionals.

    FastMCP renders every ``Optional[T]`` parameter as
    ``anyOf: [T, null]`` plus ``default: null``. That costs roughly forty
    characters per optional parameter on the 42-tool advertised surface, and it advertises
    a value the transport cannot carry: ``None`` is stripped from the outbound
    payload, so ``null`` only ever means "omitted". Declaring the bare type and
    keeping the parameter out of ``required`` says the same thing in less
    space and matches what a call actually accepts.
    """
    properties: dict[str, Any] = {}
    required: list[str] = []
    for param in td.params:
        declared: dict[str, Any] = {}
        if param.type == "enum":
            declared["type"] = "integer"
            declared["enum"] = [member.value for member in script_source_type]
        elif param.type in _JSON_TYPES:
            declared["type"] = _JSON_TYPES[param.type]
        if param.description:
            declared["description"] = param.description
        if param.required:
            required.append(param.name)
        else:
            default = handler_default(param, unset)
            if default is not None:
                declared["default"] = default.value if isinstance(default, Enum) else default
        properties[param.name] = declared

    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        schema["required"] = required
    return schema


def make_handler(
    td: Any,
    rm: Any,
    unset: Any,
    script_source_type: type[Enum],
) -> Callable[..., Any]:
    """Create an async handler whose signature mirrors the ToolDef params."""
    sig_parts: list[str] = []
    payload_parts: list[str] = []

    for p in td.params:
        ts = param_type_str(p)

        if p.required:
            sig_parts.append(f"{p.name}: {_annotated(ts, p.description)}")
        elif p.type == "enum":
            # enum defaults must render as ScriptSourceType.MEMBER (repr is invalid Python)
            annotated = _annotated(f"Optional[{ts}]", p.description)
            if p.default is unset:
                sig_parts.append(f"{p.name}: {annotated} = None")
            else:
                sig_parts.append(f"{p.name}: {annotated} = ScriptSourceType.{p.default.name}")
        else:
            default = handler_default(p, unset)
            sig_parts.append(
                f"{p.name}: {_annotated(f'Optional[{ts}]', p.description)} = {default!r}"
            )

        if p.type == "enum":
            if p.default is unset:
                payload_parts.append(
                    f'"{p.name}": {p.name}.value if {p.name} is not None else None'
                )
            else:
                payload_parts.append(f'"{p.name}": {p.name}.value')
        else:
            payload_parts.append(f'"{p.name}": {p.name}')

    params_str = ", ".join(sig_parts)
    payload_str = ", ".join(payload_parts)

    # Build source — exec with a carefully controlled namespace
    src = (
        f"async def {td.name}({params_str}) -> dict:\n"
        f"    return await _invoke(_rm, _td, {{{payload_str}}})\n"
    )

    ns: dict[str, Any] = {
        "_rm": rm,
        "_td": td,
        "_invoke": _invoke,
        "Annotated": Annotated,
        "Any": Any,
        "Field": Field,
        "Optional": Optional,
        "ScriptSourceType": script_source_type,
    }
    exec(src, ns)
    handler = ns[td.name]
    handler.__mcp_parameters__ = native_schema(td, unset, script_source_type)
    handler.__doc__ = td.description
    handler.__qualname__ = f"MiniWorldMCPPlugin.{td.name}"
    return handler


def make_bridged_handler(td: Any, rm: Any) -> Callable[..., Any]:
    """Wrap a catalog tool so FastMCP passes the caller's arguments through.

    The official modules are ``def.run(args)`` functions, so the handler keeps
    the caller's keyword arguments as one table.  Parameter validation is done
    by FastMCP publishing the catalog schema and by the Lua dispatcher, which
    rejects unknown keys and missing required keys with ``INVALID_PARAMS``.
    """

    async def handler(**kwargs: Any) -> Any:
        problems = validate_arguments(td.parameters, kwargs)
        if problems:
            return _refuse(rm, td, kwargs, "; ".join(problems))
        return await _invoke(rm, td, kwargs)

    handler.__name__ = td.name
    handler.__qualname__ = f"MiniWorldMCPPlugin.{td.name}"
    handler.__doc__ = td.description
    return handler


def make_bridged_tool(td: Any, rm: Any) -> FunctionTool:
    """Build a FastMCP tool whose advertised schema is the catalog's.

    FastMCP's own timeout is 10 s above the catalog deadline, like the native
    path, so the request manager returns a structured ``TIMEOUT`` first.
    """
    return FunctionTool(
        fn=make_bridged_handler(td, rm),
        name=td.name,
        description=td.description,
        parameters=td.parameters,
        annotations=ToolAnnotations(**td.annotations()),
        timeout=td.timeout + 10,
    )


class ResultRenderingMiddleware(Middleware):
    """Make the model-facing text readable without touching structured data.

    FastMCP serializes a returned dict as one compact JSON line in every
    content block.  Large game payloads (prefab trees, component catalogs,
    debug logs) are expensive to read that way, so successes are re-rendered
    as pretty JSON or a bounded summary.  Failures keep their existing
    ``CODE: message`` text.  ``structuredContent`` is never modified.
    """

    async def on_call_tool(self, context: Any, call_next: Any) -> Any:
        result = await call_next(context)
        if getattr(result, "is_error", False):
            return result

        structured = getattr(result, "structured_content", None)
        if not isinstance(structured, dict) or structured.get("success") is not True:
            return result

        content = getattr(result, "content", None) or []
        if not content or not isinstance(content[0], TextContent):
            return result
        # Leave a handler that produced its own prose alone; only replace the
        # JSON text FastMCP generated for a dict return.
        if not content[0].text.lstrip().startswith("{"):
            return result

        tool = str(getattr(context.message, "name", "<unknown>"))
        rendered = TextContent(type="text", text=render_success_text(tool, structured))
        # Preserve trailing non-text blocks (for example fgui_shot's image).
        result.content = [rendered, *content[1:]]
        return result


class FoldedAliasMiddleware(Middleware):
    """Route the 14 folded official tool names to their advertised replacement.

    The folded names are not advertised (``tools/list`` stays at 42), but a
    client migrating from the official MCP may still call them.  The rewrite
    happens before tool lookup, and the selector arguments are merged into the
    caller's arguments (they are never accepted from the caller).
    """

    def __init__(self, aliases: dict[str, dict[str, Any]]) -> None:
        self.aliases = aliases

    async def on_call_tool(self, context: Any, call_next: Any) -> Any:
        name = str(getattr(context.message, "name", ""))
        route = self.aliases.get(name)
        if route is None:
            return await call_next(context)
        arguments = dict(getattr(context.message, "arguments", None) or {})
        problems = validate_arguments(route.get("parameters"), arguments)
        if problems:
            message = "; ".join(problems)
            envelope = _error_envelope("INVALID_PARAMS", message)
            logger.warning("{}: refused folded alias before dispatch: {}", name, message)
            result, _ = _failure_result(envelope)
            emit_audit(format_audit_line(name, arguments, envelope, 0.0, None))
            return result
        arguments.update(route.get("inject") or {})
        message = context.message.model_copy(
            update={"name": route["target"], "arguments": arguments}
        )
        return await call_next(context.copy(message=message))


class ArgumentErrorMiddleware(Middleware):
    """Map FastMCP argument-binding failures onto the documented envelope.

    Without this hook a caller sees a raw pydantic dump (``2 validation errors
    for call[...]`` plus a docs URL) instead of the six-key ``error`` object
    every other failure carries, so the same client needs two parsers.
    """

    async def on_call_tool(self, context: Any, call_next: Any) -> Any:
        tool = str(getattr(context.message, "name", "<unknown>"))
        arguments = getattr(context.message, "arguments", None) or {}
        try:
            return await call_next(context)
        except ValidationError as exc:
            message = _binding_message(exc)
            logger.warning("{}: refused before dispatch: {}", tool, message)
            envelope = _error_envelope("INVALID_PARAMS", message)
            result, _ = _failure_result(envelope)
            emit_audit(format_audit_line(tool, arguments, envelope, 0.0, None))
            return result


def _binding_message(exc: Exception) -> str:
    for candidate in (exc, exc.__cause__, exc.__context__):
        errors = getattr(candidate, "errors", None)
        if not callable(errors):
            continue
        try:
            parts: list[str] = []
            for item in errors():
                location = item.get("loc") or ()
                name = ".".join(str(piece) for piece in location if piece != "call")
                detail = str(item.get("msg") or "invalid value")
                parts.append(f"{name}: {detail}" if name else detail)
            if parts:
                return "; ".join(parts)
        except Exception:  # pragma: no cover - never mask the caller's error
            continue
    text = str(exc).strip()
    return text.splitlines()[0] if text else "invalid arguments"
