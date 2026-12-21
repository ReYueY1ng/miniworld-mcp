"""Bridged prefab inspection, thumbnail, variable and UI-template tools (unit 15).

The ten tools below are advertised exactly once with their official
``inputSchema`` and annotations, and the dispatcher forwards the official
parameter names unchanged.  ``screenshot_prefab`` is the only one that
degrades when ``ThumbnailTools`` is missing; ``wait_prefab_saved`` is a
separate bridged tool and native ``wait_saved`` stays resource-only.

Every expected schema, parameter name and annotation is read from
``contract/official_catalog.json`` - the test keeps no second table.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import harness
import pytest
from fastmcp import FastMCP

ROOT = harness.PLUGIN_ROOT
CATALOG_PATH = ROOT / "contract" / "official_catalog.json"
LUA_CONTRACT_PATH = ROOT / "src" / "lua" / "21_tool_contract.lua"
CLIENT_LUA = ROOT / "client.lua"

THUMBNAIL_MODULE = "luascript.ugc.mcp.tools.ThumbnailTools"

UNIT_TOOLS = (
    "init_session",
    "open_prefab",
    "close_prefab",
    "get_node",
    "wait_prefab_saved",
    "screenshot_prefab",
    "list_prefab_capabilities",
    "create_table_var",
    "create_ui_template_from_node",
    "create_asset_from_preset",
)

# Pure inspection/capability reads.
READ_ONLY_TOOLS = (
    "get_node",
    "wait_prefab_saved",
    "screenshot_prefab",
    "list_prefab_capabilities",
)

# Smallest caller payload that satisfies every required official property.
MINIMAL_ARGS: dict[str, dict[str, Any]] = {
    "init_session": {"owid": 1001, "uin": 10001},
    "open_prefab": {"uuid": "prefab-1"},
    "close_prefab": {},
    "get_node": {"prefab_uuid": "prefab-1", "node_uuid": "node-1"},
    "wait_prefab_saved": {"uuid": "prefab-1"},
    "screenshot_prefab": {"prefab_uuid": "prefab-1"},
    "list_prefab_capabilities": {"category": "prefab"},
    "create_table_var": {"id": "var-1"},
    "create_ui_template_from_node": {"uiid": "ui-1", "node_id": "node-1"},
    "create_asset_from_preset": {"preset_id": "preset-1"},
}

ANNOTATION_KEYS = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")

# Tool name -> caller args that must be rejected by the official schema.
MALFORMED_CASES = (
    ("init_session", {}),
    ("open_prefab", {}),
    ("get_node", {"prefab_uuid": "prefab-1"}),
    ("wait_prefab_saved", {}),
    ("screenshot_prefab", {}),
    ("create_table_var", {}),
    ("create_ui_template_from_node", {"uiid": "ui-1"}),
    ("create_asset_from_preset", {}),
    ("close_prefab", {"extra": 1}),
    ("list_prefab_capabilities", {"extra": 1}),
)

# Stub official modules.  They record the exact argument table the dispatcher
# passes so the test can assert official parameter names and no ``def`` leak.
STUB_SOURCE = r"""
RECEIVED = {}
CALLS = {}

function RECORD_TOOL_CALL(name, args)
    RECEIVED[name] = args
    CALLS[#CALLS + 1] = name
end

package.preload["luascript.ugc.mcp.tools.SessionTools"] = function()
    return {
        init_session = {
            name = "init_session",
            run = function(args)
                RECORD_TOOL_CALL("init_session", args)
                return { ok = true, owid = args.owid, uin = args.uin }
            end,
        },
    }
end

package.preload["luascript.ugc.mcp.tools.PrefabTools"] = function()
    return {
        open_prefab = {
            name = "open_prefab",
            run = function(args)
                RECORD_TOOL_CALL("open_prefab", args)
                return { uuid = args.uuid, owid = args.owid }
            end,
        },
        close_prefab = {
            name = "close_prefab",
            run = function(args)
                RECORD_TOOL_CALL("close_prefab", args)
                return { ok = true }
            end,
        },
        wait_prefab_saved = {
            name = "wait_prefab_saved",
            run = function(args)
                RECORD_TOOL_CALL("wait_prefab_saved", args)
                return { ready = true, uuid = args.uuid }
            end,
        },
    }
end

package.preload["luascript.ugc.mcp.tools.NodeTools"] = function()
    return {
        get_node = {
            name = "get_node",
            run = function(args)
                RECORD_TOOL_CALL("get_node", args)
                return { prefab_uuid = args.prefab_uuid, node_uuid = args.node_uuid }
            end,
        },
    }
end

package.preload["luascript.ugc.mcp.tools.PrefabCapabilityTools"] = function()
    return {
        list_prefab_capabilities = {
            name = "list_prefab_capabilities",
            run = function(args)
                RECORD_TOOL_CALL("list_prefab_capabilities", args)
                return { category = args.category or "all" }
            end,
        },
    }
end

package.preload["luascript.ugc.mcp.tools.VarTools"] = function()
    return {
        create_table_var = {
            name = "create_table_var",
            run = function(args)
                RECORD_TOOL_CALL("create_table_var", args)
                if args.id == "rpc-fail" then
                    -- An upstream failure that misleadingly marks itself
                    -- successful must never reach the caller as success.
                    return {
                        success = true,
                        __rpc_error = {
                            code = -32000,
                            message = "variable write failed",
                            data = { code = "VAR_BROKEN" },
                        },
                    }
                end
                return { id = args.id }
            end,
        },
    }
end

package.preload["luascript.ugc.mcp.tools.UINodeTools"] = function()
    return {
        create_ui_template_from_node = {
            name = "create_ui_template_from_node",
            run = function(args)
                RECORD_TOOL_CALL("create_ui_template_from_node", args)
                return { uiid = args.uiid, node_id = args.node_id }
            end,
        },
    }
end

package.preload["luascript.ugc.mcp.tools.PrefabPresetTools"] = function()
    return {
        create_asset_from_preset = {
            name = "create_asset_from_preset",
            run = function(args)
                RECORD_TOOL_CALL("create_asset_from_preset", args)
                return { preset_id = args.preset_id }
            end,
        },
    }
end
"""

THUMBNAIL_STUB_SOURCE = r"""
package.preload["luascript.ugc.mcp.tools.ThumbnailTools"] = function()
    return {
        screenshot_prefab = {
            name = "screenshot_prefab",
            run = function(args)
                RECORD_TOOL_CALL("screenshot_prefab", args)
                return { prefab_uuid = args.prefab_uuid, written = true }
            end,
        },
    }
end
"""


class _StubRM:
    async def send_event(
        self,
        event: str,
        data: dict[str, Any] | None = None,
        timeout: float = 30.0,  # noqa: ASYNC109 - matches RequestManager.send_event
        *,
        mutating: bool = True,
    ) -> dict[str, Any]:
        return {"success": True, "result": {"event": event}}


async def _advertised_tools() -> tuple[list[Any], list[str]]:
    import handler_factory
    import plugin
    import tool_defs

    rm = _StubRM()
    mcp = FastMCP("bridged-tools-test", dereference_schemas=False)
    plugin._register_tools(
        mcp,
        tool_defs.TOOL_DEFS,
        handler_factory.make_handler,
        rm,
        tool_defs._UNSET,
        tool_defs.ScriptSourceType,
    )
    shadowed = plugin._register_bridged_tools(
        mcp,
        tool_defs.BRIDGED_TOOL_DEFS,
        handler_factory.make_bridged_tool,
        rm,
        {td.name for td in tool_defs.TOOL_DEFS},
    )
    return await mcp.list_tools(), shadowed


def _load_client(
    lua: Any,
    engine: Any,
    *,
    include_thumbnail: bool = True,
) -> SimpleNamespace:
    engine.WorldMgr.world_id = 1001
    engine.install(lua.globals())
    lua.globals().FAKE_ENGINE = engine
    lua.execute(STUB_SOURCE, name="bridged_tools_stubs")
    if include_thumbnail:
        lua.execute(THUMBNAIL_STUB_SOURCE, name="bridged_tools_thumbnail_stub")
    else:
        lua.execute(
            "package.loaded['" + THUMBNAIL_MODULE + "'] = nil;"
            "package.preload['" + THUMBNAIL_MODULE + "'] = nil"
        )
    lua.execute("FAKE_ENGINE.ScenePrefabMgr.PlugMapDefaultLib = function(self, owid) end")
    mw = lua.execute(CLIENT_LUA.read_text(encoding="utf-8"), name="client.lua")
    return SimpleNamespace(lua=lua, mw=mw, engine=engine)


@pytest.fixture
def client(lua_runtime: Any, fake_engine: Any) -> SimpleNamespace:
    return _load_client(lua_runtime, fake_engine)


@pytest.fixture(scope="module")
def catalog() -> dict[str, dict[str, Any]]:
    data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    return {entry["name"]: entry for entry in data["tools"]}


def _dispatch(client: SimpleNamespace, tool: str, args: dict[str, Any]) -> Any:
    payload = client.lua.table_from(args, recursive=True)
    return client.mw.dispatch(tool, payload)


def _keys(table: Any) -> set[str]:
    assert table is not None, "stub did not receive an argument table"
    return {key for key, _ in table.items()}


def _sample_value(prop: dict[str, Any]) -> Any:
    kind = prop.get("type")
    if kind == "string":
        return "sample"
    if kind == "integer":
        return 1
    if kind == "number":
        return 1.5
    if kind == "boolean":
        return True
    if kind == "array":
        return ["a"]
    if kind == "object":
        return {"key": "value"}
    return "sample"


def _all_official_args(entry: dict[str, Any]) -> dict[str, Any]:
    properties = entry["inputSchema"].get("properties", {})
    return {name: _sample_value(prop) for name, prop in properties.items()}


# ---------------------------------------------------------------------------
# Advertised surface
# ---------------------------------------------------------------------------


async def test_prefab_extras_are_advertised_once_with_official_schemas(
    catalog: dict[str, dict[str, Any]],
) -> None:
    tools, shadowed = await _advertised_tools()
    names = [tool.name for tool in tools]
    by_name = {tool.name: tool for tool in tools}

    assert shadowed == []
    for name in UNIT_TOOLS:
        entry = catalog[name]
        assert entry["surface"] == "bridged", name
        assert names.count(name) == 1, name
        tool = by_name[name]
        assert tool.parameters == entry["inputSchema"], name
        assert tool.description == entry["description"], name
        assert tool.timeout == entry["timeout"] + 10, name
        hints = {key: getattr(tool.annotations, key) for key in ANNOTATION_KEYS}
        assert hints == entry["annotations"], name

    # wait_resource_saved is folded into the native resource-level wait_saved.
    assert "wait_resource_saved" not in names
    assert names.count("wait_saved") == 1
    bridged_names = {entry["name"] for entry in catalog.values() if entry["surface"] == "bridged"}
    assert "wait_saved" not in bridged_names


async def test_prefab_extras_stale_state_annotations_are_catalog_derived(
    catalog: dict[str, dict[str, Any]],
    client: SimpleNamespace,
    tmp_path: Any,
) -> None:
    import tool_defs

    tools, _ = await _advertised_tools()
    by_name = {tool.name: tool for tool in tools}

    for name in UNIT_TOOLS:
        expected = catalog[name]["annotations"]
        advertised = {key: getattr(by_name[name].annotations, key) for key in ANNOTATION_KEYS}
        assert advertised == expected, name
        lua_row = client.mw.bridge.contract[name]
        assert lua_row is not None, name
        lua_hints = {key: bool(lua_row.annotations[key]) for key in ANNOTATION_KEYS}
        assert lua_hints == expected, name

    # Prove the loader has no second annotation table: a changed catalog is
    # reflected by the very next load.
    changed = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    for entry in changed["tools"]:
        if entry["name"] == "get_node":
            entry["annotations"]["readOnlyHint"] = False
    changed_path = tmp_path / "official_catalog.json"
    changed_path.write_text(json.dumps(changed), encoding="utf-8")

    reloaded = {td.name: td for td in tool_defs.load_bridged_tool_defs(changed_path)}
    assert reloaded["get_node"].annotations()["readOnlyHint"] is False
    assert reloaded["screenshot_prefab"].annotations()["readOnlyHint"] is True
    current = {td.name: td for td in tool_defs.BRIDGED_TOOL_DEFS}
    assert current["get_node"].annotations()["readOnlyHint"] is True


def test_prefab_extras_annotation_policy(catalog: dict[str, dict[str, Any]]) -> None:
    for name in READ_ONLY_TOOLS:
        assert catalog[name]["annotations"]["readOnlyHint"] is True, name
        assert catalog[name]["annotations"]["destructiveHint"] is False, name

    for name in UNIT_TOOLS:
        expected_destructive = name == "create_asset_from_preset"
        assert catalog[name]["annotations"]["destructiveHint"] is expected_destructive, name

    for name in (
        "init_session",
        "open_prefab",
        "close_prefab",
        "create_table_var",
        "create_ui_template_from_node",
        "create_asset_from_preset",
    ):
        assert catalog[name]["annotations"]["readOnlyHint"] is False, name


# ---------------------------------------------------------------------------
# Dispatch with official parameter names
# ---------------------------------------------------------------------------


def test_prefab_extras_dispatch_every_official_parameter_name(
    catalog: dict[str, dict[str, Any]],
    client: SimpleNamespace,
) -> None:
    for name in UNIT_TOOLS:
        entry = catalog[name]
        args = _all_official_args(entry)
        result = _dispatch(client, name, args)

        assert result.success is True, name
        received = client.lua.globals().RECEIVED[name]
        assert _keys(received) == set(entry["inputSchema"].get("properties", {})), name
        for key, value in args.items():
            if isinstance(value, (str, int, float, bool)):
                assert received[key] == value, (name, key)


def test_prefab_extras_dispatch_minimal_args_and_inject_owid(
    catalog: dict[str, dict[str, Any]],
    client: SimpleNamespace,
) -> None:
    for name in UNIT_TOOLS:
        args = dict(MINIMAL_ARGS[name])
        entry = catalog[name]
        properties = entry["inputSchema"].get("properties", {})
        required = set(entry["inputSchema"].get("required", []))

        result = _dispatch(client, name, args)

        assert result.success is True, name
        received = client.lua.globals().RECEIVED[name]
        expected_keys = set(args)
        injected = "owid" in properties and "owid" not in required and "owid" not in args
        if injected:
            expected_keys.add("owid")
            assert received.owid == 1001, name
        assert _keys(received) == expected_keys, name
        assert required <= expected_keys, name


def test_prefab_extras_wait_prefab_saved_is_separate_from_wait_saved(
    catalog: dict[str, dict[str, Any]],
    client: SimpleNamespace,
) -> None:
    assert client.mw.bridge.registered["wait_prefab_saved"] is True
    assert client.mw.bridge.registered["wait_saved"] is None
    assert client.mw.bridge_resolve("wait_saved") is None

    resolved = client.mw.bridge_resolve("wait_prefab_saved")
    assert resolved is not None
    assert resolved.name == "wait_prefab_saved"
    assert resolved.symbol == "wait_prefab_saved"

    # The native resource-level handler still owns the wait_saved name.
    assert client.mw.tools["wait_saved"] is not None
    assert catalog["wait_resource_saved"]["surface"] == "folded"
    assert catalog["wait_resource_saved"]["aliases"] == ["wait_saved"]


# ---------------------------------------------------------------------------
# Failure QA and adversarial cases
# ---------------------------------------------------------------------------


def test_prefab_extras_screenshot_unavailable_without_thumbnail_tools() -> None:
    lua = harness.new_lua_runtime()
    engine = harness.new_fake_engine(lua)
    client = _load_client(lua, engine, include_thumbnail=False)

    results = {name: _dispatch(client, name, MINIMAL_ARGS[name]) for name in UNIT_TOOLS}

    screenshot = results["screenshot_prefab"]
    assert screenshot.success is False
    assert screenshot.error.code == "TOOL_UNAVAILABLE"
    assert THUMBNAIL_MODULE in screenshot.result
    assert client.mw.bridge.unavailable["screenshot_prefab"] is not None

    for name in UNIT_TOOLS:
        if name == "screenshot_prefab":
            continue
        assert results[name].success is True, name


@pytest.mark.parametrize(
    ("name", "args"),
    MALFORMED_CASES,
    ids=[case[0] for case in MALFORMED_CASES],
)
def test_prefab_extras_malformed_input_is_invalid_params(
    client: SimpleNamespace,
    name: str,
    args: dict[str, Any],
) -> None:
    result = _dispatch(client, name, args)

    assert result.success is False, name
    assert result.error.code == "INVALID_PARAMS", name
    assert client.lua.globals().RECEIVED[name] is None, name


def test_vars_misleading_success_output_is_never_success(
    client: SimpleNamespace,
) -> None:
    result = _dispatch(client, "create_table_var", {"id": "rpc-fail"})

    assert result.success is False
    assert result.error.code == "UPSTREAM_ERROR"
    assert result.error.upstream_code == "VAR_BROKEN"
    assert result.error.upstream_message == "variable write failed"
    assert result.result.startswith("UPSTREAM_ERROR: variable write failed")
    assert client.lua.globals().RECEIVED.create_table_var.id == "rpc-fail"


def test_ui_template_dirty_worktree_keeps_generated_files_untouched(
    client: SimpleNamespace,
) -> None:
    with harness.generated_artifacts_unchanged():
        for name in UNIT_TOOLS:
            result = _dispatch(client, name, MINIMAL_ARGS[name])
            assert result.success is True, name


# ---------------------------------------------------------------------------
# Unit 16: the template/kind prefab factory
# ---------------------------------------------------------------------------

FACTORY_TOOLS = (
    "create_prefab_from_template",
    "create_block_prefab",
    "create_item_prefab",
    "create_object_prefab",
    "create_official_prefab_copy",
)

# Official ``required`` sets from the catalog (and the game's own schemas).
FACTORY_REQUIRED: dict[str, set[str]] = {
    "create_prefab_from_template": {"template_id"},
    "create_block_prefab": set(),
    "create_item_prefab": {"item_kind"},
    "create_object_prefab": {"object_kind"},
    "create_official_prefab_copy": {"resource_name"},
}

FACTORY_MINIMAL_ARGS: dict[str, dict[str, Any]] = {
    "create_prefab_from_template": {"template_id": "templateBasicBlock"},
    "create_block_prefab": {},
    "create_item_prefab": {"item_kind": "tool"},
    "create_object_prefab": {"object_kind": "entity"},
    "create_official_prefab_copy": {"resource_name": "cube"},
}

FACTORY_MALFORMED_CASES = (
    ("create_prefab_from_template", {}),
    ("create_block_prefab", {"unexpected": 1}),
    ("create_item_prefab", {}),
    ("create_object_prefab", {}),
    ("create_official_prefab_copy", {}),
)

SNAPSHOT_PATH = ROOT / "tests" / "tool_snapshot.json"

FACTORY_STUB_SOURCE = r"""
package.preload["luascript.ugc.mcp.tools.PrefabTemplateTools"] = function()
    return {
        create_prefab_from_template = {
            name = "create_prefab_from_template",
            run = function(args)
                RECORD_TOOL_CALL("create_prefab_from_template", args)
                return { template_id = args.template_id }
            end,
        },
        create_block_prefab = {
            name = "create_block_prefab",
            run = function(args)
                RECORD_TOOL_CALL("create_block_prefab", args)
                if args.block_kind == "rpc-fail" then
                    -- An upstream failure that marks itself successful must
                    -- never reach the caller as success.
                    return {
                        success = true,
                        __rpc_error = {
                            code = "INVALID_PARAMS",
                            message = "unknown block_kind: rpc-fail",
                        },
                    }
                end
                return { block_kind = args.block_kind or "basic" }
            end,
        },
        create_item_prefab = {
            name = "create_item_prefab",
            run = function(args)
                RECORD_TOOL_CALL("create_item_prefab", args)
                return { item_kind = args.item_kind }
            end,
        },
        create_object_prefab = {
            name = "create_object_prefab",
            run = function(args)
                RECORD_TOOL_CALL("create_object_prefab", args)
                return { object_kind = args.object_kind }
            end,
        },
        create_official_prefab_copy = {
            name = "create_official_prefab_copy",
            run = function(args)
                RECORD_TOOL_CALL("create_official_prefab_copy", args)
                return { resource_name = args.resource_name }
            end,
        },
    }
end
"""


def _install_factory_stub(client: SimpleNamespace) -> None:
    client.lua.execute(FACTORY_STUB_SOURCE, name="factory_tool_stubs")


@pytest.fixture
def factory_client(client: SimpleNamespace) -> SimpleNamespace:
    _install_factory_stub(client)
    return client


def _load_official_template_module(lua: Any, dumps: Any) -> Any:
    """Load the game's own PrefabTemplateTools from the decompiled dump.

    Only the load-time dependencies are supplied: ``PrefabCapabilityDef`` is
    the real dump module, while ``ScenePrefabMgrLoader`` and the JSON-RPC
    router are inert stand-ins for the engine.  The unknown-kind branch reads
    ``Def.BlockKinds`` and calls ``Router().MakeError`` - exactly the official
    path - so the surfaced message is the official text, not a test copy.
    """
    tools_dir = dumps / "luascript" / "ugc" / "mcp" / "tools"
    def_source = (tools_dir / "prefabcapabilitydef.lua").read_text(encoding="utf-8-sig")
    module_source = (tools_dir / "prefabtemplatetools.lua").read_text(encoding="utf-8-sig")
    globals_ = lua.globals()
    globals_.MCP_OFFICIAL_DEF_SOURCE = def_source
    globals_.MCP_OFFICIAL_TEMPLATE_SOURCE = module_source
    return lua.execute(
        r"""
package.preload["luascript.ugc.mcp.tools.ScenePrefabMgrLoader"] = function()
    return { Ensure = function() return nil, "offline test harness" end }
end
package.preload["luascript.ugc.mcp.protocol.JsonRpcRouter"] = function()
    return {
        ERR = {
            APP_ERROR = -32000,
            INTERNAL_ERROR = -32603,
            INVALID_PARAMS = -32602,
            METHOD_NOT_FOUND = -32601,
            INVALID_REQUEST = -32600,
            PARSE_ERROR = -32700,
        },
        MakeError = function(code, message, data)
            return { __rpc_error = { code = code, message = message, data = data } }
        end,
    }
end
local def = assert(load(MCP_OFFICIAL_DEF_SOURCE, "prefabcapabilitydef.lua"))()
package.loaded["luascript.ugc.mcp.tools.PrefabCapabilityDef"] = def
local module = assert(load(MCP_OFFICIAL_TEMPLATE_SOURCE, "prefabtemplatetools.lua"))()
package.loaded["luascript.ugc.mcp.tools.PrefabTemplateTools"] = module
return module
""",
        name="official_prefab_template_module",
    )


async def test_templates_factory_tools_are_advertised_once_with_official_schemas(
    catalog: dict[str, dict[str, Any]],
) -> None:
    tools, shadowed = await _advertised_tools()
    names = [tool.name for tool in tools]
    by_name = {tool.name: tool for tool in tools}

    assert shadowed == []
    for name in FACTORY_TOOLS:
        entry = catalog[name]
        assert entry["surface"] == "bridged", name
        assert names.count(name) == 1, name
        tool = by_name[name]
        assert tool.parameters == entry["inputSchema"], name
        assert tool.description == entry["description"], name
        assert tool.timeout == entry["timeout"] + 10, name
        hints = {key: getattr(tool.annotations, key) for key in ANNOTATION_KEYS}
        assert hints == entry["annotations"], name
        required = set(entry["inputSchema"]["required"])
        assert required == FACTORY_REQUIRED[name], name
        assert required <= set(entry["inputSchema"]["properties"]), name


async def test_templates_create_prefab_keeps_signature_and_cross_references(
    catalog: dict[str, dict[str, Any]],
) -> None:
    import tool_defs

    td = next(t for t in tool_defs.TOOL_DEFS if t.name == "create_prefab")

    for name in FACTORY_TOOLS:
        assert name not in td.description, f"retired tool name leaked: {name}"
    assert "empty|template|block|item|object|official" in td.description

    expected = [
        "name",
        "classType",
        "owid",
        "libdir",
        "template_id",
        "official_cfgid",
        "official_mod_type",
        "official_fallback_classType",
        "official_fallback_template_id",
    ]
    assert [p.name for p in td.params] == expected
    assert [p.required for p in td.params] == [False] * len(expected)

    tools, _ = await _advertised_tools()
    advertised = next(tool for tool in tools if tool.name == "create_prefab")
    assert set(expected) <= set(advertised.parameters["properties"])
    for name in FACTORY_TOOLS:
        assert name not in advertised.description, f"retired tool name leaked: {name}"
    assert "empty|template|block|item|object|official" in advertised.description


def test_templates_dispatch_every_official_parameter_name(
    catalog: dict[str, dict[str, Any]],
    factory_client: SimpleNamespace,
) -> None:
    for name in FACTORY_TOOLS:
        entry = catalog[name]
        args = _all_official_args(entry)
        result = _dispatch(factory_client, name, args)

        assert result.success is True, name
        received = factory_client.lua.globals().RECEIVED[name]
        assert _keys(received) == set(entry["inputSchema"]["properties"]), name
        for key, value in args.items():
            if isinstance(value, (str, int, float, bool)):
                assert received[key] == value, (name, key)


def test_templates_dispatch_minimal_args_and_inject_owid(
    catalog: dict[str, dict[str, Any]],
    factory_client: SimpleNamespace,
) -> None:
    for name in FACTORY_TOOLS:
        args = dict(FACTORY_MINIMAL_ARGS[name])
        entry = catalog[name]
        required = set(entry["inputSchema"]["required"])
        assert "owid" in entry["inputSchema"]["properties"], name

        result = _dispatch(factory_client, name, args)

        assert result.success is True, name
        received = factory_client.lua.globals().RECEIVED[name]
        expected_keys = set(args) | {"owid"}
        assert received.owid == 1001, name
        assert _keys(received) == expected_keys, name
        assert required <= expected_keys, name


@pytest.mark.parametrize(
    ("name", "args"),
    FACTORY_MALFORMED_CASES,
    ids=[case[0] for case in FACTORY_MALFORMED_CASES],
)
def test_templates_malformed_input_is_invalid_params(
    factory_client: SimpleNamespace,
    name: str,
    args: dict[str, Any],
) -> None:
    result = _dispatch(factory_client, name, args)

    assert result.success is False, name
    assert result.error.code == "INVALID_PARAMS", name
    assert factory_client.lua.globals().RECEIVED[name] is None, name


def test_templates_misleading_success_output_is_never_success(
    factory_client: SimpleNamespace,
) -> None:
    result = _dispatch(factory_client, "create_block_prefab", {"block_kind": "rpc-fail"})

    assert result.success is False
    assert result.error.code == "INVALID_PARAMS"
    assert result.error.message == "unknown block_kind: rpc-fail"
    assert result.result == "INVALID_PARAMS: unknown block_kind: rpc-fail"
    assert factory_client.lua.globals().RECEIVED.create_block_prefab.block_kind == "rpc-fail"


def test_templates_unknown_block_kind_surfaces_official_error_verbatim(
    mwrc_dumps: Any,
    client: SimpleNamespace,
) -> None:
    module = _load_official_template_module(client.lua, mwrc_dumps)
    official_args = client.lua.table_from({"block_kind": "not_a_block_kind"}, recursive=True)
    direct = module["create_block_prefab"]["run"](official_args)
    official_message = direct["__rpc_error"]["message"]
    assert "not_a_block_kind" in official_message

    result = _dispatch(client, "create_block_prefab", {"block_kind": "not_a_block_kind"})

    assert result.success is False
    assert result.error.code == "INVALID_PARAMS"
    assert result.error.message == official_message
    assert result.result == "INVALID_PARAMS: " + official_message


def test_templates_dirty_worktree_keeps_generated_files_untouched(
    factory_client: SimpleNamespace,
) -> None:
    with harness.generated_artifacts_unchanged():
        for name in FACTORY_TOOLS:
            result = _dispatch(factory_client, name, FACTORY_MINIMAL_ARGS[name])
            assert result.success is True, name


# ---------------------------------------------------------------------------
# Unit 17: the AI behaviour-tree read surface
# ---------------------------------------------------------------------------

AI_READ_TOOLS = (
    "ai_status",
    "init_ai_session",
    "list_ai_trees",
    "list_ai_node_types",
    "get_ai_node_schema",
    "get_ai_tree",
    "get_ai_node",
    "list_ai_blackboard_variables",
)

AI_MODULE = "luascript.ugc.mcp.tools.AITreeTools"

# Every official property, so the stub sees exactly the catalog's names.
AI_ALL_ARGS: dict[str, dict[str, Any]] = {
    "ai_status": {"owid": 1001},
    "init_ai_session": {"owid": 1001},
    "list_ai_trees": {"owid": 1001, "keyword": "boss", "offset": 0, "limit": 20},
    "list_ai_node_types": {
        "category": "action",
        "keyword": "move",
        "offset": 0,
        "limit": 20,
    },
    "get_ai_node_schema": {"node_type_id": 42},
    "get_ai_tree": {"owid": 1001, "tree_uuid": "ai-tree-1", "include_schema": True},
    "get_ai_node": {
        "owid": 1001,
        "tree_uuid": "ai-tree-1",
        "node_uuid": "node-1",
    },
    "list_ai_blackboard_variables": {"owid": 1001, "tree_uuid": "ai-tree-1"},
}

# Smallest caller payload that still satisfies the official ``required`` set.
AI_MINIMAL_ARGS: dict[str, dict[str, Any]] = {
    "ai_status": {},
    "init_ai_session": {"owid": 1001},
    "list_ai_trees": {},
    "list_ai_node_types": {},
    "get_ai_node_schema": {"node_type_id": 1},
    "get_ai_tree": {"tree_uuid": "ai-tree-1"},
    "get_ai_node": {"tree_uuid": "ai-tree-1", "node_uuid": "node-1"},
    "list_ai_blackboard_variables": {"tree_uuid": "ai-tree-1"},
}

AI_MALFORMED_CASES = (
    ("ai_status", {"extra": 1}),
    ("init_ai_session", {}),
    ("list_ai_trees", {"extra": 1}),
    ("list_ai_node_types", {"bogus": True}),
    ("get_ai_node_schema", {}),
    ("get_ai_tree", {}),
    ("get_ai_node", {"tree_uuid": "ai-tree-1"}),
    ("list_ai_blackboard_variables", {}),
)

# Canned official module.  ``AI_TREE_READS`` is incremented on every
# ``get_ai_tree`` so a second call must produce a second stub invocation.
AI_STUB_SOURCE = r"""
AI_TREE_READS = 0

package.preload["luascript.ugc.mcp.tools.AITreeTools"] = function()
    return {
        ai_status = {
            name = "ai_status",
            run = function(args)
                RECORD_TOOL_CALL("ai_status", args)
                return {
                    ok = true,
                    ai_session_id = "ai-session-1",
                    project_count = 1,
                    module_available = true,
                }
            end,
        },
        init_ai_session = {
            name = "init_ai_session",
            run = function(args)
                RECORD_TOOL_CALL("init_ai_session", args)
                if args.owid == 666 then
                    error("AIProjectManager session bootstrap exploded")
                end
                return {
                    ai_session_id = "10001@data/w" .. tostring(args.owid) .. "/CustomAI",
                    owid = args.owid,
                    project_count = 1,
                    state = "logoned",
                }
            end,
        },
        list_ai_trees = {
            name = "list_ai_trees",
            run = function(args)
                RECORD_TOOL_CALL("list_ai_trees", args)
                return {
                    trees = { { tree_uuid = "ai-tree-1", name = "Boss" } },
                    total = 1,
                    offset = 0,
                    limit = 100,
                }
            end,
        },
        list_ai_node_types = {
            name = "list_ai_node_types",
            run = function(args)
                RECORD_TOOL_CALL("list_ai_node_types", args)
                return {
                    node_types = { { node_type_id = 42, category = "action" } },
                    total = 1,
                }
            end,
        },
        get_ai_node_schema = {
            name = "get_ai_node_schema",
            run = function(args)
                RECORD_TOOL_CALL("get_ai_node_schema", args)
                return { node_type_id = args.node_type_id, parameters = {} }
            end,
        },
        get_ai_tree = {
            name = "get_ai_tree",
            run = function(args)
                RECORD_TOOL_CALL("get_ai_tree", args)
                AI_TREE_READS = AI_TREE_READS + 1
                if args.tree_uuid == "rpc-fail" then
                    -- An upstream failure that marks itself successful must
                    -- never reach the caller as success.
                    return {
                        success = true,
                        __rpc_error = {
                            code = -32000,
                            message = "AI tree snapshot is unreadable",
                            data = { code = "AI_TREE_CORRUPT" },
                        },
                    }
                end
                return {
                    tree_uuid = args.tree_uuid,
                    revision = AI_TREE_READS,
                    snapshot = { root_uuid = "node-1" },
                }
            end,
        },
        get_ai_node = {
            name = "get_ai_node",
            run = function(args)
                RECORD_TOOL_CALL("get_ai_node", args)
                return {
                    tree_uuid = args.tree_uuid,
                    node_uuid = args.node_uuid,
                    revision = 1,
                }
            end,
        },
        list_ai_blackboard_variables = {
            name = "list_ai_blackboard_variables",
            run = function(args)
                RECORD_TOOL_CALL("list_ai_blackboard_variables", args)
                return {
                    tree_uuid = args.tree_uuid,
                    variables = { { name = "hp", type = "number" } },
                }
            end,
        },
    }
end
"""


def _install_ai_stub(client: SimpleNamespace) -> None:
    client.lua.execute(AI_STUB_SOURCE, name="ai_tool_stubs")


@pytest.fixture
def ai_client(client: SimpleNamespace) -> SimpleNamespace:
    _install_ai_stub(client)
    return client


def _load_official_ai_module(lua: Any, dumps: Any) -> Any:
    """Load the game's own AITreeTools and AITreeResolver from the dump.

    The editing adapter, measure session and validator are load-time only for
    the read surface and are replaced by empty tables; the JSON-RPC router is
    the same inert shape as the official one.  The session and project
    resolution below runs the real resolver code, so the missing-manager text
    is the game's own.
    """
    tools_dir = dumps / "luascript" / "ugc" / "mcp" / "tools"
    resolver_source = (tools_dir / "aitreeresolver.lua").read_text(encoding="utf-8-sig")
    module_source = (tools_dir / "aitreetools.lua").read_text(encoding="utf-8-sig")
    globals_ = lua.globals()
    globals_.MCP_AI_RESOLVER_SOURCE = resolver_source
    globals_.MCP_AI_TOOLS_SOURCE = module_source
    return lua.execute(
        r"""
package.preload["luascript.ugc.mcp.protocol.JsonRpcRouter"] = function()
    return {
        ERR = {
            APP_ERROR = -32000,
            INTERNAL_ERROR = -32603,
            INVALID_PARAMS = -32602,
            METHOD_NOT_FOUND = -32601,
            INVALID_REQUEST = -32600,
            PARSE_ERROR = -32700,
        },
        MakeError = function(code, message, data)
            return { __rpc_error = { code = code, message = message, data = data } }
        end,
    }
end
package.preload["luascript.ugc.mcp.tools.AITreeEditingAdapter"] = function()
    return {}
end
package.preload["luascript.ugc.mcp.tools.AIEditorMeasureSession"] = function()
    return {}
end
package.preload["luascript.ugc.mcp.tools.AITreeValidation"] = function()
    return {}
end
local resolver = assert(load(MCP_AI_RESOLVER_SOURCE, "aitreeresolver.lua"))()
package.loaded["luascript.ugc.mcp.tools.AITreeResolver"] = resolver
local module = assert(load(MCP_AI_TOOLS_SOURCE, "aitreetools.lua"))()
package.loaded["luascript.ugc.mcp.tools.AITreeTools"] = module
return module
""",
        name="official_ai_tree_module",
    )


def _install_ai_project_manager(client: SimpleNamespace) -> None:
    """Give the real resolver a headless project library."""
    client.lua.execute(
        r"""
local ENGINE = FAKE_ENGINE
local LIBDIR = "data/w1001/CustomAI"
local manager = {
    uin = 10001,
    curState = "logoned",
    LibDB = {
        [LIBDIR] = { { uuid = "ai-tree-1", name = "Boss" } },
    },
}
ENGINE.instances["AIProjectManager"] = manager
AI_LIBDIR = LIBDIR
AI_PROJECTS = manager.LibDB[LIBDIR]
""",
        name="ai_project_manager",
    )


async def test_ai_read_tools_are_advertised_once_with_official_schemas(
    catalog: dict[str, dict[str, Any]],
) -> None:
    tools, shadowed = await _advertised_tools()
    names = [tool.name for tool in tools]
    by_name = {tool.name: tool for tool in tools}

    assert shadowed == []
    for name in AI_READ_TOOLS:
        entry = catalog[name]
        assert entry["surface"] == "bridged", name
        assert entry["module"] == AI_MODULE, name
        assert names.count(name) == 1, name
        tool = by_name[name]
        assert tool.parameters == entry["inputSchema"], name
        assert tool.description == entry["description"], name
        assert tool.timeout == entry["timeout"] + 10, name
        hints = {key: getattr(tool.annotations, key) for key in ANNOTATION_KEYS}
        assert hints == entry["annotations"], name


def test_ai_read_annotations_are_catalog_derived(
    catalog: dict[str, dict[str, Any]],
    ai_client: SimpleNamespace,
) -> None:
    for name in AI_READ_TOOLS:
        entry = catalog[name]
        lua_row = ai_client.mw.bridge.contract[name]
        assert lua_row is not None, name
        lua_hints = {key: bool(lua_row.annotations[key]) for key in ANNOTATION_KEYS}
        assert lua_hints == entry["annotations"], name

    for name in AI_READ_TOOLS:
        hints = catalog[name]["annotations"]
        assert hints["destructiveHint"] is False, name
        assert hints["readOnlyHint"] is (name != "init_ai_session"), name


def test_ai_read_dispatch_every_official_parameter_name(
    catalog: dict[str, dict[str, Any]],
    ai_client: SimpleNamespace,
) -> None:
    for name in AI_READ_TOOLS:
        entry = catalog[name]
        args = dict(AI_ALL_ARGS[name])
        result = _dispatch(ai_client, name, args)

        assert result.success is True, (name, result.result)
        received = ai_client.lua.globals().RECEIVED[name]
        assert _keys(received) == set(entry["inputSchema"].get("properties", {})), name
        for key, value in args.items():
            if isinstance(value, (str, int, float, bool)):
                assert received[key] == value, (name, key)


def test_ai_read_init_session_is_callable_with_only_owid(
    catalog: dict[str, dict[str, Any]],
    ai_client: SimpleNamespace,
) -> None:
    for name in AI_READ_TOOLS:
        args = dict(AI_MINIMAL_ARGS[name])
        entry = catalog[name]
        properties = entry["inputSchema"].get("properties", {})
        required = set(entry["inputSchema"].get("required", []))

        result = _dispatch(ai_client, name, args)

        assert result.success is True, (name, result.result)
        received = ai_client.lua.globals().RECEIVED[name]
        expected_keys = set(args)
        injected = "owid" in properties and "owid" not in required and "owid" not in args
        if injected:
            expected_keys.add("owid")
            assert received.owid == 1001, name
        assert _keys(received) == expected_keys, name
        assert required <= expected_keys, name

    init = ai_client.lua.globals().RECEIVED["init_ai_session"]
    assert _keys(init) == {"owid"}
    assert init.owid == 1001


def test_ai_read_failed_init_session_names_manager_and_next_call_works(
    ai_client: SimpleNamespace,
) -> None:
    failed = _dispatch(ai_client, "init_ai_session", {"owid": 666})

    assert failed.success is False
    assert failed.error.code == "EXEC_FAILED"
    assert "AIProjectManager" in failed.error.message
    assert "AIProjectManager" in failed.result

    # The failed session is not cached: the module is still reachable.
    assert ai_client.mw.bridge.unavailable["list_ai_trees"] is None
    recovered = _dispatch(ai_client, "list_ai_trees", {})
    assert recovered.success is True, recovered.result
    assert recovered.result.trees[1].tree_uuid == "ai-tree-1"


@pytest.mark.parametrize(
    ("name", "args"),
    AI_MALFORMED_CASES,
    ids=[case[0] for case in AI_MALFORMED_CASES],
)
def test_ai_read_malformed_input_is_invalid_params(
    ai_client: SimpleNamespace,
    name: str,
    args: dict[str, Any],
) -> None:
    result = _dispatch(ai_client, name, args)

    assert result.success is False, name
    assert result.error.code == "INVALID_PARAMS", name
    assert ai_client.lua.globals().RECEIVED[name] is None, name


def test_ai_read_misleading_success_output_is_never_success(
    ai_client: SimpleNamespace,
) -> None:
    result = _dispatch(ai_client, "get_ai_tree", {"tree_uuid": "rpc-fail"})

    assert result.success is False
    assert result.error.code == "UPSTREAM_ERROR"
    assert result.error.upstream_code == "AI_TREE_CORRUPT"
    assert result.error.upstream_message == "AI tree snapshot is unreadable"
    assert result.result.startswith("UPSTREAM_ERROR: AI tree snapshot is unreadable")
    assert ai_client.lua.globals().RECEIVED.get_ai_tree.tree_uuid == "rpc-fail"


def test_ai_read_stale_state_hits_the_stub_on_every_call(
    ai_client: SimpleNamespace,
) -> None:
    first = _dispatch(ai_client, "get_ai_tree", {"tree_uuid": "ai-tree-1"})
    second = _dispatch(ai_client, "get_ai_tree", {"tree_uuid": "ai-tree-1"})

    assert first.success is True and second.success is True
    assert first.result.revision == 1
    assert second.result.revision == 2
    assert ai_client.lua.globals().AI_TREE_READS == 2

    calls = [name for name in ai_client.lua.globals().CALLS.values()]
    assert calls.count("get_ai_tree") == 2
    assert "snapshot" not in ai_client.mw.bridge


def test_ai_read_official_missing_manager_is_named_and_recovers(
    mwrc_dumps: Any,
    client: SimpleNamespace,
) -> None:
    _load_official_ai_module(client.lua, mwrc_dumps)

    failed = _dispatch(client, "init_ai_session", {"owid": 1001})

    assert failed.success is False
    assert "AIProjectManager" in failed.error.message
    assert "AIProjectManager" in failed.result

    _install_ai_project_manager(client)

    session = _dispatch(client, "init_ai_session", {"owid": 1001})
    assert session.success is True, session.result
    assert session.result.ai_session_id == "10001@data/w1001/CustomAI"
    assert session.result.project_count == 1

    trees = _dispatch(client, "list_ai_trees", {})
    assert trees.success is True, trees.result
    assert trees.result.total == 1
    assert trees.result.trees[1].tree_uuid == "ai-tree-1"

    # A new project is visible on the next call: no snapshot is cached.
    client.lua.execute("AI_PROJECTS[2] = { uuid = 'ai-tree-2', name = 'Guard' }")
    refreshed = _dispatch(client, "list_ai_trees", {})
    assert refreshed.success is True, refreshed.result
    assert refreshed.result.total == 2


def test_ai_read_dirty_worktree_keeps_generated_files_untouched(
    ai_client: SimpleNamespace,
) -> None:
    with harness.generated_artifacts_unchanged():
        for name in AI_READ_TOOLS:
            result = _dispatch(ai_client, name, AI_MINIMAL_ARGS[name])
            assert result.success is True, (name, result.result)


# ---------------------------------------------------------------------------
# Unit 18: the AI behaviour-tree mutation surface
# ---------------------------------------------------------------------------

AI_WRITE_TOOLS = (
    "add_ai_node",
    "remove_ai_node",
    "move_ai_node",
    "set_ai_node_param",
    "bind_ai_node_param",
    "unbind_ai_node_param",
    "create_ai_blackboard_variable",
    "update_ai_blackboard_variable",
    "delete_ai_blackboard_variable",
    "validate_ai_tree",
    "arrange_ai_tree",
    "finalize_ai_tree",
    "save_ai_tree",
    "accept_ai_tree",
)

# The game's own revision-conflict text and shape, taken verbatim from
# AITreeEditingAdapter:CheckExpectedRevision and AITreeTools.errorResult:
# ``err("AI_TREE_REVISION_CONFLICT", ...)`` is returned through
# ``Router.MakeError(APP_ERROR, message, problem)``.
OFFICIAL_REVISION_CONFLICT_CODE = "AI_TREE_REVISION_CONFLICT"
OFFICIAL_REVISION_CONFLICT = "expected_revision does not match current tree revision"

# The four removals/finalize/accept carry destructiveHint; nothing else in the
# mutation surface does (validate_ai_tree is a pure validator).
DESTRUCTIVE_AI_WRITE_TOOLS = (
    "remove_ai_node",
    "delete_ai_blackboard_variable",
    "finalize_ai_tree",
    "accept_ai_tree",
)

# A revision value that a dispatcher would expose if it parsed, recomputed or
# re-serialized the caller's token.
REVISION_SENTINEL = "rev-0001:base"

# Smallest caller payload that satisfies the official ``required`` set.
AI_WRITE_MINIMAL_ARGS: dict[str, dict[str, Any]] = {
    "add_ai_node": {
        "tree_uuid": "ai-tree-1",
        "expected_revision": REVISION_SENTINEL,
        "node_type_id": 42,
        "relation": "child",
    },
    "remove_ai_node": {
        "tree_uuid": "ai-tree-1",
        "expected_revision": REVISION_SENTINEL,
        "node_uuid": "node-1",
    },
    "move_ai_node": {
        "tree_uuid": "ai-tree-1",
        "expected_revision": REVISION_SENTINEL,
        "node_uuid": "node-1",
        "relation": "top",
    },
    "set_ai_node_param": {
        "tree_uuid": "ai-tree-1",
        "expected_revision": REVISION_SENTINEL,
        "node_uuid": "node-1",
        "param_key": "speed",
        "value": 3,
    },
    "bind_ai_node_param": {
        "tree_uuid": "ai-tree-1",
        "expected_revision": REVISION_SENTINEL,
        "node_uuid": "node-1",
        "param_key": "speed",
        "binding": {"source": "blackboard", "name": "hp"},
    },
    "unbind_ai_node_param": {
        "tree_uuid": "ai-tree-1",
        "expected_revision": REVISION_SENTINEL,
        "node_uuid": "node-1",
        "param_key": "speed",
    },
    "create_ai_blackboard_variable": {
        "tree_uuid": "ai-tree-1",
        "expected_revision": REVISION_SENTINEL,
        "var_type": "number",
        "name": "hp",
    },
    "update_ai_blackboard_variable": {
        "tree_uuid": "ai-tree-1",
        "expected_revision": REVISION_SENTINEL,
        "variable_uuid": "var-1",
    },
    "delete_ai_blackboard_variable": {
        "tree_uuid": "ai-tree-1",
        "expected_revision": REVISION_SENTINEL,
        "variable_uuid": "var-1",
    },
    "validate_ai_tree": {"tree_uuid": "ai-tree-1"},
    "arrange_ai_tree": {
        "tree_uuid": "ai-tree-1",
        "expected_revision": REVISION_SENTINEL,
    },
    "finalize_ai_tree": {
        "tree_uuid": "ai-tree-1",
        "expected_revision": REVISION_SENTINEL,
    },
    "save_ai_tree": {
        "tree_uuid": "ai-tree-1",
        "expected_revision": REVISION_SENTINEL,
    },
    "accept_ai_tree": {"tree_uuid": "ai-tree-1"},
}

# Tool name -> caller args that must be rejected before the module is touched.
AI_WRITE_MALFORMED_CASES = (
    (
        "add_ai_node",
        {"tree_uuid": "ai-tree-1", "node_type_id": 42, "relation": "child"},
    ),
    (
        "remove_ai_node",
        {
            "tree_uuid": "ai-tree-1",
            "expected_revision": "rev-1",
            "node_uuid": "node-1",
            "bogus": 1,
        },
    ),
    (
        "move_ai_node",
        {
            "tree_uuid": "ai-tree-1",
            "expected_revision": "rev-1",
            "node_uuid": "node-1",
        },
    ),
    (
        "set_ai_node_param",
        {
            "tree_uuid": "ai-tree-1",
            "expected_revision": "rev-1",
            "node_uuid": "node-1",
            "param_key": "speed",
        },
    ),
    (
        "bind_ai_node_param",
        {
            "tree_uuid": "ai-tree-1",
            "expected_revision": "rev-1",
            "node_uuid": "node-1",
            "param_key": "speed",
        },
    ),
    (
        "unbind_ai_node_param",
        {
            "tree_uuid": "ai-tree-1",
            "expected_revision": "rev-1",
            "node_uuid": "node-1",
        },
    ),
    (
        "create_ai_blackboard_variable",
        {
            "tree_uuid": "ai-tree-1",
            "expected_revision": "rev-1",
            "var_type": "number",
        },
    ),
    (
        "update_ai_blackboard_variable",
        {"tree_uuid": "ai-tree-1", "expected_revision": "rev-1"},
    ),
    (
        "delete_ai_blackboard_variable",
        {"tree_uuid": "ai-tree-1", "variable_uuid": "var-1"},
    ),
    ("validate_ai_tree", {}),
    ("arrange_ai_tree", {"tree_uuid": "ai-tree-1", "unexpected": True}),
    ("finalize_ai_tree", {"tree_uuid": "ai-tree-1"}),
    ("save_ai_tree", {}),
    ("accept_ai_tree", {"tree_uuid": "ai-tree-1", "unexpected": True}),
)

# Canned official module.  Every call is counted per tool so a retry after a
# revision conflict is visible, and every produced revision is recorded so the
# caller-visible payload can be compared with what the module returned.
AI_WRITE_STUB_SOURCE = r"""
MUTATION_CALLS = {}
REVISION_SEQ = {}
LAST_REVISION = {}

local function next_revision(tree_uuid)
    local n = (REVISION_SEQ[tree_uuid] or 0) + 1
    REVISION_SEQ[tree_uuid] = n
    return "rev-" .. tostring(n)
end

local function count_call(name, args)
    MUTATION_CALLS[name] = (MUTATION_CALLS[name] or 0) + 1
    RECORD_TOOL_CALL(name, args)
end

local function revision_conflict()
    -- Mirrors Router.MakeError(Router.ERR.APP_ERROR, problem.message, problem)
    -- with the problem table built by Adapter:CheckExpectedRevision.
    return {
        __rpc_error = {
            code = -32000,
            message = "expected_revision does not match current tree revision",
            data = {
                code = "AI_TREE_REVISION_CONFLICT",
                message = "expected_revision does not match current tree revision",
                current_revision = "rev-9",
            },
        },
    }
end

local function mutate(name, args, rpc_fail_key)
    count_call(name, args)

    if args.expected_revision == "stale-revision" then
        return revision_conflict()
    end

    if rpc_fail_key ~= nil and args[rpc_fail_key] == "rpc-fail" then
        -- An upstream failure that marks itself successful must never reach
        -- the caller as success.
        return {
            success = true,
            __rpc_error = {
                code = -32000,
                message = name .. " write failed",
                data = { code = "AI_TREE_WRITE_FAILED" },
            },
        }
    end

    local revision = next_revision(args.tree_uuid)
    LAST_REVISION[name] = revision

    return {
        tree_uuid = args.tree_uuid,
        previous_revision = args.expected_revision,
        revision = revision,
        dirty = true,
        saved = false,
        changed_node_uuids = { "node-1" },
        warnings = {},
        ai_session_id = "ai-session-1",
    }
end

local TOOLS = {}

local MUTATION_NAMES = {
    "add_ai_node",
    "remove_ai_node",
    "move_ai_node",
    "bind_ai_node_param",
    "unbind_ai_node_param",
    "create_ai_blackboard_variable",
    "update_ai_blackboard_variable",
    "delete_ai_blackboard_variable",
    "arrange_ai_tree",
    "finalize_ai_tree",
    "save_ai_tree",
    "accept_ai_tree",
}

for _, name in ipairs(MUTATION_NAMES) do
    local tool_name = name
    TOOLS[tool_name] = {
        name = tool_name,
        run = function(args)
            return mutate(tool_name, args)
        end,
    }
end

TOOLS.set_ai_node_param = {
    name = "set_ai_node_param",
    run = function(args)
        return mutate("set_ai_node_param", args, "param_key")
    end,
}

TOOLS.validate_ai_tree = {
    name = "validate_ai_tree",
    run = function(args)
        count_call("validate_ai_tree", args)
        return {
            valid = true,
            revision = args.revision or "rev-0",
            errors = {},
        }
    end,
}

package.preload["luascript.ugc.mcp.tools.AITreeTools"] = function()
    return TOOLS
end
"""


def _install_ai_write_stub(client: SimpleNamespace) -> None:
    client.lua.execute(AI_WRITE_STUB_SOURCE, name="ai_write_stubs")


@pytest.fixture
def ai_write_client(client: SimpleNamespace) -> SimpleNamespace:
    _install_ai_write_stub(client)
    return client


def _mutation_calls(client: SimpleNamespace, name: str) -> int:
    return client.lua.globals().MUTATION_CALLS[name] or 0


async def test_ai_write_tools_are_advertised_once_with_official_schemas(
    catalog: dict[str, dict[str, Any]],
) -> None:
    tools, shadowed = await _advertised_tools()
    names = [tool.name for tool in tools]
    by_name = {tool.name: tool for tool in tools}

    assert shadowed == []
    for name in AI_WRITE_TOOLS:
        entry = catalog[name]
        assert entry["surface"] == "bridged", name
        assert entry["module"] == AI_MODULE, name
        assert names.count(name) == 1, name
        tool = by_name[name]
        assert tool.parameters == entry["inputSchema"], name
        assert tool.description == entry["description"], name
        assert tool.timeout == entry["timeout"] + 10, name
        hints = {key: getattr(tool.annotations, key) for key in ANNOTATION_KEYS}
        assert hints == entry["annotations"], name


def test_ai_write_destructive_annotation_set(
    catalog: dict[str, dict[str, Any]],
    ai_write_client: SimpleNamespace,
) -> None:
    destructive = {
        name for name in AI_WRITE_TOOLS if catalog[name]["annotations"]["destructiveHint"] is True
    }
    assert destructive == set(DESTRUCTIVE_AI_WRITE_TOOLS)
    for name in DESTRUCTIVE_AI_WRITE_TOOLS:
        assert catalog[name]["annotations"]["destructiveHint"] is True, name

    for name in AI_WRITE_TOOLS:
        expected = catalog[name]["annotations"]
        lua_row = ai_write_client.mw.bridge.contract[name]
        assert lua_row is not None, name
        lua_hints = {key: bool(lua_row.annotations[key]) for key in ANNOTATION_KEYS}
        assert lua_hints == expected, name
        # validate_ai_tree is a pure validator; every other mutation writes.
        assert expected["readOnlyHint"] is (name == "validate_ai_tree"), name
        assert expected["openWorldHint"] is False, name


def test_ai_write_dispatch_every_official_parameter_name(
    catalog: dict[str, dict[str, Any]],
    ai_write_client: SimpleNamespace,
) -> None:
    for name in AI_WRITE_TOOLS:
        entry = catalog[name]
        args = _all_official_args(entry)
        result = _dispatch(ai_write_client, name, args)

        assert result.success is True, (name, result.result)
        received = ai_write_client.lua.globals().RECEIVED[name]
        assert _keys(received) == set(entry["inputSchema"].get("properties", {})), name
        for key, value in args.items():
            if isinstance(value, (str, int, float, bool)):
                assert received[key] == value, (name, key)


def test_ai_write_dispatch_minimal_args(
    catalog: dict[str, dict[str, Any]],
    ai_write_client: SimpleNamespace,
) -> None:
    for name in AI_WRITE_TOOLS:
        args = dict(AI_WRITE_MINIMAL_ARGS[name])
        entry = catalog[name]
        properties = entry["inputSchema"].get("properties", {})
        required = set(entry["inputSchema"].get("required", []))

        result = _dispatch(ai_write_client, name, args)

        assert result.success is True, (name, result.result)
        received = ai_write_client.lua.globals().RECEIVED[name]
        expected_keys = set(args)
        injected = "owid" in properties and "owid" not in required and "owid" not in args
        if injected:
            expected_keys.add("owid")
            assert received.owid == 1001, name
        assert _keys(received) == expected_keys, name
        assert required <= expected_keys, name
        assert _mutation_calls(ai_write_client, name) == 1, name


def test_ai_write_expected_revision_is_passed_through_untouched(
    catalog: dict[str, dict[str, Any]],
    ai_write_client: SimpleNamespace,
) -> None:
    checked = 0
    for name in AI_WRITE_TOOLS:
        entry = catalog[name]
        properties = entry["inputSchema"].get("properties", {})
        if "expected_revision" not in properties:
            continue

        args = dict(AI_WRITE_MINIMAL_ARGS[name])
        args["expected_revision"] = REVISION_SENTINEL
        result = _dispatch(ai_write_client, name, args)

        assert result.success is True, (name, result.result)
        received = ai_write_client.lua.globals().RECEIVED[name]
        assert received.expected_revision == REVISION_SENTINEL, name
        assert isinstance(received.expected_revision, str), name

        payload = result.result
        # The caller's token comes back verbatim; the revision in the payload
        # is the one the official module produced, not one we recomputed.
        assert payload.previous_revision == REVISION_SENTINEL, name
        assert payload.revision == ai_write_client.lua.globals().LAST_REVISION[name]
        # The official session id travels with the payload unchanged.
        assert payload.ai_session_id == "ai-session-1", name
        checked += 1

    assert checked == len(AI_WRITE_TOOLS) - 1

    # ``ai_session_id`` is resolver context, not a caller parameter; the
    # official schema rejects it and we never synthesize or rewrite it.
    before = _mutation_calls(ai_write_client, "remove_ai_node")
    polluted = dict(AI_WRITE_MINIMAL_ARGS["remove_ai_node"])
    polluted["ai_session_id"] = "caller-supplied"
    rejected = _dispatch(ai_write_client, "remove_ai_node", polluted)

    assert rejected.success is False
    assert rejected.error.code == "INVALID_PARAMS"
    assert "ai_session_id" in rejected.error.message
    assert _mutation_calls(ai_write_client, "remove_ai_node") == before


def test_ai_write_stale_revision_returns_official_message_without_retry(
    catalog: dict[str, dict[str, Any]],
    ai_write_client: SimpleNamespace,
) -> None:
    args = dict(AI_WRITE_MINIMAL_ARGS["remove_ai_node"])
    args["expected_revision"] = "stale-revision"

    result = _dispatch(ai_write_client, "remove_ai_node", args)

    assert result.success is False
    assert result.error.code == "REVISION_MISMATCH"
    assert result.error.message == OFFICIAL_REVISION_CONFLICT
    assert result.error.retryable is False
    assert result.result == "REVISION_MISMATCH: " + OFFICIAL_REVISION_CONFLICT

    # No retry and no sibling tool: exactly the one official call happened.
    assert _mutation_calls(ai_write_client, "remove_ai_node") == 1
    assert _mutation_calls(ai_write_client, "add_ai_node") == 0
    assert ai_write_client.lua.globals().CALLS[1] == "remove_ai_node"
    assert len(list(ai_write_client.lua.globals().CALLS.values())) == 1

    # The official business code is the game's, not one we invented.
    assert catalog["remove_ai_node"]["inputSchema"]["required"].count("expected_revision") == 1


@pytest.mark.parametrize(
    ("name", "args"),
    AI_WRITE_MALFORMED_CASES,
    ids=[case[0] for case in AI_WRITE_MALFORMED_CASES],
)
def test_ai_write_malformed_input_is_invalid_params(
    ai_write_client: SimpleNamespace,
    name: str,
    args: dict[str, Any],
) -> None:
    result = _dispatch(ai_write_client, name, args)

    assert result.success is False, name
    assert result.error.code == "INVALID_PARAMS", name
    assert ai_write_client.lua.globals().RECEIVED[name] is None, name
    assert _mutation_calls(ai_write_client, name) == 0, name


def test_ai_write_misleading_success_output_is_never_success(
    ai_write_client: SimpleNamespace,
) -> None:
    args = dict(AI_WRITE_MINIMAL_ARGS["set_ai_node_param"])
    args["param_key"] = "rpc-fail"

    result = _dispatch(ai_write_client, "set_ai_node_param", args)

    assert result.success is False
    assert result.error.code == "UPSTREAM_ERROR"
    assert result.error.upstream_code == "AI_TREE_WRITE_FAILED"
    assert result.error.upstream_message == "set_ai_node_param write failed"
    assert result.result == ("UPSTREAM_ERROR: set_ai_node_param write failed")
    assert _mutation_calls(ai_write_client, "set_ai_node_param") == 1


def test_ai_write_stale_state_never_recomputes_revision(
    ai_write_client: SimpleNamespace,
) -> None:
    args = dict(AI_WRITE_MINIMAL_ARGS["save_ai_tree"])

    first = _dispatch(ai_write_client, "save_ai_tree", args)
    second = _dispatch(ai_write_client, "save_ai_tree", args)

    assert first.success is True, first.result
    assert second.success is True, second.result

    # The dispatcher hands the caller's token to the module on every call and
    # returns the module's revision on every call; nothing is cached.
    for call in (first, second):
        assert call.result.previous_revision == REVISION_SENTINEL
    assert first.result.revision != second.result.revision
    assert first.result.revision == "rev-1"
    assert second.result.revision == "rev-2"
    assert second.result.revision == ai_write_client.lua.globals().LAST_REVISION["save_ai_tree"]
    assert _mutation_calls(ai_write_client, "save_ai_tree") == 2

    bridge = ai_write_client.mw.bridge
    for field in ("revision", "expected_revision", "pending_revision", "snapshot"):
        assert bridge[field] is None, field


def test_ai_write_dirty_worktree_keeps_generated_files_untouched(
    ai_write_client: SimpleNamespace,
) -> None:
    with harness.generated_artifacts_unchanged():
        for name in AI_WRITE_TOOLS:
            result = _dispatch(ai_write_client, name, AI_WRITE_MINIMAL_ARGS[name])
            assert result.success is True, (name, result.result)


# ---------------------------------------------------------------------------
# Unit 19: the skill/timeline read surface
# ---------------------------------------------------------------------------

SKILL_READ_TOOLS = (
    "list_skill_capabilities",
    "list_skill_assets",
    "list_timeline_node_types",
    "get_timeline_node_schema",
    "get_skill_bundle",
    "get_timeline_asset",
    "get_timeline_node",
    "validate_skill_bundle",
)

SKILL_MODULE = "luascript.ugc.mcp.tools.SkillTools"
SKILL_BRIDGE = "luascript.ugc.mcp.tools.SkillConfigBridge"

# Smallest caller payload that satisfies the official ``required`` set.  The
# dispatcher never injects ``owid`` into a SkillTools call: the skill session
# owns the authoritative world id.
SKILL_READ_MINIMAL_ARGS: dict[str, dict[str, Any]] = {
    "list_skill_capabilities": {},
    "list_skill_assets": {},
    "list_timeline_node_types": {},
    "get_timeline_node_schema": {"node_type": "clip_move"},
    "get_skill_bundle": {"skill_name": "fireball"},
    "get_timeline_asset": {"timeline_id": "tl-1"},
    "get_timeline_node": {"timeline_id": "tl-1", "node_id": "node-1"},
    "validate_skill_bundle": {"skill_name": "fireball", "strict": True},
}

# Tool name -> caller args that must be rejected before the module is touched.
SKILL_READ_MALFORMED_CASES = (
    ("list_skill_capabilities", {"extra": 1}),
    ("list_skill_assets", {"extra": 1}),
    ("list_timeline_node_types", {"bogus": True}),
    ("get_timeline_node_schema", {}),
    ("get_skill_bundle", {}),
    ("get_timeline_asset", {}),
    ("get_timeline_node", {"timeline_id": "tl-1"}),
    ("validate_skill_bundle", {"extra": 1}),
)

# Canned official modules.  The bridge stub owns the session state so a test
# can flip it without reloading client.lua.
SKILL_STUB_SOURCE = r"""
SKILL_READ_SEQ = {}
SKILL_BEGIN_CALLS = 0
SKILL_STATUS_CALLS = 0
SKILL_SESSION_OK = false
SKILL_BEGIN_FAILS = false
SKILL_SESSION_ERROR = "Skill session is not initialized"
SKILL_LONG_DIAGNOSTIC = string.rep("official-payload-", 400)

package.preload["luascript.ugc.mcp.tools.SkillConfigBridge"] = function()
    return {
        BeginSession = function(owid)
            SKILL_BEGIN_CALLS = SKILL_BEGIN_CALLS + 1
            if SKILL_BEGIN_FAILS then
                error("skill backend exploded")
            end
            return { ok = true, owid = owid }
        end,
        GetStatus = function()
            SKILL_STATUS_CALLS = SKILL_STATUS_CALLS + 1
            if SKILL_SESSION_OK then
                return { ok = true }
            end
            return {
                ok = false,
                code = "SKILL_SESSION_UNAVAILABLE",
                message = SKILL_SESSION_ERROR,
            }
        end,
    }
end

local function next_revision(name)
    local n = (SKILL_READ_SEQ[name] or 0) + 1
    SKILL_READ_SEQ[name] = n
    return string.format("rev-%s-%d:base+08:00", name, n)
end

local function official_payload(name, args)
    RECORD_TOOL_CALL(name, args)
    if name == "get_skill_bundle" and args.skill_name == "rpc-fail" then
        -- An upstream failure that marks itself successful must never reach
        -- the caller as success.
        return {
            success = true,
            __rpc_error = {
                code = -32000,
                message = "skill bundle could not be read",
                data = { code = "SKILL_BUNDLE_UNREADABLE" },
            },
        }
    end
    return {
        ok = true,
        tool = name,
        revision = next_revision(name),
        requested = {
            skill_name = args.skill_name,
            timeline_id = args.timeline_id,
            node_id = args.node_id,
            node_type = args.node_type,
            asset_type = args.asset_type,
            kind = args.kind,
        },
        nested = { { 1, "one" }, { 2, "two" } },
        diagnostics = SKILL_LONG_DIAGNOSTIC,
    }
end

local TOOLS = {}
local NAMES = {
    "list_skill_capabilities",
    "list_skill_assets",
    "list_timeline_node_types",
    "get_timeline_node_schema",
    "get_skill_bundle",
    "get_timeline_asset",
    "get_timeline_node",
    "validate_skill_bundle",
}
for _, name in ipairs(NAMES) do
    local tool_name = name
    TOOLS[tool_name] = {
        name = tool_name,
        run = function(args)
            return official_payload(tool_name, args)
        end,
    }
end
package.preload["luascript.ugc.mcp.tools.SkillTools"] = function()
    return TOOLS
end
"""

# The exact fields the stub copies out of the caller arguments.
SKILL_REQUESTED_KEYS = (
    "skill_name",
    "timeline_id",
    "node_id",
    "node_type",
    "asset_type",
    "kind",
)


def _install_skill_stub(client: SimpleNamespace) -> None:
    client.lua.execute(SKILL_STUB_SOURCE, name="skill_tool_stubs")


def _open_skill_session(client: SimpleNamespace) -> None:
    client.lua.execute("SKILL_SESSION_OK = true")
    # A native call runs ensure_session, which bootstraps the skill session.
    native = _dispatch(client, "list_prefabs", {"libdir": "lib"})
    assert native.success is True, native.result


@pytest.fixture
def skill_read_client(client: SimpleNamespace) -> SimpleNamespace:
    _install_skill_stub(client)
    _open_skill_session(client)
    return client


def _lua_to_python(value: Any) -> Any:
    """Lossless conversion of a returned Lua table for payload comparison."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(key): _lua_to_python(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_lua_to_python(item) for item in value]
    items = list(value.items())
    if not items:
        return {}
    if all(isinstance(key, int) for key, _ in items):
        ordered = sorted(items)
        if [key for key, _ in ordered] == list(range(1, len(items) + 1)):
            return [_lua_to_python(item) for _, item in ordered]
    return {str(key): _lua_to_python(item) for key, item in items}


def _canonical(value: Any) -> str:
    return json.dumps(
        _lua_to_python(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _expected_skill_payload(
    name: str,
    args: dict[str, Any],
    revision: str,
) -> dict[str, Any]:
    return {
        "ok": True,
        "tool": name,
        "revision": revision,
        "requested": {key: args[key] for key in SKILL_REQUESTED_KEYS if key in args},
        "nested": [[1, "one"], [2, "two"]],
        "diagnostics": "official-payload-" * 400,
    }


async def test_skill_read_tools_are_advertised_once_with_official_schemas(
    catalog: dict[str, dict[str, Any]],
) -> None:
    tools, shadowed = await _advertised_tools()
    names = [tool.name for tool in tools]
    by_name = {tool.name: tool for tool in tools}

    assert shadowed == []
    for name in SKILL_READ_TOOLS:
        entry = catalog[name]
        assert entry["surface"] == "bridged", name
        assert entry["module"] == SKILL_MODULE, name
        assert names.count(name) == 1, name
        tool = by_name[name]
        assert tool.parameters == entry["inputSchema"], name
        assert tool.description == entry["description"], name
        assert tool.timeout == entry["timeout"] + 10, name
        hints = {key: getattr(tool.annotations, key) for key in ANNOTATION_KEYS}
        assert hints == entry["annotations"], name


def test_skill_read_annotations_are_catalog_derived(
    catalog: dict[str, dict[str, Any]],
    skill_read_client: SimpleNamespace,
) -> None:
    for name in SKILL_READ_TOOLS:
        expected = catalog[name]["annotations"]
        assert expected["readOnlyHint"] is True, name
        assert expected["destructiveHint"] is False, name
        assert expected["idempotentHint"] is True, name
        assert expected["openWorldHint"] is False, name

        lua_row = skill_read_client.mw.bridge.contract[name]
        assert lua_row is not None, name
        lua_hints = {key: bool(lua_row.annotations[key]) for key in ANNOTATION_KEYS}
        assert lua_hints == expected, name


def test_skill_read_dispatch_every_official_parameter_name(
    catalog: dict[str, dict[str, Any]],
    skill_read_client: SimpleNamespace,
) -> None:
    for name in SKILL_READ_TOOLS:
        entry = catalog[name]
        args = _all_official_args(entry)
        result = _dispatch(skill_read_client, name, args)

        assert result.success is True, (name, result.result)
        received = skill_read_client.lua.globals().RECEIVED[name]
        assert _keys(received) == set(entry["inputSchema"].get("properties", {})), name
        for key, value in args.items():
            if isinstance(value, (str, int, float, bool)):
                assert received[key] == value, (name, key)


def test_skill_read_minimal_args_payload_is_byte_identical(
    catalog: dict[str, dict[str, Any]],
    skill_read_client: SimpleNamespace,
) -> None:
    for name in SKILL_READ_TOOLS:
        args = dict(SKILL_READ_MINIMAL_ARGS[name])
        entry = catalog[name]
        required = set(entry["inputSchema"].get("required", []))

        result = _dispatch(skill_read_client, name, args)

        assert result.success is True, (name, result.result)
        received = skill_read_client.lua.globals().RECEIVED[name]
        # The skill session owns owid; nothing else may be injected or dropped.
        assert _keys(received) == set(args), name
        assert required <= set(args), name

        expected = _expected_skill_payload(
            name,
            args,
            f"rev-{name}-1:base+08:00",
        )
        assert _canonical(result.result) == _canonical(expected), name
        assert result.result.revision == f"rev-{name}-1:base+08:00", name

    assert skill_read_client.lua.globals().SKILL_BEGIN_CALLS == 1


def test_skill_read_session_unavailable_returns_session_unavailable(
    client: SimpleNamespace,
) -> None:
    exempt = {
        "list_skill_capabilities",
        "list_timeline_node_types",
        "get_timeline_node_schema",
    }
    for name in SKILL_READ_TOOLS:
        result = _dispatch(client, name, dict(SKILL_READ_MINIMAL_ARGS[name]))

        assert result.success is False, name
        if name in exempt:
            # Catalog-only queries bypass the backend session gate.
            assert result.error.code == "TOOL_UNAVAILABLE", name
        else:
            assert result.error.code == "SESSION_UNAVAILABLE", name
        assert client.lua.globals().RECEIVED[name] is None, name

    # The prefab session and every non-skill tool keep working.
    native = _dispatch(client, "list_prefabs", {"libdir": "lib"})
    assert native.success is True, native.result

    status = _dispatch(client, "mcp_status", {})
    assert status.success is True
    assert status.result.skill_session is False
    assert SKILL_BRIDGE in str(status.result.skill_session_error)


def test_skill_read_failing_begin_session_is_reported_and_process_stays_healthy(
    client: SimpleNamespace,
) -> None:
    _install_skill_stub(client)
    client.lua.execute("SKILL_BEGIN_FAILS = true")

    boot = _dispatch(client, "list_prefabs", {"libdir": "lib"})
    assert boot.success is True, boot.result

    status = _dispatch(client, "mcp_status", {})
    assert status.success is True
    assert status.result.skill_session is False
    assert "skill backend exploded" in str(status.result.skill_session_error)

    # Exactly one bootstrap attempt; the failure is not retried per request.
    assert client.lua.globals().SKILL_BEGIN_CALLS == 1

    failed = _dispatch(
        client,
        "validate_skill_bundle",
        {"skill_name": "fireball"},
    )
    assert failed.success is False
    assert failed.error.code == "SESSION_UNAVAILABLE"
    assert client.lua.globals().RECEIVED["validate_skill_bundle"] is None

    # The process is still healthy: native and other bridged tools work.
    native = _dispatch(client, "list_prefabs", {"libdir": "lib"})
    assert native.success is True, native.result
    prefab = _dispatch(client, "open_prefab", {"uuid": "prefab-1"})
    assert prefab.success is True, prefab.result
    assert client.lua.globals().SKILL_BEGIN_CALLS == 1


@pytest.mark.parametrize(
    ("name", "args"),
    SKILL_READ_MALFORMED_CASES,
    ids=[case[0] for case in SKILL_READ_MALFORMED_CASES],
)
def test_skill_read_malformed_input_is_invalid_params(
    skill_read_client: SimpleNamespace,
    name: str,
    args: dict[str, Any],
) -> None:
    result = _dispatch(skill_read_client, name, args)

    assert result.success is False, name
    assert result.error.code == "INVALID_PARAMS", name
    assert skill_read_client.lua.globals().RECEIVED[name] is None, name


def test_skill_read_misleading_success_output_is_never_success(
    skill_read_client: SimpleNamespace,
) -> None:
    result = _dispatch(
        skill_read_client,
        "get_skill_bundle",
        {"skill_name": "rpc-fail"},
    )

    assert result.success is False
    assert result.error.code == "UPSTREAM_ERROR"
    assert result.error.upstream_code == "SKILL_BUNDLE_UNREADABLE"
    assert result.error.upstream_message == "skill bundle could not be read"
    assert result.result == "UPSTREAM_ERROR: skill bundle could not be read"
    received = skill_read_client.lua.globals().RECEIVED["get_skill_bundle"]
    assert _keys(received) == {"skill_name"}
    assert received.skill_name == "rpc-fail"


def test_skill_read_stale_state_never_caches_payloads(
    skill_read_client: SimpleNamespace,
) -> None:
    first = _dispatch(
        skill_read_client,
        "get_skill_bundle",
        {"skill_name": "fireball"},
    )
    second = _dispatch(
        skill_read_client,
        "get_skill_bundle",
        {"skill_name": "fireball"},
    )

    assert first.success is True and second.success is True
    assert first.result.revision == "rev-get_skill_bundle-1:base+08:00"
    assert second.result.revision == "rev-get_skill_bundle-2:base+08:00"
    assert _canonical(first.result) != _canonical(second.result)

    calls = list(skill_read_client.lua.globals().CALLS.values())
    assert calls.count("get_skill_bundle") == 2
    assert skill_read_client.lua.globals().SKILL_STATUS_CALLS == 2

    bridge = skill_read_client.mw.bridge
    for field in ("revision", "payload", "bundle", "snapshot"):
        assert bridge[field] is None, field


def test_skill_read_dirty_worktree_keeps_generated_files_untouched(
    skill_read_client: SimpleNamespace,
) -> None:
    with harness.generated_artifacts_unchanged():
        for name in SKILL_READ_TOOLS:
            result = _dispatch(skill_read_client, name, SKILL_READ_MINIMAL_ARGS[name])
            assert result.success is True, (name, result.result)


# ---------------------------------------------------------------------------
# Unit 20: the skill/timeline write surface
# ---------------------------------------------------------------------------

SKILL_WRITE_TOOLS = (
    "create_skill_bundle",
    "update_skill_asset",
    "delete_skill_bundle",
    "create_timeline_asset",
    "update_timeline_asset",
    "delete_timeline_asset",
    "add_timeline_node",
    "set_timeline_node_params",
    "move_timeline_node",
    "remove_timeline_node",
    "bind_item_skills",
    "accept_skill_bundle",
)

# The three removals delete persisted content.  ``accept_skill_bundle`` is
# also flagged destructive by the official catalog because it re-reads and
# accepts (persists) a bundle.
DESTRUCTIVE_SKILL_WRITE_TOOLS = (
    "delete_skill_bundle",
    "delete_timeline_asset",
    "remove_timeline_node",
    "accept_skill_bundle",
)

# The game's own revision-conflict and validation wording, taken verbatim from
# SkillTools (``JsonRpcRouter.MakeError(APP_ERROR, ...)`` with the business
# code in ``data.code``).
OFFICIAL_SKILL_REVISION_CONFLICT_CODE = "SKILL_REVISION_CONFLICT"
OFFICIAL_SKILL_REVISION_CONFLICT = "Skill bundle revision conflict"
OFFICIAL_SKILL_VALIDATION_CODE = "SKILL_VALIDATION_FAILED"
OFFICIAL_SKILL_VALIDATION_MESSAGE = (
    'Skill validation failed: skill.reference: unknown timeline "missing-tl"'
)
OFFICIAL_SKILL_SAVE_FAILED_MESSAGE = "Skill config Bridge call failed: backend exploded"

SKILL_WRITE_REVISION_SENTINEL = "rev-0007:base+08:00"

# Smallest caller payload that satisfies the official ``required`` set.  The
# skill session owns owid for every SkillTools call, so nothing is injected.
SKILL_WRITE_MINIMAL_ARGS: dict[str, dict[str, Any]] = {
    "create_skill_bundle": {
        "skill_name": "fireball",
        "expected_revision": SKILL_WRITE_REVISION_SENTINEL,
    },
    "update_skill_asset": {
        "skill_name": "fireball",
        "expected_revision": SKILL_WRITE_REVISION_SENTINEL,
    },
    "delete_skill_bundle": {
        "skill_name": "fireball",
        "expected_bundle_revision": SKILL_WRITE_REVISION_SENTINEL,
        "confirm": True,
    },
    "create_timeline_asset": {
        "timeline_id": "tl-1",
        "expected_revision": SKILL_WRITE_REVISION_SENTINEL,
    },
    "update_timeline_asset": {
        "timeline_id": "tl-1",
        "expected_revision": SKILL_WRITE_REVISION_SENTINEL,
        "patch": {},
    },
    "delete_timeline_asset": {
        "timeline_id": "tl-1",
        "expected_revision": SKILL_WRITE_REVISION_SENTINEL,
        "confirm": True,
    },
    "add_timeline_node": {
        "timeline_id": "tl-1",
        "expected_revision": SKILL_WRITE_REVISION_SENTINEL,
        "node_id": "node-1",
        "node_type": "clip_move",
    },
    "set_timeline_node_params": {
        "timeline_id": "tl-1",
        "expected_revision": SKILL_WRITE_REVISION_SENTINEL,
        "node_id": "node-1",
        "params": {},
    },
    "move_timeline_node": {
        "timeline_id": "tl-1",
        "expected_revision": SKILL_WRITE_REVISION_SENTINEL,
        "node_id": "node-1",
    },
    "remove_timeline_node": {
        "timeline_id": "tl-1",
        "expected_revision": SKILL_WRITE_REVISION_SENTINEL,
        "node_id": "node-1",
    },
    "bind_item_skills": {
        "skills": ["fireball"],
        "mode": "replace",
        "expected_revision": SKILL_WRITE_REVISION_SENTINEL,
    },
    "accept_skill_bundle": {"skill_name": "fireball"},
}

# Tool name -> caller args that must be rejected before the module is touched.
# The two deletions and ``remove_timeline_node`` require ``confirm``; every
# mutation requires its official revision field.
SKILL_WRITE_MALFORMED_CASES = (
    ("create_skill_bundle", {"skill_name": "fireball"}),
    (
        "update_skill_asset",
        {
            "skill_name": "fireball",
            "expected_revision": SKILL_WRITE_REVISION_SENTINEL,
            "unexpected": 1,
        },
    ),
    (
        "delete_skill_bundle",
        {
            "skill_name": "fireball",
            "expected_bundle_revision": SKILL_WRITE_REVISION_SENTINEL,
        },
    ),
    ("create_timeline_asset", {}),
    (
        "update_timeline_asset",
        {
            "timeline_id": "tl-1",
            "expected_revision": SKILL_WRITE_REVISION_SENTINEL,
        },
    ),
    (
        "delete_timeline_asset",
        {
            "timeline_id": "tl-1",
            "expected_revision": SKILL_WRITE_REVISION_SENTINEL,
        },
    ),
    (
        "add_timeline_node",
        {
            "timeline_id": "tl-1",
            "expected_revision": SKILL_WRITE_REVISION_SENTINEL,
            "node_type": "clip_move",
        },
    ),
    (
        "set_timeline_node_params",
        {
            "timeline_id": "tl-1",
            "expected_revision": SKILL_WRITE_REVISION_SENTINEL,
            "node_id": "node-1",
        },
    ),
    (
        "move_timeline_node",
        {
            "timeline_id": "tl-1",
            "expected_revision": SKILL_WRITE_REVISION_SENTINEL,
            "node_id": "node-1",
            "bogus": 1,
        },
    ),
    (
        "remove_timeline_node",
        {
            "timeline_id": "tl-1",
            "expected_revision": SKILL_WRITE_REVISION_SENTINEL,
        },
    ),
    ("bind_item_skills", {"skills": ["fireball"], "mode": "replace"}),
    ("accept_skill_bundle", {"skill_name": "fireball", "unexpected": 1}),
)

SKILL_WRITE_ASSET_TYPES = {
    "create_skill_bundle": "skill",
    "update_skill_asset": "skill",
    "delete_skill_bundle": "skill",
    "create_timeline_asset": "timeline",
    "update_timeline_asset": "timeline",
    "delete_timeline_asset": "timeline",
    "add_timeline_node": "timeline_node",
    "set_timeline_node_params": "timeline_node",
    "move_timeline_node": "timeline_node",
    "remove_timeline_node": "timeline_node",
    "bind_item_skills": "item",
    "accept_skill_bundle": "skill",
}

# Canned official module.  It mirrors the shapes produced by SkillTools:
# successful mutations return the adapter's payload, failures return the
# ``JsonRpcRouter.MakeError`` table with the game's business code in
# ``data.code``.  ``SKILL_WRITE_APPLIED`` models persisted state so a rejected
# commit can be proven not to apply partially.
SKILL_WRITE_STUB_SOURCE = r"""
SKILL_WRITE_SEQ = {}
SKILL_WRITE_LAST_REVISION = {}
SKILL_WRITE_CALLS = {}
SKILL_WRITE_APPLIED = {}
SKILL_WRITE_COMMIT_ATTEMPTS = 0
SKILL_W_BEGIN_CALLS = 0
SKILL_W_SESSION_OK = false

package.preload["luascript.ugc.mcp.tools.SkillConfigBridge"] = function()
    return {
        BeginSession = function(owid)
            SKILL_W_BEGIN_CALLS = SKILL_W_BEGIN_CALLS + 1
            return { ok = true, owid = owid }
        end,
        GetStatus = function()
            if SKILL_W_SESSION_OK then
                return { ok = true }
            end
            return {
                ok = false,
                code = "SKILL_SESSION_UNAVAILABLE",
                message = "Skill session is not initialized",
            }
        end,
    }
end

local ASSET_TYPES = {
    create_skill_bundle = "skill",
    update_skill_asset = "skill",
    delete_skill_bundle = "skill",
    create_timeline_asset = "timeline",
    update_timeline_asset = "timeline",
    delete_timeline_asset = "timeline",
    add_timeline_node = "timeline_node",
    set_timeline_node_params = "timeline_node",
    move_timeline_node = "timeline_node",
    remove_timeline_node = "timeline_node",
    bind_item_skills = "item",
    accept_skill_bundle = "skill",
}

local function next_revision(name)
    local n = (SKILL_WRITE_SEQ[name] or 0) + 1
    SKILL_WRITE_SEQ[name] = n
    return string.format("wrev-%s-%d", name, n)
end

local function revision_conflict(name)
    local messages = {
        delete_skill_bundle = "Skill bundle revision conflict",
    }
    local message = messages[name] or "Timeline revision conflict"
    return {
        __rpc_error = {
            code = -32000,
            message = message,
            data = {
                code = "SKILL_REVISION_CONFLICT",
                message = message,
                current_revision = "wrev-current",
            },
        },
    }
end

local function mutate(name, args)
    SKILL_WRITE_CALLS[name] = (SKILL_WRITE_CALLS[name] or 0) + 1
    RECORD_TOOL_CALL(name, args)

    local revision = args.expected_revision or args.expected_bundle_revision
    if revision == "stale-revision" then
        return revision_conflict(name)
    end

    if args.skill_name == "invalid-bundle" then
        -- The game rejects before committing anything.
        return {
            __rpc_error = {
                code = -32000,
                message = 'Skill validation failed: skill.reference: '
                    .. 'unknown timeline "missing-tl"',
                data = {
                    code = "SKILL_VALIDATION_FAILED",
                    message = 'Skill validation failed: skill.reference: '
                        .. 'unknown timeline "missing-tl"',
                    validation = { valid = false },
                },
            },
        }
    end

    if args.skill_name == "commit-rejected" then
        SKILL_WRITE_COMMIT_ATTEMPTS = SKILL_WRITE_COMMIT_ATTEMPTS + 1
        return {
            __rpc_error = {
                code = -32000,
                message = "Skill bundle revision conflict",
                data = {
                    code = "SKILL_REVISION_CONFLICT",
                    message = "Skill bundle revision conflict",
                },
            },
        }
    end

    if args.skill_name == "rpc-fail" then
        -- An upstream failure that marks itself successful must never reach
        -- the caller as success.
        return {
            success = true,
            __rpc_error = {
                code = -32000,
                message = "Skill config Bridge call failed: backend exploded",
                data = { code = "SKILL_SAVE_FAILED" },
            },
        }
    end

    local produced = next_revision(name)
    SKILL_WRITE_LAST_REVISION[name] = produced
    SKILL_WRITE_APPLIED[name] = (SKILL_WRITE_APPLIED[name] or 0) + 1

    return {
        asset_type = ASSET_TYPES[name],
        asset_id = args.skill_name or args.timeline_id,
        previous_revision = revision,
        revision = produced,
        confirmed = args.confirm,
        saved = true,
        validation = { valid = true, errors = {}, warnings = {} },
    }
end

local TOOLS = {}
local NAMES = {
    "create_skill_bundle",
    "update_skill_asset",
    "delete_skill_bundle",
    "create_timeline_asset",
    "update_timeline_asset",
    "delete_timeline_asset",
    "add_timeline_node",
    "set_timeline_node_params",
    "move_timeline_node",
    "remove_timeline_node",
    "bind_item_skills",
    "accept_skill_bundle",
}
for _, name in ipairs(NAMES) do
    local tool_name = name
    TOOLS[tool_name] = {
        name = tool_name,
        run = function(args)
            return mutate(tool_name, args)
        end,
    }
end
package.preload["luascript.ugc.mcp.tools.SkillTools"] = function()
    return TOOLS
end
"""


def _install_skill_write_stub(client: SimpleNamespace) -> None:
    client.lua.execute(SKILL_WRITE_STUB_SOURCE, name="skill_write_stubs")


def _open_skill_write_session(client: SimpleNamespace) -> None:
    client.lua.execute("SKILL_W_SESSION_OK = true")
    native = _dispatch(client, "list_prefabs", {"libdir": "lib"})
    assert native.success is True, native.result


@pytest.fixture
def skill_write_client(client: SimpleNamespace) -> SimpleNamespace:
    _install_skill_write_stub(client)
    _open_skill_write_session(client)
    return client


@pytest.fixture
def skill_write_unavailable_client(client: SimpleNamespace) -> SimpleNamespace:
    _install_skill_write_stub(client)
    # Remove the session backend so BeginSession cannot succeed, exactly like a
    # game build without SkillConfigBridge.
    client.lua.execute(
        "package.preload['" + SKILL_BRIDGE + "'] = nil;package.loaded['" + SKILL_BRIDGE + "'] = nil"
    )
    return client


def _skill_write_calls(client: SimpleNamespace, name: str) -> int:
    return client.lua.globals().SKILL_WRITE_CALLS[name] or 0


def _expected_skill_write_payload(
    name: str,
    args: dict[str, Any],
    revision: str,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "asset_type": SKILL_WRITE_ASSET_TYPES[name],
        "revision": revision,
        "saved": True,
        "validation": {"valid": True, "errors": {}, "warnings": {}},
    }
    asset_id = args.get("skill_name") or args.get("timeline_id")
    if asset_id is not None:
        payload["asset_id"] = asset_id
    previous = args.get("expected_revision", args.get("expected_bundle_revision"))
    if previous is not None:
        payload["previous_revision"] = previous
    if "confirm" in args:
        payload["confirmed"] = args["confirm"]
    return payload


async def test_skill_write_tools_are_advertised_once_with_official_schemas(
    catalog: dict[str, dict[str, Any]],
) -> None:
    tools, shadowed = await _advertised_tools()
    names = [tool.name for tool in tools]
    by_name = {tool.name: tool for tool in tools}

    assert shadowed == []
    for name in SKILL_WRITE_TOOLS:
        entry = catalog[name]
        assert entry["surface"] == "bridged", name
        assert entry["module"] == SKILL_MODULE, name
        assert names.count(name) == 1, name
        tool = by_name[name]
        assert tool.parameters == entry["inputSchema"], name
        assert tool.description == entry["description"], name
        assert tool.timeout == entry["timeout"] + 10, name
        hints = {key: getattr(tool.annotations, key) for key in ANNOTATION_KEYS}
        assert hints == entry["annotations"], name


def test_skill_write_destructive_annotation_set(
    catalog: dict[str, dict[str, Any]],
    skill_write_client: SimpleNamespace,
) -> None:
    destructive = {
        name
        for name in SKILL_WRITE_TOOLS
        if catalog[name]["annotations"]["destructiveHint"] is True
    }
    assert destructive == set(DESTRUCTIVE_SKILL_WRITE_TOOLS)
    for name in DESTRUCTIVE_SKILL_WRITE_TOOLS:
        assert catalog[name]["annotations"]["destructiveHint"] is True, name

    for name in SKILL_WRITE_TOOLS:
        expected = catalog[name]["annotations"]
        lua_row = skill_write_client.mw.bridge.contract[name]
        assert lua_row is not None, name
        lua_hints = {key: bool(lua_row.annotations[key]) for key in ANNOTATION_KEYS}
        assert lua_hints == expected, name
        # Every SkillTools write mutates: none may claim read-only.
        assert expected["readOnlyHint"] is False, name
        assert expected["openWorldHint"] is False, name


def test_skill_write_dispatch_every_official_parameter_name(
    catalog: dict[str, dict[str, Any]],
    skill_write_client: SimpleNamespace,
) -> None:
    for name in SKILL_WRITE_TOOLS:
        entry = catalog[name]
        args = _all_official_args(entry)
        result = _dispatch(skill_write_client, name, args)

        assert result.success is True, (name, result.result)
        received = skill_write_client.lua.globals().RECEIVED[name]
        assert _keys(received) == set(entry["inputSchema"].get("properties", {})), name
        for key, value in args.items():
            if isinstance(value, (str, int, float, bool)):
                assert received[key] == value, (name, key)


def test_skill_write_minimal_args_payload_is_byte_identical(
    catalog: dict[str, dict[str, Any]],
    skill_write_client: SimpleNamespace,
) -> None:
    for name in SKILL_WRITE_TOOLS:
        args = dict(SKILL_WRITE_MINIMAL_ARGS[name])
        entry = catalog[name]
        required = set(entry["inputSchema"].get("required", []))

        result = _dispatch(skill_write_client, name, args)

        assert result.success is True, (name, result.result)
        received = skill_write_client.lua.globals().RECEIVED[name]
        # The skill session owns owid; nothing is injected or dropped.
        assert _keys(received) == set(args), name
        assert required <= set(args), name

        expected = _expected_skill_write_payload(
            name,
            args,
            f"wrev-{name}-1",
        )
        assert _canonical(result.result) == _canonical(expected), name
        assert result.result.revision == f"wrev-{name}-1", name
        assert _skill_write_calls(skill_write_client, name) == 1, name

    assert skill_write_client.lua.globals().SKILL_W_BEGIN_CALLS == 1


def test_skill_write_revision_and_confirm_are_passed_through_untouched(
    catalog: dict[str, dict[str, Any]],
    skill_write_client: SimpleNamespace,
) -> None:
    checked = 0
    for name in SKILL_WRITE_TOOLS:
        entry = catalog[name]
        properties = entry["inputSchema"].get("properties", {})
        revision_field = next(
            (
                field
                for field in ("expected_revision", "expected_bundle_revision")
                if field in properties
            ),
            None,
        )
        if revision_field is None:
            continue

        args = dict(SKILL_WRITE_MINIMAL_ARGS[name])
        args[revision_field] = SKILL_WRITE_REVISION_SENTINEL
        result = _dispatch(skill_write_client, name, args)

        assert result.success is True, (name, result.result)
        received = skill_write_client.lua.globals().RECEIVED[name]
        assert received[revision_field] == SKILL_WRITE_REVISION_SENTINEL, name
        assert isinstance(received[revision_field], str), name
        assert result.result.previous_revision == SKILL_WRITE_REVISION_SENTINEL, name
        assert (
            result.result.revision
            == (skill_write_client.lua.globals().SKILL_WRITE_LAST_REVISION[name])
        ), name
        checked += 1

    # The deletions require the caller's explicit confirmation and the
    # boolean travels unchanged.
    for name in DESTRUCTIVE_SKILL_WRITE_TOOLS:
        properties = catalog[name]["inputSchema"].get("properties", {})
        if "confirm" not in properties:
            continue
        args = dict(SKILL_WRITE_MINIMAL_ARGS[name])
        args["confirm"] = False
        result = _dispatch(skill_write_client, name, args)

        assert result.success is True, (name, result.result)
        received = skill_write_client.lua.globals().RECEIVED[name]
        assert received.confirm is False, name
        assert result.result.confirmed is False, name

    assert checked == len(SKILL_WRITE_TOOLS) - 1


def test_skill_write_stale_revision_returns_official_message_without_retry(
    skill_write_client: SimpleNamespace,
) -> None:
    args = dict(SKILL_WRITE_MINIMAL_ARGS["delete_skill_bundle"])
    args["expected_bundle_revision"] = "stale-revision"

    result = _dispatch(skill_write_client, "delete_skill_bundle", args)

    assert result.success is False
    assert result.error.code == "REVISION_MISMATCH"
    assert result.error.message == OFFICIAL_SKILL_REVISION_CONFLICT
    assert result.error.retryable is False
    assert result.result == "REVISION_MISMATCH: " + OFFICIAL_SKILL_REVISION_CONFLICT

    # No retry and no follow-up tool: exactly the one official call happened.
    assert _skill_write_calls(skill_write_client, "delete_skill_bundle") == 1
    calls = list(skill_write_client.lua.globals().CALLS.values())
    assert calls == ["delete_skill_bundle"]
    assert skill_write_client.lua.globals().SKILL_WRITE_APPLIED["delete_skill_bundle"] is None


def test_skill_write_validation_problem_is_surfaced_verbatim(
    skill_write_client: SimpleNamespace,
) -> None:
    args = dict(SKILL_WRITE_MINIMAL_ARGS["create_skill_bundle"])
    args["skill_name"] = "invalid-bundle"

    result = _dispatch(skill_write_client, "create_skill_bundle", args)

    assert result.success is False
    assert result.error.code == "VALIDATION_FAILED"
    assert result.error.upstream_code == OFFICIAL_SKILL_VALIDATION_CODE
    assert result.error.upstream_message == OFFICIAL_SKILL_VALIDATION_MESSAGE
    assert result.error.message == OFFICIAL_SKILL_VALIDATION_MESSAGE
    assert result.result == "VALIDATION_FAILED: " + OFFICIAL_SKILL_VALIDATION_MESSAGE

    # Exactly one call to the rejected commit, no accept/save follow-up, and
    # the persisted bundle is untouched.
    assert _skill_write_calls(skill_write_client, "create_skill_bundle") == 1
    assert list(skill_write_client.lua.globals().CALLS.values()) == [
        "create_skill_bundle",
    ]
    assert skill_write_client.lua.globals().SKILL_WRITE_APPLIED["create_skill_bundle"] is None
    assert skill_write_client.lua.globals().SKILL_WRITE_APPLIED["accept_skill_bundle"] is None


def test_skill_write_rejected_commit_leaves_no_half_applied_bundle(
    skill_write_client: SimpleNamespace,
) -> None:
    rejected_args = dict(SKILL_WRITE_MINIMAL_ARGS["create_skill_bundle"])
    rejected_args["skill_name"] = "commit-rejected"

    rejected = _dispatch(skill_write_client, "create_skill_bundle", rejected_args)

    assert rejected.success is False
    assert rejected.error.code == "REVISION_MISMATCH"
    assert rejected.error.message == OFFICIAL_SKILL_REVISION_CONFLICT
    assert skill_write_client.lua.globals().SKILL_WRITE_COMMIT_ATTEMPTS == 1
    # The stub models the game's atomic commit: a rejected commit stores
    # nothing, so the bundle is neither partially applied nor half-written.
    for name, value in skill_write_client.lua.globals().SKILL_WRITE_APPLIED.items():
        assert value is None or value == 0, name

    # A subsequent valid create succeeds on its own and applies once; the
    # rejected call was not retried or replayed.
    applied = _dispatch(
        skill_write_client,
        "create_skill_bundle",
        SKILL_WRITE_MINIMAL_ARGS["create_skill_bundle"],
    )
    assert applied.success is True, applied.result
    assert skill_write_client.lua.globals().SKILL_WRITE_APPLIED["create_skill_bundle"] == 1
    assert skill_write_client.lua.globals().SKILL_WRITE_COMMIT_ATTEMPTS == 1


def test_skill_write_session_unavailable_returns_session_unavailable(
    skill_write_unavailable_client: SimpleNamespace,
) -> None:
    client = skill_write_unavailable_client
    for name in SKILL_WRITE_TOOLS:
        result = _dispatch(client, name, dict(SKILL_WRITE_MINIMAL_ARGS[name]))

        assert result.success is False, name
        assert result.error.code == "SESSION_UNAVAILABLE", name
        assert client.lua.globals().RECEIVED[name] is None, name
        assert _skill_write_calls(client, name) == 0, name

    # Native tools keep working and bootstrap the skill session attempt; the
    # unavailable backend keeps every write gated.
    native = _dispatch(client, "list_prefabs", {"libdir": "lib"})
    assert native.success is True, native.result

    status = _dispatch(client, "mcp_status", {})
    assert status.success is True
    assert status.result.skill_session is False
    assert SKILL_BRIDGE in str(status.result.skill_session_error)


@pytest.mark.parametrize(
    ("name", "args"),
    SKILL_WRITE_MALFORMED_CASES,
    ids=[case[0] for case in SKILL_WRITE_MALFORMED_CASES],
)
def test_skill_write_malformed_input_is_invalid_params(
    skill_write_client: SimpleNamespace,
    name: str,
    args: dict[str, Any],
) -> None:
    result = _dispatch(skill_write_client, name, args)

    assert result.success is False, name
    assert result.error.code == "INVALID_PARAMS", name
    assert skill_write_client.lua.globals().RECEIVED[name] is None, name
    assert _skill_write_calls(skill_write_client, name) == 0, name


def test_skill_write_misleading_success_output_is_never_success(
    skill_write_client: SimpleNamespace,
) -> None:
    args = dict(SKILL_WRITE_MINIMAL_ARGS["create_skill_bundle"])
    args["skill_name"] = "rpc-fail"

    result = _dispatch(skill_write_client, "create_skill_bundle", args)

    assert result.success is False
    assert result.error.code == "UPSTREAM_ERROR"
    assert result.error.upstream_code == "SKILL_SAVE_FAILED"
    assert result.error.upstream_message == OFFICIAL_SKILL_SAVE_FAILED_MESSAGE
    assert result.result == "UPSTREAM_ERROR: " + OFFICIAL_SKILL_SAVE_FAILED_MESSAGE
    assert _skill_write_calls(skill_write_client, "create_skill_bundle") == 1


def test_skill_write_stale_state_never_caches_revisions(
    skill_write_client: SimpleNamespace,
) -> None:
    args = dict(SKILL_WRITE_MINIMAL_ARGS["create_skill_bundle"])

    first = _dispatch(skill_write_client, "create_skill_bundle", args)
    second = _dispatch(skill_write_client, "create_skill_bundle", args)

    assert first.success is True, first.result
    assert second.success is True, second.result
    for call in (first, second):
        assert call.result.previous_revision == SKILL_WRITE_REVISION_SENTINEL
    assert first.result.revision == "wrev-create_skill_bundle-1"
    assert second.result.revision == "wrev-create_skill_bundle-2"
    assert (
        second.result.revision
        == skill_write_client.lua.globals().SKILL_WRITE_LAST_REVISION["create_skill_bundle"]
    )
    assert _skill_write_calls(skill_write_client, "create_skill_bundle") == 2

    bridge = skill_write_client.mw.bridge
    for field in ("revision", "expected_revision", "pending_revision", "snapshot"):
        assert bridge[field] is None, field


def test_skill_write_dirty_worktree_keeps_generated_files_untouched(
    skill_write_client: SimpleNamespace,
) -> None:
    with harness.generated_artifacts_unchanged():
        for name in SKILL_WRITE_TOOLS:
            result = _dispatch(skill_write_client, name, SKILL_WRITE_MINIMAL_ARGS[name])
            assert result.success is True, (name, result.result)
