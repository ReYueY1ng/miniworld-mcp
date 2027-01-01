# miniworld-mcp

An MWRC plugin that exposes the Mini World UGC editor to external AI agents over
the Model Context Protocol (MCP). The plugin runs an HTTP MCP server on
`127.0.0.1:11460`, receives tool calls, and forwards them through the MWRC
WebSocket bridge to a Lua client loaded inside the game. By default both the
MCP endpoint and the MWRC bridge listen on loopback; binding the MCP endpoint
to a non-loopback address additionally requires a bearer token.

The plugin is a *folder plugin* with two halves:

- `plugin.py` — registers the tool surface with FastMCP and owns the MCP
  server thread.
- `client.lua` — the generated Lua bundle that talks to the UGC editor inside
  the running game. It is built from the sources in `src/lua/` and must not be
  edited by hand.

Per-tool reference material lives in [`knowledge/`](knowledge/), not here.

## Prerequisites

| Requirement | Notes |
|---|---|
| `uv` | Python project manager used for the pinned environment. Verified with `uv 0.12.23`. |
| Python 3.11+ | `pyproject.toml` requires `>=3.11`; `.python-version` pins `3.12`. |
| MWRC host | The Python host (`mwrc-console` >= 2.0.1) in a sibling `mwrc` checkout. It owns the WebSocket connection to the game and loads this plugin. See that checkout's README. |
| Mini World game client | A running client with the MWRC Lua client injected and connected to the host (default `127.0.0.1:11455`), plus the UGC editor available. |

A game build that does not ship some official MCP modules still loads the
plugin; the affected tools answer with `TOOL_UNAVAILABLE` instead of failing
to register.

## Setup

The plugin is its own repository. For development and tests, from this
directory:

```bash
uv sync --locked          # create .venv from the committed uv.lock
uv lock --check           # optional: fail if uv.lock is stale
bash tools/check.sh       # ruff + pytest + build/contract checks, offline
bash tools/check_host.sh  # host-side src/lua hot-reload tests, offline
```

`uv sync --locked` installs exactly the versions in `uv.lock` (87 resolved
packages) and refuses to update the lockfile. The development group pulls
`mwrc-console` from GitHub for the host-integration tests; the plugin's own
`.venv` is for tests only. To run the plugin, install this directory (and its
runtime dependencies) into the Python environment that runs `mwrc`:

```bash
# from the folder containing both checkouts
uv pip install --python mwrc/.venv -e miniworld-mcp
# or, with the host venv active:
# python -m pip install -e /path/to/miniworld-mcp
```

Both check scripts are self-contained: `tools/check.sh` activates `.venv`
itself, and `tools/check_host.sh` reuses the same interpreter while running the
host tests from the worktree root. The commands later in this document assume
the environment is active in your shell:

```bash
source .venv/bin/activate
```

`tools/check.sh` performs:

1. `ruff check .`
2. `pytest tests/ -q`
3. `python tools/build_client.py --check` (generated bundle is current)
4. `python tools/gen_official_contract.py --check` (Lua contract re-derives
   byte-identically from `contract/official_catalog.json`; the dump
   re-extraction is skipped when `MINIWORLD_MCP_DUMPS` is unset)

## Enabling

The plugin ships enabled in [`manifest.json`](manifest.json):

```json
{
  "name": "miniworld-mcp",
  "type": "both",
  "enabled": true
}
```

Start the MWRC host (manual step; it needs the game client to connect to it),
then use the host console:

```
/pm load miniworld-mcp     # server half: starts the MCP HTTP server
/cpm load miniworld-mcp    # client half: sends client.lua to the game
```

Keep the folder name `miniworld-mcp`; the plugin manager locates folder plugins
by directory name. `type: "both"` means the two commands load the Python and
Lua halves respectively. `enabled` is the startup default only: the server
never rewrites `manifest.json` when it is loaded, unloaded, enabled or
disabled, so `/pm unload` leaves the file unchanged. If the plugin is disabled
in the manifest and therefore not loaded at startup, set `"enabled": true` and
restart the host, or run `/pm load miniworld-mcp`, which force-loads it for the
current session.

Point an MCP client at:

```
http://127.0.0.1:11460/mcp
```

For clients configured with JSON:

```json
{
  "mcpServers": {
    "miniworld": {
      "url": "http://127.0.0.1:11460/mcp"
    }
  }
}
```

With `MINIWORLD_MCP_TOKEN` set (or a token in `config.json`), add
`"headers": {"Authorization": "Bearer <token>"}` to that server entry.

The MCP server is reachable as soon as the server half is enabled, but tool
calls that need the game cannot succeed until the game client is connected and
the client half is loaded; with no client connected they fail with
`CLIENT_DISCONNECTED`.

With `MINIWORLD_MCP_TOKEN` set, every request must send
`Authorization: Bearer <token>`; the plugin also validates Host/Origin headers
and refuses to bind a non-loopback address without a token. `exec_lua` with
`mode="global"` is disabled unless `MINIWORLD_MCP_ALLOW_GLOBAL_EXEC=1`, and
always requires `confirm=true`.

## Configuration

The plugin reads [`config.json`](config.json) next to `manifest.json` on every
enable. The legacy `MWRC_MCP_*` environment names remain accepted as fallbacks.
Precedence is:

1. `MINIWORLD_MCP_*` environment variables
2. legacy `MWRC_MCP_*` environment variables
3. `config.json` (or the file named by `MINIWORLD_MCP_CONFIG`)
4. built-in defaults

Config file keys (all optional, unknown keys are rejected):

| Key | Default | Purpose |
|---|---|---|
| `host` | `127.0.0.1` | Bind address for the MCP HTTP server. A non-loopback address requires a token; the server refuses to start without one. |
| `port` | `11460` | Bind port for the MCP HTTP server (0-65535). If another process holds it, the plugin retries briefly and then logs a bind error instead of crashing the host. |
| `token` | `""` | Bearer token required on every HTTP request. Set this whenever the endpoint is reachable by anything other than the local user; avoid committing a real token. |
| `allowed_hosts` | `[]` | Extra Host-header values accepted by the Host/Origin guard. The bind host is added automatically when it is an explicit non-loopback address. |
| `allow_global_exec` | `false` | Allow `exec_lua` with `mode="global"` (arbitrary Lua in `_G`, equivalent to a shell on the game host); `confirm=true` is still required. |
| `text` | `auto` | How successful results are rendered in the model-facing text block: `auto` pretty-prints small payloads and summarizes large ones; `summary` always summarizes; `json` restores the legacy one-line envelope. `structuredContent` is unchanged in every mode. |
| `file_roots` | `[user home]` | Directories host file tools may access; relative paths resolve against the first root and paths outside are rejected. |
| `file_max_bytes` | `4194304` | Maximum UTF-8 file size for `workspace_file`, `component_code`, `exec_lua` and `asset_io` reads/writes. |
| `audit_file` | `logs/audit.jsonl` | JSONL file receiving one `AUDIT` line per tool call (relative to the plugin directory; `""` disables). |
| `audit_console` | `false` | Also log `AUDIT` lines to the host console; off by default to keep the terminal readable. |

Environment variables (override the file):

| Variable | Legacy name | Default | Purpose |
|---|---|---|---|
| `MINIWORLD_MCP_HOST` | `MWRC_MCP_HOST` | `127.0.0.1` | Bind address; a non-loopback address requires a token. |
| `MINIWORLD_MCP_PORT` | `MWRC_MCP_PORT` | `11460` | Bind port (validated as an integer 0-65535). |
| `MINIWORLD_MCP_TOKEN` | `MWRC_MCP_TOKEN` | unset | Bearer token required on every HTTP request. |
| `MINIWORLD_MCP_ALLOWED_HOSTS` | `MWRC_MCP_ALLOWED_HOSTS` | unset | Comma-separated extra Host-header values. |
| `MINIWORLD_MCP_ALLOW_GLOBAL_EXEC` | `MWRC_MCP_ALLOW_GLOBAL_EXEC` | unset | Set to `1` to enable `exec_lua` with `mode="global"`. |
| `MINIWORLD_MCP_TEXT` | `MWRC_MCP_TEXT` | `auto` | Text rendering mode: `auto`, `summary` or `json`. |
| `MINIWORLD_MCP_FILE_ROOTS` | `MWRC_MCP_FILE_ROOTS` | unset | Comma- or path-separator-separated allowed file roots; empty disables host file tools. |
| `MINIWORLD_MCP_FILE_MAX_BYTES` | `MWRC_MCP_FILE_MAX_BYTES` | unset | Positive per-file byte ceiling. |
| `MINIWORLD_MCP_AUDIT_FILE` | `MWRC_MCP_AUDIT_FILE` | unset | Override the audit JSONL path; empty disables the audit file. |
| `MINIWORLD_MCP_AUDIT_CONSOLE` | `MWRC_MCP_AUDIT_CONSOLE` | unset | Set to `1` to mirror `AUDIT` lines to the host console. |
| `MINIWORLD_MCP_CONFIG` | `MWRC_MCP_CONFIG` | `config.json` next to `manifest.json` | Alternative config file path. |
| `MINIWORLD_MCP_DUMPS` | `MWRC_DUMPS` | unset | Root of the decompiled Mini World client Lua dump, used only by `tools/gen_official_contract.py` and `tools/check_docs.py`. |

## Live UI control (`fgui`)

`fgui` is the runtime FairyGUI facade, ported from the former `ui-agent` plugin:

| action | what it does |
|---|---|
| `session` | capability probe: which FGUI capture/wait paths exist; no control/observe gate |
| `snapshot` / `find` / `hit` | tree, by-name lookup across every root (adds `click_ref`/`click_target` for the nearest clickable ancestor), and the topmost visible interactive node at a screen point |
| `act` | click / set text / focus / scroll / back (guarded words need `confirm=true`; set writes the widget text, numeric scene-editor fields commit via keypad or +/- steps; `op=back` runs the game ESC shortcut, accepts `times=1-5`, and falls back to closing UI-editor creator popups) |
| `probe` | one non-blocking exists / visible / gone / text check; accepts the same `text` parameter as `wait`, and stale refs return the standard `STALE_REF` error envelope |
| `wait` | wait for exists / visible / gone / text; stale refs return `STALE_REF`; `condition=gone` reports `value=false` while the node still exists |
| `shot` | PNG. `scope=ui` is the composited frame, `scope=screen` drops the UI only with `hide_ui=true`, `scope=node` rasterises one node; `overlay=true` draws numbered boxes first. `inline` defaults to true and returns an image block; `inline=false` keeps the path envelope with `stdio_root`/`path_note` (the path is game-side) |
| `events` / `screen` | `op=poll|clear|subscribe|unsubscribe` on the click ring buffer (monotonic `seq`; `poll` accepts inclusive `since`/`limit`), and `op=list|open|close|show|hide`; `list` returns `MiniUIManager` managed screens plus raw GRoot strata, and mutate ops return `NOT_FOUND` for unknown screens |
| `key` | in-game keyboard input: `key`/`keys`/`text`, `via=engine|win_post_message|lua` (default `engine`: synthetic `Rainbow::InputEvent` -> `ClientCurGame:OnInputEvent`; `win_post_message`: `PostMessageA` WM_KEYDOWN/UP on Windows/Wine; `lua`: manually fire the Lua UI key listeners); `key="Escape"` runs the game's own ESC shortcut (right-side/pause menu) |

With `inline` on by default the Lua client waits for the async writer, base64-encodes
the PNG (preferring `Rainbow.Crypto.CryptoCodec.EncodeBase64` with a pure-Lua
fallback), and returns the bytes in the same response. The host validates the PNG, wraps it as an
MCP image block and strips the base64 from the text summary (which reports
`pending=false`, `bytes` and `sha256`); the host never reads capture files from
disk. Images larger than one chunk are sent as chunk events and reassembled by
the host. When capture times out the envelope records `inline_error` instead.
The temporary capture files are deleted after the PNG has been read (the result
carries `cleaned=true`), and a late fallback capture is suppressed. Failed or
timed-out captures are left on disk for inspection.
`inline=false` skips the wait and returns the `path`/`fallback_path` envelope
without deleting the files, together with `stdio_root` and `host_access=false`;
the path is game-side, so host callers should use `inline=true` for PNG bytes.
`snapshot mode=diff` compares only snapshots with the same sampling scope
(`max_nodes`/`max_depth`/root/filter); when the scope changes it returns
`scope_changed=true, comparable=false` instead of false added/removed deltas.
Details: `knowledge/ui-agent/`, served over MCP as
`miniworld-mcp://knowledge/ui-agent/<name>`.

## Tool surface

The live registry advertises **47 tools**. Under them sit the same
**106 native** plugin handlers plus **68 tools bridged** from the official Mini
World MCP catalog; those 174 handlers remain registered in the game for
dispatch, while an MCP client sees one facade per entity and lifecycle, plus
three host-side tools (`workspace_file`, `asset_io`, `resource`). No name is registered twice.
The 14 folded official names are never advertised, but a call using the old name
is routed to its replacement (for example
`set_transform` → `prefab_node(action="update")`), so official-name clients
keep working.

The counts come from the registry itself: `tool_defs.py` defines `TOOL_DEFS`
(106) and `BRIDGED_TOOL_DEFS` (68, loaded from
`contract/official_catalog.json`); `merged_tools.py` defines the 33 facades and
the retired names; `host_tools.py` defines the 2 host tools; the `resource` facade lives in `merged_tools.py`.
`tests/test_contract.py` asserts the 174-handler union,
`tests/test_surface_completeness.py` and `tests/test_tool_snapshot.py` assert
the 47-tool advertised surface.

A facade takes a selector (`action`, `kind`, `section`, `target`, `source`,
`detail`, `domain` or `mode`) and forwards only that target's parameters. The
result echoes `action` and `target_tool` so a caller can confirm which
operation ran. Examples:

- `create_prefab(source=block|item|object|template|official|empty, ...)`
- `prefab_session(action=open|save|close|refresh|sync|open_editor, ...)`
  (`refresh`/`sync` rescan disk and merge the live in-game editor objects)
- `prefab_node(action=add|update|list|get, ...)`; node tools accept `node_uuid`
  or the stable `node_path`/`node_index`/`node_name` selectors, and
  `prefab_node add` accepts `parent_path`/`parent_index`/`parent_name`.
  `list_prefabs` reports `libdir`, `saved`, `source`, `dirty` and
  `opened_in_ui`, hiding unsaved memory-only entries unless `include_unsaved=true`.
- `node_component(action=add|list|info|schema|set, ...)`
- `delete_asset(kind=prefab|resource|skill|timeline|ai_tree|ui_project|ui_template|table_var|node|component|ui_node, confirm=true)`
  (UI projects must use `kind=ui_project`; `kind=prefab` and `kind=resource` refuse UI-project rows)
- `ui_project(action=create|open|open_editor|list|save|close|save_template)`
  (`list` enumerates known UI projects; `open_editor` opens one in the editor) / `ui_node` / `ui_set`,
  `ai_tree` / `ai_node` / `ai_node_param` / `ai_blackboard`, `skill`, `timeline`,
  `timeline_node`
- `visualcode(action=projects|list|get|catalog|describe|create|add|set|remove|generate|save|validate|workspaces|workspace|comments|open|symbols, ...)`
  edits a 3.0 component trigger graph, previews or saves its generated `Component` Lua,
  validates references and rebuilds the open editor page after each change; the legacy
  2.0 lane is rejected
- `world_block(action=get|region|find|catalog|icon, ...)` reads map blocks in the
  current world: one block, a region palette/heightmap/symbol grid, block-id
  positions, the block catalog with descriptions and icon keys, or one block's
  icon and shape metadata (read-only)
- `world_edit(action=set|fill|replace|clear|clone|apply|undo|status, ...)` writes map
  blocks. `path=native` (default) applies on this frame through `CurWorld`, `path=area`
  uses the `AreaManager` batch call (lands a frame later and reports `settled`),
  `path=service` goes through the UGC framework filter, `path=auto` picks per volume.
  Large edits are resumable slices (`pending` + `job_id` advanced by `status`) with
  adaptive pacing and in-game progress, and every write snapshots its cells so
  `undo` can restore them; the game saves chunks itself, so there is no save action
- `validate(target=...)` and `accept(target=...)`
- `exec_lua(mode=ugc|global, ...)`

The surface covers prefab, node, component, reference, resource and preset
editing; static validation and batch acceptance; UI projects and nodes; AI
behaviour trees, skills and timelines; 3.0 VisualCode component triggers; world block
read/write (get, region, find, catalog, icon, set, fill, replace, clear, clone, apply,
undo, status); blueprints,
debug logs, variables and editor/world state queries. Tools with no natural
family stay standalone:
`ping`, `list_prefabs`, `list_resources`, `get_prefab_tree`,
`get_prefab_dependencies`, `get_ui_tree`, `array_op`, `create_table_var`,
`list_blueprints`, `place_blueprint`, `read_debug_log`, `get_cur_map_mods`,
`workspace_file`, `asset_io` and `resource`.
The old per-operation names are no longer advertised; the mapping is in
[`knowledge/compat-map.md`](knowledge/compat-map.md).

### Local files and asset bundles

Host-side tools run in the plugin process and only touch paths inside
`file_roots` (default: the user's home directory). Writes require
`confirm=true`, are UTF-8 and are capped by `file_max_bytes`.

- `workspace_file(action=read|write|list|stat, path=..., ...)` reads, writes,
  lists or stats host files without involving the game.
- `component_code(action=save, component_id=..., file=...)` reads the host file
  into `content`; `component_code(action=get, component_id=...,
  output_file=..., confirm=true)` writes the fetched Lua source to disk and
  returns `output_file`/`bytes`/`sha256`; `exec_lua(mode=..., file=...)` reads
  the chunk from a host file instead of `code`.
- `resource(action=maps|map_resources|cloud_resources|local|map|cloud|upload|status, ...)`
  imports host files (image/audio/model via `file`/`files`, chunked from
  `file_roots`), resources from another map, or cloud resources into the
  current map, uploads map resources to cloud resources (material/effect
  packages through `UpdateResouceListV3`; already cloud-backed resources report
  `already_uploaded`; other local-only kinds return `TOOL_UNAVAILABLE`), and
  polls async jobs through `action=status`.
- `asset_io(action=export|import, kind=prefab|ui_project|ai_tree, file=...,
  confirm=true)` writes or reads a JSON bundle (`format`
  `miniworld-mcp-asset`, `version` 1). Export snapshots the asset; import
  creates a new asset with a fresh id from `data`. Prefab import is also
  reachable as `create_prefab(source=file, tree=...)`; raw AI project tables
  via `ai_tree(action=export_table|import_table, ...)`.

`AUDIT` lines are appended to `audit_file` as JSONL (one line per call) and are
not printed to the console unless `audit_console=true`.

### Client contract

The server publishes `initialize.instructions` describing the result envelope
and the error object, and serves `knowledge/` (including `knowledge/ui-agent/`)
plus this README as `miniworld-mcp://knowledge/<name>` resources (index:
`miniworld-mcp://knowledge/index`); the legacy `mwrc://knowledge/...` URIs stay
available for existing clients, so a client can read the calling conventions
without leaving the protocol.

Every successful call keeps the full payload in `structuredContent` as
`{"success": true, "result": <payload>}`. The text block is a rendering of
that payload: pretty JSON for small results and a bounded summary with a
preview for large ones. A client that only reads text can set
`MINIWORLD_MCP_TEXT=json` to get the legacy one-line envelope back. A failed call
keeps its `CODE: message` text and the structured `error` object. Business
rejections (`INVALID_PARAMS`, `NOT_FOUND`, `CONFIRM_REQUIRED`, `VALIDATION_FAILED`,
`STALE_REF`, `NOT_SUPPORTED`, `XPCALL_FAILED` ...) are normal results with
`success=false`; official `APP_ERROR` business codes and messages (unknown
`ui_type`, unsupported properties, missing AI node types, editor-not-ready,
blackboard validation, `requires confirm=true`) are mapped into those business
codes. Only transport failures (`CLIENT_DISCONNECTED`,
`TIMEOUT`, `UPSTREAM_ERROR`, `INTERNAL_ERROR`, `RAW_LOADER_MISSING`) set
`isError=true`.

Arguments are validated before dispatch: an unknown parameter, a missing
required parameter, a value of the wrong JSON type, or a value outside the
selected facade action's enum/bounds is refused with `INVALID_PARAMS` and never
reaches the game. Deleting an asset requires
`confirm=true`, and `exec_lua` with `mode="global"` requires both the
environment opt-in and `confirm=true`; `null` is not accepted for a required
argument.

Large catalogs are names-only by default: `list_editor_catalog` with
`section="component"` returns component names, and `include_schema=true` opts
into the full property schemas. `read_debug_log` returns its cache-key
inventory only with `include_cache_keys=true`.

For the full tool list, parameter schemas and rationale, read
[`knowledge/api_index.md`](knowledge/api_index.md) and
[`knowledge/mcp_tools_design.md`](knowledge/mcp_tools_design.md). For renamed
or folded official names, the error-code contract and the business/transport
`isError` split, read [`knowledge/compat-map.md`](knowledge/compat-map.md).

## Developer loop

Edit the Lua sources, not `client.lua`:

1. Change one or more files under [`src/lua/`](src/lua/).
2. Rebuild the bundle:

   ```bash
   python tools/build_client.py          # rebuild client.lua
   python tools/build_client.py --check  # verify only; never writes
   python tools/build_client.py --print-order  # module names in build order
   ```

   The build concatenates the modules in `src/lua/` in dependency order and
   wraps each one in a `do` block, so a module's locals stay module-scoped;
   cross-module helpers are imported with `local x = M.x`. It validates the
   whole bundle in memory with `luac5.1` (Lua 5.1 grammar, the
   same gate CI uses) and falls back to `luajit -bl` or `lupa` only when it is
   absent, then replaces `client.lua` via a temp file plus `os.replace`. A
   failed build leaves the previous bundle untouched.

3. With MWRC hot reload running, step 2 happens automatically. The host
   watcher (hotreload.py in the core checkout) watches the plugin directory
   recursively. For a folder plugin that owns `tools/build_client.py`, editing
   any Lua source under `src/lua/` rebuilds the bundle and reloads only the
   client half; changing `plugin.py`, `manifest.json` or `client.lua` reloads the
   server and client halves. Builds are subprocess-bounded, debounced, and a
   failed build keeps the existing `client.lua` and logs the compiler error.
   The watcher ignores the bundle write it produced itself, so one source edit
   produces at most one reload.

Edit `knowledge/` or tests freely; they are not bundled into `client.lua`.

## Manual in-game smoke checklist

These steps cannot run offline: they need a real Mini World client. They are
manual acceptance steps, not part of `tools/check.sh`.

- [ ] MWRC host is running and logs the game client as connected.
- [ ] `/pm load miniworld-mcp` logs `MCP server running on 127.0.0.1:11460`,
      and `/cpm load miniworld-mcp` sends the client bundle to the game.
- [ ] An MCP client connected to `http://127.0.0.1:11460/mcp` sees exactly
      47 tools in `tools/list`.
- [ ] Call `status` with `detail="world"`; it returns the current player and
      world context. `status` with `detail="bridge"` returns the bridge/session
      state.
- [ ] Call `ping`; it returns the server-side time and the fixed `pong`
      string.
- [ ] Call `prefab_session` with `action="open"` and the UUID of a prefab in
      the current project; the editor switches the current prefab.
- [ ] Call `prefab_session` with `action="open"` and a nonexistent UUID; the
      result is a normal tool result (`isError: false`) with `success=false`
      and a structured `error.code=NOT_FOUND` from the
      [compat map](knowledge/compat-map.md#error-codes), not a successful
      empty result.
- [ ] Edit a file under `src/lua/`, wait for the hot-reload build, and confirm
      `python tools/build_client.py --check` exits 0 and the game still
      responds to `ping`.

## Troubleshooting

- **Port already in use** — the log reports bind attempts on the configured
  `host:port` (from `config.json` or `MINIWORLD_MCP_HOST`/`MINIWORLD_MCP_PORT`).
  Stop the other process or choose another port; the host process keeps running.
- **`INVALID_PARAMS`** — the call was refused before the game saw it: compare
  the argument names and types with `tools/list`, and pass `confirm=true` for a
  destructive tool.
- **`CLIENT_DISCONNECTED`** — the game client is not connected or the client
  half is not loaded; check the MWRC WebSocket connection and
  `/cpm load miniworld-mcp`.
- **`TOOL_UNAVAILABLE`** — the installed game build does not expose the
  official module behind that tool. Re-run `tools/gen_official_contract.py`
  against a matching `MINIWORLD_MCP_DUMPS` when the game updates.
- **Stale bundle** — `python tools/build_client.py --check` exits 1 and names
  `client.lua`; run `python tools/build_client.py` to regenerate it.

## Documentation map

- [`knowledge/compat-map.md`](knowledge/compat-map.md) — 2.0 compatibility
  contract: folded names, adapter mappings, error codes.
- [`knowledge/api_index.md`](knowledge/api_index.md) — API index.
- [`knowledge/mcp_tools_design.md`](knowledge/mcp_tools_design.md) — tool
  design and per-tool behaviour.
- [`knowledge/quickstart.md`](knowledge/quickstart.md) — UGC scripting
  quickstart.
- [`contract/official_catalog.json`](contract/official_catalog.json) —
  vendored official tool catalog used to generate the bridged surface.
- `PLUGIN_API.md` in the MWRC core checkout — the plugin contract and
  `mwrc.api` facade the host exposes.
