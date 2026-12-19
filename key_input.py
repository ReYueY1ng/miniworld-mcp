"""Host-side keyboard input for the ``fgui`` facade (``action=key``).

The game runs under Wine on the same host as this plugin, so real X11 key
events via ``xdotool`` reach the game the way a keyboard does: the FGUI
``UGCCommon`` key listeners (the numeric keypad popup), engine global shortcuts
(Escape opens the right-side/pause menu), and native input widgets.  The Lua
bridge cannot synthesize those events.

``fgui_act op=back`` is different: it only calls
``MiniUIManager:OnAccelKey_Escape()`` and pops an FGUI frame from history.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

DEFAULT_DELAY_MS = 60
MAX_KEYS = 64
MAX_TEXT = 128
RUN_TIMEOUT_S = 3.0

ALLOWED_ARGS = frozenset({"key", "keys", "text", "delay_ms"})

_ALIASES = {
    "esc": "Escape",
    "escape": "Escape",
    "backspace": "BackSpace",
    "back_space": "BackSpace",
    "enter": "Return",
    "return": "Return",
    "tab": "Tab",
    "delete": "Delete",
    "del": "Delete",
    "space": "space",
    "spacebar": "space",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "home": "Home",
    "end": "End",
    "pageup": "Prior",
    "pagedown": "Next",
    "period": "period",
    "dot": "period",
    ".": "period",
    "minus": "minus",
    "-": "minus",
    "comma": "comma",
    ",": "comma",
    "slash": "slash",
    "/": "slash",
    "equal": "equal",
    "=": "equal",
    "plus": "plus",
    "+": "plus",
    "apostrophe": "apostrophe",
    "backslash": "backslash",
}

_MODIFIERS = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "shift": "shift",
    "alt": "alt",
    "meta": "super",
    "super": "super",
    "win": "super",
}


class XdotoolError(RuntimeError):
    pass


def _error(code: str, message: str) -> dict[str, Any]:
    return {
        "success": False,
        "result": f"{code}: {message}",
        "error": {
            "code": code,
            "message": message,
            "outcome": "failed",
            "retryable": False,
        },
    }


def _display() -> str:
    for name in ("MW_DISPLAY", "DISPLAY"):
        value = os.environ.get(name)
        if value and value.strip():
            return value.strip()
    if Path("/tmp/.X11-unix/X1").exists():
        return ":1"
    return ":0"


def _run(
    argv: list[str],
    display: str,
    *,
    timeout: float = RUN_TIMEOUT_S,
    stdin: bytes | None = None,
) -> subprocess.CompletedProcess[bytes]:
    env = dict(os.environ)
    env["DISPLAY"] = display
    try:
        return subprocess.run(
            argv,
            input=stdin,
            capture_output=True,
            timeout=timeout,
            check=False,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise XdotoolError(f"{argv[0]} {argv[1] if len(argv) > 1 else ''} timed out") from exc


def _stderr_text(proc: subprocess.CompletedProcess[bytes]) -> str:
    return proc.stderr.decode("utf-8", "replace").strip() or f"exit {proc.returncode}"


def _normalise_keysym(token: str) -> str:
    low = token.lower()
    if low in _ALIASES:
        return _ALIASES[low]
    if len(token) == 1:
        return token
    return token


def _normalise_key(spec: str) -> str:
    text = spec.strip()
    if not text:
        raise ValueError("empty key name")
    if len(text) > 32:
        raise ValueError(f"key name too long: {spec!r}")
    parts = text.split("+")
    if any(part == "" for part in parts):
        raise ValueError(f"bad key chord: {spec!r}")
    if len(parts) > 1:
        mods: list[str] = []
        for part in parts[:-1]:
            low = part.lower()
            if low not in _MODIFIERS:
                raise ValueError(f"unknown modifier in chord: {part!r}")
            mods.append(_MODIFIERS[low])
        return "+".join([*mods, _normalise_keysym(parts[-1])])
    return _normalise_keysym(text)


def _build_plan(args: dict[str, Any]) -> dict[str, Any]:
    unknown = sorted(set(args) - ALLOWED_ARGS)
    if unknown:
        raise ValueError(f"key action accepts key/keys/text/delay_ms, got: {', '.join(unknown)}")
    raw_keys: list[str] = []
    key = args.get("key")
    if key is not None:
        if not isinstance(key, str):
            raise ValueError("key must be a string")
        raw_keys.append(key)
    keys = args.get("keys")
    if keys is not None:
        if not isinstance(keys, list) or any(not isinstance(item, str) for item in keys):
            raise ValueError("keys must be a list of strings")
        raw_keys.extend(keys)
    if len(raw_keys) > MAX_KEYS:
        raise ValueError(f"too many keys ({len(raw_keys)} > {MAX_KEYS})")
    normalised = [_normalise_key(item) for item in raw_keys]

    text = args.get("text")
    if text is not None:
        if not isinstance(text, str):
            raise ValueError("text must be a string")
        if len(text) > MAX_TEXT:
            raise ValueError(f"text too long ({len(text)} > {MAX_TEXT})")
        if text == "":
            text = None

    delay = args.get("delay_ms", DEFAULT_DELAY_MS)
    if isinstance(delay, bool) or not isinstance(delay, int):
        raise ValueError("delay_ms must be an integer")
    if delay < 0 or delay > 1000:
        raise ValueError("delay_ms must be between 0 and 1000")

    if not normalised and text is None:
        raise ValueError("pass key, keys or text")
    return {"keys": normalised, "text": text, "delay_ms": delay}


def _find_window(xdotool_bin: str, display: str) -> int | None:
    override = os.environ.get("MW_GAME_WINDOW", "").strip()
    if override:
        if override.isdigit():
            return int(override)
        proc = _run([xdotool_bin, "search", "--onlyvisible", "--name", override], display)
    else:
        game_class = os.environ.get("MW_GAME_CLASS", "noace.exe")
        proc = _run([xdotool_bin, "search", "--onlyvisible", "--class", game_class], display)
    ids = [int(item) for item in proc.stdout.decode("ascii", "replace").split() if item.isdigit()]
    return ids[0] if ids else None


def _ensure_focus(xdotool_bin: str, display: str, window: int) -> str | None:
    proc = _run([xdotool_bin, "getactivewindow"], display)
    active = proc.stdout.decode("ascii", "replace").strip()
    if proc.returncode == 0 and active == str(window):
        return None
    activate = _run([xdotool_bin, "windowactivate", "--sync", str(window)], display, timeout=4.0)
    if activate.returncode != 0:
        return f"could not focus game window {window}: {_stderr_text(activate)}"
    proc = _run([xdotool_bin, "getactivewindow"], display)
    active = proc.stdout.decode("ascii", "replace").strip()
    if proc.returncode != 0 or active != str(window):
        return f"game window {window} is not active (active={active or 'none'})"
    return None


def _tap(xdotool_bin: str, display: str, key: str, delay_ms: int) -> None:
    hold_ms = max(30, min(delay_ms, 200))
    down = _run([xdotool_bin, "keydown", "--clearmodifiers", key], display)
    if down.returncode != 0:
        raise XdotoolError(f"keydown {key}: {_stderr_text(down)}")
    try:
        time.sleep(hold_ms / 1000.0)
    finally:
        up = _run([xdotool_bin, "keyup", "--clearmodifiers", key], display)
    if up.returncode != 0:
        raise XdotoolError(f"keyup {key}: {_stderr_text(up)}")
    time.sleep(delay_ms / 1000.0)


def _type_text(xdotool_bin: str, display: str, text: str, delay_ms: int) -> None:
    proc = _run(
        [xdotool_bin, "type", "--clearmodifiers", "--delay", str(delay_ms), "--file", "-"],
        display,
        stdin=text.encode("utf-8"),
    )
    if proc.returncode != 0:
        raise XdotoolError(f"type {text!r}: {_stderr_text(proc)}")


def press(args: dict[str, Any]) -> dict[str, Any]:
    try:
        plan = _build_plan(args)
    except ValueError as exc:
        return _error("INVALID_PARAMS", str(exc))

    xdotool_bin = shutil.which("xdotool")
    if xdotool_bin is None:
        return _error("TOOL_UNAVAILABLE", "xdotool is not installed on this host")
    display = _display()
    try:
        window = _find_window(xdotool_bin, display)
    except XdotoolError as exc:
        return _error("EXEC_FAILED", str(exc))
    if window is None:
        return _error(
            "NOT_FOUND",
            f"no visible game window on display {display} (set MW_GAME_WINDOW or MW_GAME_CLASS)",
        )
    try:
        focus_error = _ensure_focus(xdotool_bin, display, window)
        if focus_error is not None:
            return _error("EXEC_FAILED", focus_error)
        for key in plan["keys"]:
            _tap(xdotool_bin, display, key, plan["delay_ms"])
        if plan["text"] is not None:
            _type_text(xdotool_bin, display, plan["text"], plan["delay_ms"])
    except XdotoolError as exc:
        return _error("EXEC_FAILED", str(exc))

    result: dict[str, Any] = {
        "via": "xdotool",
        "display": display,
        "window": window,
        "keys": plan["keys"],
        "delay_ms": plan["delay_ms"],
    }
    if plan["text"] is not None:
        result["text"] = plan["text"]
    return {"success": True, "result": result}
