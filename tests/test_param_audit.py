"""The audit checks one direction only: every ``args.*`` read is declared.

It walks ``src/lua/*.lua`` registration calls, extracts each handler's own
body (balanced parentheses, strings/comments skipped) and compares the
``args.<name>`` reads against the matching ``ToolDef`` in ``tool_defs.py``.
It cannot detect the reverse mismatch - a parameter the tool advertises but
never reads - so each implemented parameter's behaviour is asserted by the
tests below instead.  Several legacy aliases are deliberately kept for
compatibility; they are listed explicitly so the allowlist stays reviewable.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
TOOL_DEFS_PATH = PLUGIN_ROOT / "tool_defs.py"
LUA_DIR = PLUGIN_ROOT / "src" / "lua"
CLIENT_LUA = PLUGIN_ROOT / "client.lua"

# Legacy argument aliases kept for already-published callers.  Each entry is
# (tool name, alias) and documents which declared parameter it stands in for.
ALIASES: dict[str, set[str]] = {
    # delete_prefab accepts uuid or its old prefab_uuid spelling.
    "delete_prefab": {"prefab_uuid"},
    # create_script_component/create_trigger_component accept uuid (alias of
    # uiid) and camelCase displayName (alias of display_name).
    "create_script_component": {"uuid", "displayName"},
    "create_trigger_component": {"uuid", "displayName"},
    # read_debug_log keeps its pre-refactor head_title spelling; the debug-log
    # field cleanup is explicitly out of this plan's scope.
    "read_debug_log": {"head_title"},
    # Internal flag sent only by the delete_asset kind=prefab fallback: it must
    # never delete a resource whose type is not PREFAB.
    "delete_resource": {"_prefab_only"},
}

_REGISTER_RE = re.compile(r"MiniWorldMCP\.register\(\s*'([\w]+)'")
_ARG_READ_RE = re.compile(r"args\.([A-Za-z_]\w*)")


def _load_tool_defs(path: Path = TOOL_DEFS_PATH) -> dict[str, list[str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    tools: dict[str, list[str]] = {}
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "ToolDef"
        ):
            continue
        name: str | None = None
        params: list[str] = []
        for kw in node.keywords:
            if kw.arg == "name" and isinstance(kw.value, ast.Constant):
                name = str(kw.value.value)
            elif kw.arg == "params" and isinstance(kw.value, ast.Tuple):
                for elt in kw.value.elts:
                    if (
                        isinstance(elt, ast.Call)
                        and isinstance(elt.func, ast.Name)
                        and elt.func.id == "Param"
                        and elt.args
                        and isinstance(elt.args[0], ast.Constant)
                    ):
                        params.append(str(elt.args[0].value))
                    elif (
                        isinstance(elt, ast.Starred)
                        and isinstance(elt.value, ast.Call)
                        and isinstance(elt.value.func, ast.Name)
                        and elt.value.func.id == "_node_selector_params"
                    ):
                        params.extend(["node_uuid", "node_path", "node_index", "node_name"])
                    elif (
                        isinstance(elt, ast.Starred)
                        and isinstance(elt.value, ast.Call)
                        and isinstance(elt.value.func, ast.Name)
                        and elt.value.func.id == "_visualcode_context_params"
                    ):
                        params.extend(["uiid", "actor_type", "workspace_id"])
        if name:
            tools[name] = params
    return tools


def _register_bodies(text: str) -> list[tuple[str, str]]:
    """Return ``(tool_name, handler_source)`` for every register call.

    The body is the text inside ``MiniWorldMCP.register(...)`` with balanced
    parentheses; helper functions defined after a registration therefore do
    not leak their ``args`` reads into the previous tool's audit.
    """
    bodies: list[tuple[str, str]] = []
    for match in _REGISTER_RE.finditer(text):
        start = text.index("(", match.start())
        depth = 0
        i = start
        n = len(text)
        while i < n:
            char = text[i]
            if char in "'\"":
                quote = char
                i += 1
                while i < n:
                    if text[i] == "\\":
                        i += 2
                        continue
                    if text[i] == quote:
                        break
                    i += 1
            elif text.startswith("--", i):
                newline = text.find("\n", i)
                i = n if newline < 0 else newline
            elif text.startswith("[[", i):
                closing = text.find("]]", i + 2)
                i = n if closing < 0 else closing + 1
            elif char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        bodies.append((match.group(1), text[start + 1 : i]))
    return bodies


def audit(plugin_root: Path = PLUGIN_ROOT) -> list[str]:
    """Return one message per undeclared ``args.<name>`` read."""
    tools = _load_tool_defs(plugin_root / "tool_defs.py")
    violations: list[str] = []
    for lua_path in sorted((plugin_root / "src" / "lua").glob("*.lua")):
        text = lua_path.read_text(encoding="utf-8")
        for tool_name, body in _register_bodies(text):
            declared = set(tools.get(tool_name, ()))
            allowed = declared | ALIASES.get(tool_name, set())
            for read in sorted(set(_ARG_READ_RE.findall(body))):
                if read not in allowed:
                    violations.append(f"{lua_path.name}: {tool_name} reads undeclared args.{read}")
    return violations


def test_audit_returns_no_undeclared_reads() -> None:
    violations = audit()
    assert not violations, "\n".join(violations)


def test_audit_fails_on_a_scratch_undeclared_read(tmp_path: Path) -> None:
    """Failure QA: a scratch copy with an undeclared read must be named."""
    scratch = tmp_path / "plugin"
    (scratch / "src" / "lua").mkdir(parents=True)
    (scratch / "tool_defs.py").write_text(TOOL_DEFS_PATH.read_text(encoding="utf-8"))
    undeclared = "base" + "_name"
    source = (LUA_DIR / "14_tools_component_assets.lua").read_text(encoding="utf-8")
    mutated = source.replace(
        "local displayName = args.display_name or args.displayName or args.name",
        f"local displayName = args.{undeclared} or args.display_name",
        1,
    )
    assert mutated != source
    (scratch / "src" / "lua" / "14_tools_component_assets.lua").write_text(
        mutated, encoding="utf-8"
    )

    violations = audit(scratch)

    assert any(
        "create_script_component" in message and f"args.{undeclared}" in message
        for message in violations
    ), violations


# ---------------------------------------------------------------------------
# Behaviour: the implemented parameters really reach the Lua handler.
# ---------------------------------------------------------------------------

FIXTURE_LUA = r"""
local F = {}

local function make_node(uuid)
    local component = {
        __name__ = "Script", name = "Script", displayName = "Script", properties = {},
    }
    function component:GetProperty(name)
        for _, prop in ipairs(self.properties) do
            if prop.name == name then return prop end
        end
        return nil
    end
    local node = {
        uuid = uuid,
        name = "Root",
        children = {},
        components = { component },
    }
    function node:GetComponentByName(name)
        for _, comp in ipairs(self.components) do
            if comp.__name__ == name then return comp end
        end
        return nil
    end
    return node
end

function F.install(engine)
    engine.ScenePrefabMgr.GetPrefabByUUID = function(self, libdir, uuid)
        return engine.prefabs[uuid]
    end
    return engine
end

function F.new_prefab(engine, uuid)
    local prefab = { uuid = uuid, name = "P", root = make_node(uuid .. "-root") }
    engine.prefabs[uuid] = prefab
    return prefab, prefab.root
end

function F.add_array(node, recorder)
    local property = { name = "items", __type__ = "Array", value = {} }
    function property:CreateItem(index)
        local item = { __type__ = "CustomData" }
        if index then
            table.insert(self.value, index, item)
        else
            self.value[#self.value + 1] = item
        end
        return item
    end
    function property:SetItemValue(index, value)
        recorder.set_value = value
        if self.value[index] then self.value[index].value = value end
        return true
    end
    function property:SetItemMemberValue(index, key, value)
        recorder.members = recorder.members or {}
        recorder.members[key] = value
        if self.value[index] then
            self.value[index].value = self.value[index].value or {}
            self.value[index].value[key] = value
        end
        return true
    end
    node.components[1].properties[#node.components[1].properties + 1] = property
    return property
end

function F.components_mgr()
    local mgr = { scriptInfo = {}, calls = {} }
    function mgr:AddMapScriptInfo(uiid, sourceType, selectType, displayName)
        self.calls.add = { uiid = uiid, sourceType = sourceType, displayName = displayName }
    end
    function mgr:CreateScriptDefalutFile(uiid, selectType, displayName)
        self.calls.default_file = { uiid = uiid, displayName = displayName }
    end
    function mgr:SaveScript(uiid, content, selectType, displayName)
        self.calls.save = { uiid = uiid, content = content, displayName = displayName }
    end
    function mgr:CreateDisplayName(name, objType)
        self.calls.display_name_arg = name
        return "auto_" .. tostring(name)
    end
    return mgr
end

function F.resource_mgr(data)
    local mgr = { datas = data or {} }
    function mgr:GetResDataByuuid(uuid)
        return self.datas[uuid]
    end
    return mgr
end

return F
"""


@pytest.fixture
def client(lua_runtime: Any, fake_engine: Any) -> SimpleNamespace:
    fake_engine.WorldMgr.world_id = 0
    fake_engine.install(lua_runtime.globals())
    fixture = lua_runtime.execute(FIXTURE_LUA)
    fixture.install(fake_engine)
    lua_runtime.execute(
        "package.loaded['cjson'] = {"
        " encode = function() return '{}' end,"
        " decode = function() return {} end }"
    )
    mw = lua_runtime.execute(CLIENT_LUA.read_text(encoding="utf-8"), name="client.lua")
    lua_runtime.globals().MiniWorldMCP = mw
    return SimpleNamespace(lua=lua_runtime, mw=mw, fixture=fixture, engine=fake_engine)


def _dispatch(client: SimpleNamespace, tool: str, args: dict) -> Any:
    return client.mw.dispatch(tool, client.lua.table_from(args))


def _dispatch_lua(client: SimpleNamespace, tool: str, args_expr: str) -> Any:
    return client.mw.dispatch(tool, client.lua.eval(args_expr))


def test_array_op_add_applies_value(client: SimpleNamespace) -> None:
    _prefab, node = client.fixture.new_prefab(client.engine, "p-arr")
    recorder = client.lua.table()
    client.fixture.add_array(node, recorder)

    result = _dispatch_lua(
        client,
        "array_op",
        "{ prefab_uuid = 'p-arr', node_uuid = '"
        + node.uuid
        + "', component_name = 'Script', property_name = 'items', "
        "action = 'add', value = { speed = 9 }, libdir = 'lib' }",
    )

    assert result.success is True, result.result
    assert result.result.value_applied is True
    assert recorder.members.speed == 9
    assert result.result.array.total == 1


def test_list_resources_uuid_returns_single_resource(client: SimpleNamespace) -> None:
    client.lua.execute(
        "RESOURCE_DATA = { ['uid-1'] = { resourceID = 'uid-1', resourceName = 'Rock', "
        "  assetType = 3, fileData = 'raw-bytes' } }"
    )
    client.engine.instances["ResourceDataMgr"] = client.fixture.resource_mgr(
        client.lua.globals().RESOURCE_DATA
    )

    result = _dispatch(client, "list_resources", {"uuid": "uid-1", "include_fileData": True})

    assert result.success is True, result.result
    assert result.result.found is True
    assert result.result.resource.uuid == "uid-1"
    assert result.result.resource.name == "Rock"
    assert result.result.fileData == "raw-bytes"

    plain = _dispatch(client, "list_resources", {"uuid": "uid-1"})
    assert plain.result.fileData is None


def test_list_resources_uuid_missing_reports_not_found(client: SimpleNamespace) -> None:
    client.engine.instances["ResourceDataMgr"] = client.fixture.resource_mgr(client.lua.table())

    result = _dispatch(client, "list_resources", {"uuid": "nope"})

    assert result.success is True
    assert result.result.found is False
    assert result.result.uuid == "nope"


def _script_globals(client: SimpleNamespace) -> Any:
    lua = client.lua
    lua.execute(
        "UgcAssetType = { SCRIPT = 7, TRIGGER = 8 } "
        "ComponentSourceType = { ScriptDev = 1, TriggerDev = 2 } "
        "ObjType = { World = 1, Entity = 2 } "
        "ComponentRunEnv = { RunAndEdit = 1, OnlyEdit = 2, OnlyRun = 3 }"
    )
    mgr = client.fixture.components_mgr()
    common = lua.table(
        CreateTriggerScriptID=lambda _self: "cmp-script-1",
        CreateTriggerActorID=lambda _self: "cmp-trigger-1",
    )
    client.engine.instances["ComponentsMgr"] = mgr
    client.engine.instances["UGCCommon"] = common
    return mgr


def test_create_script_component_reads_display_name(client: SimpleNamespace) -> None:
    mgr = _script_globals(client)

    result = _dispatch(
        client,
        "create_script_component",
        {"display_name": "Nice Script", "objType": 1},
    )

    assert result.success is True, result.result
    assert result.result.component.displayName == "Nice Script"
    assert mgr.calls.add.displayName == "Nice Script"


def test_create_script_component_falls_back_to_name(client: SimpleNamespace) -> None:
    _script_globals(client)

    result = _dispatch(client, "create_script_component", {"name": "fallback", "objType": 1})

    assert result.success is True, result.result
    assert result.result.component.displayName == "fallback"


def test_create_trigger_component_reads_display_name(client: SimpleNamespace) -> None:
    mgr = _script_globals(client)
    client.lua.execute(
        "VisualCodeDef = { ActorToObjType = 100 } "
        "VisualCodeInterface = { OpenVisualCode = function(self, param) return true end }"
    )
    client.engine.instances["VisualCodeInterface"] = client.lua.globals().VisualCodeInterface

    result = _dispatch(
        client,
        "create_trigger_component",
        {"display_name": "Nice Trigger", "objType": 1, "open_editor": True},
    )

    assert result.success is True, result.result
    assert result.result.component.displayName == "Nice Trigger"
    assert mgr.calls.add.displayName == "Nice Trigger"


def _install_accept_stubs(client: SimpleNamespace, *, refers: bool = False) -> Any:
    lua = client.lua
    lua.execute("ACCEPT_CALLS = {}")
    lua.execute(
        "MiniWorldMCP.tools.validate_prefab = function(args) "
        "  return { success = true, result = { ok = true, "
        "    counts = { errors = 0, warnings = 0 } } } "
        "end"
    )
    lua.execute(
        "MiniWorldMCP.tools.wait_saved = function(args) "
        "  return { success = true, result = { ready = true, found = true } } "
        "end"
    )
    lua.execute(
        "MiniWorldMCP.tools.list_nodes = function(args) "
        "  ACCEPT_CALLS.list_nodes = (ACCEPT_CALLS.list_nodes or 0) + 1 "
        "  return { success = true, result = { root_uuid = 'root', total = 1 } } "
        "end"
    )
    lua.execute(
        "MiniWorldMCP.tools.list_node_components = function(args) "
        "  ACCEPT_CALLS.components = (ACCEPT_CALLS.components or 0) + 1 "
        "  return { success = true, result = { total = 1, "
        "    components = { { name = 'Transform' } } } } "
        "end"
    )
    if refers:
        lua.execute(
            "MiniWorldMCP.tools.find_prefab_refers = function(args) "
            "  ACCEPT_CALLS.refers = (ACCEPT_CALLS.refers or 0) + 1 "
            "  return { success = false, result = 'refers unavailable' } "
            "end"
        )
    else:
        lua.execute(
            "MiniWorldMCP.tools.find_prefab_refers = function(args) "
            "  ACCEPT_CALLS.refers = (ACCEPT_CALLS.refers or 0) + 1 "
            "  return { success = true, result = { total = 0, refers = {} } } "
            "end"
        )
    return lua.globals().ACCEPT_CALLS


def test_accept_prefab_include_components_false_skips_structure(
    client: SimpleNamespace,
) -> None:
    calls = _install_accept_stubs(client)

    result = _dispatch(
        client,
        "accept_prefab",
        {"uuid": "p-1", "include_components": False},
    )

    assert result.success is True
    assert calls.list_nodes is None
    assert calls.components is None


def test_accept_prefab_include_components_checks_expected(client: SimpleNamespace) -> None:
    calls = _install_accept_stubs(client)

    result = _dispatch_lua(
        client,
        "accept_prefab",
        "{ uuid = 'p-1', expected = { components = { 'Script' } } }",
    )

    assert result.success is True
    assert calls.list_nodes == 1
    assert calls.components == 1
    checks = result.result.checks
    expected_check = next(
        check
        for check in (checks[i] for i in range(1, len(checks) + 1))
        if check.name == "expected_components"
    )
    assert expected_check.ok is False
    assert expected_check.missing[1] == "Script"


def test_accept_prefab_preset_id_merges_acceptance(client: SimpleNamespace) -> None:
    _install_accept_stubs(client)
    client.lua.execute(
        "PRESETS = { p1 = { id = 'p1', kind = 'prefab', "
        "  acceptance = { expected_components = { 'Script' }, ui_hint = 'panel' } } } "
        "package.preload['luascript.ugc.mcp.tools.PrefabPresetDef'] = function() "
        "  return { Find = function(id) return PRESETS[id] end } "
        "end"
    )

    result = _dispatch(client, "accept_prefab", {"uuid": "p-1", "preset_id": "p1"})

    assert result.success is True
    assert result.result.expected.components[1] == "Script"
    assert result.result.expected.ui_hint == "panel"


def test_accept_resources_by_prefix_forwards_dedupe_and_strict(
    client: SimpleNamespace,
) -> None:
    _install_accept_stubs(client, refers=True)
    client.lua.execute(
        "LIST_CALLS = {} "
        "MiniWorldMCP.tools.list_resources = function(args) "
        "  LIST_CALLS.dedupe = args.dedupe "
        "  return { success = true, result = { resources = { "
        "    { uuid = 'p-1', name = 'P', assetType = 'PREFAB' } }, total = 1 } } "
        "end"
    )

    result = _dispatch(
        client,
        "accept_resources_by_prefix",
        {"name_prefix": "P", "dedupe": False, "strict": True},
    )

    assert result.success is True
    assert client.lua.globals().LIST_CALLS.dedupe is False
    assert result.result.summary.manual_required == 1
    assert result.result.ok is False


def test_create_from_preset_runs_accept_and_wait_saved(client: SimpleNamespace) -> None:
    lua = client.lua
    lua.execute(
        "PRESETS = { mk = { id = 'mk', kind = 'prefab', root = {}, "
        "  create = { tool = 'fake_create', args = {} } } } "
        "package.preload['luascript.ugc.mcp.tools.PrefabPresetDef'] = function() "
        "  return { Find = function(id) return PRESETS[id] end } "
        "end "
        "MiniWorldMCP.tools.fake_create = function(args) "
        "  return { success = true, result = { prefab = { uuid = 'p-1' } } } "
        "end "
        "MiniWorldMCP.tools.list_nodes = function(args) "
        "  return { success = true, result = { root_uuid = 'root', total = 1 } } "
        "end "
        "PRESET_CALLS = {} "
        "MiniWorldMCP.tools.accept_prefab = function(args) "
        "  PRESET_CALLS.accept = (PRESET_CALLS.accept or 0) + 1 "
        "  return { success = true, result = { ok = true, kind = 'prefab' } } "
        "end "
        "MiniWorldMCP.tools.wait_saved = function(args) "
        "  PRESET_CALLS.wait_saved = (PRESET_CALLS.wait_saved or 0) + 1 "
        "  return { success = true, result = { ready = true } } "
        "end"
    )

    single = _dispatch(
        client,
        "create_from_preset",
        {"preset_id": "mk", "validate": False, "save": False, "accept": True, "wait_saved": True},
    )

    assert single.success is True, single.result
    assert single.result.acceptance.ok is True
    assert single.result.wait_saved.ready is True

    batch = _dispatch_lua(
        client,
        "create_preset_batch",
        "{ items = { { preset_id = 'mk', validate = false, save = false } }, "
        "  accept = true, wait_saved = true }",
    )

    assert batch.success is True, batch.result
    item = batch.result["items"][1]
    assert item.acceptance.ok is True
    assert item.wait_saved.ready is True
    assert client.lua.globals().PRESET_CALLS.accept == 2
    assert client.lua.globals().PRESET_CALLS.wait_saved == 2
