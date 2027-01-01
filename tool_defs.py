"""Declarative tool definitions for the Mini World MCP server.

``TOOL_DEFS`` holds the 106 native tools; each maps 1:1 to an entry in
``tests/tool_snapshot.json``.  The 68 bridged tools are read verbatim from
``contract/official_catalog.json`` by ``load_bridged_tool_defs`` so their
official ``inputSchema`` is the only source for their parameters.  Together
they are 174 registered handlers behind the 47 advertised tools.  The 14
folded official names are adapter rows in ``knowledge/compat-map.md`` and are
never advertised.

The test ``tests/test_tool_snapshot.py`` validates name/event/params/required/
schema hash/annotations/timeout/surface/aliases for the whole registry.
"""

import json
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Sentinel for optional parameters whose snapshot default is null.
# ``Param.default`` must be non-None for optional params (test requirement),
# but the handler signature should use ``None`` for these params so the
# Lua side receives ``nil`` (maintaining ``args or {}`` compatibility).
# ---------------------------------------------------------------------------


class _Unset:
    """Singleton sentinel — ``is not None`` yet semantically 'unset'."""

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "<UNSET>"

    def __bool__(self) -> bool:
        return False


_UNSET: Any = _Unset()


# ---------------------------------------------------------------------------
# Script source type enum (shared with plugin.py)
# ---------------------------------------------------------------------------


class ScriptSourceType(Enum):
    Official = 1
    DevTrigger = 2  # was (2,) — bug fixed
    DevScript = 3


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Param:
    name: str
    type: str  # "str"|"int"|"bool"|"list"|"dict"|"any"|"enum"
    required: bool = False
    default: Any = None
    description: str = ""


@dataclass(frozen=True)
class ToolDef:
    name: str
    event: str
    description: str
    params: tuple[Param, ...] = ()
    read_only: bool = False
    destructive: bool = False
    idempotent: bool = False
    open_world: bool = False
    # How long the game is given to answer before the MCP call fails with
    # TIMEOUT.  Only the four honest classes 10/30/60/120 are used: 10 for
    # trivial reads, 30 for ordinary edits, 60 for saves/serialization and
    # 120 for multi-item acceptance batches.  FastMCP gets timeout + 10s so
    # this server-side deadline always fires first.
    timeout: int = 30

    def annotations(self) -> dict[str, bool]:
        """Return the four MCP hints for this tool (worst case, never per-arg)."""
        return {
            "readOnlyHint": self.read_only,
            "destructiveHint": self.destructive,
            "idempotentHint": self.idempotent,
            "openWorldHint": self.open_world,
        }


def _node_selector_params(uuid_desc: str = "Target node UUID.") -> tuple[Param, ...]:
    """Shared node addressing: node_uuid plus stable path/index/name fallbacks."""
    return (
        Param(
            "node_uuid",
            "str",
            default=_UNSET,
            description=(f"{uuid_desc} Optional when node_path/node_index/node_name is supplied."),
        ),
        Param(
            "node_path",
            "str",
            default=_UNSET,
            description=(
                "Stable tree path from prefab_node list (root=0, children 0-based, e.g. 0/1/0)."
            ),
        ),
        Param(
            "node_index",
            "int",
            default=_UNSET,
            description="Stable node index from prefab_node list.",
        ),
        Param(
            "node_name",
            "str",
            default=_UNSET,
            description="Node name fallback; first depth-first exact match.",
        ),
    )


def _node_selector_fields() -> list[Param]:
    """Mutable list variant for splicing into an existing param block."""
    return list(_node_selector_params())


@dataclass(frozen=True)
class BridgedToolDef:
    """One official tool dispatched through its module and symbol.

    ``parameters`` is the catalog's ``inputSchema`` object, unchanged.  There
    is deliberately no second schema representation: the generated Lua table
    and this Python view both come from the same JSON file.
    """

    name: str
    module: str
    symbol: str
    description: str
    parameters: dict[str, Any]
    timeout: int
    read_only: bool
    destructive: bool
    idempotent: bool
    open_world: bool
    aliases: tuple[str, ...] = ()

    @property
    def event(self) -> str:
        return self.name

    def annotations(self) -> dict[str, bool]:
        return {
            "readOnlyHint": self.read_only,
            "destructiveHint": self.destructive,
            "idempotentHint": self.idempotent,
            "openWorldHint": self.open_world,
        }


CATALOG_PATH = Path(__file__).with_name("contract") / "official_catalog.json"


def _visualcode_context_params() -> tuple[Param, ...]:
    return (
        Param(
            "uiid",
            "str",
            default=_UNSET,
            description="3.0 trigger component id; defaults to the open editor's component.",
        ),
        Param(
            "actor_type",
            "int",
            default=_UNSET,
            description=("3.0 actorType (ObjType + 1000); required when the editor is closed."),
        ),
        Param(
            "workspace_id",
            "str",
            default=_UNSET,
            description="Canvas id; defaults to the attached workspace or newest.",
        ),
    )


# ---------------------------------------------------------------------------
# TOOL_DEFS — 106 native tools, one entry per snapshot key
# ---------------------------------------------------------------------------

TOOL_DEFS: tuple[ToolDef, ...] = (
    # ── 1. get_state ────────────────────────────────────────────────────────
    ToolDef(
        name="get_state",
        timeout=10,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="get_state",
        description=(
            "Return the current player identity and world context. "
            "Includes the numeric uin, display name, map id, map name and "
            "owid. Use this as a quick connectivity test, or to obtain the "
            "owid that other tools accept as an explicit argument."
        ),
    ),
    # ── 2. get_component_info ───────────────────────────────────────────────
    ToolDef(
        name="get_component_info",
        timeout=10,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="get_component_info",
        description=(
            "Read the metadata JSON of a registered script/trigger component "
            "by its component_id. Returns the full ComponentInfo structure "
            "including sourceType, selectType and displayName. "
            "Pass mod_id to scope to a specific mod; omit for the current map."
        ),
        params=(
            Param(
                "component_id",
                "str",
                required=True,
                description="The unique component id (uiid) to look up.",
            ),
            Param(
                "mod_id",
                "str",
                default=_UNSET,
                description="Optional mod scope; defaults to current map.",
            ),
        ),
    ),
    # ── 3. get_component_code ───────────────────────────────────────────────
    ToolDef(
        name="get_component_code",
        timeout=10,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="get_component_code",
        description=(
            "Read the Lua source code of a registered script/trigger component. "
            "Returns the raw code string. Pass mod_id to scope to a specific mod."
        ),
        params=(
            Param(
                "component_id",
                "str",
                required=True,
                description="The unique component id (uiid) to read code from.",
            ),
            Param(
                "mod_id",
                "str",
                default=_UNSET,
                description="Optional mod scope; defaults to current map.",
            ),
        ),
    ),
    # ── 4. get_cur_map_mods ─────────────────────────────────────────────────
    ToolDef(
        name="get_cur_map_mods",
        timeout=10,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="get_cur_map_mods",
        description=(
            "List all mod packs currently loaded in the active map. "
            "Returns the ModPacksDataManager map store mods table. "
            "Useful for discovering which mod_ids are available."
        ),
    ),
    # ── 5. save_component_code ──────────────────────────────────────────────
    ToolDef(
        name="save_component_code",
        timeout=60,
        read_only=False,
        destructive=True,
        idempotent=True,
        open_world=False,
        event="save_component_code",
        description=(
            "Write new Lua source code to an existing script/trigger component. "
            "The component must already exist and have sourceType=ScriptDev. "
            "When check=true (default), the code is syntax-checked via "
            "CheckCmpCode before saving."
        ),
        params=(
            Param("component_id", "str", required=True, description="Target component id (uiid)."),
            Param("content", "str", required=True, description="Full Lua source code to write."),
            Param(
                "select_type",
                "list",
                default=_UNSET,
                description="Override selectType array (rare).",
            ),
            Param("display_name", "str", default=_UNSET, description="Override display name."),
            Param("check", "bool", default=True, description="Run CheckCmpCode before saving."),
        ),
    ),
    # ── 6. exec_ugc_code ────────────────────────────────────────────────────
    ToolDef(
        name="exec_ugc_code",
        timeout=60,
        read_only=False,
        destructive=True,
        idempotent=False,
        open_world=False,
        event="exec_ugc_code",
        description=(
            "Execute a Lua snippet inside the UGC 3.0 sandboxed script "
            "environment. The sandbox exposes all registered UGC APIs but "
            "restricts debug/io/loadstring. To access restricted modules, "
            "read them from the GlobalEnv table injected before execution. "
            "script_source_type controls the fenv; default is DevScript."
        ),
        params=(
            Param("code", "str", required=True, description="Lua source code to execute."),
            Param("name", "str", default="agent_lua", description="Chunk name for error messages."),
            Param(
                "mod_id",
                "str",
                default=_UNSET,
                description="Mod id for fenv resolution; None uses map default.",
            ),
            Param(
                "script_source_type",
                "enum",
                default=ScriptSourceType.DevScript,
                description="ScriptSourceType enum value.",
            ),
        ),
    ),
    # ── 7. exec_code ────────────────────────────────────────────────────────
    ToolDef(
        name="exec_code",
        timeout=60,
        read_only=False,
        destructive=True,
        idempotent=False,
        open_world=True,
        event="exec_code",
        description=(
            "Execute a Lua snippet in the **global** Lua environment (_G), "
            "outside the UGC sandbox. Use this for low-level debugging or "
            "accessing engine internals that the sandbox blocks. "
            "Returns {success, result = {returns = [...]}} like exec_ugc_code."
        ),
        params=(
            Param("code", "str", required=True, description="Lua source code to execute."),
            Param("name", "str", default="agent_lua", description="Chunk name for error messages."),
        ),
    ),
    # ── 8. ping ─────────────────────────────────────────────────────────────
    ToolDef(
        name="ping",
        timeout=10,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="ping",
        description=(
            "Health check. Returns the game client's os.time() and a fixed "
            "'pong' string. Use to verify the event bus round-trip is alive."
        ),
    ),
    # ── 9. mcp_status ───────────────────────────────────────────────────────
    ToolDef(
        name="mcp_status",
        timeout=10,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="mcp_status",
        description=(
            "Report the full MCP bridge health: current uin/owid, whether "
            "ScenePrefabMgr is loaded and logged on, the currently opened "
            "prefab (if any), and all loaded lib directories with prefab counts."
        ),
    ),
    # ── 10. list_component_types ────────────────────────────────────────────
    ToolDef(
        name="list_component_types",
        timeout=10,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="list_component_types",
        description=(
            "List every component type available in the current runtime via "
            "SchemaExporter:BuildComponentCatalog(). By default this returns the "
            "component names only; pass include_schema=true to receive each "
            "component's property definitions, types and defaults. "
            "Pass name_filter to substring-match component names (case-insensitive)."
        ),
        params=(
            Param(
                "name_filter",
                "str",
                default=_UNSET,
                description="Case-insensitive substring to filter component names.",
            ),
            Param(
                "limit",
                "int",
                default=100,
                description="Max component entries (1-1000); total reports the match count.",
            ),
            Param(
                "offset",
                "int",
                default=_UNSET,
                description="Zero-based offset into the sorted component list (default 0).",
            ),
            Param(
                "include_schema",
                "bool",
                default=False,
                description=(
                    "Include each component's full property schema. Off by default "
                    "because the full catalog can be hundreds of kilobytes."
                ),
            ),
        ),
    ),
    # ── 11. list_scene_data_types ───────────────────────────────────────────
    ToolDef(
        name="list_scene_data_types",
        timeout=10,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="list_scene_data_types",
        description=(
            "List all SceneData primitive types (Number, Vector3, Color, "
            "Enum, Array, etc.) via SchemaExporter:BuildSceneDataTypeList(). "
            "Useful for understanding what types a component property can hold."
        ),
    ),
    # ── 12. list_prefabs ────────────────────────────────────────────────────
    ToolDef(
        name="list_prefabs",
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="list_prefabs",
        description=(
            "List the prefabs in the map's default lib for the given owid. "
            "Each entry carries uuid, name, classType, nodecount, libdir, "
            "saved, source(project|disk|memory), dirty and opened_in_ui. "
            "Unsaved memory-only entries are hidden unless include_unsaved=true. "
            "If owid is omitted the current world id is used."
        ),
        params=(
            Param(
                "owid", "int", default=_UNSET, description="Owner world id; defaults to current."
            ),
            Param(
                "libdir",
                "str",
                default=_UNSET,
                description="Explicit lib directory; overrides owid.",
            ),
            Param(
                "include_unsaved",
                "bool",
                default=False,
                description=(
                    "Include memory-only prefabs that are not saved to disk/resource "
                    "index (default false)."
                ),
            ),
            Param(
                "limit",
                "int",
                default=200,
                description="Maximum prefabs to return (1-1000); total reports the library size.",
            ),
        ),
    ),
    # ── 13. create_prefab ───────────────────────────────────────────────────
    ToolDef(
        name="create_prefab",
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        event="create_prefab",
        description=(
            "Create a new empty prefab and add it to the map's lib. "
            "Supports three creation paths: from an official template "
            "(official_cfgid + official_mod_type), from a template_id string, "
            "or a plain NewPrefab by classType. The official path falls back "
            "to fallback_template_id or fallback_classType when the official "
            "template is not found. UUID is auto-generated. "
            "Use the create_prefab facade source selector "
            "(empty|template|block|item|object|official) to choose the pipeline; "
            "template/kind creation delegates to the official template tools."
        ),
        params=(
            Param("name", "str", default="new_prefab", description="Prefab name."),
            Param("classType", "str", default="Entity", description="ObjType name or number."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
            Param("template_id", "str", default=_UNSET, description="CreateProjectByTemplate id."),
            Param("official_cfgid", "int", default=_UNSET, description="Official template cfg id."),
            Param(
                "official_mod_type",
                "str",
                default=_UNSET,
                description="Mod type for official template (block/item/monster/...).",
            ),
            Param(
                "official_fallback_classType",
                "str",
                default=_UNSET,
                description="Fallback classType when official template fails.",
            ),
            Param(
                "official_fallback_template_id",
                "str",
                default=_UNSET,
                description="Fallback template id when official template fails.",
            ),
        ),
    ),
    # ── 14. save_prefab ─────────────────────────────────────────────────────
    ToolDef(
        name="save_prefab",
        timeout=60,
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="save_prefab",
        description=(
            "Serialize a prefab to JSON and write it to disk as .uprefab via "
            "UGCMapResourceMgr:SaveContent(). Returns the byte count and a "
            "save_status snapshot showing memory/resource/mod-definition readiness."
        ),
        params=(
            Param("uuid", "str", required=True, description="Prefab UUID to save."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
        ),
    ),
    # ── 15. delete_prefab ───────────────────────────────────────────────────
    ToolDef(
        name="delete_prefab",
        read_only=False,
        destructive=True,
        idempotent=True,
        open_world=False,
        event="delete_prefab",
        description=(
            "Delete a prefab from the lib and from disk. **Destructive** — "
            "requires confirm=true. Checks ownership (uin match) before "
            "deleting. The prefab is removed from ScenePrefabMgr.LibDB."
        ),
        params=(
            Param("uuid", "str", required=True, description="Prefab UUID to delete."),
            Param("confirm", "bool", required=True, description="Must be true to proceed."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
        ),
    ),
    # ── 15b. refresh_prefab_lib ─────────────────────────────────────────────
    ToolDef(
        name="refresh_prefab_lib",
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="refresh_prefab_lib",
        description=(
            "Refresh the prefab library for the current world by rescanning disk "
            "resources and merging the in-game SceneProjectMgr live objects. "
            "Reports how many prefabs were added/kept and saved vs unsaved."
        ),
        params=(
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
        ),
    ),
    # ── 15c. open_prefab_editor ─────────────────────────────────────────────
    ToolDef(
        name="open_prefab_editor",
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        event="open_prefab_editor",
        description=(
            "Open a prefab in the in-game prefab/scene-tree editor so a human can "
            "inspect or continue editing it. Mirrors the resource panel edit entry."
        ),
        params=(
            Param("uuid", "str", required=True, description="Prefab UUID to open."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
        ),
    ),
    # ── 16. get_prefab_tree ─────────────────────────────────────────────────
    ToolDef(
        name="get_prefab_tree",
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="get_prefab_tree",
        description=(
            "Return the full serialized prefab tree (Prefab → Node → "
            "Component → SceneData) as JSON using NormalSerialize format. "
            "Use this to inspect the complete structure of a prefab."
        ),
        params=(
            Param("uuid", "str", required=True, description="Prefab UUID."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
        ),
    ),
    # ── 17. get_prefab_dependencies ─────────────────────────────────────────
    ToolDef(
        name="get_prefab_dependencies",
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="get_prefab_dependencies",
        description=(
            "Scan a prefab for external UGC resource dependencies (Model, "
            "Material, Item, PrefabRefer, etc.) using DependencyScanner. "
            "Returns a list of resource ids the prefab depends on."
        ),
        params=(
            Param("uuid", "str", required=True, description="Prefab UUID."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
        ),
    ),
    # ── 18. add_node ────────────────────────────────────────────────────────
    ToolDef(
        name="add_node",
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        event="add_node",
        description=(
            "Add a node to a prefab. If the prefab has no root yet, omit "
            "parent selectors and the new node becomes the root. Otherwise "
            "address the parent with parent_uuid, parent_path, parent_index "
            "or parent_name. Default node_type is 'emptynode'."
        ),
        params=(
            Param("prefab_uuid", "str", required=True, description="Target prefab UUID."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
            Param("name", "str", default=_UNSET, description="Node display name."),
            Param(
                "node_type", "str", default=_UNSET, description="Node type (default 'emptynode')."
            ),
            Param(
                "parent_uuid", "str", default=_UNSET, description="Parent node UUID; omit for root."
            ),
            Param(
                "parent_path",
                "str",
                default=_UNSET,
                description="Parent stable tree path (root=0, e.g. 0/1).",
            ),
            Param("parent_index", "int", default=_UNSET, description="Parent stable node index."),
            Param("parent_name", "str", default=_UNSET, description="Parent node name fallback."),
        ),
    ),
    # ── 19. remove_node ─────────────────────────────────────────────────────
    ToolDef(
        name="remove_node",
        read_only=False,
        destructive=True,
        idempotent=True,
        open_world=False,
        event="remove_node",
        description=(
            "Remove a node and its entire subtree from a prefab. **Destructive** "
            "— requires confirm=true. No live instance is needed. If the node "
            "is the prefab root, the root is set to nil."
        ),
        params=(
            Param("prefab_uuid", "str", required=True, description="Target prefab UUID."),
            Param("confirm", "bool", required=True, description="Must be true to proceed."),
            *_node_selector_params("Node UUID to remove."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
        ),
    ),
    # ── 20. list_nodes ──────────────────────────────────────────────────────
    ToolDef(
        name="list_nodes",
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="list_nodes",
        description=(
            "List all nodes in a prefab as a flat array with parent_uuid "
            "information for hierarchy reconstruction. Includes uuid, name, "
            "active state, children and component names per node."
        ),
        params=(
            Param("prefab_uuid", "str", required=True, description="Target prefab UUID."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
        ),
    ),
    # ── 21. update_node ─────────────────────────────────────────────────────
    ToolDef(
        name="update_node",
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="update_node",
        description=(
            "Set basic node properties and/or transform. Supports name, "
            "active, position, rotation and scale. Transform vectors are "
            "[x, y, z] arrays. A Transform component is auto-created if "
            "missing when position/rotation/scale are provided."
        ),
        params=(
            Param("prefab_uuid", "str", required=True, description="Target prefab UUID."),
            *_node_selector_params("Target node UUID."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
            Param("name", "str", default=_UNSET, description="New node name."),
            Param("active", "bool", default=_UNSET, description="Active state."),
            Param("position", "list", default=_UNSET, description="[x, y, z] position."),
            Param("rotation", "list", default=_UNSET, description="[x, y, z] rotation."),
            Param("scale", "list", default=_UNSET, description="[x, y, z] scale."),
        ),
    ),
    # ── 22. add_component ───────────────────────────────────────────────────
    ToolDef(
        name="add_component",
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        event="add_component",
        description=(
            "Add a component to a node by name. The component must not "
            "already exist on the node. Default property values are merged "
            "automatically from the component schema."
        ),
        params=(
            Param("prefab_uuid", "str", required=True, description="Target prefab UUID."),
            Param("component_name", "str", required=True, description="Component type name."),
            *_node_selector_params("Target node UUID."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
        ),
    ),
    # ── 23. remove_component ────────────────────────────────────────────────
    ToolDef(
        name="remove_component",
        read_only=False,
        destructive=True,
        idempotent=True,
        open_world=False,
        event="remove_component",
        description=(
            "Remove a component from a node by name. **Destructive** — "
            "requires confirm=true. The component must exist on the node."
        ),
        params=(
            Param("prefab_uuid", "str", required=True, description="Target prefab UUID."),
            Param(
                "component_name", "str", required=True, description="Component type name to remove."
            ),
            Param("confirm", "bool", required=True, description="Must be true to proceed."),
            *_node_selector_params("Target node UUID."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
        ),
    ),
    # ── 24. list_node_components ────────────────────────────────────────────
    ToolDef(
        name="list_node_components",
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="list_node_components",
        description=(
            "List all components on a node with their current property "
            "values. Returns component name, displayName and properties array."
        ),
        params=(
            Param("prefab_uuid", "str", required=True, description="Target prefab UUID."),
            *_node_selector_params("Target node UUID."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
        ),
    ),
    # ── 25. set_property ────────────────────────────────────────────────────
    ToolDef(
        name="set_property",
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="set_property",
        description=(
            "Set a property value on a component. The value format depends "
            "on the SceneData type (number, string, bool, array, etc.). "
            "CSV-backed properties are auto-created if missing. "
            "Array properties should use array_op instead."
        ),
        params=(
            Param("prefab_uuid", "str", required=True, description="Target prefab UUID."),
            Param("component_name", "str", required=True, description="Component type name."),
            Param("property_name", "str", required=True, description="Property name to set."),
            Param(
                "value",
                "any",
                required=True,
                description="New value (type depends on SceneData type).",
            ),
            *_node_selector_params("Target node UUID."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
        ),
    ),
    # ── 26. get_component_schema_for_node ───────────────────────────────────
    ToolDef(
        name="get_component_schema_for_node",
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="get_component_schema_for_node",
        description=(
            "Return the merged schema of a component as installed on a "
            "specific node. Combines the registry definition with the "
            "current property values, including sptype, enumDef and customDef."
        ),
        params=(
            Param("prefab_uuid", "str", required=True, description="Target prefab UUID."),
            Param("component_name", "str", required=True, description="Component type name."),
            *_node_selector_params("Target node UUID."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
        ),
    ),
    # ── 27. array_op ────────────────────────────────────────────────────────
    ToolDef(
        name="array_op",
        read_only=False,
        destructive=True,
        idempotent=False,
        open_world=False,
        event="array_op",
        description=(
            "Unified array property operations: add, set_member, remove, "
            "clear and list. The action parameter selects the operation. "
            "For add/set_member/remove, index is required (1-based). "
            "For add, value initializes the new item; for set_member it is "
            "the member value. extraData is passed through to SetItemMemberValue. "
            "customDef metadata is omitted unless include_custom_def=true."
        ),
        params=(
            Param("prefab_uuid", "str", required=True, description="Target prefab UUID."),
            Param("component_name", "str", required=True, description="Component type name."),
            Param("property_name", "str", required=True, description="Array property name."),
            Param(
                "action",
                "str",
                required=True,
                description="Action: add/set_member/remove/clear/list.",
            ),
            *_node_selector_params("Target node UUID."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
            Param("index", "int", default=_UNSET, description="1-based array index."),
            Param(
                "member_name",
                "str",
                default=_UNSET,
                description="Member name for set_member action.",
            ),
            Param(
                "value",
                "any",
                default=_UNSET,
                description="Value for the add (initial item value) or set_member action.",
            ),
            Param(
                "extraData", "any", default=_UNSET, description="Extra data for set_member action."
            ),
            Param(
                "replace_when_index_equal_size",
                "bool",
                default=False,
                description="Replace last item when index equals array size.",
            ),
            Param(
                "include_custom_def",
                "bool",
                default=False,
                description=(
                    "Include the property customDef metadata in the returned array "
                    "snapshot. Off by default because it can be several kilobytes."
                ),
            ),
        ),
    ),
    # ── 28. add_prefab_refer ────────────────────────────────────────────────
    ToolDef(
        name="add_prefab_refer",
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="add_prefab_refer",
        description=(
            "Attach a PrefabRefer on a node, pointing to another prefab's "
            "root. Rejects self-reference and cyclic references. "
            "The target prefab must exist in the lib."
        ),
        params=(
            Param("prefab_uuid", "str", required=True, description="Source prefab UUID."),
            Param("target_prefab_uuid", "str", required=True, description="Target prefab UUID."),
            *_node_selector_params("Node to attach refer on."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
        ),
    ),
    # ── 29. remove_prefab_refer ─────────────────────────────────────────────
    ToolDef(
        name="remove_prefab_refer",
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="remove_prefab_refer",
        description=(
            "Disconnect the PrefabRefer on a node. The node itself remains; "
            "only the reference is removed. Returns the previous target UUID."
        ),
        params=(
            Param("prefab_uuid", "str", required=True, description="Target prefab UUID."),
            *_node_selector_params("Node with the refer."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
        ),
    ),
    # ── 30. get_prefab_refer ────────────────────────────────────────────────
    ToolDef(
        name="get_prefab_refer",
        timeout=10,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="get_prefab_refer",
        description=(
            "Read the PrefabRefer info on a node (if any). Returns "
            "target_prefab_uuid, target_root_index and whether the target "
            "exists in the current lib."
        ),
        params=(
            Param("prefab_uuid", "str", required=True, description="Target prefab UUID."),
            *_node_selector_params("Node to inspect."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
        ),
    ),
    # ── 31. find_prefab_refers ──────────────────────────────────────────────
    ToolDef(
        name="find_prefab_refers",
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="find_prefab_refers",
        description=(
            "Walk a prefab and list every PrefabRefer in it. Marks which "
            "targets are dangling (missing from the lib). Useful for "
            "dependency auditing before deletion."
        ),
        params=(
            Param("prefab_uuid", "str", required=True, description="Prefab UUID to scan."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
        ),
    ),
    # ── 32. create_config_asset ─────────────────────────────────────────────
    ToolDef(
        name="create_config_asset",
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        event="create_config_asset",
        description=(
            "Create a map-owned config asset (skybox, filter or emitter) "
            "without opening the editor. Builds asset data from built-in "
            "templates, merges optional properties, and writes via "
            "ResourceDataMgr:NewAssetFileData()."
        ),
        params=(
            Param(
                "asset_kind",
                "str",
                required=True,
                description="Asset kind: skybox, filter or emitter.",
            ),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("name", "str", default=_UNSET, description="Asset name."),
            Param(
                "folderIdx",
                "int",
                default=_UNSET,
                description="Folder index (150 for skybox/filter, 109 for emitter).",
            ),
            Param(
                "template_index", "int", default=1, description="Template index for skybox/filter."
            ),
            Param(
                "version",
                "str",
                default=_UNSET,
                description="Version string; defaults to current editor version.",
            ),
            Param(
                "reload", "bool", default=True, description="Reload resource data after creation."
            ),
            Param(
                "include_fileData",
                "bool",
                default=False,
                description="Include raw file data in response.",
            ),
            Param(
                "properties",
                "dict",
                default=_UNSET,
                description="Extra properties to merge into asset data.",
            ),
        ),
    ),
    # ── 33. create_material_asset ───────────────────────────────────────────
    ToolDef(
        name="create_material_asset",
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        event="create_material_asset",
        description=(
            "Create a default material asset via UGCResourceServerV3. "
            "This is asynchronous — the response includes a request_id; "
            "poll wait_saved with that id to check completion."
        ),
        params=(
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("name", "str", default=_UNSET, description="Material name."),
            Param("folderIdx", "int", default=_UNSET, description="Folder index."),
            Param(
                "material_kind",
                "str",
                default=_UNSET,
                description="Material kind (object, block, etc.).",
            ),
        ),
    ),
    # ── 34. create_effect_asset ─────────────────────────────────────────────
    ToolDef(
        name="create_effect_asset",
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        event="create_effect_asset",
        description=(
            "Create a default particle effect asset via UGCResourceServerV3. "
            "This is asynchronous — poll wait_saved with the returned "
            "request_id to check completion."
        ),
        params=(
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("name", "str", default=_UNSET, description="Effect name."),
            Param("folderIdx", "int", default=_UNSET, description="Folder index."),
        ),
    ),
    # ── 35. create_script_component ─────────────────────────────────────────
    ToolDef(
        name="create_script_component",
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        event="create_script_component",
        description=(
            "Create a developer script component resource. By default this "
            "is headless and writes the default script file. Pass "
            "open_editor=true to open VisualCode. component_scope maps to "
            "ObjType (world/entity/player/block/...). Pass code to save "
            "initial source instead of the template."
        ),
        params=(
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("name", "str", default=_UNSET, description="Component name."),
            Param(
                "display_name", "str", default=_UNSET, description="Display name for the component."
            ),
            Param(
                "component_scope",
                "str",
                default=_UNSET,
                description="ObjType scope: world/entity/player/block/...",
            ),
            Param(
                "selectType",
                "list",
                default=_UNSET,
                description="Explicit selectType array (overrides scope).",
            ),
            Param(
                "uiid",
                "str",
                default=_UNSET,
                description="Explicit component id; auto-generated if omitted.",
            ),
            Param("code", "str", default=_UNSET, description="Initial Lua source code."),
            Param(
                "open_editor", "bool", default=False, description="Open VisualCode after creation."
            ),
            Param("run_in_editor", "bool", default=False, description="Set runEnv to RunAndEdit."),
            Param(
                "run_env",
                "str",
                default=_UNSET,
                description="Run environment: RunAndEdit/OnlyEdit/OnlyRun.",
            ),
            Param(
                "objType",
                "int",
                default=_UNSET,
                description="Explicit ObjType number (overrides scope).",
            ),
            Param(
                "attach_to_world",
                "bool",
                default=False,
                description=(
                    "When true and component_scope=world, mount the script on the "
                    "world node and save world rule data (official module)."
                ),
            ),
        ),
    ),
    # ── 36. create_trigger_component ────────────────────────────────────────
    ToolDef(
        name="create_trigger_component",
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        event="create_trigger_component",
        description=(
            "Create a developer trigger component resource. Requires "
            "open_editor=true because trigger resources need a VisualCode "
            "project/content file. component_scope maps to ObjType."
        ),
        params=(
            Param(
                "open_editor",
                "bool",
                required=True,
                description="Must be true for trigger components.",
            ),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("name", "str", default=_UNSET, description="Component name."),
            Param(
                "display_name", "str", default=_UNSET, description="Display name for the component."
            ),
            Param(
                "component_scope",
                "str",
                default=_UNSET,
                description="ObjType scope: world/entity/player/block/...",
            ),
            Param(
                "selectType",
                "list",
                default=_UNSET,
                description="Explicit selectType array (overrides scope).",
            ),
            Param(
                "uiid",
                "str",
                default=_UNSET,
                description="Explicit component id; auto-generated if omitted.",
            ),
            Param(
                "objType",
                "int",
                default=_UNSET,
                description="Explicit ObjType number (overrides scope).",
            ),
        ),
    ),
    # ── 37. create_ui_project ───────────────────────────────────────────────
    ToolDef(
        name="create_ui_project",
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        event="create_ui_project",
        description=(
            "Create a map UI project through the official "
            "EditorProjectAssetTools implementation. By default the project is "
            "created headlessly; pass open_editor=true to show the UI editor. "
            "The project is saved and optionally closed after creation. Use "
            "open_editor=true (with keep_open=true) before ui_node writes; "
            "headless keep_open is rejected because node edits can wedge the client, "
            "and use a non-empty template (e.g. dialog_panel) when adding nodes."
        ),
        params=(
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("name", "str", default=_UNSET, description="Project name."),
            Param(
                "open_editor", "bool", default=False, description="Open UI editor after creation."
            ),
            Param("folderIdx", "int", default=150, description="Folder index."),
            Param(
                "register_resource", "bool", default=False, description="Register as map resource."
            ),
            Param(
                "auto_add_trigger", "bool", default=True, description="Auto-add trigger component."
            ),
            Param(
                "close_after_create",
                "bool",
                default=False,
                description="Close editor after creation.",
            ),
            Param("bind_to_scene", "bool", default=True, description="Bind UI to current scene."),
            Param(
                "keep_open",
                "bool",
                default=False,
                description=(
                    "Requires open_editor=true: keep the project open so "
                    "ui_node action=add and ui_set can edit it. Headless "
                    "keep_open is rejected because it wedges the client on edits."
                ),
            ),
            Param(
                "template",
                "str",
                default=_UNSET,
                description=(
                    "Built-in layout template (shop_panel, hud_status_panel, "
                    "evaluation_panel, ...). Uses the official template builder."
                ),
            ),
        ),
    ),
    # ── 38. open_ui_project ─────────────────────────────────────────────────
    ToolDef(
        name="open_ui_project",
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="open_ui_project",
        description=(
            "Open an existing map UI project into the resident editor model so "
            "add_ui_node / set_ui_* can edit it after ui_project close. Pass "
            "open_editor=true to show the UI editor window."
        ),
        params=(
            Param("uiid", "str", required=True, description="UI project id."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("open_editor", "bool", default=False, description="Show the UI editor window."),
            Param("name", "str", default=_UNSET, description="Optional display name."),
        ),
    ),
    # ── 38b. list_ui_projects ───────────────────────────────────────────────
    ToolDef(
        name="list_ui_projects",
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="list_ui_projects",
        description=(
            "List UI projects known to UIEditorModelManager across map/mod/editor/"
            "template/total libraries, including name, node count and whether the "
            "project is currently open in the UI editor."
        ),
        params=(
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param(
                "include_templates",
                "bool",
                default=False,
                description="Include template/official library entries in the list.",
            ),
        ),
    ),
    # ── 39. create_ai_tree ──────────────────────────────────────────────────
    ToolDef(
        name="create_ai_tree",
        timeout=60,
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        event="create_ai_tree",
        description=(
            "Create an AI behavior tree project. Defaults to headless "
            "creation and save; pass open_editor=true to enter the AI "
            "editor. The tree is created in the map's CustomAI lib directory."
        ),
        params=(
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("name", "str", default=_UNSET, description="AI tree name."),
            Param("libdir", "str", default=_UNSET, description="Explicit AI lib directory."),
            Param(
                "open_editor", "bool", default=False, description="Open AI editor after creation."
            ),
            Param("fromId", "int", default=1, description="From id for AI editor."),
        ),
    ),
    # ── 40. list_resources ──────────────────────────────────────────────────
    ToolDef(
        name="list_resources",
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="list_resources",
        description=(
            "List ResourceDataMgr and current-map resources with optional "
            "filters. Combines results from both data sources and deduplicates. "
            "Returns resource metadata (uuid, name, assetType, folderIdx). "
            "Pass uuid to get the folded get_resource_info contract: a single "
            "resource with found/source/resource (and fileData when "
            "include_fileData=true)."
        ),
        params=(
            Param(
                "uuid",
                "str",
                default=_UNSET,
                description="Return one resource by UUID instead of a list (get_resource_info).",
            ),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param(
                "asset_kind",
                "str",
                default=_UNSET,
                description="Asset kind filter (prefab/skybox/filter/...).",
            ),
            Param("assetType", "int", default=_UNSET, description="Numeric asset type filter."),
            Param("firstClassify", "int", default=_UNSET, description="First classify filter."),
            Param("folderIdx", "int", default=_UNSET, description="Folder index filter."),
            Param("owner_only", "bool", default=False, description="Only show owned resources."),
            Param("name", "str", default=_UNSET, description="Exact name match."),
            Param("name_prefix", "str", default=_UNSET, description="Name prefix filter."),
            Param("name_contains", "str", default=_UNSET, description="Name substring filter."),
            Param("dedupe", "bool", default=True, description="Remove duplicate UUIDs."),
            Param(
                "include_fileData",
                "bool",
                default=False,
                description="Include raw fileData in the single-resource response.",
            ),
            Param("limit", "int", default=100, description="Max results per page (1-500)."),
            Param(
                "offset",
                "int",
                default=0,
                description="Matches to skip before the page; use it to page past limit.",
            ),
        ),
    ),
    # ── 41. wait_saved ──────────────────────────────────────────────────────
    ToolDef(
        name="wait_saved",
        timeout=60,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="wait_saved",
        description=(
            "Poll resource creation/save status. For async "
            "create_material_asset/create_effect_asset, pass request_id. "
            "Can also filter by uuid, name, name_prefix or asset_kind."
        ),
        params=(
            Param("request_id", "str", default=_UNSET, description="Async creation request id."),
            Param("uuid", "str", default=_UNSET, description="Resource UUID to check."),
            Param("name", "str", default=_UNSET, description="Resource name filter."),
            Param("name_prefix", "str", default=_UNSET, description="Name prefix filter."),
            Param("asset_kind", "str", default=_UNSET, description="Asset kind filter."),
            Param("limit", "int", default=20, description="Max results."),
            Param("dedupe", "bool", default=True, description="Remove duplicate UUIDs."),
        ),
    ),
    # ── 42. delete_resource ─────────────────────────────────────────────────
    ToolDef(
        name="delete_resource",
        read_only=False,
        destructive=True,
        idempotent=True,
        open_world=False,
        event="delete_resource",
        description=(
            "Delete a non-prefab map resource asset. **Destructive** — "
            "requires confirm=true. Prefab resources should use delete_prefab "
            "instead unless allow_prefab=true. Optionally enforce a "
            "safe_name_prefix guard."
        ),
        params=(
            Param("uuid", "str", required=True, description="Resource UUID to delete."),
            Param("confirm", "bool", required=True, description="Must be true to proceed."),
            Param(
                "allow_prefab",
                "bool",
                default=False,
                description="Allow deleting PREFAB resources.",
            ),
            Param(
                "safe_name_prefix",
                "str",
                default=_UNSET,
                description="Only delete if name starts with this prefix.",
            ),
            Param(
                "asset_kind",
                "str",
                default=_UNSET,
                description=(
                    "Optional project-asset class "
                    "(resource/ai_tree/ui_project/ui_template/table_var); "
                    "delete_asset injects this from its kind selector."
                ),
            ),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param(
                "libdir",
                "str",
                default=_UNSET,
                description="Explicit AI project lib dir when deleting an AI tree.",
            ),
        ),
    ),
    # ── 43. list_presets ────────────────────────────────────────────────────
    ToolDef(
        name="list_presets",
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="list_presets",
        description=(
            "List high-level MCP prefab presets that can create configured "
            "prefabs from a preset_id. Each preset defines a create step, "
            "component defaults and acceptance criteria."
        ),
        params=(
            Param("category", "str", default=_UNSET, description="Filter by category."),
            Param(
                "include_unverified",
                "bool",
                default=False,
                description="Include unverified presets.",
            ),
            Param("include_steps", "bool", default=False, description="Include step details."),
        ),
    ),
    # ── 44. get_preset ──────────────────────────────────────────────────────
    ToolDef(
        name="get_preset",
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="get_preset",
        description=(
            "Return one preset definition by preset_id, including create "
            "step, component defaults, arrays and acceptance hints. "
            "Use include_defaults/include_acceptance to control output."
        ),
        params=(
            Param("preset_id", "str", required=True, description="Preset id to retrieve."),
            Param(
                "include_defaults",
                "bool",
                default=True,
                description="Include default component/property values.",
            ),
            Param(
                "include_acceptance",
                "bool",
                default=True,
                description="Include acceptance criteria.",
            ),
        ),
    ),
    # ── 45. create_from_preset ──────────────────────────────────────────────
    ToolDef(
        name="create_from_preset",
        timeout=60,
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        event="create_from_preset",
        description=(
            "Create, configure, validate and optionally save a prefab from "
            "a high-level preset_id. Supports property overrides and "
            "create_args for the initial creation step."
        ),
        params=(
            Param("preset_id", "str", required=True, description="Preset id to create from."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
            Param("name", "str", default=_UNSET, description="Prefab name override."),
            Param("save", "bool", default=True, description="Save after creation."),
            Param("validate", "bool", default=True, description="Run validation."),
            Param("accept", "bool", default=False, description="Run acceptance checks."),
            Param(
                "save_on_validation_error",
                "bool",
                default=False,
                description="Save even if validation fails.",
            ),
            Param("wait_saved", "bool", default=False, description="Wait for save completion."),
            Param(
                "wait_timeout",
                "int",
                default=10,
                description="Bounded seconds for wait_saved polling (default 10).",
            ),
            Param("overrides", "dict", default=_UNSET, description="Property/component overrides."),
            Param(
                "create_args", "dict", default=_UNSET, description="Arguments for the create step."
            ),
        ),
    ),
    # ── 46. create_preset_batch ─────────────────────────────────────────────
    ToolDef(
        name="create_preset_batch",
        timeout=120,
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        event="create_preset_batch",
        description=(
            "Create up to max_items preset resources in sequence. "
            "Each item in the items array has its own preset_id and "
            "optional overrides. continue_on_error controls whether to "
            "proceed after a failure."
        ),
        params=(
            Param(
                "items",
                "list",
                required=True,
                description="Array of {preset_id, ...overrides} items.",
            ),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
            Param("save", "bool", default=True, description="Save after each creation."),
            Param("validate", "bool", default=True, description="Run validation."),
            Param("accept", "bool", default=False, description="Run acceptance checks."),
            Param(
                "continue_on_error", "bool", default=True, description="Continue after a failure."
            ),
            Param("wait_saved", "bool", default=False, description="Wait for save completion."),
            Param(
                "wait_timeout",
                "int",
                default=10,
                description="Bounded seconds for wait_saved polling (default 10).",
            ),
            Param("max_items", "int", default=10, description="Max items to process."),
            Param(
                "name_prefix",
                "str",
                default=_UNSET,
                description=(
                    "Default name prefix for items without a name: "
                    "prefix + '_' + sanitized preset_id."
                ),
            ),
            Param(
                "allow_open_editor",
                "bool",
                default=False,
                description=(
                    "Let a preset step open its editor when it needs one; "
                    "forwarded as create_args.open_editor."
                ),
            ),
        ),
    ),
    # ── 47. validate_prefab ─────────────────────────────────────────────────
    ToolDef(
        name="validate_prefab",
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="validate_prefab",
        description=(
            "Statically validate a prefab: duplicate UUIDs, unknown "
            "components, dangling refers, cyclic refers and illegal "
            "SceneData types. Returns a validation report."
        ),
        params=(
            Param("prefab_uuid", "str", required=True, description="Prefab UUID to validate."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
        ),
    ),
    # ── 48. accept_prefab ───────────────────────────────────────────────────
    ToolDef(
        name="accept_prefab",
        timeout=120,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="accept_prefab",
        description=(
            "Run read-only acceptance checks for one prefab: validate, "
            "save visibility, dependencies, refers and components. "
            "Identify by uuid, name or preset_id."
        ),
        params=(
            Param("uuid", "str", default=_UNSET, description="Prefab UUID."),
            Param("name", "str", default=_UNSET, description="Prefab name."),
            Param("preset_id", "str", default=_UNSET, description="Preset id to match."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
            Param(
                "include_components",
                "bool",
                default=False,
                description="Include per-component checks.",
            ),
            Param(
                "expected", "dict", default=_UNSET, description="Expected values to check against."
            ),
        ),
    ),
    # ── 49. accept_resources_by_prefix ──────────────────────────────────────
    ToolDef(
        name="accept_resources_by_prefix",
        timeout=120,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="accept_resources_by_prefix",
        description=(
            "List resources by name_prefix and run batch acceptance. "
            "Prefabs receive prefab checks; other resources receive "
            "resource checks. Returns per-item acceptance results."
        ),
        params=(
            Param(
                "name_prefix", "str", required=True, description="Name prefix to filter resources."
            ),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
            Param("asset_kind", "str", default=_UNSET, description="Asset kind filter."),
            Param("include_prefabs", "bool", default=True, description="Include prefab resources."),
            Param(
                "include_non_prefabs",
                "bool",
                default=True,
                description="Include non-prefab resources.",
            ),
            Param("dedupe", "bool", default=True, description="Remove duplicate UUIDs."),
            Param(
                "strict",
                "bool",
                default=False,
                description="Treat items that need manual checks as failures.",
            ),
            Param("limit", "int", default=100, description="Max resources to process."),
        ),
    ),
    # ── 50. run_acceptance_batch ────────────────────────────────────────────
    ToolDef(
        name="run_acceptance_batch",
        timeout=120,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="run_acceptance_batch",
        description=(
            "Run acceptance for an explicit list of prefab/resource items. "
            "Each item is identified by uuid. Returns per-item acceptance "
            "results with optional details."
        ),
        params=(
            Param("items", "list", required=True, description="Array of {uuid, ...} items."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
            Param("include_details", "bool", default=True, description="Include per-item details."),
            Param(
                "strict",
                "bool",
                default=False,
                description="Treat items that need manual checks as failures.",
            ),
        ),
    ),
    # ── 51. list_blueprints ─────────────────────────────────────────────────
    ToolDef(
        name="list_blueprints",
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="list_blueprints",
        description=(
            "List UGC blueprints by type, key, name or prefix. "
            "This is read-only. Returns blueprint metadata including "
            "key, name, type and modPath."
        ),
        params=(
            Param("blueprint_type", "str", default=_UNSET, description="Blueprint type filter."),
            Param(
                "type",
                "str",
                default=_UNSET,
                description="Alias of blueprint_type (custom/official/res/varlib or id).",
            ),
            Param("key", "str", default=_UNSET, description="Exact key match."),
            Param("name", "str", default=_UNSET, description="Exact name match."),
            Param("key_prefix", "str", default=_UNSET, description="Key prefix filter."),
            Param("name_prefix", "str", default=_UNSET, description="Name prefix filter."),
            Param("key_contains", "str", default=_UNSET, description="Key substring filter."),
            Param("name_contains", "str", default=_UNSET, description="Name substring filter."),
            Param("limit", "int", default=100, description="Max results."),
            Param(
                "offset", "int", default=0, description="Zero-based offset into the filtered list."
            ),
        ),
    ),
    # ── 52. place_blueprint ─────────────────────────────────────────────────
    ToolDef(
        name="place_blueprint",
        read_only=False,
        destructive=True,
        idempotent=False,
        open_world=False,
        event="place_blueprint",
        description=(
            "Place a loaded UGC blueprint by key or name at explicit "
            "block coordinates or in front of the player. Supports "
            "rotation and mirroring."
        ),
        params=(
            Param("key", "str", default=_UNSET, description="Blueprint key."),
            Param("name", "str", default=_UNSET, description="Blueprint name."),
            Param("name_contains", "str", default=_UNSET, description="Name substring match."),
            Param("blueprint_type", "str", default=_UNSET, description="Blueprint type filter."),
            Param(
                "type",
                "str",
                default=_UNSET,
                description="Alias of blueprint_type (custom/official/res/varlib or id).",
            ),
            Param("modPath", "str", default=_UNSET, description="Mod path for blueprint."),
            Param("x", "int", default=_UNSET, description="X coordinate."),
            Param("y", "int", default=_UNSET, description="Y coordinate."),
            Param("z", "int", default=_UNSET, description="Z coordinate."),
            Param(
                "position",
                "dict",
                default=_UNSET,
                description="Position dict {x, y, z} (alternative to x/y/z).",
            ),
            Param("distance", "int", default=_UNSET, description="Distance from player."),
            Param("rotate", "int", default=_UNSET, description="Rotation steps."),
            Param("rotateAngle", "int", default=_UNSET, description="Rotation angle in degrees."),
            Param("mirrorX", "bool", default=False, description="Mirror along X axis."),
            Param(
                "replaceAll", "bool", default=False, description="Replace all blocks in the region."
            ),
        ),
    ),
    # ── 53. read_debug_log ──────────────────────────────────────────────────
    ToolDef(
        name="read_debug_log",
        read_only=False,
        destructive=True,
        idempotent=False,
        open_world=False,
        event="read_debug_log",
        description=(
            "Read debug logs from the UGC VisualCode/Trigger debug system. "
            "Returns structured log entries with event traces, action "
            "results and error info. Debug logging must be enabled in the "
            "game first from the in-game DebugLog panel."
        ),
        params=(
            Param("level", "int", default=_UNSET, description="Log level filter."),
            Param("limit", "int", default=50, description="Max log entries to return."),
            Param("script_type", "str", default=_UNSET, description="Script type filter."),
            Param("clear", "bool", default=False, description="Clear logs after reading."),
            Param("grep", "str", default=_UNSET, description="Grep filter for log messages."),
            Param(
                "include_cache_keys",
                "bool",
                default=False,
                description="Include the raw debug-cache key inventory for diagnostics.",
            ),
        ),
    ),
    # ── fgui_* — live FairyGUI control (ported from the ui-agent plugin) ────
    ToolDef(
        name="fgui_session",
        timeout=10,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="fgui_session",
        description="Report what the FGUI runtime can do on this client: whether the UI tree is live and which capture/wait paths exist (caps). Read-only; actions write directly without a control/observe gate.",
        params=(),
    ),
    ToolDef(
        name="fgui_snapshot",
        timeout=10,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="fgui_snapshot",
        description="Snapshot the live FairyGUI tree with ref/path/name/cls/text/rect per node plus an epoch; mode=diff returns only what changed.",
        params=(
            Param(
                "ref", "dict", default=_UNSET, description="Node selector used as the subtree root."
            ),
            Param("max_depth", "int", default=_UNSET, description="Depth limit, default 6."),
            Param("max_nodes", "int", default=_UNSET, description="Node budget, default 250."),
            Param(
                "filter",
                "str",
                default=_UNSET,
                description="interactive restricts to touchable/text nodes.",
            ),
            Param(
                "mode",
                "str",
                default=_UNSET,
                description="diff compares against the previous snapshot.",
            ),
            Param(
                "root",
                "str",
                default=_UNSET,
                description="all walks every FGUI root and prefixes paths with the root name.",
            ),
        ),
    ),
    ToolDef(
        name="fgui_find",
        timeout=10,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="fgui_find",
        description="Find live UI nodes by name/id/text/cls substring; returns refs usable by fgui_act and fgui_shot, plus click_ref/click_path/click_target for the nearest clickable ancestor.",
        params=(
            Param("name", "str", default=_UNSET, description="Name substring."),
            Param("id", "str", default=_UNSET, description="id substring."),
            Param("text", "str", default=_UNSET, description="Text substring."),
            Param("cls", "str", default=_UNSET, description="Class substring, e.g. GButton."),
            Param(
                "ref",
                "dict",
                default=_UNSET,
                description="Node selector to search inside instead of the whole root.",
            ),
            Param("limit", "int", default=_UNSET, description="Maximum matches, default 200."),
            Param("depth", "int", default=_UNSET, description="Search depth limit, default 16."),
            Param(
                "max_nodes",
                "int",
                default=_UNSET,
                description="Visited-node budget, default max(20000, limit*100).",
            ),
        ),
    ),
    ToolDef(
        name="fgui_hit",
        timeout=10,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="fgui_hit",
        description="Hit-test a screen point across every FGUI root and return the topmost visible interactive node a real touch would land on (plus click_target).",
        params=(
            Param("x", "int", required=True, description="Screen x."),
            Param("y", "int", required=True, description="Screen y."),
        ),
    ),
    ToolDef(
        name="fgui_act",
        timeout=30,
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        event="fgui_act",
        description="Act on a node: op=click|set|focus|scroll|back|invoke|emit (default click). set focuses the node, writes the text and fires the change event; invoke calls a method on the node; emit dispatches a UIEventType_* event. Guarded words (购买/充值/支付/删除/发布/退出/分享/解散/举报/清空) need confirm=true, and dangerous invoke methods also require confirm=true. op=set only writes the widget's own text: scene-editor numeric fields (*_input_txt) do not commit from setText; drive their keypad (click *_input_mask, digits, then numberInputMask) or the +/- step buttons (width_add_btn etc).",
        params=(
            Param(
                "target",
                "dict",
                default=_UNSET,
                description="Node selector: the {ref, path} object from snapshot/find; a fresh ref alone also resolves.",
            ),
            Param(
                "op",
                "str",
                default=_UNSET,
                description="click|set|focus|scroll|back|invoke|emit; default click. (action is the facade selector.)",
            ),
            Param(
                "text",
                "str",
                default=_UNSET,
                description="Value for op=set, or ASCII characters to tap as keys for action=key.",
            ),
            Param("confirm", "bool", default=_UNSET, description="Required for guarded actions."),
            Param(
                "notify",
                "bool",
                default=_UNSET,
                description="op=set only: also fire the UIEventType_TextChange and LostFocus callbacks registered through MiniUIEventDispatcher.",
            ),
            Param(
                "blur",
                "bool",
                default=_UNSET,
                description="op=set: also focus the widget, then blur it settle_ms later (through the game's scheduler, after this call returns). Rarely needed: notify already dispatches TextChange and LostFocus. Use it only when the widget's behaviour depends on real focus (engine input buffer, soft keyboard, IME).",
            ),
            Param(
                "settle_ms",
                "int",
                default=_UNSET,
                description="op=set + blur: how long to hold focus before blurring; default 200. The engine drops an immediate focus-out.",
            ),
            Param(
                "method",
                "str",
                default=_UNSET,
                description="op=invoke: method name to call on the target node; op=set sends the value through it as the first argument.",
            ),
            Param(
                "event",
                "str",
                default=_UNSET,
                description="op=emit: event type, either a UIEventType_* name (Click, LostFocus, TextChange) or its numeric id.",
            ),
            Param(
                "data",
                "any",
                default=_UNSET,
                description="op=emit: optional second dispatchEvent argument (fgui data, usually a cc.Ref).",
            ),
            Param("x", "int", default=_UNSET, description="Screen x for a raw click."),
            Param("y", "int", default=_UNSET, description="Screen y for a raw click."),
            Param(
                "times",
                "int",
                default=1,
                description=(
                    "op=back: how many Escape steps to apply (1-5); use 2 to close a "
                    "dialog plus an orphan full-screen mask."
                ),
            ),
        ),
    ),
    ToolDef(
        name="fgui_wait",
        timeout=60,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="fgui_wait",
        description="Wait for a node condition (exists|visible|gone|text) up to timeout_ms. Pass the fresh {ref, path} object from snapshot/find.",
        params=(
            Param(
                "target",
                "dict",
                default=_UNSET,
                description="Node selector: the {ref, path} object from snapshot/find; a fresh ref alone also resolves.",
            ),
            Param(
                "condition",
                "str",
                default=_UNSET,
                description="exists|visible|gone|text; default exists.",
            ),
            Param("text", "str", default=_UNSET, description="Expected text for condition=text."),
            Param("timeout_ms", "int", default=_UNSET, description="Deadline, default 2000."),
        ),
    ),
    ToolDef(
        name="fgui_shot",
        timeout=60,
        read_only=True,
        destructive=False,
        idempotent=False,
        open_world=False,
        event="fgui_shot",
        description="Capture a PNG. scope=ui is the composited frame (what the player sees), scope=screen drops the UI only when hide_ui=true, scope=node rasterises one node. overlay=true draws numbered boxes on the FGUI layer before capturing. inline defaults to true: the Lua client waits for the async writer and returns the PNG bytes in the same response, which the host wraps as an MCP image block (the text envelope reports pending=false, bytes and sha256); pass inline=false for the path-only two-phase envelope.",
        params=(
            Param("scope", "str", default=_UNSET, description="ui|screen|node; default ui."),
            Param("target", "dict", default=_UNSET, description="Node selector for scope=node."),
            Param(
                "overlay",
                "bool",
                default=_UNSET,
                description="Draw numbered node boxes before capturing.",
            ),
            Param(
                "hide_ui",
                "bool",
                default=_UNSET,
                description="scope=screen only: true captures the world frame without FGUI.",
            ),
            Param(
                "inline",
                "bool",
                default=True,
                description="Embed the PNG as an MCP image block (default true; the PNG is returned from the Lua client in the response, the host does not read capture files).",
            ),
            Param(
                "width",
                "int",
                default=_UNSET,
                description="Capture width, defaults to the root size.",
            ),
            Param(
                "height",
                "int",
                default=_UNSET,
                description="Capture height, defaults to the root size.",
            ),
        ),
    ),
    ToolDef(
        name="fgui_events",
        timeout=10,
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        event="fgui_events",
        description="Read, clear or subscribe to the UI event ring buffer (clicks observed on the FGUI layer). Each event has a monotonic seq; poll accepts since/limit to return only events after a seq.",
        params=(
            Param(
                "op",
                "str",
                default=_UNSET,
                description="poll (default)|clear|subscribe|unsubscribe. (action is the facade selector.)",
            ),
            Param(
                "since",
                "int",
                default=_UNSET,
                description=(
                    "poll: only return events with seq >= since (inclusive) and drop older "
                    "ones; pass an event's seq or next_seq to continue."
                ),
            ),
            Param(
                "limit",
                "int",
                default=_UNSET,
                description="poll: maximum events to return (1-64, default 64).",
            ),
        ),
    ),
    ToolDef(
        name="fgui_screen",
        timeout=10,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="fgui_screen",
        description="List the FGUI strata/screen roots with refs, rects and child counts, or open/close/show/hide a miniui screen by name (op=open needs pkgpath and classlua).",
        params=(
            Param(
                "op",
                "str",
                default=_UNSET,
                description="list (default)|open|close|show|hide. (action is the facade selector.)",
            ),
            Param(
                "name", "str", default=_UNSET, description="UI name for op=open|close|show|hide."
            ),
            Param("pkgpath", "str", default=_UNSET, description="Package path for op=open."),
            Param("classlua", "str", default=_UNSET, description="Class lua for op=open."),
            Param("param", "dict", default=_UNSET, description="Open parameters for op=open."),
        ),
    ),
    ToolDef(
        name="fgui_probe",
        timeout=10,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="fgui_probe",
        description="Probe one node condition without waiting (exists|visible|gone|text); used as a health check.",
        params=(
            Param(
                "target",
                "dict",
                default=_UNSET,
                description="Node selector: the {ref, path} object from snapshot/find; a fresh ref alone also resolves.",
            ),
            Param("condition", "str", default=_UNSET, description="exists|visible|gone|text."),
            Param("text", "str", default=_UNSET, description="Expected text for condition=text."),
        ),
    ),
    ToolDef(
        name="import_prefab_tree",
        timeout=60,
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        event="import_prefab_tree",
        description=(
            "Create a new prefab from a NormalSerialize tree table (the same shape "
            "get_prefab_tree returns under result.tree) and save it. Node uuid fields "
            "are stripped so the imported prefab gets fresh identifiers."
        ),
        params=(
            Param(
                "tree", "dict", required=True, description="Serialized prefab desc including root."
            ),
            Param(
                "name",
                "str",
                default=_UNSET,
                description="Optional display name for the new prefab.",
            ),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit lib directory."),
        ),
    ),
    ToolDef(
        name="export_ai_tree_table",
        timeout=30,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="export_ai_tree_table",
        description=(
            "Return the raw serialized AI project table (AIProject:ToTable) for an AI tree, "
            "used by asset_io export."
        ),
        params=(
            Param("tree_uuid", "str", required=True, description="AI tree uuid."),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit AI library directory."),
        ),
    ),
    ToolDef(
        name="import_ai_tree_table",
        timeout=60,
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        event="import_ai_tree_table",
        description=(
            "Create a new AI tree project from a raw serialized project table "
            "(the shape export_ai_tree_table returns under table)."
        ),
        params=(
            Param("table", "dict", required=True, description="Serialized AI project table."),
            Param(
                "name", "str", default=_UNSET, description="Optional display name for the new tree."
            ),
            Param("owid", "int", default=_UNSET, description="Owner world id."),
            Param("libdir", "str", default=_UNSET, description="Explicit AI library directory."),
        ),
    ),
    ToolDef(
        name="visualcode_list_projects",
        timeout=30,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="visualcode_list_projects",
        description=(
            "List 3.0 VisualCode trigger component projects known to ComponentsMgr "
            "and the loaded actor cache. 2.0 trigger projects are not included."
        ),
    ),
    ToolDef(
        name="visualcode_get_workspace",
        timeout=30,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="visualcode_get_workspace",
        description=(
            "Read a 3.0 VisualCode workspace: trigger summaries, the nested block "
            "tree, a flat block map, or the generated Component Lua. detail=triggers "
            "is the default. Pass uiid plus actor_type when the editor is closed."
        ),
        params=(
            *_visualcode_context_params(),
            Param(
                "detail",
                "str",
                default="triggers",
                description="triggers|tree|flat|code|all.",
            ),
            Param("max_nodes", "int", default=500, description="Tree node cap (1-2000)."),
            Param("max_blocks", "int", default=1000, description="Flat block cap (1-5000)."),
        ),
    ),
    ToolDef(
        name="visualcode_list_blocks",
        timeout=30,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="visualcode_list_blocks",
        description=(
            "Browse the 3.0 CmpCodeBlockConfig catalog with branch (event/condition/"
            "action), id, palette text, category and parameter schema. Pick def_id "
            "for visualcode action=add."
        ),
        params=(
            Param("branch", "str", default=_UNSET, description="event|condition|action|all."),
            Param(
                "query", "str", default=_UNSET, description="Substring over id/type/name/palette."
            ),
            Param("limit", "int", default=50, description="Page size 1-200 (default 50)."),
            Param("offset", "int", default=0, description="Page offset (default 0)."),
        ),
    ),
    ToolDef(
        name="visualcode_describe",
        timeout=30,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="visualcode_describe",
        description=(
            "Describe one 3.0 VisualCode metadata object: kind=block|event|enum|param. "
            "Use it to inspect event ids, enum ids, parameter defaults and block schema."
        ),
        params=(
            Param("kind", "str", default="block", description="block|event|enum|param."),
            Param("id", "int", default=_UNSET, description="Generic object id."),
            Param("def_id", "int", default=_UNSET, description="Block definition id."),
            Param("event_id", "int", default=_UNSET, description="3.0 VCFactorToEvent id."),
            Param("enum_id", "int", default=_UNSET, description="3.0 enum id."),
            Param("param_id", "int", default=_UNSET, description="CodeBlockParam id."),
            Param("valuetype", "int", default=_UNSET, description="ParamType for kind=param."),
            Param(
                "value", "any", default=_UNSET, description="Value for kind=param display lookup."
            ),
            Param("query", "str", default=_UNSET, description="Substring search for kind=block."),
        ),
    ),
    ToolDef(
        name="visualcode_create_trigger",
        timeout=60,
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        event="visualcode_create_trigger",
        description=(
            "Create an empty 3.0 trigger (event/condition/action container) on a "
            "component VisualCode canvas. Edits stay in memory until visualcode action=save."
        ),
        params=(
            *_visualcode_context_params(),
            Param(
                "name", "str", default=_UNSET, description="Trigger name; auto-numbered if omitted."
            ),
            Param("x", "int", default=_UNSET, description="Canvas x position."),
            Param("y", "int", default=_UNSET, description="Canvas y position."),
            Param("save", "bool", default=False, description="Persist after creating."),
        ),
    ),
    ToolDef(
        name="visualcode_add_block",
        timeout=60,
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        event="visualcode_add_block",
        description=(
            "Add one event, condition or action block to a 3.0 trigger: preprocesses "
            "the CmpCodeBlockConfig definition, creates the block, plugs it into the "
            "branch and applies message-1 params. A failed param write rolls back the "
            "block and unplugs it."
        ),
        params=(
            Param("trigger_id", "str", required=True, description="Trigger block id."),
            Param("branch", "str", required=True, description="event|condition|action."),
            *_visualcode_context_params(),
            Param("def_id", "int", default=_UNSET, description="3.0 block definition id."),
            Param("block_type", "str", default=_UNSET, description="Block definition type string."),
            Param("message", "str", default=_UNSET, description="Palette text substring."),
            Param(
                "params",
                "list",
                default=_UNSET,
                description=(
                    "Args in order; each item may be a value or "
                    "{index, message, value, enumid, valuetype}."
                ),
            ),
            Param("index", "int", default=_UNSET, description="Insert position in the branch."),
            Param("enabled", "bool", default=True, description="Branch switch for this block."),
            Param("save", "bool", default=False, description="Persist after adding."),
        ),
    ),
    ToolDef(
        name="visualcode_set_block_param",
        timeout=60,
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        event="visualcode_set_block_param",
        description=(
            "Change one 3.0 block: rename a trigger, toggle it, move it, or write "
            "multiple arg values. Option args require a numeric enum value so the "
            "editor stores both the display text and enum id."
        ),
        params=(
            Param("block_id", "str", required=True, description="Trigger or child block id."),
            *_visualcode_context_params(),
            Param("name", "str", default=_UNSET, description="Rename a trigger block."),
            Param("enabled", "bool", default=_UNSET, description="Toggle the block/branch switch."),
            Param("x", "int", default=_UNSET, description="Canvas x position."),
            Param("y", "int", default=_UNSET, description="Canvas y position."),
            Param(
                "params",
                "list",
                default=_UNSET,
                description=("Arg writes: [{index, message, value, enumid, valuetype}, ...]."),
            ),
            Param(
                "arg_index", "int", default=_UNSET, description="Single arg index (legacy form)."
            ),
            Param(
                "message_index", "int", default=1, description="Single message index (legacy form)."
            ),
            Param("value", "any", default=_UNSET, description="Single arg value (legacy form)."),
            Param("enumid", "int", default=_UNSET, description="Single option enum id."),
            Param("valuetype", "int", default=_UNSET, description="ParamType for the single arg."),
            Param("save", "bool", default=False, description="Persist after the change."),
        ),
    ),
    ToolDef(
        name="visualcode_remove_block",
        timeout=60,
        read_only=False,
        destructive=True,
        idempotent=True,
        open_world=False,
        event="visualcode_remove_block",
        description=(
            "Delete a 3.0 block by id. A trigger deletes its branches; a plugged child "
            "is unplugged from its trigger before deletion so no (none) ghost remains. "
            "Requires confirm=true."
        ),
        params=(
            Param("block_id", "str", required=True, description="Trigger or child block id."),
            *_visualcode_context_params(),
            Param("confirm", "bool", default=False, description="Must be true to delete."),
            Param("save", "bool", default=False, description="Persist after deleting."),
        ),
    ),
    ToolDef(
        name="visualcode_generate_code",
        timeout=60,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="visualcode_generate_code",
        description=(
            "Preview the 3.0 Component Lua for the current workspace without saving. "
            "Use it before visualcode action=save to catch malformed arguments."
        ),
        params=(*_visualcode_context_params(),),
    ),
    ToolDef(
        name="visualcode_save_workspace",
        timeout=60,
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="visualcode_save_workspace",
        description=(
            "Save the 3.0 component trigger: actor/function/trigger DBs, workspace.db "
            "and generated Component Lua through SaveContent + ReLoadMapComponent. "
            "Returns the generated code and a before/after preview."
        ),
        params=(
            *_visualcode_context_params(),
            Param(
                "focus_block_id", "str", default=_UNSET, description="Block to focus after refresh."
            ),
        ),
    ),
    ToolDef(
        name="visualcode_validate",
        timeout=60,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="visualcode_validate",
        description=(
            "Validate a 3.0 VisualCode workspace: dangling referIds, invalid blocks, "
            "empty trigger slots and blocks plugged into the wrong branch."
        ),
        params=(*_visualcode_context_params(),),
    ),
    ToolDef(
        name="visualcode_workspace",
        timeout=60,
        read_only=False,
        destructive=True,
        idempotent=False,
        open_world=False,
        event="visualcode_workspace",
        description=(
            "Manage 3.0 component trigger canvases: op=list|create|copy|rename|delete|"
            "activate|select. delete requires confirm=true."
        ),
        params=(
            *_visualcode_context_params(),
            Param(
                "op",
                "str",
                default="list",
                description="list|create|copy|rename|delete|activate|select.",
            ),
            Param(
                "name", "str", default=_UNSET, description="Workspace name for create/copy/rename."
            ),
            Param("src_id", "str", default=_UNSET, description="Source workspace id for copy."),
            Param("enabled", "bool", default=True, description="Workspace switch for activate."),
            Param("select", "bool", default=True, description="Select the new workspace."),
            Param("confirm", "bool", default=False, description="Required for delete."),
            Param("save", "bool", default=False, description="Persist after the operation."),
        ),
    ),
    ToolDef(
        name="visualcode_comments",
        timeout=60,
        read_only=False,
        destructive=True,
        idempotent=False,
        open_world=False,
        event="visualcode_comments",
        description=(
            "Read or edit 3.0 VisualCode canvas comments: op=list|add|update|delete. "
            "delete requires confirm=true."
        ),
        params=(
            *_visualcode_context_params(),
            Param("op", "str", default="list", description="list|add|update|delete."),
            Param("comment_id", "str", default=_UNSET, description="Comment id."),
            Param("text", "str", default=_UNSET, description="Comment text."),
            Param("x", "int", default=_UNSET, description="Comment x position."),
            Param("y", "int", default=_UNSET, description="Comment y position."),
            Param("width", "int", default=_UNSET, description="Comment width."),
            Param("height", "int", default=_UNSET, description="Comment height."),
            Param("status", "int", default=_UNSET, description="Comment status."),
            Param("confirm", "bool", default=False, description="Required for delete."),
            Param("save", "bool", default=False, description="Persist after the operation."),
        ),
    ),
    ToolDef(
        name="visualcode_symbols",
        timeout=30,
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="visualcode_symbols",
        description=(
            "List the 3.0 component's variables, custom messages and custom functions. "
            "This is a read-only inventory for choosing block params."
        ),
        params=(*_visualcode_context_params(),),
    ),
    ToolDef(
        name="visualcode_open_editor",
        timeout=30,
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="visualcode_open_editor",
        description=(
            "Open a 3.0 trigger component project in the in-game VisualCode editor. "
            "Pass uiid plus actor_type when the editor is closed."
        ),
        params=(
            *_visualcode_context_params(),
            Param("from_id", "int", default=1, description="Editor entry source id."),
        ),
    ),
    # ── world blocks: read side (world_block facade) ────────────────────────
    ToolDef(
        name="get_block",
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="get_block",
        description=(
            "Read one block: id, definition name and description, data, the "
            "solid/liquid/air flags, whether scripts may place it, and the "
            "column top height."
        ),
        params=(
            Param("x", "int", required=True, description="Block X coordinate."),
            Param("y", "int", required=True, description="Block Y coordinate."),
            Param("z", "int", required=True, description="Block Z coordinate."),
        ),
        timeout=10,
    ),
    ToolDef(
        name="read_block_region",
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="read_block_region",
        description=(
            "Read a box of blocks without one call per cell. view=summary|palette "
            "returns per-block-id counts (via the AreaManager counter when that "
            "binding exists, otherwise a sampled scan whose stride is reported); "
            "view=heightmap returns the top height per column; view=grid returns "
            "symbol layers plus a legend. scan_complete/cursor report the part of "
            "the box that was actually read."
        ),
        params=(
            Param("x1", "int", required=True, description="First corner X."),
            Param("y1", "int", required=True, description="First corner Y."),
            Param("z1", "int", required=True, description="First corner Z."),
            Param("x2", "int", required=True, description="Second corner X."),
            Param("y2", "int", required=True, description="Second corner Y."),
            Param("z2", "int", required=True, description="Second corner Z."),
            Param(
                "view",
                "str",
                default="summary",
                description="summary|palette|heightmap|grid.",
            ),
            Param(
                "limit",
                "int",
                default=_UNSET,
                description="Cells read in this call (default 4096, max 262144).",
            ),
            Param(
                "ids",
                "list",
                default=_UNSET,
                description="Only report these block ids.",
            ),
            Param(
                "cursor",
                "int",
                default=_UNSET,
                description="Resume offset returned by the previous call.",
            ),
        ),
        timeout=30,
    ),
    ToolDef(
        name="find_blocks",
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="find_blocks",
        description=(
            "Find positions of the given block ids inside a box. Scans up to "
            "max_scan cells and returns up to limit positions plus the cursor to "
            "resume from."
        ),
        params=(
            Param("x1", "int", required=True, description="First corner X."),
            Param("y1", "int", required=True, description="First corner Y."),
            Param("z1", "int", required=True, description="First corner Z."),
            Param("x2", "int", required=True, description="Second corner X."),
            Param("y2", "int", required=True, description="Second corner Y."),
            Param("z2", "int", required=True, description="Second corner Z."),
            Param("ids", "list", required=True, description="Block ids to look for."),
            Param("limit", "int", default=_UNSET, description="Max positions (default 256)."),
            Param(
                "max_scan",
                "int",
                default=_UNSET,
                description="Cells scanned in this call (default 65536).",
            ),
            Param(
                "cursor",
                "int",
                default=_UNSET,
                description="Resume offset returned by the previous call.",
            ),
        ),
        timeout=30,
    ),
    ToolDef(
        name="list_blocks",
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="list_blocks",
        description=(
            "Search the block catalog: id, name, description, icon key, "
            "script_usable, two_size, multi_grids, size, trigger_type and "
            "item_group. Paged with offset/limit."
        ),
        params=(
            Param(
                "query",
                "str",
                default=_UNSET,
                description="Substring of the name/description, or an exact id.",
            ),
            Param("offset", "int", default=0, description="Paging offset."),
            Param("limit", "int", default=50, description="Page size (max 200)."),
            Param(
                "script_only",
                "bool",
                default=False,
                description="Only blocks scripts may place.",
            ),
        ),
        timeout=30,
    ),
    ToolDef(
        name="get_block_icon",
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        event="get_block_icon",
        description=(
            "Describe a block's appearance and shape: name, description, the UI "
            "icon key, two_size/multi_grids/size/mesh_type. The client exposes "
            "icons as UI keys, not decodable PNG bytes, and the response says so "
            "in image_note."
        ),
        params=(Param("block_id", "any", required=True, description="Block id."),),
        timeout=10,
    ),
    # ── world blocks: write side (world_edit facade) ────────────────────────
    ToolDef(
        name="set_block",
        read_only=False,
        destructive=True,
        idempotent=True,
        open_world=False,
        event="set_block",
        description=(
            "Write one block. path=auto|native|area|service; native (default) "
            "applies on this frame through CurWorld. block_id=0 clears the cell. "
            "Returns the previous block and whether the write verified."
        ),
        params=(
            Param("x", "int", required=True, description="Block X coordinate."),
            Param("y", "int", required=True, description="Block Y coordinate."),
            Param("z", "int", required=True, description="Block Z coordinate."),
            Param(
                "block_id",
                "any",
                required=True,
                description="Block id (integer) or custom block asset id string; 0 clears.",
            ),
            Param("data", "int", default=0, description="Block data/state value."),
            Param(
                "path",
                "str",
                default="auto",
                description="auto|native|area|service (see the facade description).",
            ),
            Param("drop", "bool", default=False, description="Drop the block item when clearing."),
            Param(
                "snapshot",
                "bool",
                default=True,
                description="Record the previous cells so undo can restore them.",
            ),
        ),
        timeout=30,
    ),
    ToolDef(
        name="fill_blocks",
        read_only=False,
        destructive=True,
        idempotent=True,
        open_world=False,
        event="fill_blocks",
        description=(
            "Fill an inclusive box with one block id (0 clears). mode=replace "
            "writes every cell; mode=keep only fills air. Large boxes run as "
            "resumable slices: a response with pending=true carries a job_id that "
            "world_edit(action=status) advances."
        ),
        params=(
            Param("x1", "int", required=True, description="First corner X."),
            Param("y1", "int", required=True, description="First corner Y."),
            Param("z1", "int", required=True, description="First corner Z."),
            Param("x2", "int", required=True, description="Second corner X."),
            Param("y2", "int", required=True, description="Second corner Y."),
            Param("z2", "int", required=True, description="Second corner Z."),
            Param(
                "block_id",
                "any",
                required=True,
                description="Block id (integer) or custom block asset id string; 0 clears.",
            ),
            Param("data", "int", default=0, description="Block data/state value."),
            Param("mode", "str", default="replace", description="replace|keep."),
            Param(
                "path",
                "str",
                default="auto",
                description="auto|native|area|service.",
            ),
            Param("drop", "bool", default=False, description="Drop items when block_id=0."),
            Param(
                "snapshot",
                "bool",
                default=True,
                description="Record previous cells for undo (skipped above the journal cap).",
            ),
            Param(
                "max_cells",
                "int",
                default=_UNSET,
                description="Cells per slice; the first batch size before adaptation.",
            ),
            Param(
                "slice_ms",
                "int",
                default=_UNSET,
                description="Milliseconds this call may spend writing (default 8).",
            ),
            Param(
                "show_progress",
                "bool",
                default=True,
                description="Publish slice progress to the in-game overlay/log.",
            ),
        ),
        timeout=120,
    ),
    ToolDef(
        name="replace_blocks",
        read_only=False,
        destructive=True,
        idempotent=True,
        open_world=False,
        event="replace_blocks",
        description=(
            "Replace blocks matching one or more source ids inside a box with a "
            "single destination id. in_air controls whether air cells count as a "
            "source. Slicing and progress behave like fill_blocks."
        ),
        params=(
            Param("x1", "int", required=True, description="First corner X."),
            Param("y1", "int", required=True, description="First corner Y."),
            Param("z1", "int", required=True, description="First corner Z."),
            Param("x2", "int", required=True, description="Second corner X."),
            Param("y2", "int", required=True, description="Second corner Y."),
            Param("z2", "int", required=True, description="Second corner Z."),
            Param("block_id", "any", required=True, description="Replacement block id."),
            Param("data", "int", default=0, description="Block data/state value."),
            Param("ids", "list", default=_UNSET, description="Source block ids."),
            Param(
                "src_id",
                "any",
                default=_UNSET,
                description="Single source id when ids is omitted.",
            ),
            Param(
                "in_air",
                "bool",
                default=True,
                description="Treat air as a replaceable source.",
            ),
            Param("path", "str", default="auto", description="auto|native|area|service."),
            Param("snapshot", "bool", default=True, description="Record previous cells for undo."),
            Param("max_cells", "int", default=_UNSET, description="Cells per slice."),
            Param(
                "slice_ms", "int", default=_UNSET, description="Milliseconds per call (default 8)."
            ),
            Param("show_progress", "bool", default=True, description="Publish slice progress."),
        ),
        timeout=120,
    ),
    ToolDef(
        name="clear_blocks",
        read_only=False,
        destructive=True,
        idempotent=True,
        open_world=False,
        event="clear_blocks",
        description=(
            "Remove blocks inside a box, optionally limited to the given ids. "
            "drop=true spawns the block items. Same slicing and progress as "
            "fill_blocks."
        ),
        params=(
            Param("x1", "int", required=True, description="First corner X."),
            Param("y1", "int", required=True, description="First corner Y."),
            Param("z1", "int", required=True, description="First corner Z."),
            Param("x2", "int", required=True, description="Second corner X."),
            Param("y2", "int", required=True, description="Second corner Y."),
            Param("z2", "int", required=True, description="Second corner Z."),
            Param("ids", "list", default=_UNSET, description="Only clear these block ids."),
            Param("drop", "bool", default=False, description="Spawn the removed block items."),
            Param(
                "trigger_events",
                "bool",
                default=False,
                description="Fire block trigger events for the area path.",
            ),
            Param("path", "str", default="auto", description="auto|native|area|service."),
            Param("snapshot", "bool", default=True, description="Record previous cells for undo."),
            Param("max_cells", "int", default=_UNSET, description="Cells per slice."),
            Param(
                "slice_ms", "int", default=_UNSET, description="Milliseconds per call (default 8)."
            ),
            Param("show_progress", "bool", default=True, description="Publish slice progress."),
        ),
        timeout=120,
    ),
    ToolDef(
        name="clone_blocks",
        read_only=False,
        destructive=True,
        idempotent=False,
        open_world=False,
        event="clone_blocks",
        description=(
            "Copy a box to a destination origin (dest_x/y/z). clear_source=true "
            "turns the copy into a move. The destination box is snapshotted for "
            "undo before the write."
        ),
        params=(
            Param("x1", "int", required=True, description="First corner X."),
            Param("y1", "int", required=True, description="First corner Y."),
            Param("z1", "int", required=True, description="First corner Z."),
            Param("x2", "int", required=True, description="Second corner X."),
            Param("y2", "int", required=True, description="Second corner Y."),
            Param("z2", "int", required=True, description="Second corner Z."),
            Param("dest_x", "int", required=True, description="Destination origin X."),
            Param("dest_y", "int", required=True, description="Destination origin Y."),
            Param("dest_z", "int", required=True, description="Destination origin Z."),
            Param(
                "clear_source",
                "bool",
                default=False,
                description="Clear the source box afterwards (move).",
            ),
            Param("path", "str", default="auto", description="auto|native|area|service."),
            Param("snapshot", "bool", default=True, description="Record the destination for undo."),
            Param("max_cells", "int", default=_UNSET, description="Cells per slice."),
            Param(
                "slice_ms", "int", default=_UNSET, description="Milliseconds per call (default 8)."
            ),
            Param("show_progress", "bool", default=True, description="Publish slice progress."),
        ),
        timeout=120,
    ),
    ToolDef(
        name="apply_block_ops",
        read_only=False,
        destructive=True,
        idempotent=False,
        open_world=False,
        event="apply_block_ops",
        description=(
            "Apply 1-256 rectangle operations in one call. Each op is "
            "{op: set|fill|replace|clear, ...}: set takes x/y/z, fill/clear take "
            "x1..z2, replace adds ids or src_id. dry_run reports the volume "
            "without writing; the batch is snapshotted for one undo entry."
        ),
        params=(
            Param(
                "ops",
                "list",
                required=True,
                description="Rectangle operations, max 256.",
            ),
            Param("dry_run", "bool", default=False, description="Report without writing."),
            Param("snapshot", "bool", default=True, description="Record previous cells for undo."),
            Param("max_cells", "int", default=_UNSET, description="Cells per slice."),
            Param(
                "slice_ms", "int", default=_UNSET, description="Milliseconds per call (default 8)."
            ),
            Param("show_progress", "bool", default=True, description="Publish slice progress."),
        ),
        timeout=120,
    ),
    ToolDef(
        name="block_edit_status",
        read_only=False,
        destructive=True,
        idempotent=False,
        open_world=False,
        event="block_edit_status",
        description=(
            "Advance or inspect a sliced block edit. Omit job_id to list active "
            "jobs; pass job_id to run the next slice (the batch size adapts to the "
            "measured cost); cancel=true stops it."
        ),
        params=(
            Param("job_id", "str", default=_UNSET, description="Job returned by a pending edit."),
            Param("cancel", "bool", default=False, description="Stop the job."),
            Param("slice_ms", "int", default=_UNSET, description="Milliseconds for this slice."),
        ),
        timeout=120,
    ),
    ToolDef(
        name="undo_block_edits",
        read_only=False,
        destructive=True,
        idempotent=False,
        open_world=False,
        event="undo_block_edits",
        description=(
            "Restore the newest journaled block edits (default 1 step, up to 8) "
            "or list the journal with list=true. Every write snapshots its cells "
            "unless snapshot=false was passed."
        ),
        params=(
            Param("steps", "int", default=1, description="How many edits to restore."),
            Param("list", "bool", default=False, description="Only list the journal."),
        ),
        timeout=120,
    ),
    ToolDef(
        name="list_resource_sources",
        read_only=True,
        idempotent=True,
        event="list_resource_sources",
        description=(
            "List other maps available as import sources (3.0 tool maps, or the "
            "owned map list as fallback) with per-kind resource counts."
        ),
        params=(
            Param(
                "asset_kind",
                "str",
                default="all",
                description="Filter: model|image|audio|spine|material|effect|prefab|all.",
            ),
            Param(
                "name_contains",
                "str",
                default=_UNSET,
                description="Case-insensitive map name filter.",
            ),
            Param("include_counts", "bool", default=True, description="Count resources per kind."),
            Param("limit", "int", default=100, description="Max maps to return (1-500)."),
            Param("offset", "int", default=0, description="Zero-based result offset."),
        ),
        timeout=30,
    ),
    ToolDef(
        name="list_resource_source_items",
        read_only=True,
        idempotent=True,
        event="list_resource_source_items",
        description=(
            "List resources of another map for import. Filters owned, unmodified "
            "resources by default, matching the import-from-map dialog."
        ),
        params=(
            Param("owid", "int", required=True, description="Source map owid."),
            Param(
                "asset_kind",
                "str",
                default="all",
                description="Filter: model|image|audio|spine|prefab|... or all.",
            ),
            Param(
                "name_contains",
                "str",
                default=_UNSET,
                description="Case-insensitive resource name filter.",
            ),
            Param(
                "include_non_owner",
                "bool",
                default=False,
                description="Include non-owned resources.",
            ),
            Param(
                "include_modified",
                "bool",
                default=False,
                description="Include locally modified resources.",
            ),
            Param("limit", "int", default=100, description="Max resources to return (1-500)."),
            Param("offset", "int", default=0, description="Zero-based result offset."),
        ),
        timeout=60,
    ),
    ToolDef(
        name="list_cloud_resources",
        read_only=True,
        idempotent=True,
        event="list_cloud_resources",
        description=(
            "List the account's cloud resources (models, images, audio, materials, "
            "effects, spine, packages). Pulls cloud folder data when not cached."
        ),
        params=(
            Param(
                "asset_kind",
                "str",
                default="all",
                description="Filter: model|image|audio|spine|material|effect|all.",
            ),
            Param(
                "name_contains", "str", default=_UNSET, description="Case-insensitive name filter."
            ),
            Param(
                "refresh",
                "bool",
                default=False,
                description="Re-pull cloud folder data before listing.",
            ),
            Param(
                "wait_seconds", "int", default=15, description="Max seconds to wait for cloud pull."
            ),
            Param("limit", "int", default=100, description="Max resources to return (1-500)."),
            Param("offset", "int", default=0, description="Zero-based result offset."),
        ),
        timeout=60,
    ),
    ToolDef(
        name="import_local_resource",
        read_only=False,
        idempotent=False,
        event="import_local_resource",
        description=(
            "Import staged host files into the current map (image/audio/model). "
            "Normally called through resource action=local with file/files; uploads "
            "each resource to cloud and adds the map resource."
        ),
        params=(
            Param(
                "uploads",
                "list",
                required=True,
                description="Staged upload entries (path/file_name/asset_kind).",
            ),
            Param(
                "folderIdx", "int", default=_UNSET, description="Target map resource folder index."
            ),
            Param("asset_kind", "str", default="auto", description="auto|image|audio|model."),
            Param("name", "str", default=_UNSET, description="Display name (single file)."),
            Param(
                "name_prefix",
                "str",
                default=_UNSET,
                description="Name prefix for multi-file imports.",
            ),
            Param("desc", "str", default="", description="Resource description."),
            Param(
                "texture_type",
                "int",
                default=_UNSET,
                description="1=block texture (128/256), 2=cubemap (1024x512).",
            ),
            Param(
                "model_type",
                "str",
                default=_UNSET,
                description="fbx|obj|glb|bbmodel override for model imports.",
            ),
            Param(
                "wait",
                "bool",
                default=True,
                description="Wait for upload completion before returning.",
            ),
            Param(
                "wait_seconds", "int", default=30, description="Max seconds to wait when wait=true."
            ),
        ),
        timeout=120,
    ),
    ToolDef(
        name="import_resource_from_map",
        read_only=False,
        idempotent=False,
        event="import_resource_from_map",
        description=(
            "Import resources from another map into the current map, expanding "
            "dependencies through ResourceFunction:ImportFromMapV3 (falling back "
            "to UGCMapResourceMgr:ImportFromMap)."
        ),
        params=(
            Param("source_owid", "int", required=True, description="Source map owid."),
            Param(
                "ids",
                "list",
                default=_UNSET,
                description="Resource ids from list_resource_source_items.",
            ),
            Param(
                "asset_kind",
                "str",
                default="all",
                description="Selection kind when ids is omitted.",
            ),
            Param(
                "name_contains",
                "str",
                default=_UNSET,
                description="Selection name filter when ids is omitted.",
            ),
            Param(
                "folderIdx",
                "int",
                default=_UNSET,
                description="Target folder index in the current map.",
            ),
            Param(
                "include_dependencies",
                "bool",
                default=True,
                description="Expand and import dependencies.",
            ),
            Param(
                "limit",
                "int",
                default=100,
                description="Max resources to select without ids (1-500).",
            ),
        ),
        timeout=120,
    ),
    ToolDef(
        name="import_resource_from_cloud",
        read_only=False,
        idempotent=False,
        event="import_resource_from_cloud",
        description=(
            "Import cloud resources into the current map through "
            "ResourceCloudData:ImportResToMap, grouped by resource classify."
        ),
        params=(
            Param(
                "ids",
                "list",
                default=_UNSET,
                description="Cloud resource ids (c_<id> or numeric server id).",
            ),
            Param(
                "asset_kind",
                "str",
                default="all",
                description="Selection kind when ids is omitted.",
            ),
            Param(
                "name_contains",
                "str",
                default=_UNSET,
                description="Selection name filter when ids is omitted.",
            ),
            Param(
                "folderIdx",
                "int",
                default=_UNSET,
                description="Target folder index in the current map.",
            ),
            Param(
                "limit",
                "int",
                default=100,
                description="Max resources to select without ids (1-500).",
            ),
            Param(
                "refresh",
                "bool",
                default=False,
                description="Re-pull cloud folder data before importing.",
            ),
            Param(
                "wait_seconds", "int", default=15, description="Max seconds to wait for cloud pull."
            ),
        ),
        timeout=120,
    ),
    ToolDef(
        name="upload_resource_to_cloud",
        read_only=False,
        destructive=False,
        idempotent=False,
        event="upload_resource_to_cloud",
        description=(
            "Upload current-map resources to cloud resources. Material/effect "
            "packages use UGCMapResourceUpload:UpdateResouceListV3; already "
            "cloud-backed resources are reported as already_uploaded; other "
            "local-only kinds have no safe cloud upload path in the 3.0 lane and "
            "are reported as TOOL_UNAVAILABLE."
        ),
        params=(
            Param("ids", "list", default=_UNSET, description="Map resource ids to upload."),
            Param(
                "asset_kind",
                "str",
                default="all",
                description="Selection kind when ids is omitted.",
            ),
            Param("name_contains", "str", default=_UNSET, description="Selection name filter."),
            Param("name_prefix", "str", default=_UNSET, description="Selection name prefix."),
            Param(
                "modified_only",
                "bool",
                default=False,
                description="Only resources flagged as modified.",
            ),
            Param(
                "limit",
                "int",
                default=100,
                description="Max resources to select without ids (1-500).",
            ),
            Param(
                "wait",
                "bool",
                default=True,
                description="Wait for upload completion before returning.",
            ),
            Param(
                "wait_seconds", "int", default=30, description="Max seconds to wait when wait=true."
            ),
        ),
        timeout=120,
    ),
    ToolDef(
        name="resource_job_status",
        read_only=True,
        idempotent=True,
        event="resource_job_status",
        description=(
            "Inspect or wait for a resource import/upload job. Omit job_id to list "
            "recent jobs; pass wait_seconds to wait for a running job."
        ),
        params=(
            Param(
                "job_id", "str", default=_UNSET, description="Job id from an import/upload call."
            ),
            Param(
                "wait_seconds", "int", default=0, description="Max seconds to wait for completion."
            ),
            Param(
                "limit", "int", default=20, description="Max recent jobs when job_id is omitted."
            ),
        ),
        timeout=60,
    ),
    ToolDef(
        name="resource_transfer_chunk",
        read_only=False,
        idempotent=False,
        event="resource_transfer_chunk",
        description=(
            "Internal host-file transfer chunk for resource action=local. "
            "Assembles base64 chunks into a staged game temp file."
        ),
        params=(
            Param(
                "transfer_id", "str", required=True, description="Transfer id shared by all chunks."
            ),
            Param("index", "int", required=True, description="1-based chunk index."),
            Param("total", "int", required=True, description="Total chunk count."),
            Param("data", "str", required=True, description="Base64 chunk bytes."),
            Param("file_name", "str", default=_UNSET, description="Original host file name."),
            Param(
                "asset_kind",
                "str",
                default=_UNSET,
                description="Detected asset kind for staging directory.",
            ),
        ),
        timeout=30,
    ),
)


# ---------------------------------------------------------------------------
# Bridged official tools — verbatim from the generated catalog
# ---------------------------------------------------------------------------


def load_bridged_tool_defs(
    catalog_path: Path = CATALOG_PATH,
) -> tuple[BridgedToolDef, ...]:
    """Return every ``surface == "bridged"`` entry from the catalog."""
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    definitions: list[BridgedToolDef] = []
    for entry in catalog["tools"]:
        if entry.get("surface") != "bridged":
            continue
        hints = entry["annotations"]
        definitions.append(
            BridgedToolDef(
                name=entry["name"],
                module=entry["module"],
                symbol=entry["symbol"],
                description=entry["description"],
                parameters=entry["inputSchema"],
                timeout=int(entry["timeout"]),
                read_only=bool(hints["readOnlyHint"]),
                destructive=bool(hints["destructiveHint"]),
                idempotent=bool(hints["idempotentHint"]),
                open_world=bool(hints["openWorldHint"]),
                aliases=tuple(entry.get("aliases") or ()),
            ),
        )
    return tuple(definitions)


BRIDGED_TOOL_DEFS: tuple[BridgedToolDef, ...] = load_bridged_tool_defs()
