# Mini World MCP 2.1 compatibility map

Version: `2.1.0`.

This file is the migration contract for the public MCP surface. The 2.1.0
server advertises exactly **120** tools: **52 native** plugin tools and **68**
tools bridged from the official Mini World MCP catalog. The **14** official
names in the table below are **not advertised**; each is a documented adapter
contract satisfied by an advertised plugin tool. The 36 exact-name native
tools, the 68 bridged tools and the 11 re-pointed UI tools keep their official
names, so no same-surface rename appears in this map.

## Renames and folds

Every row is version `2.1.0`; the fold itself landed in 2.0.0. "New name"
and "Replacement" name the advertised tool that replaces the old official
name; "Adapter mapping" shows how to call that replacement with the old
arguments. The replacement tools appear in `tools/list`; the old names do not.

| Old name | New name | Replacement | Version | Adapter mapping |
|---|---|---|---|---|
| `set_node_props` | `update_node` | `update_node` | 2.1.0 | Call `update_node` with the same ids plus `name` and/or `active`. |
| `set_transform` | `update_node` | `update_node` | 2.1.0 | Call `update_node` with the same ids plus `position`, `rotation` and/or `scale` as `[x, y, z]` arrays. |
| `list_array_items` | `array_op` | `array_op` | 2.1.0 | Call `array_op` with `action="list"` and the same prefab, node, component and property ids. |
| `array_add_item` | `array_op` | `array_op` | 2.1.0 | Call `array_op` with `action="add"`, optional `index`, `value` and `replace_when_index_equal_size`. |
| `array_set_item_member` | `array_op` | `array_op` | 2.1.0 | Call `array_op` with `action="set_member"`, plus `index`, `member_name`, `value` and optional `extraData`. |
| `array_remove_item` | `array_op` | `array_op` | 2.1.0 | Call `array_op` with `action="remove"` and the required 1-based `index`. |
| `array_clear` | `array_op` | `array_op` | 2.1.0 | Call `array_op` with `action="clear"` and the same prefab, node, component and property ids. |
| `list_map_resources` | `list_resources` | `list_resources` | 2.1.0 | Call `list_resources` with the same filters (`assetType`, `asset_kind`, `firstClassify`, `folderIdx`, `owner_only`, `name`, `name_prefix`, `name_contains`, `dedupe`, `limit`). |
| `get_resource_info` | `list_resources` | `list_resources` | 2.1.0 | Call `list_resources` with `uuid` and optional `include_fileData`; it returns the single-resource contract (`found`, `source`, `resource`). |
| `wait_resource_saved` | `wait_saved` | `wait_saved` | 2.1.0 | Call `wait_saved` with `request_id` or the same `uuid`, `name`, `name_prefix`, `asset_kind`, `limit` and `dedupe` filters. |
| `delete_resource_asset` | `delete_resource` | `delete_resource` | 2.1.0 | Call `delete_resource` with the same `uuid`; `confirm=true` is still required and `allow_prefab` guards prefab deletion. |
| `list_prefab_presets` | `list_presets` | `list_presets` | 2.1.0 | Call `list_presets` with the same `category`, `include_steps` and `include_unverified` filters. |
| `get_prefab_preset` | `get_preset` | `get_preset` | 2.1.0 | Call `get_preset` with the same `preset_id`, `include_defaults` and `include_acceptance` arguments. |
| `create_prefab_from_preset` | `create_from_preset` | `create_from_preset` | 2.1.0 | Call `create_from_preset` with the same `preset_id`, `owid`, `libdir`, `name`, `save`, `validate`, `accept`, `save_on_validation_error`, `wait_saved`, `overrides` and `create_args` arguments. |

The 14 old names above are the official `surface == "folded"` catalog rows.
Their catalog `aliases` entry names the replacement, and the generated Lua
contract never registers them: only `surface == "bridged"` catalog rows are
registered by `src/lua/21_bridge_dispatch.lua`.

## Behavior change: success=false becomes isError=true

Before `2.0.0`, a failed dispatch returned a normal tool result whose payload
was `{"success": false, "result": "..."}`. Clients had to inspect `success`
inside a successful MCP response.

In `2.0.0`, every envelope whose `success` is not `true` is returned as an MCP
tool error: the protocol result carries `isError=true`. In short,
`success=false` becomes `isError=true`. The structured content keeps `success`
and `result` and adds one machine-readable `error` object with exactly these
keys:

```json
{
  "code": "INVALID_PARAMS",
  "message": "human-readable message",
  "outcome": "failed",
  "retryable": false,
  "upstream_code": "original code or null",
  "upstream_message": "original message or null"
}
```

A successful call (`success == true`) is unchanged and still returns
`isError=false`. Native and bridged tools share this mapping through
`handler_factory._invoke`.

The machine-readable form of this change is the block below. Its keys are a
contract: `error_keys` is the exact key set of the structured `error` object
and `default_error_code` is the code used when no more specific one applies.

```json
{
  "version": "2.1.0",
  "behavior_change": {
    "failure": {"success": false, "isError": true},
    "success": {"success": true, "isError": false},
    "error_keys": ["code", "message", "outcome", "retryable", "upstream_code", "upstream_message"],
    "default_error_code": "EXEC_FAILED"
  }
}
```

## Error codes

The `error.code` value is always one of the 14 codes below. A code reported by
the game that is outside this set is normalized to `UPSTREAM_ERROR`, with the
original value preserved in `error.upstream_code`.

| Code | Meaning |
|---|---|
| `INVALID_PARAMS` | The caller's arguments failed schema, required-key or unknown-key validation. |
| `UNKNOWN_TOOL` | No handler is registered for the requested tool name. |
| `TOOL_UNAVAILABLE` | The handler exists but the official module or symbol is not available in this game build. |
| `SESSION_UNAVAILABLE` | The prefab or skill session required by the tool has not been initialized. |
| `CLIENT_DISCONNECTED` | The game client disconnected before answering the request. |
| `TIMEOUT` | The game did not answer within the tool's deadline. |
| `CONFIRM_REQUIRED` | A destructive tool was called without `confirm=true`. |
| `NOT_FOUND` | The target prefab, node, component, property or resource does not exist. |
| `REVISION_MISMATCH` | `expected_revision` does not match the current revision. |
| `VALIDATION_FAILED` | Static validation rejected the payload. |
| `EXEC_FAILED` | The tool body raised or returned a failure without a more specific code. |
| `UPSTREAM_ERROR` | The official or engine error had no recognized code; the raw value is in `upstream_code`. |
| `INTERNAL_ERROR` | The plugin failed before or while dispatching the request (for example a transport or host-loop failure). |
| `RAW_LOADER_MISSING` | No raw Lua compiler is available (`MWRCClient.rawLoadstring`, `MWRC.loadstring`, `SecurityMgr.native.loadstring`, `_G.loadstring` are all missing), so `exec_code`/`exec_ugc_code` could not compile the body. |

## Agent-facing argument and error contract

These rules hold for every advertised tool, before, during and after a call.

- Arguments are validated before dispatch. A bridged tool refuses an unknown
  parameter, a missing required parameter or a value of the wrong JSON type
  with `INVALID_PARAMS`, and the request never reaches the game. The wording
  matches `src/lua/21_bridge_dispatch.lua` (`unknown parameter: <key>`,
  `<key> required`).
- A native tool whose arguments do not bind to its signature returns the same
  six-key `error` object with `INVALID_PARAMS`; the raw pydantic message is
  never exposed.
- A required argument that arrives as JSON `null` is `INVALID_PARAMS`.
  Optional arguments that are `null` are omitted from the outbound payload,
  which is how "no value" is expressed on the wire.
- Optional parameters are advertised by omission (`required` lists only the
  mandatory ones) instead of a `T | null` union, because the wire never
  carries `null`: an omitted argument and an explicit `null` mean the same
  thing, and the shorter form keeps the 120-tool surface within a workable
  context budget.
- The game's own `error` object is forwarded unchanged: `code`, `message`,
  `outcome` and `retryable` survive the bridge, and the original code is also
  kept in `upstream_code`.
- `confirm` is a required argument of `delete_prefab`, `remove_node`,
  `remove_component`, `delete_resource`, `delete_skill_bundle`,
  `delete_timeline_asset` and `remove_ui_node`; pass `confirm: true`.
- `get_state` returns `owid`; `ping` reports the game client's `os.time()`.
- `set_property` on a `SceneDataArray` property is `INVALID_PARAMS` naming
  `array_op`; it is no longer a successful call that changes nothing.
- `list_prefabs` takes `limit` (1-1000, default 200) and always returns
  `total` plus `truncated`.
- Every native tool accepts every parameter its official twin accepts. The
  official names are added where the plugin used to drop them:
  `create_script_component.attach_to_world`, `create_ui_project.keep_open` and
  `create_ui_project.template`, `create_preset_batch.name_prefix` and
  `create_preset_batch.allow_open_editor`, plus `type` as the official alias
  of `blueprint_type` on `list_blueprints` and `place_blueprint`.
  `create_trigger_component.open_editor` is required here too, matching the
  official schema.
- `exec_ugc_code` returns `{"returns": [...]}` with every value the chunk
  returned; the leading `pcall` flag is gone.
- The server publishes `initialize.instructions` and serves the reference
  material as `mwrc://knowledge/<name>` resources, indexed at
  `mwrc://knowledge/index`.

## Adapters not advertised

The 14 old names are intentionally absent from `tools/list` so a client sees
one tool per published capability, not two names for the same operation. The
replacement tools accept the documented arguments directly; no alias entry is
registered for the old names. Folded names are therefore alias-only names for
protocol purposes and must never be advertised.
