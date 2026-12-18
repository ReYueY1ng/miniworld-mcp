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

## 输入框：两个缓冲、两种监听（1.61 实测）

`GTextInput` 有两份文本：

- `node:setText/getText` — FGUI 侧显示值；
- `node:getFuiInput():setText/getText` — 引擎原生输入控件（`miniui.FUIInput`）的缓冲。

只写前者时，`setFocus(false)` 会把空的原生缓冲写回，字段当场变空（建图页 `m2_nameInputText` 复现）。
`fgui act op=set` 因此两个都写，返回里 `native_text: 1` 表示原生缓冲也写成功。

监听分两套，决定了「发事件」能不能从 Lua 直接做：

- `MiniUIEventDispatcher:addEventListener` 登记的（自动生成 UI 基本都是）：`key2Type` 里有键，
  `dispatcher:response(obj, key, ctx)` 可以直接跑回调——`fgui act op=set notify=true` 走这条，
  返回 `fired={"UIEventType_TextChange": n, "UIEventType_LostFocus": n}`。实测手写 listener
  `hits=1`，确认会调用。
- `node:on(type, func, tag)` 原生登记的（**UGC 页面编辑器**走这条：`UIEditorBaseNode:AddEventListener`
  → `UIEditorFunction:RegUIEventAutoRecycle` → `FuiRegisterEvent`，而 `RegisterUIEventType()` 恒真）：
  Lua 侧拿不到回调，也构造不出 `fairygui.UIEvent`（绑定只暴露 `miniui.FUIEventContext` 的 getter，
  `dispatchEvent` 拒绝一切 Lua 值，`tolua.cast` 也不成）。

所以对原生监听唯一的路子是产生真实事件：

```
op=set → 写两个缓冲 → setFocus(true) → settle_ms(默认200) → setFocus(false)
```

即 `blur=true`。立即失焦会被引擎丢掉（用户实测，我复现）；只有「真的聚焦过一会儿」才发
focus-out，且同一个控件触发一次后要等一次真实点击重置状态。

等待不能写在请求处理线程里：`threadpool:wait` 只有线程内合法（用户指出）。所以延时走游戏自己的
调度器 `MiniuiPrivateDelay(node, delay, fn)`（内部 `GetInst("MiniUIScheduler"):reg`，并随节点 Exit
自动取消）。失焦因此在 `op=set` 返回之后发生，返回里 `fired.blur` 为 `"scheduled"`（没有调度器时
退化为 `"immediate"`）。

`notify` 与 `blur` 互相独立：前者跑 dispatcher 回调，后者产生真实 focus 事件。
