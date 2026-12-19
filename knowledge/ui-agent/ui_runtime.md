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

监听分两套，但两套都能从 Lua 触发——前提是用 `GObject:dispatchEvent` 而不是自己翻注册表：

- `MiniUIEventDispatcher:addEventListener` 登记的（自动生成 UI 基本都是）：`key2Type[key]=type`，
  `dispatcher:response(obj, key, ctx)` 能跑回调。
- `node:on(type, func, tag)` 原生登记的（**UGC 页面编辑器**走这条：`UIEditorBaseNode:AddEventListener`
  → `UIEditorFunction:RegUIEventAutoRecycle` → `FuiRegisterEvent`，`RegisterUIEventType()` 恒真）：
  回调在 C++ 里，Lua 拿不到函数本身，但 `node:dispatchEvent(type)` 会让 C++ 去调它。

`dispatchEvent` 的重载（兄弟 agent 找到，本机复验）：

```lua
obj:dispatchEvent(UIEventType_Click)              -- 只带类型
obj:dispatchEvent(UIEventType_Click, ref)         -- 带 data（cc.Ref 系 userdata）
obj:dispatchEvent(UIEventType_Click, ref, ctx)    -- 再带一个 FUIEventContext
```

返回布尔（`pushboolean`），是 handler 链的返回值，**不是成功标志**（`false` 也可能已经触发）。

实测（1.61）：原生 `node:on(UIEventType_LostFocus, cb, tag)` 注册后 `node:dispatchEvent(UIEventType_LostFocus)`
→ `hits=1`；dispatcher 注册的 Click 监听同样 `hits=1`。事件 id：`Click=13`、`LostFocus=81`、`TextChange=85`。

页面编辑器实测（2026-12-19，用户在编辑器里跑）：`input_title`
（`FGUI_STRATA_PERMANENT/UIEditorNode/UIEditorSetNode/PropertyUIMain/node/LabelStyle/base/input_title`，
path `3/1/5/2/0/7/0/9`，`miniui.GTextInput`）执行 `op=set notify=true text=Aaaa` 后

```json
{"fired": {"UIEventType_TextChange": true, "UIEventType_LostFocus": true,
           "dispatch_via": "dispatchEvent", "native_text": 1, "text_after": "Aaaa"}}
```

属性面板随之刷新——这就是之前 `notify` 打不动的那个输入框。

因此 `notify=true` 现在直接 dispatch `UIEventType_TextChange` + `UIEventType_LostFocus`（`fired.dispatch_via="dispatchEvent"`，
只有 dispatchEvent 不可用才退回按 key 遍历注册表，报 `"keys"`）；`fgui act op=emit event=LostFocus|81` 可以单独发任意事件。
`blur=true` 不是必需路径：`notify` 已经把两类监听都发到了。只有当控件的行为依赖**真实焦点**
（引擎输入缓冲、软键盘、输入法候选）时才需要它，且失焦在调用返回之后发生（`fired.blur="scheduled"`）。
