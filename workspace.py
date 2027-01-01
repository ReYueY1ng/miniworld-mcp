"""Host-side file access constrained to configured ``file_roots``.

Only this Python process touches the host filesystem; the game client still
receives plain code strings over the MWRC bridge.  Every path is resolved
(including symlinks) and must stay inside one of the configured roots, so a
caller cannot escape through ``..`` or a symlink.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import json
import os
import tempfile
from pathlib import Path
from typing import Any

SETTINGS_FILE = Path(__file__).with_name("settings.py")
_settings_cache: Any = None


class WorkspaceError(Exception):
    """A host-side file operation failed with a closed-set MCP error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def _settings() -> Any:
    global _settings_cache
    if _settings_cache is None:
        spec = importlib.util.spec_from_file_location("miniworld_mcp_settings", SETTINGS_FILE)
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load {SETTINGS_FILE}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _settings_cache = module
    return _settings_cache


def _plugin_dir() -> Path:
    return Path(__file__).resolve().parent


def _load_settings() -> Any:
    return _settings().load_settings(_plugin_dir())


def allowed_roots() -> tuple[Path, ...]:
    """Return the resolved directories host file operations may touch."""
    try:
        settings = _load_settings()
    except Exception:
        return ()
    roots: list[Path] = []
    for raw in settings.file_roots:
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = _plugin_dir() / candidate
        try:
            resolved = candidate.resolve(strict=False)
        except OSError:
            continue
        if resolved not in roots:
            roots.append(resolved)
    return tuple(roots)


def max_bytes() -> int:
    """Return the configured per-file size ceiling (falls back to 4 MiB)."""
    try:
        limit = int(_load_settings().file_max_bytes)
    except Exception:
        limit = 4 * 1024 * 1024
    return limit if limit > 0 else 4 * 1024 * 1024


def resolve_path(raw: Any) -> Path:
    """Parse ``raw`` into a path guaranteed to sit inside an allowed root.

    Relative paths resolve against the first configured root.  ``~`` expands
    first, and the final ``resolve()`` follows symlinks before containment is
    checked, so a link pointing outside the roots is refused.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise WorkspaceError("INVALID_PARAMS", "path must be a non-empty string")
    if "\x00" in raw:
        raise WorkspaceError("INVALID_PARAMS", "path must not contain NUL bytes")
    roots = allowed_roots()
    if not roots:
        raise WorkspaceError("INVALID_PARAMS", "no file_roots configured")
    candidate = Path(raw.strip()).expanduser()
    if not candidate.is_absolute():
        candidate = roots[0] / candidate
    try:
        resolved = candidate.resolve(strict=False)
    except OSError as exc:
        raise WorkspaceError("INVALID_PARAMS", f"cannot resolve path: {exc}") from exc
    if not any(resolved == root or root in resolved.parents for root in roots):
        raise WorkspaceError("INVALID_PARAMS", f"path is outside allowed file_roots: {raw}")
    return resolved


def require_confirm(confirm: Any, message: str) -> None:
    if confirm is not True:
        raise WorkspaceError("CONFIRM_REQUIRED", message)


def _encode_limited(text: str, label: str) -> bytes:
    if not isinstance(text, str):
        raise WorkspaceError("INVALID_PARAMS", f"{label} must be a string")
    try:
        data = text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise WorkspaceError("INVALID_PARAMS", f"{label} is not valid UTF-8: {exc}") from exc
    limit = max_bytes()
    if len(data) > limit:
        raise WorkspaceError(
            "INVALID_PARAMS",
            f"{label} is {len(data)} bytes; file_max_bytes limit is {limit}",
        )
    return data


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_text(raw: Any) -> dict[str, Any]:
    """Read a UTF-8 text file inside the allowed roots."""
    path = resolve_path(raw)
    if not path.exists():
        raise WorkspaceError("NOT_FOUND", f"file not found: {path}")
    if not path.is_file():
        raise WorkspaceError("INVALID_PARAMS", f"not a regular file: {path}")
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise WorkspaceError("EXEC_FAILED", f"cannot stat {path}: {exc}") from exc
    limit = max_bytes()
    if size > limit:
        raise WorkspaceError(
            "INVALID_PARAMS",
            f"file is {size} bytes; file_max_bytes limit is {limit}",
        )
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise WorkspaceError("EXEC_FAILED", f"cannot read {path}: {exc}") from exc
    try:
        content = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise WorkspaceError("INVALID_PARAMS", f"file is not valid UTF-8: {path}") from exc
    return {
        "path": str(path),
        "bytes": len(data),
        "sha256": _sha256(data),
        "content": content,
    }


def check_writable(raw: Any) -> Path:
    """Validate a write target before doing any work that could fail later."""
    path = resolve_path(raw)
    if path.exists() and path.is_dir():
        raise WorkspaceError("INVALID_PARAMS", f"path is a directory: {path}")
    return path


def write_text(raw: Any, content: Any) -> dict[str, Any]:
    """Write a UTF-8 text file atomically inside the allowed roots."""
    if not isinstance(content, str):
        raise WorkspaceError("INVALID_PARAMS", "content must be a string")
    data = _encode_limited(content, "content")
    path = check_writable(raw)
    existed = path.exists()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise WorkspaceError("EXEC_FAILED", f"cannot create directory for {path}: {exc}") from exc
    # Re-check after directory creation in case a parent was a symlink target.
    if not any(path == root or root in path.parents for root in allowed_roots()):
        raise WorkspaceError("INVALID_PARAMS", f"path is outside allowed file_roots: {raw}")
    tmp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=path.parent, prefix=".mcp-write-", delete=False
        ) as handle:
            tmp_name = handle.name
            handle.write(data)
        os.replace(tmp_name, path)
        tmp_name = None
    except OSError as exc:
        raise WorkspaceError("EXEC_FAILED", f"cannot write {path}: {exc}") from exc
    finally:
        if tmp_name is not None:
            with contextlib.suppress(OSError):
                os.unlink(tmp_name)
    return {
        "path": str(path),
        "bytes": len(data),
        "sha256": _sha256(data),
        "created": not existed,
        "overwritten": existed,
    }


def read_bytes(raw: Any, limit: int | None = None) -> dict[str, Any]:
    """Read a binary file inside the allowed roots (resource imports)."""
    path = resolve_path(raw)
    if not path.exists():
        raise WorkspaceError("NOT_FOUND", f"file not found: {path}")
    if not path.is_file():
        raise WorkspaceError("INVALID_PARAMS", f"not a regular file: {path}")
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise WorkspaceError("EXEC_FAILED", f"cannot stat {path}: {exc}") from exc
    ceiling = limit if limit is not None and limit > 0 else max_bytes()
    if size > ceiling:
        raise WorkspaceError(
            "INVALID_PARAMS",
            f"file is {size} bytes; limit is {ceiling}",
        )
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise WorkspaceError("EXEC_FAILED", f"cannot read {path}: {exc}") from exc
    return {
        "path": str(path),
        "bytes": len(data),
        "sha256": _sha256(data),
        "data": data,
    }


def read_json(raw: Any) -> dict[str, Any]:
    """Read and parse a JSON file inside the allowed roots."""
    loaded = read_text(raw)
    try:
        payload = json.loads(loaded["content"])
    except json.JSONDecodeError as exc:
        raise WorkspaceError(
            "INVALID_PARAMS",
            f"invalid JSON in {loaded['path']}: {exc.msg} (line {exc.lineno})",
        ) from exc
    return {
        "path": loaded["path"],
        "bytes": loaded["bytes"],
        "sha256": loaded["sha256"],
        "data": payload,
    }


def write_json(raw: Any, payload: Any) -> dict[str, Any]:
    """Write a pretty JSON document (UTF-8, trailing newline)."""
    try:
        text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    except (TypeError, ValueError) as exc:
        raise WorkspaceError("INVALID_PARAMS", f"payload is not JSON serializable: {exc}") from exc
    return write_text(raw, text)


def list_directory(raw: Any, limit: Any = 200) -> dict[str, Any]:
    """List one directory inside the allowed roots (non-recursive)."""
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
        raise WorkspaceError("INVALID_PARAMS", "limit must be an integer between 1 and 1000")
    path = resolve_path(raw) if raw not in (None, "") else _default_root()
    if not path.exists():
        raise WorkspaceError("NOT_FOUND", f"directory not found: {path}")
    if not path.is_dir():
        raise WorkspaceError("INVALID_PARAMS", f"not a directory: {path}")
    try:
        children = sorted(path.iterdir(), key=lambda child: child.name)
    except OSError as exc:
        raise WorkspaceError("EXEC_FAILED", f"cannot list {path}: {exc}") from exc
    total = len(children)
    entries: list[dict[str, Any]] = []
    for child in children[:limit]:
        entry: dict[str, Any] = {"name": child.name, "path": str(child)}
        try:
            stat = child.stat()
        except OSError:
            entry["type"] = "missing"
            entries.append(entry)
            continue
        if child.is_dir():
            entry["type"] = "directory"
        elif child.is_file():
            entry["type"] = "file"
            entry["size"] = stat.st_size
        else:
            entry["type"] = "other"
        entry["mtime"] = int(stat.st_mtime)
        entries.append(entry)
    return {
        "path": str(path),
        "entries": entries,
        "total": total,
        "returned": len(entries),
        "truncated": total > len(entries),
        "limit": limit,
    }


def _default_root() -> Path:
    roots = allowed_roots()
    if not roots:
        raise WorkspaceError("INVALID_PARAMS", "no file_roots configured")
    return roots[0]


def stat_path(raw: Any) -> dict[str, Any]:
    """Return metadata for a path inside the allowed roots (missing is ok)."""
    path = resolve_path(raw)
    try:
        stat = path.stat()
    except FileNotFoundError:
        return {"path": str(path), "exists": False}
    except OSError as exc:
        raise WorkspaceError("EXEC_FAILED", f"cannot stat {path}: {exc}") from exc
    result: dict[str, Any] = {
        "path": str(path),
        "exists": True,
        "size": stat.st_size,
        "mtime": int(stat.st_mtime),
    }
    if path.is_dir():
        result["type"] = "directory"
    elif path.is_file():
        result["type"] = "file"
        if stat.st_size <= max_bytes():
            with contextlib.suppress(OSError):
                result["sha256"] = _sha256(path.read_bytes())
    else:
        result["type"] = "other"
    return result
