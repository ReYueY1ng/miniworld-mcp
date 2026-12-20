# miniworld-mcp

MWRC plugin that exposes the Mini World UGC editor to external AI agents over
the Model Context Protocol (MCP). The plugin runs an HTTP MCP server on
`127.0.0.1:11460`, receives tool calls, and forwards them through the MWRC
WebSocket bridge to a Lua client loaded inside the game. Nothing leaves the
machine: the MCP endpoint and the MWRC bridge are both local-only.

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
| MWRC host | The Python host in the sibling `mwrc` checkout. It owns the WebSocket connection to the game and loads this plugin. See that checkout's README. |
| Mini World game client | A running client with the MWRC Lua client injected and connected to the host (default `127.0.0.1:11455`), plus the UGC editor available. |

A game build that does not ship some official MCP modules still loads the
plugin; the affected tools answer with `TOOL_UNAVAILABLE` instead of failing
to register.

## Setup

From this directory (the `miniworld-mcp` plugin folder of the plugins repo):

```bash
uv sync --locked          # create .venv from the committed uv.lock
uv lock --check           # optional: fail if uv.lock is stale
bash tools/check.sh       # ruff + pytest + build/contract checks, offline
bash tools/check_host.sh  # host-side src/lua hot-reload tests, offline
```

`uv sync --locked` installs exactly the versions in `uv.lock` (84 resolved
packages) and refuses to update the lockfile. Both check scripts are
self-contained: `tools/check.sh` activates `.venv` itself, and
`tools/check_host.sh` reuses the same interpreter while running the host tests
from the worktree root. The commands later in this document assume the
environment is active in your shell:

```bash
source .venv/bin/activate
```

`tools/check.sh` performs:

1. `ruff check .`
2. `pytest tests/ -q`
3. `python tools/build_client.py --check` (generated bundle is current)
4. `python tools/gen_official_contract.py --check` (Lua contract re-derives
   byte-identically from `contract/official_catalog.json`; the dump
   re-extraction is skipped when `MWRC_DUMPS` is unset)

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

With `MWRC_MCP_TOKEN` set, add
`"headers": {"Authorization": "Bearer <token>"}` to that server entry.

The MCP server is reachable as soon as the server half is enabled, but tool
calls that need the game cannot succeed until the game client is connected and
the client half is loaded; with no client connected they fail with
`CLIENT_DISCONNECTED`.

With `MWRC_MCP_TOKEN` set, every request must send
`Authorization: Bearer <token>`; the plugin also validates Host/Origin headers
and refuses to bind a non-loopback address without a token. `exec_lua` with
`mode="global"` is disabled unless `MWRC_MCP_ALLOW_GLOBAL_EXEC=1`, and always
requires `confirm=true`.

## Configuration

Set these environment variables in the shell that starts the MWRC host,
before the plugin is loaded.

| Variable | Default | Purpose |
|---|---|---|
| `MWRC_MCP_HOST` | `127.0.0.1` | Bind address for the MCP HTTP server. A non-loopback address requires `MWRC_MCP_TOKEN`; the server refuses to start otherwise. |
| `MWRC_MCP_PORT` | `11460` | Bind port for the MCP HTTP server. If another process holds it, the plugin retries briefly and then logs a bind error instead of crashing the host. |
| `MWRC_MCP_TOKEN` | unset | Bearer token required on every HTTP request. Set this whenever the endpoint is reachable by anything other than the local user. |
| `MWRC_MCP_ALLOWED_HOSTS` | unset | Comma-separated extra Host-header values accepted by the Host/Origin guard. The bind host is added automatically when it is an explicit non-loopback address. |
| `MWRC_MCP_ALLOW_GLOBAL_EXEC` | unset | Set to `1` to enable `exec_lua` with `mode="global"` (arbitrary Lua in `_G`, equivalent to a shell on the game host). Disabled by default. |
| `MWRC_DUMPS` | unset | Root of the decompiled Mini World client Lua dump. Used only by `python tools/gen_official_contract.py` to re-extract and verify `contract/official_catalog.json`; normal operation uses the committed catalog. When unset, the dump comparison is skipped explicitly. |
| `MWRC_MCP_TEXT` | `auto` | How successful results are rendered in the model-facing text block. `auto` pretty-prints small payloads and summarizes large ones; `summary` always summarizes; `json` restores the legacy one-line envelope. `structuredContent` is unchanged in every mode. |

## Live UI control (`fgui`)

`fgui` is the runtime FairyGUI facade, ported from the former `ui-agent` plugin:

| action | what it does |
|---|---|
| `session` | capability probe: which FGUI capture/wait paths exist; no control/observe gate |
| `snapshot` / `find` / `hit` | tree, by-name lookup, and the topmost node at a screen point |
| `act` | click / set text / focus / scroll / back (guarded words need `confirm=true`; set writes the widget text, numeric scene-editor fields commit via keypad or +/- steps; `op=back` only pops FGUI history, not the ESC key) |
| `wait` | wait for exists / visible / gone / text |
| `shot` | PNG. `scope=ui` is the composited frame, `scope=screen` drops the UI only with `hide_ui=true`, `scope=node` rasterises one node; `overlay=true` draws numbered boxes first. `inline` defaults to true and returns an image block; `inline=false` keeps the path envelope |
| `events` / `screen` | `op=poll|clear|subscribe|unsubscribe` on the click ring buffer, and `op=list|open|close|show|hide` on the strata/root listing |
| `key` | in-game keyboard input: `key`/`keys`/`text`, `via=engine|win_post_message|lua` (default `engine`: synthetic `Rainbow::InputEvent` -> `ClientCurGame:OnInputEvent`; `win_post_message`: `PostMessageA` WM_KEYDOWN/UP on Windows/Wine; `lua`: manually fire the Lua UI key listeners); `key="Escape"` runs the game's own ESC shortcut (right-side/pause menu) |

The capture is two-phase in Lua: `shot` returns `pending=true` with `path` and
`fallback_path`, and the game writes the frame a moment later. With `inline` on
by default the host polls those files (up to 5s), returns the PNG as an image
block and flips `pending` to false in the text envelope; when no complete PNG
arrives it records `inline_error` instead. `inline=false` returns the envelope
and you poll those files yourself.
Details: `knowledge/ui-agent/`.

## Tool surface

The live registry advertises **41 tools**. Under them sit the same
**62 native** plugin handlers plus **68 tools bridged** from the official Mini
World MCP catalog; those 130 handlers remain registered in the game for
dispatch, while an MCP client sees one facade per entity and lifecycle. No
name is registered twice. The 14 folded official names are never advertised,
but a call using the old name is routed to its replacement (for example
`set_transform` → `prefab_node(action="update")`), so official-name clients
keep working.

The counts come from the registry itself: `tool_defs.py` defines `TOOL_DEFS`
(52) and `BRIDGED_TOOL_DEFS` (68, loaded from
`contract/official_catalog.json`); `merged_tools.py` defines the 28 facades and
the retired names. `tests/test_contract.py` asserts the 120-handler union,
`tests/test_surface_completeness.py` and `tests/test_tool_snapshot.py` assert
the 40-tool advertised surface.

A facade takes a selector (`action`, `kind`, `section`, `target`, `source`,
`detail`, `domain` or `mode`) and forwards only that target's parameters. The
result echoes `action` and `target_tool` so a caller can confirm which
operation ran. Examples:

- `create_prefab(source=block|item|object|template|official|empty, ...)`
- `prefab_node(action=add|update|list|get, ...)`
- `node_component(action=add|list|info|schema|set, ...)`
- `delete_asset(kind=prefab|resource|skill|timeline|node|component|ui_node, confirm=true)`
- `ui_project` / `ui_node` / `ui_set`, `ai_tree` / `ai_node` /
  `ai_node_param` / `ai_blackboard`, `skill`, `timeline`, `timeline_node`
- `validate(target=...)` and `accept(target=...)`
- `exec_lua(mode=ugc|global, ...)`

The surface covers prefab, node, component, reference, resource and preset
editing; static validation and batch acceptance; UI projects and nodes; AI
behaviour trees, skills and timelines; blueprints, debug logs, variables and
editor/world state queries. Tools with no natural family stay standalone:
`ping`, `list_prefabs`, `list_resources`, `get_prefab_tree`,
`get_prefab_dependencies`, `get_ui_tree`, `array_op`, `create_table_var`,
`list_blueprints`, `place_blueprint`, `read_debug_log` and `get_cur_map_mods`.
The old per-operation names are no longer advertised; the mapping is in
[`knowledge/compat-map.md`](knowledge/compat-map.md).

### Client contract

The server publishes `initialize.instructions` describing the result envelope
and the error object, and serves `knowledge/` plus this README as
`mwrc://knowledge/<name>` resources (index: `mwrc://knowledge/index`), so a
client can read the calling conventions without leaving the protocol.

Every successful call keeps the full payload in `structuredContent` as
`{"success": true, "result": <payload>}`. The text block is a rendering of
that payload: pretty JSON for small results and a bounded summary with a
preview for large ones. A client that only reads text can set
`MWRC_MCP_TEXT=json` to get the legacy one-line envelope back. A failed call
keeps its `CODE: message` text and the structured `error` object. Business
rejections (`INVALID_PARAMS`, `NOT_FOUND`, `CONFIRM_REQUIRED` ...) are normal
results with `success=false`; only transport failures (`CLIENT_DISCONNECTED`,
`TIMEOUT`, `UPSTREAM_ERROR`, `INTERNAL_ERROR`, `RAW_LOADER_MISSING`) set
`isError=true`.

Arguments are validated before dispatch: an unknown parameter, a missing
required parameter or a value of the wrong JSON type is refused with
`INVALID_PARAMS` and never reaches the game. Deleting an asset requires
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
      41 tools in `tools/list`.
- [ ] Call `get_state`; it returns the current player and world context.
- [ ] Call `ping`; it returns the server-side time and the fixed `pong`
      string.
- [ ] Call `open_prefab` with the UUID of a prefab in the current project; the
      editor switches the current prefab.
- [ ] Call `prefab_session` with `action="open"` and a nonexistent UUID; the
      result is a normal tool result (`isError: false`) with `success=false`
      and a structured `error.code=NOT_FOUND` from the
      [compat map](knowledge/compat-map.md#error-codes), not a successful
      empty result.
- [ ] Edit a file under `src/lua/`, wait for the hot-reload build, and confirm
      `python tools/build_client.py --check` exits 0 and the game still
      responds to `ping`.

## Troubleshooting

- **Port already in use** — the log reports bind attempts on
  `MWRC_MCP_HOST:MWRC_MCP_PORT`. Stop the other process or choose another
  port; the host process keeps running.
- **`INVALID_PARAMS`** — the call was refused before the game saw it: compare
  the argument names and types with `tools/list`, and pass `confirm=true` for a
  destructive tool.
- **`CLIENT_DISCONNECTED`** — the game client is not connected or the client
  half is not loaded; check the MWRC WebSocket connection and
  `/cpm load miniworld-mcp`.
- **`TOOL_UNAVAILABLE`** — the installed game build does not expose the
  official module behind that tool. Re-run `tools/gen_official_contract.py`
  against a matching `MWRC_DUMPS` when the game updates.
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
- mwrc/docs/PLUGIN_API.md — the plugin
  contract and `mwrc.api` facade the host exposes.
