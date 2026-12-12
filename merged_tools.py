"""Merged MCP surface: one advertised tool per entity + lifecycle.

The underlying registry keeps its 52 native and 68 bridged handlers, so the Lua
dispatcher and the official-parity tests still see every original tool.  This
module only decides what an MCP client can *see*: a facade tool selects an
underlying target through an ``action``/``kind``/``section`` value, validates
the call against that target's own schema, and forwards the request through the
request manager.

Schema generation is derived from the target definitions; there is no second
hand-written copy of each parameter.  A facade advertises the union of its
targets' properties plus the selector, and the handler refuses a parameter the
chosen target does not accept, so a bridged target never sees an unknown key.
"""

import copy
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Target:
    """One selector value mapped to an underlying tool name."""

    tool: str
    required: tuple[str, ...] = ()
    inject: tuple[tuple[str, str], ...] = ()
    drop: tuple[str, ...] = ()


@dataclass(frozen=True)
class Facade:
    """An advertised tool that routes to one target per selector value."""

    name: str
    description: str
    selector: str
    targets: tuple[tuple[str, Target], ...]
    extra: tuple[tuple[str, dict[str, Any]], ...] = ()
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
    ),
    Facade(
        name="create_prefab",
        description=(
            "Create a prefab. source=empty|template|block|item|object|official selects the "
            "native factory; source=preset is handled by the preset facade."
        ),
        selector="source",
        targets=(
            ("empty", Target("create_prefab")),
            ("template", Target("create_prefab_from_template")),
            ("block", Target("create_block_prefab")),
            ("item", Target("create_item_prefab")),
            ("object", Target("create_object_prefab")),
            ("official", Target("create_official_prefab_copy")),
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
            "Prefab lifecycle: action=open|save|close. open refuses a missing uuid with "
            "NOT_FOUND before the official open tool runs."
        ),
        selector="action",
        targets=(
            ("open", Target("open_prefab")),
            ("save", Target("save_prefab")),
            ("close", Target("close_prefab", drop=("uuid",))),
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
        description="Prefab nodes: action=add|update|remove|list|get.",
        selector="action",
        targets=(
            ("add", Target("add_node")),
            ("update", Target("update_node")),
            ("remove", Target("remove_node")),
            ("list", Target("list_nodes")),
            ("get", Target("get_node")),
        ),
    ),
    Facade(
        name="node_component",
        description=(
            "Component operations on a node: action=add|remove|list|info|schema|set. "
            "set validates the value against the component schema before writing."
        ),
        selector="action",
        targets=(
            ("add", Target("add_component")),
            ("remove", Target("remove_component")),
            ("list", Target("list_node_components")),
            ("info", Target("get_component_info")),
            ("schema", Target("get_component_schema_for_node")),
            ("set", Target("set_property")),
        ),
    ),
    Facade(
        name="component_code",
        description="Script/trigger component source: action=get|save.",
        selector="action",
        targets=(
            ("get", Target("get_component_code")),
            ("save", Target("save_component_code")),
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
            "Delete an asset. kind=prefab|resource|skill|timeline. One code path so the "
            "lib, the resource index and the open session are cleaned together."
        ),
        selector="kind",
        targets=(
            ("prefab", Target("delete_prefab")),
            ("resource", Target("delete_resource")),
            ("skill", Target("delete_skill_bundle")),
            ("timeline", Target("delete_timeline_asset")),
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
        description="UI projects: action=create|save|close|save_template.",
        selector="action",
        targets=(
            ("create", Target("create_ui_project")),
            ("save", Target("save_ui_project")),
            ("close", Target("close_ui_project")),
            ("save_template", Target("create_ui_template_from_node")),
        ),
    ),
    Facade(
        name="ui_node",
        description=(
            "UI nodes: action=add|remove|move|get. remove requires confirm=true and is "
            "refused before the official tool runs."
        ),
        selector="action",
        targets=(
            ("add", Target("add_ui_node")),
            ("remove", Target("remove_ui_node")),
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
            ("scene_data", Target("list_scene_data_types")),
            ("ui_type", Target("list_ui_component_types")),
            ("ui_image", Target("list_ui_images")),
            ("ai_node", Target("list_ai_node_types")),
            ("timeline_node", Target("list_timeline_node_types")),
        ),
    ),
    Facade(
        name="ai_tree",
        description=(
            "AI behaviour trees: action=create|init|list|get|save|finalize|arrange. save "
            "auto-finalizes an unfinalized MCP-generated tree."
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
        description="AI blackboard variables: action=create|list|update|delete.",
        selector="action",
        targets=(
            ("create", Target("create_ai_blackboard_variable")),
            ("list", Target("list_ai_blackboard_variables")),
            ("update", Target("update_ai_blackboard_variable")),
            ("delete", Target("delete_ai_blackboard_variable")),
        ),
    ),
    Facade(
        name="skill",
        description="Skill assets: action=create|get|update|delete|bind_item|list|capabilities.",
        selector="action",
        targets=(
            ("create", Target("create_skill_bundle")),
            ("get", Target("get_skill_bundle")),
            ("update", Target("update_skill_asset")),
            ("delete", Target("delete_skill_bundle")),
            ("bind_item", Target("bind_item_skills")),
            ("list", Target("list_skill_assets")),
            ("capabilities", Target("list_skill_capabilities")),
        ),
    ),
    Facade(
        name="timeline",
        description="Timeline assets: action=create|get|update|delete|list|types.",
        selector="action",
        targets=(
            ("create", Target("create_timeline_asset")),
            ("get", Target("get_timeline_asset")),
            ("update", Target("update_timeline_asset")),
            ("delete", Target("delete_timeline_asset")),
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
            "Execute Lua. mode=ugc runs inside the UGC sandbox; mode=global runs in _G with "
            "io/os/debug available (equivalent to a shell on the game host)."
        ),
        selector="mode",
        targets=(
            ("ugc", Target("exec_ugc_code")),
            ("global", Target("exec_code")),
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
    if left == right:
        return left
    if not left:
        return right
    if not right:
        return left
    description = left.get("description") or right.get("description") or ""
    return {"description": description} if description else {}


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
    out: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "required": [facade.selector],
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
                raise KeyError(f"{facade.name}: unknown target tool {target.tool}")
            if td.name in native:
                props, defs, required = _native_properties(td, schema_fn, unset, script_source_type)
            else:
                props, defs, required = _bridged_properties(td)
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
        built.append(
            Facade(
                name=facade.name,
                description=facade.description,
                selector=facade.selector,
                targets=facade.targets,
                extra=facade.extra,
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

        payload: dict[str, Any] = {}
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

        for name in (*entry["required"], *entry["extra_required"]):
            if payload.get(name) is None:
                return _refuse(
                    finish,
                    rm,
                    facade,
                    {facade.selector: selector, **kwargs},
                    f"{name} required",
                )

        for name, spec in entry["properties"].items():
            if name in payload:
                continue
            default = spec.get("default") if isinstance(spec, dict) else None
            if default is not None:
                payload[name] = copy.deepcopy(default)

        resource_probe = (
            facade.name == "ai_tree" and selector in {"get", "save", "finalize", "arrange"}
        ) or (facade.name in {"accept", "validate"} and selector == "ai_tree")
        if resource_probe and payload.get("tree_uuid"):
            probe = await rm.send_event(
                "wait_saved",
                {"uuid": payload["tree_uuid"]},
                timeout=10.0,
                mutating=False,
            )
            body = probe.get("result") if isinstance(probe.get("result"), dict) else {}
            if (
                isinstance(probe, dict)
                and probe.get("success") is True
                and body.get("found") is False
            ):
                return _fail(
                    finish,
                    rm,
                    facade,
                    {facade.selector: selector, **kwargs},
                    "NOT_FOUND",
                    f"AI tree not found: {payload['tree_uuid']}",
                )

        if facade.name == "ui_node" and selector == "remove" and payload.get("confirm") is not True:
            return _fail(
                finish,
                rm,
                facade,
                {facade.selector: selector, **kwargs},
                "CONFIRM_REQUIRED",
                "ui_node remove requires confirm=true",
            )

        if facade.name == "prefab_session" and selector == "open":
            probe = await rm.send_event(
                "wait_prefab_saved",
                {"uuid": payload.get("uuid")},
                timeout=10.0,
                mutating=False,
            )
            if not (isinstance(probe, dict) and probe.get("success") is True):
                return _fail(
                    finish,
                    rm,
                    facade,
                    {facade.selector: selector, **kwargs},
                    "NOT_FOUND",
                    f"prefab not found: {payload.get('uuid')}",
                )
            body = probe.get("result") if isinstance(probe.get("result"), dict) else {}
            if body.get("memory_ready") is False or (
                body.get("found") is False and body.get("ready") is False
            ):
                return _fail(
                    finish,
                    rm,
                    facade,
                    {facade.selector: selector, **kwargs},
                    "NOT_FOUND",
                    f"prefab not found: {payload.get('uuid')}",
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
            and "NOT_FOUND" in str(result.get("result", ""))
            and payload.get("uuid")
        ):
            result = await rm.send_event(
                "delete_resource",
                {
                    "uuid": payload["uuid"],
                    "confirm": True,
                    "allow_prefab": True,
                },
                timeout=float(entry["timeout"]),
                mutating=True,
            )
            if isinstance(result, dict) and result.get("success") is True:
                result = dict(result)
                result["fallback"] = "delete_resource"

        if (
            facade.name == "ai_tree"
            and selector == "save"
            and isinstance(result, dict)
            and result.get("success") is not True
            and "finalize" in str(result.get("result", "")).lower()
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

        if isinstance(result, dict) and result.get("success") is True:
            result = dict(result)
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
