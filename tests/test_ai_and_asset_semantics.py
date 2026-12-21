"""AI tree results and config/component creation semantics (plan unit 21).

* ``create_ai_tree`` must answer with the official shape: a top-level
  ``tree_uuid``/``revision`` pair (plus ``ai_tree.tree_uuid``/``revision``),
  because AI editing tools key their calls on the tree uuid.
* ``create_config_asset(asset_kind="emitter")`` must fail before touching
  ``ResourceDataMgr`` when the native ``EmitterEdit.GetDefaultData`` binding is
  absent, and report ``TOOL_UNAVAILABLE`` rather than a generic failure.
* A component whose VisualCode editor cannot be opened must be rolled back
  (``ComponentsMgr:RemoveComponent`` and friends), so a failed call leaves no
  partial script/trigger resource behind.

The tests drive the generated ``client.lua`` through ``MiniWorldMCP.dispatch``,
matching production wiring.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import harness
import pytest

CLIENT_LUA = harness.PLUGIN_ROOT / "client.lua"

BOOTSTRAP_LUA = r"""
-- Asset/component enums the handlers expect from the game globals.
UgcAssetType = { SCRIPT = 7, TRIGGER = 8, EMITTERSET = 22, AI = 100 }
ComponentSourceType = { ScriptDev = 1, TriggerDev = 2 }
ObjType = { World = 1, Entity = 2 }
ComponentRunEnv = { RunAndEdit = 1, OnlyEdit = 2, OnlyRun = 3 }
VisualCodeDef = { ActorToObjType = 100 }

local engine = FAKE_ENGINE

-- ResourceDataMgr: records every asset write so tests can prove nothing was
-- created when a pre-create check fails.
local resourceDataMgr = { created = {} }
function resourceDataMgr:NewAssetFileData(data, assetTypeId, folderIdx)
    self.created[#self.created + 1] = {
        data = data,
        assetTypeId = assetTypeId,
        folderIdx = folderIdx,
    }
    return {
        resourceID = "asset-new-1",
        resourceName = data.Name,
        assetType = assetTypeId,
    }
end
function resourceDataMgr:ReloadMapResData() end
function resourceDataMgr:GetResDataByuuid(uuid) return nil end
engine.instances["ResourceDataMgr"] = resourceDataMgr

-- AI project manager + editing adapter.
local project = {
    GetUUID = function() return "ai-tree-1" end,
    GetName = function() return "Tree" end,
    GetProjectDir = function() return "data/w/CustomAI/ai-tree-1" end,
}
local projectMgr = {}
function projectMgr:CreateProject(libdir, save)
    PROJECT_CREATE = { libdir = libdir, save = save }
    return project
end
function projectMgr:PlugLib(libdir) PROJECT_PLUG_LIB = libdir end
function projectMgr:LogOn(uin) PROJECT_LOGON = uin end
function projectMgr:SetProjectName(libdir, uuid, name)
    PROJECT_NAME = { libdir = libdir, uuid = uuid, name = name }
end
engine.instances["AIProjectManager"] = projectMgr

package.preload["luascript.ugc.mcp.tools.AITreeEditingAdapter"] = function()
    return {
        new = function(_opts)
            return { GetRevision = function(_self) return 7 end }
        end,
    }
end

-- ComponentsMgr: records creation and rollback calls.
local componentsMgr = { scriptInfo = {}, calls = {} }
function componentsMgr:AddMapScriptInfo(uiid, sourceType, selectType, displayName)
    self.calls.add = {
        uiid = uiid,
        sourceType = sourceType,
        selectType = selectType,
        displayName = displayName,
    }
end
function componentsMgr:RemoveComponent(uiid)
    self.calls.remove = uiid
end
function componentsMgr:CreateScriptDefalutFile(uiid, selectType, displayName)
    self.calls.default_file = { uiid = uiid, displayName = displayName }
end
function componentsMgr:SaveScript(uiid, content, selectType, displayName)
    self.calls.save = { uiid = uiid, content = content, displayName = displayName }
end
function componentsMgr:CreateDisplayName(name, objType)
    return "auto_" .. tostring(name)
end
engine.instances["ComponentsMgr"] = componentsMgr

local ugcCommon = {
    CreateTriggerScriptID = function(_self) return "cmp-script-1" end,
    CreateTriggerActorID = function(_self) return "cmp-trigger-1" end,
}
engine.instances["UGCCommon"] = ugcCommon

-- VisualCodeInterface can be made to fail, like a broken editor project.
local visualCode = {}
function visualCode:OpenVisualCode(param)
    if VISUAL_CODE_FAIL then
        error("visual code open exploded")
    end
    VISUAL_CODE_OPENED = param
end
engine.instances["VisualCodeInterface"] = visualCode

-- Native EmitterEdit binding is absent by default.
package.preload["luascript.ugc.framework.mod.emmiter.EmitterEdit"] = function()
    return {}
end

RESOURCE_MGR = resourceDataMgr
COMPONENTS_MGR = componentsMgr
"""


@pytest.fixture
def client(lua_runtime: Any, fake_engine: Any) -> SimpleNamespace:
    # world_id 0 skips PlugMapDefaultLib during ensure_session.
    fake_engine.WorldMgr.world_id = 0
    fake_engine.install(lua_runtime.globals())
    lua_runtime.globals().FAKE_ENGINE = fake_engine
    lua_runtime.execute(BOOTSTRAP_LUA, name="ai_and_asset_bootstrap")
    mw = lua_runtime.execute(CLIENT_LUA.read_text(encoding="utf-8"), name="client.lua")
    return SimpleNamespace(lua=lua_runtime, mw=mw, engine=fake_engine)


def _dispatch(client: SimpleNamespace, tool: str, args: dict[str, Any]) -> Any:
    return client.mw.dispatch(tool, client.lua.table_from(args))


# -- create_ai_tree ----------------------------------------------------------


def test_create_ai_tree_returns_tree_uuid_and_revision(client: SimpleNamespace) -> None:
    result = _dispatch(
        client,
        "create_ai_tree",
        {"libdir": "data/w/CustomAI", "name": "Tree"},
    )

    assert result.success is True, result.result
    assert result.result.tree_uuid == "ai-tree-1"
    assert result.result.revision == 7

    tree = result.result.ai_tree
    assert tree.uuid == "ai-tree-1"
    assert tree.tree_uuid == "ai-tree-1"
    assert tree.revision == 7
    assert tree.libdir == "data/w/CustomAI"
    assert [tree.next_actions[1], tree.next_actions[2], tree.next_actions[3]] == [
        "ai_tree",
        "list_editor_catalog",
        "ai_node",
    ]

    created = client.lua.globals().PROJECT_CREATE
    assert created.libdir == "data/w/CustomAI"
    assert created.save is True
    assert client.lua.globals().PROJECT_NAME.name == "Tree"


def test_create_ai_tree_without_libdir_is_a_structured_error(
    client: SimpleNamespace,
) -> None:
    result = _dispatch(client, "create_ai_tree", {})

    assert result.success is False
    assert result.result == "AI libdir not available"
    assert result.error.code == "EXEC_FAILED"


# -- create_config_asset(emitter) -------------------------------------------


def test_emitter_without_get_default_data_is_tool_unavailable(
    client: SimpleNamespace,
) -> None:
    result = _dispatch(
        client,
        "create_config_asset",
        {"asset_kind": "emitter", "name": "Emitter"},
    )

    # Misleading-success guard: the call must be an error, not an empty success.
    assert result.success is False
    assert result.error.code == "TOOL_UNAVAILABLE"
    assert "EmitterEdit" in result.error.message
    assert result.result.startswith("TOOL_UNAVAILABLE:")

    # No partial asset: the native call was never reached.
    assert len(client.lua.globals().RESOURCE_MGR.created) == 0


def test_emitter_with_get_default_data_creates_the_asset(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        "package.preload['luascript.ugc.framework.mod.emmiter.EmitterEdit'] = "
        "function() return { GetDefaultData = function(_self, version) "
        "  return { Name = 'default', version = version } end } end"
    )

    result = _dispatch(
        client,
        "create_config_asset",
        {"asset_kind": "emitter", "name": "Emitter"},
    )

    assert result.success is True, result.result
    assert result.result.asset.uuid == "asset-new-1"
    assert result.result.asset.name == "Emitter"
    created = client.lua.globals().RESOURCE_MGR.created
    assert len(created) == 1
    assert created[1].assetTypeId == 22


# -- rollback on VisualCode open failure ------------------------------------


def test_create_trigger_component_rolls_back_when_editor_open_fails(
    client: SimpleNamespace,
) -> None:
    client.lua.execute("VISUAL_CODE_FAIL = true")

    result = _dispatch(
        client,
        "create_trigger_component",
        {"display_name": "Broken Trigger", "objType": 1, "open_editor": True},
    )

    assert result.success is False
    assert "visual code open exploded" in result.result
    calls = client.lua.globals().COMPONENTS_MGR.calls
    assert calls.add.uiid == "cmp-trigger-1"
    assert calls.remove == "cmp-trigger-1"


def test_create_script_component_rolls_back_when_editor_open_fails(
    client: SimpleNamespace,
) -> None:
    client.lua.execute("VISUAL_CODE_FAIL = true")

    result = _dispatch(
        client,
        "create_script_component",
        {"display_name": "Broken Script", "objType": 1, "open_editor": True},
    )

    assert result.success is False
    assert "visual code open exploded" in result.result
    calls = client.lua.globals().COMPONENTS_MGR.calls
    assert calls.add.uiid == "cmp-script-1"
    assert calls.remove == "cmp-script-1"


def test_trigger_creation_still_succeeds_when_editor_opens(
    client: SimpleNamespace,
) -> None:
    result = _dispatch(
        client,
        "create_trigger_component",
        {"display_name": "Good Trigger", "objType": 1, "open_editor": True},
    )

    assert result.success is True, result.result
    assert client.lua.globals().COMPONENTS_MGR.calls.remove is None
    assert client.lua.globals().VISUAL_CODE_OPENED.uiid == "cmp-trigger-1"


# -- official-only parameters ------------------------------------------------


def test_create_script_component_attach_to_world_delegates_to_official(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        "package.preload['luascript.ugc.mcp.tools.ComponentAssetTools'] = function() "
        " return { create_script_component = { run = function(args) "
        "   WORLD_ATTACH_ARGS = args "
        "   return { attached_to_world = true, component = { uiid = 'delegated' } } "
        " end } } end"
    )

    result = _dispatch(
        client,
        "create_script_component",
        {"name": "world_script", "component_scope": "world", "attach_to_world": True},
    )

    assert result.success is True, result.result
    assert result.result.attached_to_world is True
    assert result.result.component.uiid == "delegated"
    forwarded = client.lua.globals().WORLD_ATTACH_ARGS
    assert forwarded.attach_to_world is True
    assert forwarded.name == "world_script"
    assert client.lua.globals().COMPONENTS_MGR.calls.add is None


def test_create_script_component_attach_to_world_without_official_is_unavailable(
    client: SimpleNamespace,
) -> None:
    result = _dispatch(
        client,
        "create_script_component",
        {"name": "world_script", "component_scope": "world", "attach_to_world": True},
    )

    assert result.success is False
    assert result.error.code == "TOOL_UNAVAILABLE"
    assert client.lua.globals().COMPONENTS_MGR.calls.add is None


def test_create_ui_project_delegates_every_call_to_official(client: SimpleNamespace) -> None:
    client.lua.execute(
        "package.preload['luascript.ugc.mcp.tools.EditorProjectAssetTools'] = function() "
        " return { create_ui_project = { run = function(args) "
        "   UI_CREATE_ARGS = args "
        "   return { ui_project = { uiid = 'delegated-ui', name = args.name, "
        "     assetType = 'PREFAB' }, resource_found = true } "
        " end } } end"
    )

    rejected = _dispatch(client, "create_ui_project", {"name": "Headless", "keep_open": True})
    assert rejected.success is False, rejected.result
    assert rejected.error.code == "INVALID_PARAMS"
    assert client.lua.globals().UI_CREATE_ARGS is None

    kept = _dispatch(
        client,
        "create_ui_project",
        {"name": "Kept", "keep_open": True, "open_editor": True},
    )
    assert kept.success is True, kept.result
    assert kept.result.ui_project.uiid == "delegated-ui"
    assert kept.result.ui_project.assetType == "UI"
    forwarded = client.lua.globals().UI_CREATE_ARGS
    assert forwarded.name == "Kept"
    assert forwarded.keep_open is True
    assert forwarded.open_editor is True

    templated = _dispatch(client, "create_ui_project", {"name": "Shop", "template": "shop_panel"})
    assert templated.success is True, templated.result
    forwarded = client.lua.globals().UI_CREATE_ARGS
    assert forwarded.template == "shop_panel"


def test_create_ui_project_without_official_is_unavailable(client: SimpleNamespace) -> None:
    result = _dispatch(client, "create_ui_project", {"name": "NoOfficial"})

    assert result.success is False
    assert result.error.code == "TOOL_UNAVAILABLE"
    assert "EditorProjectAssetTools" in result.result


def test_create_preset_batch_applies_name_prefix_and_allow_open_editor(
    client: SimpleNamespace,
) -> None:
    client.lua.execute(
        "package.preload['luascript.ugc.mcp.tools.PrefabPresetDef'] = function() "
        " return { Find = function(id) "
        "   return { id = id, create = { tool = 'fake_create' } } "
        " end, List = function() return {} end } end"
    )
    client.lua.globals().MW = client.mw
    client.lua.execute(
        "CAPTURED = {} "
        "MW.register('fake_create', function(args) "
        "  CAPTURED[#CAPTURED + 1] = args "
        "  return { success = true, result = { prefab = { uuid = 'p-1' } } } "
        "end) "
        "MW.register('list_nodes', function(args) "
        "  return { success = true, result = { root_uuid = 'n-1' } } "
        "end)"
    )

    result = client.mw.dispatch(
        "create_preset_batch",
        client.lua.eval(
            "{ items = { { preset_id = 'block.cube' } }, name_prefix = 'shop', "
            "allow_open_editor = true, validate = false, save = false }"
        ),
    )

    assert result.success is True, result.result
    assert result.result.summary.created == 1
    captured = client.lua.globals().CAPTURED[1]
    assert captured.name == "shop_block_cube"
    assert captured.open_editor is True


def test_create_from_preset_applies_arrays_and_overrides(client: SimpleNamespace) -> None:
    client.lua.execute(
        "package.preload['luascript.ugc.mcp.tools.PrefabPresetDef'] = function() "
        " return { Find = function(id) "
        "   return { id = id, create = { tool = 'fake_create' }, root = { "
        "     arrays = { { component = 'BlockEdit', property = 'arr', "
        "       mode = 'replace', items = { { a = 1 }, { a = 2 } } } }, "
        "     properties = { BlockEdit = { speed = 1 } } } } "
        " end, List = function() return {} end } end"
    )
    client.lua.globals().MW = client.mw
    client.lua.execute(
        "ARRAY_OPS = {} "
        "SET_PROPS = {} "
        "REMOVED = {} "
        "MW.register('fake_create', function(args) "
        "  return { success = true, result = { prefab = { uuid = 'p-arr' } } } "
        "end) "
        "MW.register('list_nodes', function(args) "
        "  return { success = true, result = { root_uuid = 'n-root' } } "
        "end) "
        "MW.register('remove_component', function(args) "
        "  REMOVED[#REMOVED + 1] = args "
        "  return { success = true, result = { removed = true } } "
        "end) "
        "MW.register('set_property', function(args) "
        "  SET_PROPS[#SET_PROPS + 1] = args "
        "  return { success = true, result = { applied = { property = args.property_name } } } "
        "end) "
        "MW.register('array_op', function(args) "
        "  ARRAY_OPS[#ARRAY_OPS + 1] = args "
        "  return { success = true, result = { array = { total = 2 } } } "
        "end)"
    )

    result = client.mw.dispatch(
        "create_from_preset",
        client.lua.eval(
            "{ preset_id = 'p-arrays', name = 'MyBlock', validate = false, save = false, "
            "  overrides = { remove_components = { 'OldComp' }, "
            "    arrays = { ['BlockEdit.arr'] = { { a = 9 } } } } }"
        ),
    )

    assert result.success is True, result.result
    assert result.result.arrays.ok == 3
    assert result.result.arrays.failed == 0
    array_ops = list(client.lua.globals().ARRAY_OPS.values())
    actions = [op.action for op in array_ops]
    assert actions[0] == "clear" and actions[-1] == "list"
    assert any(op.value is not None and op.value.a == 9 for op in array_ops)
    assert client.lua.globals().REMOVED[1].component_name == "OldComp"
    assert client.lua.globals().REMOVED[1].confirm is True
    properties = client.lua.globals().SET_PROPS.values()
    block_props = [entry for entry in properties if entry.component_name == "BlockEdit"]
    assert any(entry.property_name == "name" and entry.value == "MyBlock" for entry in block_props)


# -- malformed input ---------------------------------------------------------


@pytest.mark.parametrize(
    "tool,args",
    [
        ("create_config_asset", {}),
        ("create_config_asset", {"asset_kind": "unknown"}),
        ("create_trigger_component", {"display_name": "no editor"}),
    ],
)
def test_malformed_asset_input_is_a_structured_error(
    client: SimpleNamespace, tool: str, args: dict[str, Any]
) -> None:
    result = _dispatch(client, tool, args)

    assert result.success is False
    assert isinstance(result.result, str)
    assert result.result != ""
    assert result.error.code in {"EXEC_FAILED", "INVALID_PARAMS"}
    assert client.lua.globals().COMPONENTS_MGR.calls.add is None
