"""Key/chord planning for the ``fgui`` facade (``action=key``).

All three transports dispatch inside the game client (``38_ui_key.lua``):
``engine`` feeds a synthetic Rainbow::InputEvent to ClientCurGame:OnInputEvent,
``win_post_message`` posts WM_KEYDOWN/WM_KEYUP to the game window (Windows or
Wine only), and ``lua`` fires the Lua UI key listeners manually.  This module
only normalises key names/chords and validates arguments before the bridge
call.

``fgui_act op=back`` is different: it only calls
``MiniUIManager:OnAccelKey_Escape()`` and pops an FGUI frame from history.
"""

from __future__ import annotations

from typing import Any

VIA_VALUES = ("engine", "win_post_message", "lua")
MAX_KEYS = 64
MAX_TEXT = 128

ALLOWED_ARGS = frozenset({"key", "keys", "text"})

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


def _normalise_keysym(token: str) -> str:
    return _ALIASES.get(token.lower(), token)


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


def build_plan(args: dict[str, Any]) -> dict[str, Any]:
    unknown = sorted(set(args) - ALLOWED_ARGS)
    if unknown:
        raise ValueError(f"key action accepts key/keys/text, got: {', '.join(unknown)}")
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

    if not normalised and text is None:
        raise ValueError("pass key, keys or text")
    return {"keys": normalised, "text": text}
