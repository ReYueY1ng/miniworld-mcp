"""Merged MCP surface: one advertised tool per entity + lifecycle.

The underlying registry keeps its 106 native and 68 bridged handlers (174 in
total), so the Lua dispatcher and the official-parity tests still see every
original tool.  This module only decides what an MCP client can *see*: a facade
tool selects an underlying target through an ``action``/``kind``/``section``
value, validates the call against that target's own schema, and forwards the
request through the request manager.

Schema generation is derived from the target definitions; there is no second
hand-written copy of each parameter.  A facade advertises the union of its
targets' properties plus the selector, and the handler refuses a parameter the
chosen target does not accept, so a bridged target never sees an unknown key.
"""

import copy
import importlib.util
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from loguru import logger

CATALOG_PATH = Path(__file__).with_name("contract") / "official_catalog.json"
GLOBAL_EXEC_ENV = "MINIWORLD_MCP_ALLOW_GLOBAL_EXEC"

_settings_cache: Any = None
_key_input_cache: Any = None
_workspace_cache: Any = None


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


@dataclass(frozen=True)
class Target:
    """One selector value mapped to an underlying tool name."""

    tool: str
    required: tuple[str, ...] = ()
    inject: tuple[tuple[str, Any], ...] = ()
    drop: tuple[str, ...] = ()


@dataclass(frozen=True)
class Facade:
    """An advertised tool that routes to one target per selector value."""

    name: str
    description: str
    selector: str
    targets: tuple[tuple[str, Target], ...]
    extra: tuple[tuple[str, dict[str, Any]], ...] = ()
    common_required: tuple[str, ...] = ()
    parameters: dict[str, Any] = field(default_factory=dict)
    resolved: dict[str, dict[str, Any]] = field(default_factory=dict)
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


# ---------------------------------------------------------------------------
# Facade table — the four merge tiers agreed in the audit.
# ---------------------------------------------------------------------------

RETIRED: frozenset[str] = frozenset(
    {
        "screenshot_prefab",
        "resource_transfer_chunk",
    }
)

FACADES: tuple[Facade, ...] = (
    Facade(
        name="status",
        description=(
            "Bridge/world/AI session status. detail=bridge (mcp_status), "
            "world (get_state) or ai (ai_status)."
        ),
        selector="detail",
        targets=(
            ("bridge", Target("mcp_status")),
            ("world", Target("get_state")),
            ("ai", Target("ai_status")),
        ),
    ),
    Facade(
        name="init",
        description="Force a session login. target=prefab (init_session) or ai (init_ai_session).",
        selector="target",
        targets=(
            ("prefab", Target("init_session")),
            ("ai", Target("init_ai_session")),
        ),
        common_required=("owid",),
    ),
    Facade(
        name="create_prefab",
        description=(
            "Create a prefab. source=empty|template|block|item|object|official selects the "
            "native factory; source=preset is handled by the preset facade; source=file "
            "imports a serialized tree (get_prefab_tree result.tree)."
        ),
        selector="source",
        targets=(
            ("empty", Target("create_prefab")),
            ("template", Target("create_prefab_from_template")),
            ("block", Target("create_block_prefab")),
            ("item", Target("create_item_prefab")),
            ("object", Target("create_object_prefab")),
            ("official", Target("create_official_prefab_copy")),
            ("file", Target("import_prefab_tree")),
        ),
    ),
    Facade(
        name="preset",
        description=(
            "High-level presets: action=list|get|create|batch|asset. create applies one "
            "preset; batch applies many; asset creates non-prefab preset resources."
        ),
        selector="action",
        targets=(
            ("list", Target("list_presets")),
            ("get", Target("get_preset")),
            ("create", Target("create_from_preset")),
            ("batch", Target("create_preset_batch")),
            ("asset", Target("create_asset_from_preset")),
        ),
    ),
    Facade(
        name="create_asset",
        description="Create a resource. kind=skybox|filter|emitter|material|effect.",
        selector="kind",
        targets=(
            ("skybox", Target("create_config_asset", inject=(("asset_kind", "skybox"),))),
            ("filter", Target("create_config_asset", inject=(("asset_kind", "filter"),))),
            ("emitter", Target("create_config_asset", inject=(("asset_kind", "emitter"),))),
            ("material", Target("create_material_asset")),
            ("effect", Target("create_effect_asset")),
        ),
    ),
    Facade(
        name="create_component",
        description="Create a developer component resource. kind=script|trigger.",
        selector="kind",
        targets=(
            ("script", Target("create_script_component")),
            ("trigger", Target("create_trigger_component")),
        ),
    ),
    Facade(
        name="prefab_session",
        description=(
            "Prefab lifecycle: action=open|save|close|refresh|sync|open_editor. "
            "open and close refuse a missing uuid with NOT_FOUND before the official "
            "tool runs. refresh/sync rescan disk and merge the live in-game editor "
            "objects; open_editor opens the prefab in the in-game editor."
        ),
        selector="action",
        targets=(
            ("open", Target("open_prefab")),
            ("save", Target("save_prefab")),
            ("close", Target("close_prefab", drop=("uuid",))),
            ("refresh", Target("refresh_prefab_lib")),
            ("sync", Target("refresh_prefab_lib")),
            ("open_editor", Target("open_prefab_editor", required=("uuid",))),
        ),
    ),
    Facade(
        name="wait_saved",
        description="Poll a save. kind=auto|resource|prefab.",
        selector="kind",
        targets=(
            ("auto", Target("wait_saved")),
            ("resource", Target("wait_saved")),
            ("prefab", Target("wait_prefab_saved")),
        ),
    ),
    Facade(
        name="prefab_node",
        description=(
            "Prefab nodes: action=add|update|list|get. "
            "Remove a node through delete_asset kind=node."
        ),
        selector="action",
        targets=(
            ("add", Target("add_node")),
            ("update", Target("update_node")),
            ("list", Target("list_nodes")),
            ("get", Target("get_node")),
        ),
    ),
    Facade(
        name="node_component",
        description=(
            "Component operations on a node: action=add|list|info|schema|set. "
            "set validates the value against the component schema before writing. "
            "Remove a component through delete_asset kind=component."
        ),
        selector="action",
        targets=(
            ("add", Target("add_component")),
            ("list", Target("list_node_components")),
            ("info", Target("get_component_info")),
            ("schema", Target("get_component_schema_for_node")),
            ("set", Target("set_property")),
        ),
    ),
    Facade(
        name="component_code",
        description=(
            "Script/trigger component source: action=get|save. save accepts file=<host path> "
            "instead of content; get accepts output_file=<host path> plus confirm=true to write "
            "the source to a local file and return path/bytes/sha256."
        ),
        selector="action",
        targets=(
            (
                "get",
                Target("get_component_code", drop=("file", "output_file", "confirm")),
            ),
            (
                "save",
                Target("save_component_code", drop=("file", "output_file", "confirm")),
            ),
        ),
        extra=(
            (
                "file",
                {
                    "type": "string",
                    "description": (
                        "Host file to read Lua source from (save only); replaces content."
                    ),
                },
            ),
            (
                "output_file",
                {
                    "type": "string",
                    "description": (
                        "Host file to write fetched source to (get only); needs confirm=true."
                    ),
                },
            ),
            (
                "confirm",
                {
                    "type": "boolean",
                    "description": "Must be true when output_file is supplied.",
                },
            ),
        ),
    ),
    Facade(
        name="prefab_refer",
        description="Prefab references: action=attach|detach|get|scan.",
        selector="action",
        targets=(
            ("attach", Target("add_prefab_refer")),
            ("detach", Target("remove_prefab_refer")),
            ("get", Target("get_prefab_refer")),
            ("scan", Target("find_prefab_refers")),
        ),
    ),
    Facade(
        name="delete_asset",
        description=(
            "Delete an asset, node, component or UI node. "
            "kind=prefab|resource|skill|timeline|ai_tree|ui_project|ui_template|"
            "table_var|node|component|ui_node. "
            "kind=ui_template also recognises a UI project, but prefer kind=ui_project. "
            "One code path so the lib, the resource index and the open session "
            "are cleaned together."
        ),
        selector="kind",
        targets=(
            ("prefab", Target("delete_prefab")),
            ("resource", Target("delete_resource")),
            ("skill", Target("delete_skill_bundle")),
            ("timeline", Target("delete_timeline_asset")),
            ("ai_tree", Target("delete_resource", inject=(("asset_kind", "ai_tree"),))),
            ("ui_project", Target("delete_resource", inject=(("asset_kind", "ui_project"),))),
            ("ui_template", Target("delete_resource", inject=(("asset_kind", "ui_template"),))),
            ("table_var", Target("delete_resource", inject=(("asset_kind", "table_var"),))),
            ("node", Target("remove_node")),
            ("component", Target("remove_component")),
            ("ui_node", Target("remove_ui_node", required=("confirm",))),
        ),
        destructive=True,
    ),
    Facade(
        name="validate",
        description="Static validation. target=prefab|ai_tree|skill.",
        selector="target",
        targets=(
            ("prefab", Target("validate_prefab")),
            ("ai_tree", Target("validate_ai_tree")),
            ("skill", Target("validate_skill_bundle")),
        ),
    ),
    Facade(
        name="accept",
        description="Read-only acceptance. target=prefab|ai_tree|skill|resources|batch.",
        selector="target",
        targets=(
            ("prefab", Target("accept_prefab")),
            ("ai_tree", Target("accept_ai_tree")),
            ("skill", Target("accept_skill_bundle")),
            ("resources", Target("accept_resources_by_prefix")),
            ("batch", Target("run_acceptance_batch")),
        ),
    ),
    Facade(
        name="ui_project",
        description=(
            "UI projects: action=create|open|open_editor|list|save|close|save_template. "
            "close waits for the async model close and closes an open editor "
            "window before releasing the resident model; open reloads a closed "
            "project for further editing; open_editor also shows the in-game editor; "
            "list enumerates known UI projects."
        ),
        selector="action",
        targets=(
            ("create", Target("create_ui_project")),
            ("open", Target("open_ui_project")),
            (
                "open_editor",
                Target("open_ui_project", required=("uiid",), inject=(("open_editor", True),)),
            ),
            ("list", Target("list_ui_projects")),
            ("save", Target("save_ui_project")),
            ("close", Target("close_ui_project")),
            ("save_template", Target("create_ui_template_from_node")),
        ),
    ),
    Facade(
        name="ui_node",
        description=(
            "UI nodes: action=add|move|get. Remove a UI node through delete_asset kind=ui_node."
        ),
        selector="action",
        targets=(
            ("add", Target("add_ui_node")),
            ("move", Target("move_ui_node")),
            ("get", Target("get_ui_node")),
        ),
    ),
    Facade(
        name="ui_set",
        description="Set UI values. target=node (common props) or component (type props).",
        selector="target",
        targets=(
            ("node", Target("set_ui_node_props")),
            ("component", Target("set_ui_component_property")),
        ),
    ),
    Facade(
        name="list_editor_catalog",
        description=(
            "Editor catalogs: section=component|scene_data|ui_type|ui_image|ai_node|timeline_node."
        ),
        selector="section",
        targets=(
            ("component", Target("list_component_types")),
            ("scene_data", Target("list_scene_data_types", drop=("limit", "offset"))),
            ("ui_type", Target("list_ui_component_types", drop=("limit", "offset"))),
            ("ui_image", Target("list_ui_images")),
            ("ai_node", Target("list_ai_node_types")),
            ("timeline_node", Target("list_timeline_node_types", drop=("limit", "offset"))),
        ),
    ),
    Facade(
        name="ai_tree",
        description=(
            "AI behaviour trees: action=create|init|list|get|save|finalize|arrange|"
            "export_table|import_table. "
            "create defaults to a headless project; finalize runs headless_exact layout "
            "and persists by default (pass save=false to leave it dirty); arrange uses "
            "the open editor canvas and falls back to headless finalize when the tree is "
            "not open. export_table/import_table move the raw AI project table."
        ),
        selector="action",
        targets=(
            ("create", Target("create_ai_tree")),
            ("init", Target("init_ai_session")),
            ("list", Target("list_ai_trees")),
            ("get", Target("get_ai_tree")),
            ("save", Target("save_ai_tree")),
            ("finalize", Target("finalize_ai_tree")),
            ("arrange", Target("arrange_ai_tree")),
            ("export_table", Target("export_ai_tree_table")),
            ("import_table", Target("import_ai_tree_table")),
        ),
    ),
    Facade(
        name="ai_node",
        description="AI tree nodes: action=add|remove|move|get|schema.",
        selector="action",
        targets=(
            ("add", Target("add_ai_node")),
            ("remove", Target("remove_ai_node")),
            ("move", Target("move_ai_node")),
            ("get", Target("get_ai_node")),
            ("schema", Target("get_ai_node_schema")),
        ),
    ),
    Facade(
        name="ai_node_param",
        description="AI node parameters: action=set|bind|unbind.",
        selector="action",
        targets=(
            ("set", Target("set_ai_node_param")),
            ("bind", Target("bind_ai_node_param")),
            ("unbind", Target("unbind_ai_node_param")),
        ),
    ),
    Facade(
        name="ai_blackboard",
        description=(
            "AI blackboard variables: action=create|list|update|delete. "
            "create requires expected_revision (from ai_tree get/list); update and "
            "delete also take expected_revision. var_type accepts a numeric "
            "AIDefine.VarDatacfg key (1005 number, 1010 string, 1014 bool, ...) or a type name."
        ),
        selector="action",
        targets=(
            ("create", Target("create_ai_blackboard_variable")),
            ("list", Target("list_ai_blackboard_variables")),
            ("update", Target("update_ai_blackboard_variable")),
            ("delete", Target("delete_ai_blackboard_variable")),
        ),
        extra=(
            (
                "var_type",
                {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": (
                        "AIDefine.VarDatacfg key (1005=number, 1010=string, 1014=bool) "
                        "or a type name (number, string, bool, ...)."
                    ),
                },
            ),
        ),
    ),
    Facade(
        name="skill",
        description=(
            "Skill assets: action=create|get|update|bind_item|list|capabilities. "
            "Delete a skill bundle through delete_asset kind=skill."
        ),
        selector="action",
        targets=(
            ("create", Target("create_skill_bundle")),
            ("get", Target("get_skill_bundle")),
            ("update", Target("update_skill_asset")),
            ("bind_item", Target("bind_item_skills")),
            ("list", Target("list_skill_assets")),
            ("capabilities", Target("list_skill_capabilities")),
        ),
    ),
    Facade(
        name="timeline",
        description=(
            "Timeline assets: action=create|get|update|list|types. "
            "Delete a timeline through delete_asset kind=timeline."
        ),
        selector="action",
        targets=(
            ("create", Target("create_timeline_asset")),
            ("get", Target("get_timeline_asset")),
            ("update", Target("update_timeline_asset")),
            ("list", Target("list_skill_assets")),
            ("types", Target("list_timeline_node_types")),
        ),
    ),
    Facade(
        name="timeline_node",
        description="Timeline nodes: action=add|remove|move|get|set|schema.",
        selector="action",
        targets=(
            ("add", Target("add_timeline_node")),
            ("remove", Target("remove_timeline_node")),
            ("move", Target("move_timeline_node")),
            ("get", Target("get_timeline_node")),
            ("set", Target("set_timeline_node_params")),
            ("schema", Target("get_timeline_node_schema")),
        ),
    ),
    Facade(
        name="exec_lua",
        description=(
            "Execute Lua. Pass code=<Lua source> or file=<host path> (read from file_roots). "
            "mode=ugc runs inside the UGC sandbox; mode=global runs in _G with io/os/debug "
            "available (equivalent to a shell on the game host) and is disabled unless "
            "MINIWORLD_MCP_ALLOW_GLOBAL_EXEC=1; it also requires confirm=true."
        ),
        selector="mode",
        extra=(
            (
                "file",
                {
                    "type": "string",
                    "description": "Host file to read the Lua chunk from; replaces code.",
                },
            ),
            (
                "confirm",
                {"type": "boolean", "description": "Must be true for mode=global."},
            ),
        ),
        targets=(
            ("ugc", Target("exec_ugc_code", drop=("confirm", "file"))),
            ("global", Target("exec_code", drop=("confirm", "file"))),
        ),
    ),
    Facade(
        name="list_capabilities",
        description="Capability catalogs: domain=prefab|skill.",
        selector="domain",
        targets=(
            ("prefab", Target("list_prefab_capabilities")),
            ("skill", Target("list_skill_capabilities")),
        ),
    ),
    Facade(
        name="fgui",
        description=(
            "Live FairyGUI control. action=session|snapshot|find|hit|act|wait|shot|events|"
            "screen|probe|key selects the runtime tool; refs come from action=snapshot/find "
            "and are validated on every action. act op=click|set|focus|scroll|back|invoke|emit "
            "(default click); shot returns an image block by default "
            "(inline=false keeps the path envelope). action=key sends in-game keyboard "
            "input (key/keys/text, via=engine|win_post_message|lua): engine feeds a "
            "synthetic Rainbow::InputEvent to ClientCurGame:OnInputEvent; "
            "win_post_message posts WM_KEYDOWN/UP to the game window (Windows/Wine only); "
            "lua fires the Lua UI key listeners manually. Escape triggers the game's own "
            "shortcut (right-side/pause menu), unlike act op=back which only pops FGUI "
            "history."
        ),
        selector="action",
        targets=(
            ("session", Target("fgui_session")),
            ("snapshot", Target("fgui_snapshot")),
            ("find", Target("fgui_find")),
            ("hit", Target("fgui_hit")),
            ("act", Target("fgui_act")),
            ("wait", Target("fgui_wait")),
            ("shot", Target("fgui_shot")),
            ("events", Target("fgui_events")),
            ("screen", Target("fgui_screen")),
            ("probe", Target("fgui_probe")),
            ("key", Target("fgui_act", inject=(("op", "key"),))),
        ),
        extra=(
            (
                "key",
                {
                    "type": "string",
                    "description": (
                        "action=key: one key or chord (Escape, BackSpace, Return, Tab, Delete, "
                        "Left, 0-9, a-z, period, minus, ctrl+z)."
                    ),
                },
            ),
            (
                "keys",
                {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "action=key: ordered keys/chords to tap, e.g. ['BackSpace','1','8','0']."
                    ),
                },
            ),
            (
                "via",
                {
                    "type": "string",
                    "enum": ["engine", "win_post_message", "lua"],
                    "default": "engine",
                    "description": (
                        "action=key transport: engine (synthetic Rainbow::InputEvent through "
                        "ClientCurGame:OnInputEvent), win_post_message (PostMessageA "
                        "WM_KEYDOWN/UP to the game window; Windows/Wine only), lua (manually "
                        "fire the Lua UI key listeners). Default engine."
                    ),
                },
            ),
        ),
        timeout=60,
        read_only=False,
    ),
    Facade(
        name="visualcode",
        description=(
            "3.0 VisualCode component trigger editing. action=projects|list|get|catalog|"
            "describe|create|add|set|remove|generate|save|validate|workspaces|workspace|"
            "comments|open|symbols. The legacy 2.0 lane is rejected. Edits write the "
            "workspace model and rebuild the open editor page; they stay in memory until "
            "action=save. Optional save=true persists after a mutation.\n"
            "- add: trigger_id, branch; params fills the block args\n"
            "- set: block_id; params or arg_index/value writes args; option args need enumid\n"
            "- remove: block_id, confirm\n"
            "- workspace: op; delete needs confirm\n"
            "- comments: op; delete needs confirm"
        ),
        selector="action",
        targets=(
            ("projects", Target("visualcode_list_projects")),
            ("list", Target("visualcode_get_workspace", inject=(("detail", "triggers"),))),
            ("get", Target("visualcode_get_workspace")),
            ("catalog", Target("visualcode_list_blocks")),
            ("describe", Target("visualcode_describe")),
            ("create", Target("visualcode_create_trigger")),
            ("add", Target("visualcode_add_block")),
            ("set", Target("visualcode_set_block_param")),
            ("remove", Target("visualcode_remove_block")),
            ("generate", Target("visualcode_generate_code")),
            ("save", Target("visualcode_save_workspace")),
            ("validate", Target("visualcode_validate")),
            ("workspaces", Target("visualcode_workspace", inject=(("op", "list"),))),
            ("workspace", Target("visualcode_workspace")),
            ("comments", Target("visualcode_comments")),
            ("open", Target("visualcode_open_editor")),
            ("symbols", Target("visualcode_symbols")),
        ),
        timeout=60,
        read_only=False,
        destructive=True,
    ),
    Facade(
        name="world_block",
        description=(
            "Inspect map blocks in the current world (read-only). "
            "action=get reads one block; action=region reads a box as a palette, "
            "heightmap or symbol grid; action=find locates block ids; "
            "action=catalog searches block definitions; action=icon describes a "
            "block's appearance and shape. Coordinates are block coordinates "
            "(floored world position)."
        ),
        selector="action",
        targets=(
            ("get", Target("get_block")),
            ("region", Target("read_block_region")),
            ("find", Target("find_blocks")),
            ("catalog", Target("list_blocks")),
            ("icon", Target("get_block_icon")),
        ),
        timeout=30,
        read_only=True,
        destructive=False,
        idempotent=True,
    ),
    Facade(
        name="world_edit",
        description=(
            "Edit map blocks in the current world. "
            "action=set|fill|replace|clear|clone|apply|undo|status. "
            "path picks the write binding: native (default, applies on this frame "
            "through CurWorld), area (AreaManager batch call, lands a frame or more "
            "later and reports settled), service (UGC framework, filters blocks "
            "scripts may not place) or auto (area above 4096 cells, native below). "
            "Large edits run as resumable slices: pending=true returns a job_id that "
            "action=status advances, and every write snapshots its cells for "
            "action=undo unless snapshot=false."
        ),
        selector="action",
        targets=(
            ("set", Target("set_block")),
            ("fill", Target("fill_blocks")),
            ("replace", Target("replace_blocks")),
            ("clear", Target("clear_blocks")),
            ("clone", Target("clone_blocks")),
            ("apply", Target("apply_block_ops")),
            ("undo", Target("undo_block_edits")),
            ("status", Target("block_edit_status")),
        ),
        timeout=120,
        read_only=False,
        destructive=True,
    ),
    Facade(
        name="resource",
        description=(
            "Import resources into the current map and upload map resources to cloud resources. "
            "action=maps lists other maps; action=map_resources lists one source map's resources; "
            "action=cloud_resources lists cloud resources; action=local imports host files "
            "(file or files; images/audio/models) and uploads them to cloud; action=map imports "
            "resources from another map; action=cloud imports cloud resources into the current "
            "map; action=upload uploads current-map resources to cloud; action=status inspects "
            "or waits for an import/upload job."
        ),
        selector="action",
        targets=(
            ("maps", Target("list_resource_sources")),
            ("map_resources", Target("list_resource_source_items")),
            ("cloud_resources", Target("list_cloud_resources")),
            ("local", Target("import_local_resource", drop=("file", "files"))),
            ("map", Target("import_resource_from_map")),
            ("cloud", Target("import_resource_from_cloud")),
            ("upload", Target("upload_resource_to_cloud")),
            ("status", Target("resource_job_status")),
        ),
        extra=(
            (
                "file",
                {
                    "type": "string",
                    "description": ("action=local: host file path inside file_roots to import."),
                },
            ),
            (
                "files",
                {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "action=local: host file paths inside file_roots to import (max 20)."
                    ),
                },
            ),
        ),
        timeout=120,
        read_only=False,
        destructive=False,
        idempotent=False,
    ),
)


# ---------------------------------------------------------------------------
# Schema derivation
# ---------------------------------------------------------------------------


def _native_properties(
    td: Any, schema_fn: Any, unset: Any, script_source_type: Any
) -> tuple[dict, dict, tuple[str, ...]]:
    schema = schema_fn(td, unset, script_source_type)
    return (
        dict(schema.get("properties") or {}),
        dict(schema.get("$defs") or {}),
        tuple(schema.get("required") or ()),
    )


def _bridged_properties(td: Any) -> tuple[dict, dict, tuple[str, ...]]:
    schema = td.parameters or {}
    return (
        dict(schema.get("properties") or {}),
        dict(schema.get("$defs") or {}),
        tuple(schema.get("required") or ()),
    )


def _merge_property(left: dict, right: dict) -> dict:
    """Merge two target declarations into a schema that accepts both.

    The advertised schema is also the validation contract FastMCP uses, so a
    merged property must accept the union of both targets.  A validation key
    (``type``/``enum``/bounds...) is therefore kept only when both targets
    declare exactly the same value; otherwise it is dropped and the call is
    checked against the selected target's own schema at dispatch time.

    Descriptions are documentation, not validation, so they are merged and
    deduplicated instead of collapsing the whole property to text.
    """
    if left == right:
        return left

    merged: dict[str, Any] = {}
    for keyword in ("anyOf", "oneOf"):
        if keyword in left:
            merged[keyword] = copy.deepcopy(left[keyword])
    for key in (
        "type",
        "items",
        "enum",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "minLength",
        "maxLength",
        "pattern",
        "minItems",
        "maxItems",
        "uniqueItems",
        "format",
    ):
        value = left.get(key)
        if value is not None and value == right.get(key):
            merged[key] = value

    default = left.get("default")
    if default is not None and default == right.get("default"):
        merged["default"] = default

    descriptions: list[str] = []
    for text in (left.get("description"), right.get("description")):
        if text and text not in descriptions:
            descriptions.append(text)
    if descriptions:
        merged["description"] = " ".join(descriptions)
    return merged


def global_exec_enabled() -> bool:
    """Whether mode=global Lua execution is explicitly allowed."""
    try:
        return bool(_settings().global_exec_enabled())
    except Exception:
        return False


def _build_parameters(
    facade: Facade,
    resolved: dict[str, dict[str, Any]],
    selector_prop: dict[str, Any],
) -> dict[str, Any]:
    properties: dict[str, Any] = {facade.selector: selector_prop}
    defs: dict[str, Any] = {}
    for name, spec in facade.extra:
        properties[name] = spec
    for _, entry in resolved.items():
        for name, spec in (entry.get("properties") or {}).items():
            if name in properties:
                properties[name] = _merge_property(properties[name], spec)
            else:
                properties[name] = spec
        for name, spec in (entry.get("defs") or {}).items():
            defs.setdefault(name, spec)
    required = [facade.selector]
    for name in facade.common_required:
        if name not in required:
            required.append(name)

    for prop_name, spec in list(properties.items()):
        if prop_name == facade.selector or not isinstance(spec, dict):
            continue
        selectors = [
            selector
            for selector, entry in resolved.items()
            if prop_name in (entry.get("properties") or {})
        ]
        if selectors and len(selectors) < len(resolved):
            suffix = (
                " Applies to: "
                + ", ".join(f"{facade.selector}={selector}" for selector in selectors)
                + "."
            )
            description = str(spec.get("description") or "")
            if suffix.strip() not in description:
                updated = dict(spec)
                updated["description"] = (description + suffix).strip()
                properties[prop_name] = updated

    out: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }
    if defs:
        out["$defs"] = defs
    return out


def build_facades(
    native_defs: tuple[Any, ...],
    bridged_defs: tuple[Any, ...],
    schema_fn: Any,
    unset: Any,
    script_source_type: Any,
) -> tuple[tuple[Facade, ...], set[str]]:
    """Resolve every target and return ``(facades, covered_names)``."""
    native = {td.name: td for td in native_defs}
    bridged = {td.name: td for td in bridged_defs}
    covered: set[str] = set()
    built: list[Facade] = []

    for facade in FACADES:
        resolved: dict[str, dict[str, Any]] = {}
        timeout = 0
        read_only = True
        destructive = False
        idempotent = True
        open_world = False
        for selector, target in facade.targets:
            td = native.get(target.tool) or bridged.get(target.tool)
            if td is None:
                # A missing official module must disable one selector, not
                # prevent the whole plugin from loading.
                reason = (
                    f"tool {target.tool} is not available in this build; "
                    f"{facade.name}.{selector} is disabled"
                )
                logger.warning("{}: {}", facade.name, reason)
                resolved[selector] = {
                    "target": target.tool,
                    "required": (),
                    "extra_required": target.required,
                    "inject": dict(target.inject),
                    "drop": set(target.drop),
                    "properties": {},
                    "defs": {},
                    "timeout": 30,
                    "mutating": True,
                    "unavailable": reason,
                }
                continue
            if td.name in native:
                props, defs, required = _native_properties(td, schema_fn, unset, script_source_type)
            else:
                props, defs, required = _bridged_properties(td)
            if facade.name == "list_editor_catalog" and "limit" not in props:
                # The target has no native limit; the facade slices its result
                # below so every catalog section accepts the same parameter.
                props = dict(props)
                props["limit"] = {
                    "type": "integer",
                    "description": "Max entries to return (1-1000).",
                }
            if facade.name == "list_editor_catalog" and "offset" not in props:
                props = dict(props)
                props["offset"] = {
                    "type": "integer",
                    "description": "Zero-based offset into the catalog list.",
                }
            if (
                facade.name == "ai_blackboard"
                and selector in {"create", "update"}
                and isinstance(props.get("var_type"), dict)
            ):
                # The official target only declares an integer key; the Lua
                # bridge normalizes documented type names (number/string/bool).
                # Keep per-target validation in sync with the advertised facade
                # so a name reaches the bridge instead of being refused here.
                props = dict(props)
                props["var_type"] = {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": (
                        "AIDefine.VarDatacfg key (1005=number, 1010=string, 1014=bool) "
                        "or a type name (number, string, bool, ...)."
                    ),
                }
            if (
                facade.name == "world_block"
                and selector in {"set", "fill"}
                and isinstance(props.get("block_id"), dict)
            ):
                # Native Param has no union type; advertise the integer|string
                # block id the Lua side accepts instead of an untyped property.
                props = dict(props)
                block_id_spec = props["block_id"]
                props["block_id"] = {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": str(block_id_spec.get("description") or ""),
                }
            resolved[selector] = {
                "target": target.tool,
                "required": required,
                "extra_required": target.required,
                "inject": dict(target.inject),
                "drop": set(target.drop),
                "properties": props,
                "defs": defs,
                "timeout": getattr(td, "timeout", 30),
                "mutating": not getattr(td, "read_only", False),
            }
            covered.add(target.tool)
            timeout = max(timeout, getattr(td, "timeout", 30))
            read_only = read_only and getattr(td, "read_only", False)
            destructive = destructive or getattr(td, "destructive", False)
            idempotent = idempotent and getattr(td, "idempotent", False)
            open_world = open_world or getattr(td, "open_world", False)

        selector_prop = {
            "type": "string",
            "enum": [selector for selector, _ in facade.targets],
            "description": f"Selects the underlying operation ({facade.selector}).",
        }
        parameters = _build_parameters(facade, resolved, selector_prop)

        # The union schema can only require the selector, because required
        # arguments differ per action.  Spell out the per-action requirement
        # in the description so the model does not have to learn by trial.
        required_rows: list[str] = []
        for selector, entry in resolved.items():
            names = list(entry["required"])
            names.extend(name for name in entry["extra_required"] if name not in names)
            if names:
                required_rows.append(f"- {selector}: {', '.join(names)}")
        description = facade.description
        if required_rows:
            description += f"\n\nRequired per {facade.selector}:\n" + "\n".join(required_rows)

        built.append(
            Facade(
                name=facade.name,
                description=description,
                selector=facade.selector,
                targets=facade.targets,
                extra=facade.extra,
                common_required=facade.common_required,
                parameters=parameters,
                resolved=resolved,
                timeout=timeout,
                read_only=read_only,
                destructive=destructive,
                idempotent=idempotent,
                open_world=open_world,
            )
        )
    return tuple(built), covered | set(RETIRED)


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------


def _failure_text(result: Any) -> str:
    """All human-readable failure text in an envelope, for narrow matching."""
    if not isinstance(result, dict):
        return str(result)
    parts = [str(result.get("result") or "")]
    error = result.get("error")
    if isinstance(error, dict):
        parts.append(str(error.get("message") or ""))
        parts.append(str(error.get("code") or ""))
    return " ".join(part for part in parts if part)


def _is_not_found(result: Any) -> bool:
    """Use the structured code when present, the legacy text otherwise."""
    if not isinstance(result, dict):
        return False
    error = result.get("error")
    if isinstance(error, dict) and error.get("code") == "NOT_FOUND":
        return True
    return "NOT_FOUND" in str(result.get("result") or "")


def _fail(
    finish: Any,
    rm: Any,
    facade: Facade,
    payload: dict,
    code: str,
    message: str,
) -> Any:
    import time

    envelope = {
        "success": False,
        "result": f"{code}: {message}",
        "error": {
            "code": code,
            "message": message,
            "outcome": "not_started",
            "retryable": False,
        },
    }
    return finish(rm, facade, payload, envelope, time.perf_counter())


def _refuse(finish: Any, rm: Any, facade: Facade, payload: dict, message: str) -> Any:
    return _fail(finish, rm, facade, payload, "INVALID_PARAMS", message)


def _key_input() -> Any:
    """Load the host-side keyboard input module next to this file."""
    global _key_input_cache
    if _key_input_cache is None:
        path = Path(__file__).with_name("key_input.py")
        spec = importlib.util.spec_from_file_location("miniworld_mcp_key_input", path)
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load {path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _key_input_cache = module
    return _key_input_cache


def _workspace() -> Any:
    """Load the host-side workspace file module next to this file."""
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


RESOURCE_FILE_MAX_BYTES = 64 * 1024 * 1024
RESOURCE_CHUNK_BYTES = 256 * 1024
RESOURCE_MAX_FILES = 20
_RESOURCE_KIND_BY_EXT = {
    "png": "image",
    "jpg": "image",
    "jpeg": "image",
    "gif": "image",
    "bmp": "image",
    "tga": "image",
    "webp": "image",
    "fbx": "model",
    "obj": "model",
    "glb": "model",
    "gltf": "model",
    "bbmodel": "model",
    "mp3": "audio",
    "ogg": "audio",
    "wav": "audio",
    "m4a": "audio",
    "aac": "audio",
    "flac": "audio",
    "mid": "audio",
    "midi": "audio",
    "skel": "spine",
    "atlas": "spine",
}


def _detect_resource_kind(file_name: str) -> str:
    suffix = Path(file_name).suffix.lower().lstrip(".")
    return _RESOURCE_KIND_BY_EXT.get(suffix, "auto")


def _json_kind(value: Any) -> str:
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


def _validate_value(value: Any, spec: Any, label: str, problems: list[str]) -> None:
    if not isinstance(spec, dict):
        return
    for keyword in ("anyOf", "oneOf"):
        options = spec.get(keyword)
        if isinstance(options, list) and options:
            errors = []
            for option in options:
                candidate: list[str] = []
                _validate_value(value, option, label, candidate)
                errors.append(candidate)
            if not any(not candidate for candidate in errors):
                first = next((candidate for candidate in errors if candidate), [])
                problems.extend(first[:1] or [f"{label} must match one of the allowed shapes"])
            return
    expected = spec.get("type")
    if isinstance(expected, str):
        if not _matches_type(expected, value):
            problems.append(f"{label} must be a {expected} (got {_json_kind(value)})")
            return
    elif (
        isinstance(expected, list)
        and expected
        and not any(isinstance(item, str) and _matches_type(item, value) for item in expected)
    ):
        problems.append(f"{label} has an unexpected type ({_json_kind(value)})")
        return
    enum = spec.get("enum")
    if isinstance(enum, list) and enum:
        matched = any(
            value == option and isinstance(value, bool) == isinstance(option, bool)
            for option in enum
        )
        if not matched:
            allowed = ", ".join(str(option) for option in enum)
            problems.append(f"{label} must be one of: {allowed}")
    if isinstance(value, str):
        minimum = spec.get("minLength")
        maximum = spec.get("maxLength")
        if isinstance(minimum, int) and len(value) < minimum:
            problems.append(f"{label} must be at least {minimum} characters")
        if isinstance(maximum, int) and len(value) > maximum:
            problems.append(f"{label} must be at most {maximum} characters")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        minimum = spec.get("minimum")
        maximum = spec.get("maximum")
        if isinstance(minimum, (int, float)) and value < minimum:
            problems.append(f"{label} must be >= {minimum}")
        if isinstance(maximum, (int, float)) and value > maximum:
            problems.append(f"{label} must be <= {maximum}")
    if isinstance(value, (list, tuple)):
        minimum = spec.get("minItems")
        maximum = spec.get("maxItems")
        if isinstance(minimum, int) and len(value) < minimum:
            problems.append(f"{label} must contain at least {minimum} item(s)")
        if isinstance(maximum, int) and len(value) > maximum:
            problems.append(f"{label} must contain at most {maximum} item(s)")
        items = spec.get("items")
        if isinstance(items, dict):
            for index, item in enumerate(value):
                _validate_value(item, items, f"{label}[{index}]", problems)
    if isinstance(value, dict):
        required = spec.get("required")
        if isinstance(required, list):
            for name in required:
                if name not in value:
                    problems.append(f"{label}.{name} required")
        properties = spec.get("properties")
        if isinstance(properties, dict):
            for name, item in value.items():
                if name in properties:
                    _validate_value(item, properties[name], f"{label}.{name}", problems)


def _validate_target_payload(entry: dict[str, Any], payload: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    properties = entry.get("properties") or {}
    for name, value in payload.items():
        if value is None:
            continue
        spec = properties.get(name)
        if spec is not None:
            _validate_value(value, spec, name, problems)
    return problems


def _limit_catalog_result(
    result: dict[str, Any],
    limit: int | None,
    offset: int = 0,
) -> dict[str, Any]:
    """Apply facade-level limit/offset to catalog sections without native paging."""
    body = result.get("result")
    if not isinstance(body, dict):
        return result
    start = max(0, int(offset or 0))
    clamped = None if limit is None else max(1, min(int(limit), 1000))
    for key in ("types", "node_types", "components", "images", "nodes"):
        items = body.get(key)
        if not isinstance(items, list):
            continue
        total = body.get("total")
        if not isinstance(total, int) or isinstance(total, bool):
            total = len(items)
        end = len(items) if clamped is None else start + clamped
        sliced = items[start:end]
        updated_body = dict(body)
        updated_body[key] = sliced
        updated_body["returned"] = len(sliced)
        updated_body["offset"] = start
        updated_body["total"] = total
        if clamped is not None:
            updated_body["limit"] = clamped
        updated = dict(result)
        updated["result"] = updated_body
        return updated
    return result


def make_handler(facade: Facade, rm: Any, finish: Any) -> Any:
    """Build an async handler with an inspectable signature for FastMCP."""
    import time

    async def handler(**kwargs: Any) -> Any:
        selector = kwargs.pop(facade.selector, None)
        if not selector:
            return _refuse(finish, rm, facade, kwargs, f"{facade.selector} required")
        entry = facade.resolved.get(selector)
        if entry is None:
            return _refuse(
                finish,
                rm,
                facade,
                {facade.selector: selector, **kwargs},
                f"unknown {facade.selector}: {selector}",
            )
        unavailable = entry.get("unavailable")
        if unavailable:
            return _fail(
                finish,
                rm,
                facade,
                {facade.selector: selector, **kwargs},
                "TOOL_UNAVAILABLE",
                str(unavailable),
            )

        if facade.name == "fgui" and selector == "key":
            payload = {key: value for key, value in kwargs.items() if value is not None}
            via = str(payload.pop("via", "engine") or "engine").strip().lower()
            started = time.perf_counter()
            module = _key_input()
            if via not in module.VIA_VALUES:
                return _refuse(
                    finish,
                    rm,
                    facade,
                    {facade.selector: selector, **payload},
                    "via must be " + "|".join(module.VIA_VALUES),
                )
            try:
                plan = module.build_plan(payload)
            except ValueError as exc:
                return _refuse(
                    finish,
                    rm,
                    facade,
                    {facade.selector: selector, **payload},
                    str(exc),
                )
            lua_payload: dict[str, Any] = {
                "op": "key",
                "via": via,
                "keys": plan["keys"],
            }
            if plan["text"] is not None:
                lua_payload["text"] = plan["text"]
            try:
                result = await rm.send_event(
                    entry["target"],
                    lua_payload,
                    timeout=float(entry["timeout"]),
                    mutating=True,
                )
            except Exception as exc:
                result = {"success": False, "result": f"EXEC_FAILED: {exc}"}
            if isinstance(result, dict) and result.get("success") is True:
                result = dict(result)
                result["action"] = selector
                result["target_tool"] = entry["target"]
            return finish(
                rm,
                facade,
                {facade.selector: selector, **payload},
                result,
                started,
            )

        payload: dict[str, Any] = {}
        file_meta: dict[str, Any] | None = None
        output_target: str | None = None
        if facade.name in {"component_code", "exec_lua"}:
            workspace = _workspace()
            kwargs = dict(kwargs)
            file_arg = kwargs.get("file")
            output_arg = kwargs.get("output_file")
            if facade.name == "component_code":
                if selector == "save":
                    if output_arg is not None:
                        return _refuse(
                            finish,
                            rm,
                            facade,
                            {facade.selector: selector, **kwargs},
                            "output_file is only valid with action=get",
                        )
                    if file_arg is not None:
                        if kwargs.get("content") is not None:
                            return _refuse(
                                finish,
                                rm,
                                facade,
                                {facade.selector: selector, **kwargs},
                                "pass either content or file, not both",
                            )
                        try:
                            loaded = workspace.read_text(file_arg)
                        except workspace.WorkspaceError as exc:
                            return _fail(
                                finish,
                                rm,
                                facade,
                                {facade.selector: selector, **kwargs},
                                exc.code,
                                exc.message,
                            )
                        kwargs["content"] = loaded["content"]
                        file_meta = {
                            "source_file": loaded["path"],
                            "content_bytes": loaded["bytes"],
                            "content_sha256": loaded["sha256"],
                        }
                else:
                    if file_arg is not None:
                        return _refuse(
                            finish,
                            rm,
                            facade,
                            {facade.selector: selector, **kwargs},
                            "file is only valid with action=save",
                        )
                    if output_arg is not None:
                        if kwargs.get("confirm") is not True:
                            return _fail(
                                finish,
                                rm,
                                facade,
                                {facade.selector: selector, **kwargs},
                                "CONFIRM_REQUIRED",
                                "component_code get output_file requires confirm=true",
                            )
                        try:
                            workspace.check_writable(output_arg)
                        except workspace.WorkspaceError as exc:
                            return _fail(
                                finish,
                                rm,
                                facade,
                                {facade.selector: selector, **kwargs},
                                exc.code,
                                exc.message,
                            )
                        output_target = output_arg
            elif file_arg is not None:
                if kwargs.get("code") is not None:
                    return _refuse(
                        finish,
                        rm,
                        facade,
                        {facade.selector: selector, **kwargs},
                        "pass either code or file, not both",
                    )
                try:
                    loaded = workspace.read_text(file_arg)
                except workspace.WorkspaceError as exc:
                    return _fail(
                        finish,
                        rm,
                        facade,
                        {facade.selector: selector, **kwargs},
                        exc.code,
                        exc.message,
                    )
                kwargs["code"] = loaded["content"]
                file_meta = {
                    "source_file": loaded["path"],
                    "content_bytes": loaded["bytes"],
                    "content_sha256": loaded["sha256"],
                }

        if facade.name == "resource" and selector == "local":
            import base64
            import time as _time_mod
            import uuid

            workspace = _workspace()
            kwargs = dict(kwargs)
            file_arg = kwargs.get("file")
            files_arg = kwargs.get("files")
            if file_arg is not None and files_arg is not None:
                return _refuse(
                    finish,
                    rm,
                    facade,
                    {facade.selector: selector, **kwargs},
                    "pass either file or files, not both",
                )
            if files_arg is not None:
                if not isinstance(files_arg, (list, tuple)) or not files_arg:
                    return _refuse(
                        finish,
                        rm,
                        facade,
                        {facade.selector: selector, **kwargs},
                        "files must be a non-empty array",
                    )
                paths = list(files_arg)
            elif file_arg is not None:
                paths = [file_arg]
            else:
                return _refuse(
                    finish,
                    rm,
                    facade,
                    {facade.selector: selector, **kwargs},
                    "file or files is required for action=local",
                )
            if len(paths) > RESOURCE_MAX_FILES:
                return _refuse(
                    finish,
                    rm,
                    facade,
                    {facade.selector: selector, **kwargs},
                    f"too many files; max {RESOURCE_MAX_FILES}",
                )
            requested_kind = str(kwargs.get("asset_kind") or "auto").strip().lower()
            uploads: list[dict[str, Any]] = []
            for index, raw_path in enumerate(paths):
                try:
                    loaded = workspace.read_bytes(raw_path, limit=RESOURCE_FILE_MAX_BYTES)
                except workspace.WorkspaceError as exc:
                    return _fail(
                        finish,
                        rm,
                        facade,
                        {facade.selector: selector, **kwargs},
                        exc.code,
                        exc.message,
                    )
                file_name = Path(loaded["path"]).name
                kind = requested_kind
                if kind in {"", "auto"}:
                    kind = _detect_resource_kind(file_name)
                transfer_id = (
                    f"resxfer_{int(_time_mod.time() * 1000)}_{index}_{uuid.uuid4().hex[:8]}"
                )
                data = loaded["data"]
                total = max(1, (len(data) + RESOURCE_CHUNK_BYTES - 1) // RESOURCE_CHUNK_BYTES)
                staged_path: str | None = None
                staged_md5: str | None = None
                for chunk_index in range(1, total + 1):
                    start = (chunk_index - 1) * RESOURCE_CHUNK_BYTES
                    part = data[start : start + RESOURCE_CHUNK_BYTES]
                    envelope = await rm.send_event(
                        "resource_transfer_chunk",
                        {
                            "transfer_id": transfer_id,
                            "index": chunk_index,
                            "total": total,
                            "data": base64.b64encode(part).decode("ascii"),
                            "file_name": file_name,
                            "asset_kind": kind,
                        },
                        timeout=60.0,
                        mutating=True,
                    )
                    if not (isinstance(envelope, dict) and envelope.get("success") is True):
                        error = envelope.get("error") if isinstance(envelope, dict) else None
                        error = error if isinstance(error, dict) else {}
                        code = str(error.get("code") or "EXEC_FAILED")
                        message = str(
                            error.get("message")
                            or (envelope.get("result") if isinstance(envelope, dict) else None)
                            or "resource_transfer_chunk failed"
                        )
                        return _fail(
                            finish,
                            rm,
                            facade,
                            {facade.selector: selector, **kwargs},
                            code,
                            message,
                        )
                    body = envelope.get("result") if isinstance(envelope, dict) else None
                    body = body if isinstance(body, dict) else {}
                    if chunk_index == total:
                        staged_path = body.get("path")
                        staged_md5 = body.get("md5")
                if not isinstance(staged_path, str) or not staged_path:
                    return _fail(
                        finish,
                        rm,
                        facade,
                        {facade.selector: selector, **kwargs},
                        "EXEC_FAILED",
                        "chunk transfer returned no staged path",
                    )
                uploads.append(
                    {
                        "path": staged_path,
                        "file_name": file_name,
                        "asset_kind": kind,
                        "size": loaded["bytes"],
                        "md5": staged_md5,
                    }
                )
            kwargs.pop("file", None)
            kwargs.pop("files", None)
            kwargs["uploads"] = uploads
            file_meta = {"source_files": [upload["file_name"] for upload in uploads]}

        for key, value in kwargs.items():
            if value is not None and key not in entry["drop"]:
                payload[key] = value
        for name, selector_value in entry["inject"].items():
            payload[name] = selector_value

        allowed = set(entry["properties"])
        unknown = sorted(set(payload) - allowed)
        if unknown:
            return _refuse(
                finish,
                rm,
                facade,
                {facade.selector: selector, **kwargs},
                f"unknown parameter for {selector}: {', '.join(unknown)}",
            )

        if facade.name == "delete_asset" and kwargs.get("confirm") is not True:
            return _fail(
                finish,
                rm,
                facade,
                {facade.selector: selector, **kwargs},
                "CONFIRM_REQUIRED",
                "confirm=true is required for delete_asset",
            )
        requested_limit = kwargs.get("limit")
        if (
            facade.name == "list_editor_catalog"
            and selector in {"scene_data", "ui_type", "timeline_node"}
            and requested_limit is not None
            and (isinstance(requested_limit, bool) or not isinstance(requested_limit, int))
        ):
            return _refuse(
                finish,
                rm,
                facade,
                {facade.selector: selector, **kwargs},
                "limit must be an integer",
            )

        requested_offset = kwargs.get("offset")
        if (
            facade.name == "list_editor_catalog"
            and requested_offset is not None
            and (
                isinstance(requested_offset, bool)
                or not isinstance(requested_offset, int)
                or requested_offset < 0
            )
        ):
            return _refuse(
                finish,
                rm,
                facade,
                {facade.selector: selector, **kwargs},
                "offset must be a non-negative integer",
            )

        for name in (*entry["required"], *entry["extra_required"]):
            if payload.get(name) is None:
                message = f"{name} required"
                if facade.name == "component_code" and name == "content":
                    message = "content or file required"
                elif facade.name == "exec_lua" and name == "code":
                    message = "code or file required"
                return _refuse(
                    finish,
                    rm,
                    facade,
                    {facade.selector: selector, **kwargs},
                    message,
                )

        for name, spec in entry["properties"].items():
            if name in payload:
                continue
            default = spec.get("default") if isinstance(spec, dict) else None
            if default is not None:
                payload[name] = copy.deepcopy(default)

        problems = _validate_target_payload(entry, payload)
        if problems:
            return _refuse(
                finish,
                rm,
                facade,
                {facade.selector: selector, **kwargs},
                "; ".join(problems),
            )

        if facade.name == "ai_tree" and selector == "finalize" and payload.get("save") is None:
            payload["save"] = True

        if facade.name == "exec_lua" and selector == "global":
            if not global_exec_enabled():
                return _fail(
                    finish,
                    rm,
                    facade,
                    {facade.selector: selector, **kwargs},
                    "TOOL_UNAVAILABLE",
                    f"mode=global is disabled; set {GLOBAL_EXEC_ENV}=1 to allow it",
                )
            if kwargs.get("confirm") is not True:
                return _fail(
                    finish,
                    rm,
                    facade,
                    {facade.selector: selector, **kwargs},
                    "CONFIRM_REQUIRED",
                    "exec_lua mode=global requires confirm=true",
                )

        if facade.name == "prefab_session" and selector in {"open", "close"}:
            probe_uuid = payload.get("uuid") or kwargs.get("uuid")
            if probe_uuid:
                probe = await rm.send_event(
                    "wait_prefab_saved",
                    {"uuid": probe_uuid},
                    timeout=10.0,
                    mutating=False,
                )
                # Only a *successful* probe that says the prefab is not in
                # ScenePrefabMgr may be reported as NOT_FOUND.  A timeout or a
                # disconnect is a transport failure, not a missing prefab, so it
                # falls through to the target and keeps its own error.
                if isinstance(probe, dict) and probe.get("success") is True:
                    body = probe.get("result") if isinstance(probe.get("result"), dict) else {}
                    if body.get("memory_ready") is False:
                        return _fail(
                            finish,
                            rm,
                            facade,
                            {facade.selector: selector, **kwargs},
                            "NOT_FOUND",
                            f"prefab not found: {probe_uuid}",
                        )

        started = time.perf_counter()
        try:
            result = await rm.send_event(
                entry["target"],
                payload,
                timeout=float(entry["timeout"]),
                mutating=entry["mutating"],
            )
        except Exception as exc:  # never let a traceback become a silent success
            result = {
                "success": False,
                "result": f"INTERNAL_ERROR: {exc}",
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": str(exc),
                    "outcome": "not_started",
                    "retryable": False,
                },
            }

        if (
            facade.name == "delete_asset"
            and selector == "prefab"
            and isinstance(result, dict)
            and result.get("success") is not True
            and _is_not_found(result)
            and payload.get("uuid")
        ):
            original = result
            fallback = await rm.send_event(
                "delete_resource",
                {
                    "uuid": payload["uuid"],
                    "confirm": True,
                    "allow_prefab": True,
                    "_prefab_only": True,
                },
                timeout=float(entry["timeout"]),
                mutating=True,
            )
            if isinstance(fallback, dict) and fallback.get("success") is True:
                result = dict(fallback)
                result["fallback"] = "delete_resource"
            else:
                # Keep the original prefab NOT_FOUND when the resource fallback
                # refuses (for example because the uuid is a SCRIPT, not PREFAB).
                result = original

        if (
            facade.name == "ai_tree"
            and selector == "save"
            and isinstance(result, dict)
            and result.get("success") is not True
            and "must be finalized" in _failure_text(result).lower()
            and payload.get("expected_revision")
        ):
            finalized = await rm.send_event(
                "finalize_ai_tree",
                {
                    "tree_uuid": payload.get("tree_uuid"),
                    "expected_revision": payload.get("expected_revision"),
                    "save": True,
                },
                timeout=float(entry["timeout"]),
                mutating=True,
            )
            if isinstance(finalized, dict) and finalized.get("success") is True:
                result = finalized

        if (
            facade.name == "list_editor_catalog"
            and selector in {"scene_data", "ui_type", "timeline_node"}
            and isinstance(result, dict)
            and result.get("success") is True
            and (kwargs.get("limit") is not None or kwargs.get("offset") is not None)
        ):
            result = _limit_catalog_result(result, kwargs.get("limit"), kwargs.get("offset") or 0)

        if (
            facade.name == "init"
            and selector != "prefab"
            and isinstance(result, dict)
            and result.get("success") is True
        ):
            body = result.get("result")
            if isinstance(body, dict) and (
                body.get("partial") is True
                or body.get("skill_session_error")
                or body.get("official_error")
            ):
                detail = (
                    body.get("skill_session_error")
                    or body.get("official_error")
                    or "partial session initialization"
                )
                return _fail(
                    finish,
                    rm,
                    facade,
                    {facade.selector: selector, **payload},
                    "SESSION_UNAVAILABLE",
                    f"session initialization failed: {detail}",
                )

        if (
            facade.name == "accept"
            and selector == "ai_tree"
            and isinstance(result, dict)
            and result.get("success") is True
        ):
            body = result.get("result")
            if isinstance(body, dict) and body.get("accepted") is False:
                reason = body.get("reason")
                if reason == "project_is_dirty":
                    updated = dict(result)
                    body_copy = dict(body)
                    body_copy.setdefault("next_action", "finalize")
                    body_copy.setdefault(
                        "hint",
                        "The AI tree has unsaved changes; call ai_tree action=finalize "
                        "to layout and persist, then accept again.",
                    )
                    updated["result"] = body_copy
                    result = updated

        if isinstance(result, dict) and result.get("success") is True:
            result = dict(result)
            raw_body: Any = result.get("result")
            if file_meta is not None and isinstance(raw_body, dict):
                merged_body: Any = {**raw_body, **file_meta}
                result["result"] = merged_body
                raw_body = merged_body
            if output_target is not None:
                workspace = _workspace()
                source_body: Any = raw_body
                source: str | None = source_body if isinstance(source_body, str) else None
                if (
                    source is None
                    and isinstance(source_body, dict)
                    and isinstance(source_body.get("code"), str)
                ):
                    source = str(source_body["code"])
                if source is None:
                    return _fail(
                        finish,
                        rm,
                        facade,
                        {facade.selector: selector, **payload},
                        "EXEC_FAILED",
                        "get_component_code returned no source text to write",
                    )
                try:
                    written = workspace.write_text(output_target, source)
                except workspace.WorkspaceError as exc:
                    return _fail(
                        finish,
                        rm,
                        facade,
                        {facade.selector: selector, **payload},
                        exc.code,
                        f"output_file write failed: {exc.message}",
                    )
                result["result"] = {
                    "component_id": payload.get("component_id"),
                    "output_file": written["path"],
                    "bytes": written["bytes"],
                    "sha256": written["sha256"],
                }
            result["action"] = selector
            result["target_tool"] = result.get("fallback") or entry["target"]
        return finish(
            rm,
            facade,
            {facade.selector: selector, **payload},
            result,
            started,
        )

    handler.__name__ = facade.name
    handler.__qualname__ = f"MiniWorldMCPPlugin.{facade.name}"
    handler.__doc__ = facade.description
    handler.__dict__["__mcp_parameters__"] = facade.parameters
    return handler


# ---------------------------------------------------------------------------
# Folded official names
# ---------------------------------------------------------------------------

# Five official array tools share the native array_op implementation and differ
# only by the injected action.
FOLDED_ACTIONS: dict[str, str] = {
    "list_array_items": "list",
    "array_add_item": "add",
    "array_set_item_member": "set_member",
    "array_remove_item": "remove",
    "array_clear": "clear",
}

# Replacement tool -> (advertised tool, selector key, selector value).  The
# advertised names are what a client may call; the underlying native names are
# no longer registered as MCP tools.
FOLDED_ROUTES: dict[str, tuple[str, str | None, str | None]] = {
    "update_node": ("prefab_node", "action", "update"),
    "array_op": ("array_op", None, None),
    "wait_saved": ("wait_saved", "kind", "resource"),
    "delete_resource": ("delete_asset", "kind", "resource"),
    "list_resources": ("list_resources", None, None),
    "list_presets": ("preset", "action", "list"),
    "get_preset": ("preset", "action", "get"),
    "create_from_preset": ("preset", "action", "create"),
}


def load_folded_aliases(
    catalog_path: Path = CATALOG_PATH,
) -> dict[str, dict[str, Any]]:
    """Map every folded official name to the advertised tool that replaces it.

    The catalog records ``folded -> replacement native name``; MCP clients can
    only call advertised tools, so this maps that native name again to the
    facade (or standalone tool) and the arguments its selector needs.
    """
    catalog = json.loads(Path(catalog_path).read_text(encoding="utf-8"))
    aliases: dict[str, dict[str, Any]] = {}
    for entry in catalog.get("tools", []):
        if entry.get("surface") != "folded":
            continue
        targets = entry.get("aliases") or []
        if not targets:
            continue
        route = FOLDED_ROUTES.get(targets[0])
        if route is None:
            logger.warning("{}: no advertised route for {}", entry.get("name"), targets[0])
            continue
        tool, selector_key, selector_value = route
        inject: dict[str, Any] = {}
        if selector_key is not None:
            inject[selector_key] = selector_value
        action = FOLDED_ACTIONS.get(entry["name"])
        if targets[0] == "array_op" and action is not None:
            inject["action"] = action
        aliases[entry["name"]] = {
            "target": tool,
            "inject": inject,
            "parameters": entry.get("inputSchema") or {},
        }
    return aliases
