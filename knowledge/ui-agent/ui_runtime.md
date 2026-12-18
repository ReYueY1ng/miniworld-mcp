# ui-agent tool contract

All tools return `{success: true, result: ...}` or
`{success: false, result: "<message>", error: {code, message}}`.
Codes used: `READ_ONLY`, `STALE_REF`, `CONFIRM_REQUIRED`, `INVALID_PARAMS`,
`NOT_SUPPORTED`, `XPCALL_FAILED`, `TIMEOUT`, `CLIENT_DISCONNECTED`, `SHOT_TIMEOUT`,
`SHOT_INVALID`.

## ref

```json
{"ref": "<uid>", "path": "0/0/2", "name": "btn_bag", "id": "n12", "cls": "GButton",
 "text": "背包", "rect": {"x": 100, "y": 50, "w": 80, "h": 30}}
```

`ui_act` accepts the whole object or `{"ref": ..., "path": ...}`. Resolution walks
`path` first (stable within one screen) and then verifies `ref`, so a ref from a
screen that is gone fails with `STALE_REF` instead of clicking the wrong node.

## ui_session

`{mode?: "observe"|"control", lease_ms?: int}`. Returns `mode`, `expires_in_ms`,
and `caps` (`fgui`, `capture_node`, `snapshot_mgr`, `grich`, `stdio_root`,
`threadpool_wait`). Control needs a live GRoot; the lease is clamped to 5s..1h.

## ui_snapshot

`{ref?, max_depth?=6, max_nodes?=250, filter?: "interactive", mode?: "diff"}`.
Returns `epoch`, `size`, `count`, `truncated`, `nodes` (with `depth`,
`interactive`) and, for `mode="diff"`, `{added, removed, changed}` as uid lists.
The first call after load has no previous snapshot, so `diff` is null.

`root` selects the tree to walk: `all` iterates every FGUI root (`groot`, `miniuiscene`,
`fgui`) and prefixes paths with the root name (`miniuiscene/3/0`), so refs from such a snapshot
resolve back through the same prefix.

## ui_find

`{name?, id?, text?, cls?, limit?=50, depth?=8}` — plain substring matching
(`string.find` with `plain=true`). Returns `matches` and `count`.

## ui_hit

`{x, y}` — `GRoot:getObjByPos({x,y})` returns the topmost node a real touch lands on, as a ref.
Use it before clicking when a node's handler may live on a child (hub cards) or when a full-screen
guide may be eating the touch.

## ui_act

`{target: ref, op: "click"|"set"|"focus"|"scroll"|"back", text?, confirm?, x?, y?}`.

`op` 是节点上的动作；`action` 是 facade 选择器（`action=act`），两者不能共名——
早期版本把子动作也叫 `action`，被 facade 吃掉后**每次 set 都退化成 click**，
这也是登录密码框「设置了却没字」的真正原因。`set` 会先 `setFocus(true)` 再 `setText`；
`notified` 表示能否触发 `onChanged`（当前绑定需要 UIEvent userdata，Lua 侧派发不了，
所以依赖 TextChange 的界面要在 set 之后自己点一下搜索/提交）。
`click` uses `GRoot:getInputProcessor():simulateClick(node)`, `set` uses
`setText` then `setTitle`, `focus` uses `setFocus`, `scroll` uses the node's
scroll pane. `back` ignores the target and calls `MiniUIManager:OnAccelKey_Escape`. Guarded words (购买/充值/支付/删除/发布/退出/分享/解散/举报/清空 in
text or name) require `confirm=true`.

## ui_wait

`{target, condition: "exists"|"visible"|"gone"|"text", text?, timeout_ms?=2000}`.
The game attempts a frame-yielding wait; when `threadpool.wait` does not yield
(reply carries `supported: false`) the host polls `ui_probe` every 100 ms until
the deadline and marks `timed_out`.

## ui_shot

`{scope: "ui"|"node"|"screen", target?, overlay?=false, hide_ui?=false, inline?=true, width?, height?}`.
`ui` captures `GRoot:displayObject()` through `ccUtils.captureNode` (3 args);
`node` the target's display object; `screen` uses
`Snapshot:doSnapshotWithCompress`. `screen` uses `GRoot:getSize()` when `width`/`height` are omitted (0×0 writes nothing).
The PNG lands at
`<LuaInterface:getStdioRoot()>data/http/uiagent_<ts>_<n>.png`. With `overlay`
the game draws numbered `GGraph` boxes on the root, waits two frames, captures,
then removes them. The host waits for the file, verifies the PNG magic, mirrors
it to `artifacts/shots/`, and returns `path`, `bytes`, `sha256`.

## ui_events

`{action: "poll"|"subscribe"|"unsubscribe"}`. One `TouchBegin` listener on GRoot
records `{at, type, target}` into a 64-entry ring buffer; `poll` drains it and
reports `dropped`.

## ui_screen

`{action: "list"|"open"|"close"|"show"|"hide", name?, pkgpath?, classlua?}`.
`list` walks GRoot's children. Mutations go through `MiniUIManager` and require
control mode; `open` needs the `pkgpath` and `classlua` the game's own
`MiniUIManager:OpenUI` call uses.
