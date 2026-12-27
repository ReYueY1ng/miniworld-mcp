"""Runtime configuration for the miniworld-mcp plugin.

Precedence, highest first:

1. ``MINIWORLD_MCP_*`` environment variables
2. legacy ``MWRC_MCP_*`` environment variables
3. ``config.json`` next to this module (or ``MINIWORLD_MCP_CONFIG``)
4. built-in defaults

The file is optional: a missing file falls back to defaults.  Present files
are validated strictly, so a typo in ``port`` or an unknown key is reported as
a configuration error instead of crashing the plugin.
"""

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NamedTuple

CONFIG_NAME = "config.json"
TEXT_MODES = ("auto", "summary", "json")
DEFAULT_FILE_MAX_BYTES = 4 * 1024 * 1024
DEFAULT_AUDIT_FILE = "logs/audit.jsonl"

DEFAULTS: dict[str, Any] = {
    "host": "127.0.0.1",
    "port": 11460,
    "token": "",
    "allowed_hosts": (),
    "allow_global_exec": False,
    "text": "auto",
    "file_roots": (str(Path.home()),),
    "file_max_bytes": DEFAULT_FILE_MAX_BYTES,
    "audit_file": DEFAULT_AUDIT_FILE,
    "audit_console": False,
}

_ENV_NAMES: dict[str, tuple[str, ...]] = {
    "host": ("MINIWORLD_MCP_HOST", "MWRC_MCP_HOST"),
    "port": ("MINIWORLD_MCP_PORT", "MWRC_MCP_PORT"),
    "token": ("MINIWORLD_MCP_TOKEN", "MWRC_MCP_TOKEN"),
    "allowed_hosts": ("MINIWORLD_MCP_ALLOWED_HOSTS", "MWRC_MCP_ALLOWED_HOSTS"),
    "allow_global_exec": (
        "MINIWORLD_MCP_ALLOW_GLOBAL_EXEC",
        "MWRC_MCP_ALLOW_GLOBAL_EXEC",
    ),
    "text": ("MINIWORLD_MCP_TEXT", "MWRC_MCP_TEXT"),
    "file_roots": ("MINIWORLD_MCP_FILE_ROOTS", "MWRC_MCP_FILE_ROOTS"),
    "file_max_bytes": ("MINIWORLD_MCP_FILE_MAX_BYTES", "MWRC_MCP_FILE_MAX_BYTES"),
    "audit_file": ("MINIWORLD_MCP_AUDIT_FILE", "MWRC_MCP_AUDIT_FILE"),
    "audit_console": ("MINIWORLD_MCP_AUDIT_CONSOLE", "MWRC_MCP_AUDIT_CONSOLE"),
}

_CONFIG_ENV_NAMES = ("MINIWORLD_MCP_CONFIG", "MWRC_MCP_CONFIG")


class SettingsError(ValueError):
    """Raised when a config file or environment value is invalid."""


class Settings(NamedTuple):
    host: str = "127.0.0.1"
    port: int = 11460
    token: str = ""
    allowed_hosts: tuple[str, ...] = ()
    allow_global_exec: bool = False
    text: str = "auto"
    config_path: Path = Path(CONFIG_NAME)
    config_loaded: bool = False
    file_roots: tuple[str, ...] = (str(Path.home()),)
    file_max_bytes: int = DEFAULT_FILE_MAX_BYTES
    audit_file: str = DEFAULT_AUDIT_FILE
    audit_console: bool = False


def _resolve_config_path(base_dir: Path, env: Mapping[str, str]) -> Path:
    for name in _CONFIG_ENV_NAMES:
        raw = env.get(name, "").strip()
        if raw:
            path = Path(raw).expanduser()
            return path if path.is_absolute() else base_dir / path
    return base_dir / CONFIG_NAME


def _validate_config(raw: Any, path: Path) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise SettingsError(f"{path}: config must be a JSON object")
    unknown = sorted(set(raw) - set(DEFAULTS))
    if unknown:
        raise SettingsError(f"{path}: unknown key(s): {', '.join(unknown)}")

    values: dict[str, Any] = {}
    for key, value in raw.items():
        if key == "host":
            if not isinstance(value, str) or not value.strip():
                raise SettingsError(f"{path}: host must be a non-empty string")
            values[key] = value.strip()
        elif key == "port":
            if isinstance(value, bool) or not isinstance(value, int):
                raise SettingsError(f"{path}: port must be an integer")
            if not 0 <= value <= 65535:
                raise SettingsError(f"{path}: port must be between 0 and 65535")
            values[key] = value
        elif key == "token":
            if not isinstance(value, str):
                raise SettingsError(f"{path}: token must be a string")
            values[key] = value.strip()
        elif key == "allowed_hosts":
            if not isinstance(value, (list, tuple)) or any(
                not isinstance(item, str) for item in value
            ):
                raise SettingsError(f"{path}: allowed_hosts must be an array of strings")
            values[key] = tuple(item.strip() for item in value if item.strip())
        elif key == "allow_global_exec":
            if not isinstance(value, bool):
                raise SettingsError(f"{path}: allow_global_exec must be true or false")
            values[key] = value
        elif key == "text":
            if not isinstance(value, str) or value.strip().lower() not in TEXT_MODES:
                raise SettingsError(f"{path}: text must be one of {', '.join(TEXT_MODES)}")
            values[key] = value.strip().lower()
        elif key == "file_roots":
            if not isinstance(value, (list, tuple)) or any(
                not isinstance(item, str) for item in value
            ):
                raise SettingsError(f"{path}: file_roots must be an array of strings")
            values[key] = tuple(item.strip() for item in value if item.strip())
        elif key == "file_max_bytes":
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise SettingsError(f"{path}: file_max_bytes must be a positive integer")
            values[key] = value
        elif key == "audit_file":
            if not isinstance(value, str):
                raise SettingsError(f"{path}: audit_file must be a string")
            values[key] = value.strip()
        elif key == "audit_console":
            if not isinstance(value, bool):
                raise SettingsError(f"{path}: audit_console must be true or false")
            values[key] = value
    return values


def _read_config(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SettingsError(f"{path}: cannot read config: {exc}") from exc
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SettingsError(f"{path}: invalid JSON: {exc.msg} (line {exc.lineno})") from exc
    return _validate_config(raw, path)


def _first_env(env: Mapping[str, str], *names: str) -> tuple[str, str] | None:
    for name in names:
        if name in env:
            return name, env[name]
    return None


def _apply_environment(values: dict[str, Any], env: Mapping[str, str]) -> None:
    found = _first_env(env, *_ENV_NAMES["host"])
    if found is not None:
        name, raw = found
        host = raw.strip()
        if not host:
            raise SettingsError(f"{name} must be a non-empty string")
        values["host"] = host

    found = _first_env(env, *_ENV_NAMES["port"])
    if found is not None:
        name, raw = found
        try:
            port = int(raw.strip())
        except ValueError as exc:
            raise SettingsError(f"{name} must be an integer 0..65535: {raw!r}") from exc
        if not 0 <= port <= 65535:
            raise SettingsError(f"{name} must be between 0 and 65535: {port}")
        values["port"] = port

    found = _first_env(env, *_ENV_NAMES["token"])
    if found is not None:
        _, raw = found
        values["token"] = raw.strip()

    found = _first_env(env, *_ENV_NAMES["allowed_hosts"])
    if found is not None:
        _, raw = found
        values["allowed_hosts"] = tuple(item.strip() for item in raw.split(",") if item.strip())

    found = _first_env(env, *_ENV_NAMES["allow_global_exec"])
    if found is not None:
        _, raw = found
        values["allow_global_exec"] = raw.strip().lower() in {"1", "true", "yes", "on"}

    found = _first_env(env, *_ENV_NAMES["text"])
    if found is not None:
        _, raw = found
        mode = raw.strip().lower()
        values["text"] = mode if mode in TEXT_MODES else "auto"

    found = _first_env(env, *_ENV_NAMES["file_roots"])
    if found is not None:
        _, raw = found
        parts = [piece.strip() for piece in raw.replace(",", os.pathsep).split(os.pathsep)]
        values["file_roots"] = tuple(piece for piece in parts if piece)

    found = _first_env(env, *_ENV_NAMES["file_max_bytes"])
    if found is not None:
        name, raw = found
        try:
            limit = int(raw.strip())
        except ValueError as exc:
            raise SettingsError(f"{name} must be a positive integer: {raw!r}") from exc
        if limit <= 0:
            raise SettingsError(f"{name} must be positive: {limit}")
        values["file_max_bytes"] = limit

    found = _first_env(env, *_ENV_NAMES["audit_file"])
    if found is not None:
        _, raw = found
        values["audit_file"] = raw.strip()

    found = _first_env(env, *_ENV_NAMES["audit_console"])
    if found is not None:
        _, raw = found
        values["audit_console"] = raw.strip().lower() in {"1", "true", "yes", "on"}


def load_settings(
    base_dir: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Settings:
    """Read ``config.json`` and apply environment overrides."""
    plugin_dir = Path(base_dir) if base_dir is not None else Path(__file__).resolve().parent
    environ = os.environ if env is None else env
    path = _resolve_config_path(plugin_dir, environ)
    configured = _read_config(path)

    values = dict(DEFAULTS)
    values.update(configured)
    _apply_environment(values, environ)
    return Settings(
        host=values["host"],
        port=values["port"],
        token=values["token"],
        allowed_hosts=tuple(values["allowed_hosts"]),
        allow_global_exec=bool(values["allow_global_exec"]),
        text=values["text"],
        config_path=path,
        config_loaded=path.exists(),
        file_roots=tuple(values["file_roots"]),
        file_max_bytes=int(values["file_max_bytes"]),
        audit_file=str(values["audit_file"]),
        audit_console=bool(values["audit_console"]),
    )


def audit_file_path(
    base_dir: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Path | None:
    """Resolve ``audit_file`` to an absolute path; empty means disabled."""
    plugin_dir = Path(base_dir) if base_dir is not None else Path(__file__).resolve().parent
    try:
        settings = load_settings(plugin_dir, env)
    except SettingsError:
        return None
    raw = settings.audit_file
    if not raw:
        return None
    path = Path(raw).expanduser()
    return path if path.is_absolute() else plugin_dir / path


def text_mode(base_dir: str | Path | None = None) -> str:
    """Best-effort text mode for a per-call renderer; invalid config -> auto."""
    try:
        return load_settings(base_dir).text
    except SettingsError:
        return "auto"


def global_exec_enabled(base_dir: str | Path | None = None) -> bool:
    """Best-effort mode=global switch for a per-call handler; errors disable it."""
    try:
        return load_settings(base_dir).allow_global_exec
    except SettingsError:
        return False
