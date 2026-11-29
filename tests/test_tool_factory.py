"""Verify every ToolDef can produce a real async handler via exec.

This catches the enum-default bug class: `Param.default` renders into the
generated function signature, and enum members must render as
`ScriptSourceType.MEMBER`, not their repr (which is invalid Python).
"""

from __future__ import annotations

import asyncio
import importlib.util
import inspect
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from handler_factory import make_handler  # noqa: E402


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def td_mod():
    return _load("tool_defs")


@pytest.fixture(scope="module")
def rm_mod():
    return _load("request_manager")


def test_all_tools_generate_handlers(td_mod, rm_mod) -> None:
    """Every one of the 52 native ToolDefs (120 advertised in total) must generate."""
    rm = rm_mod.RequestManager()
    for td in td_mod.TOOL_DEFS:
        handler = make_handler(td, rm, td_mod._UNSET, td_mod.ScriptSourceType)
        assert callable(handler), f"{td.name} handler not callable"
        assert inspect.iscoroutinefunction(handler), f"{td.name} handler not async"
        sig = inspect.signature(handler)
        assert list(sig.parameters) == [p.name for p in td.params], (
            f"{td.name} signature params mismatch"
        )


def test_enum_default_renders_as_member(td_mod, rm_mod) -> None:
    """exec_ugc_code.script_source_type must default to DevScript and serialize to 3."""
    rm = rm_mod.RequestManager()
    td = next(t for t in td_mod.TOOL_DEFS if t.name == "exec_ugc_code")
    handler = make_handler(td, rm, td_mod._UNSET, td_mod.ScriptSourceType)
    sig = inspect.signature(handler)
    assert sig.parameters["script_source_type"].default is td_mod.ScriptSourceType.DevScript
    # enum value itself must be 2/3 (not a tuple — the original bug)
    assert td_mod.ScriptSourceType.DevTrigger.value == 2
    assert td_mod.ScriptSourceType.DevScript.value == 3
    assert td_mod.ScriptSourceType.Official.value == 1


def test_handler_payload_sends_all_fields(td_mod, rm_mod) -> None:
    """Payload must include every param (including None) — Lua side depends on it."""
    captured: dict = {}

    class FakeRM:
        async def send_event(self, event, data=None, timeout=30.0, *, mutating=True):  # noqa: ASYNC109
            captured["event"] = event
            captured["data"] = data
            return {"success": True, "result": "ok"}

    fake = FakeRM()
    td = next(t for t in td_mod.TOOL_DEFS if t.name == "save_component_code")
    handler = make_handler(td, fake, td_mod._UNSET, td_mod.ScriptSourceType)
    asyncio.run(handler(component_id="c1", content="print('hi')"))
    assert captured["event"] == "save_component_code"
    assert captured["data"]["component_id"] == "c1"
    assert "select_type" in captured["data"], "optional param must be in payload even when None"
    assert captured["data"]["select_type"] is None
    assert captured["data"]["check"] is True
    assert set(captured["data"]) == {p.name for p in td.params}
    assert len(captured["data"]) == 5, "the dropped bypass flag must not be sent"
