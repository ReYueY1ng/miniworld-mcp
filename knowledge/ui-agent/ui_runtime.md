# fgui facade contract (formerly ui-agent)

All tools are exposed through the `fgui` facade: call `fgui` with `action=session|snapshot|find|hit|act|wait|shot|events|screen|probe|key`; sub-actions use `op`. The `ui_*` names below are historical section names from the standalone ui-agent plugin, not advertised MCP tool names.

All calls return `{success: true, result: ...}` or
`{success: false, result: "<message>", error: {code, message}}`.
Codes used: `STALE_REF`, `CONFIRM_REQUIRED`, `INVALID_PARAMS`,
`NOT_SUPPORTED`, `XPCALL_FAILED`, `TOOL_UNAVAILABLE`, `NOT_FOUND`, `TIMEOUT`,
`CLIENT_DISCONNECTED`.

## ref

```json
{"ref": "<uid>", "path": "0/0/2", "name": "btn_bag", "id": "n12", "cls": "GButton",
 "text": "背包", "rect": {"x": 100, "y": 50, "w": 80, "h": 30}}
```

`fgui action=act` accepts the whole object or `{"ref": ..., "path": ...}`. Resolution walks
`path` first (stable within one screen) and then verifies `ref`, so a ref from a
screen that is gone fails with `STALE_REF` instead of clicking the wrong node.

## fgui action=session

`{}` — read-only capability probe. Returns `caps` (`fgui`, `capture_node`,
`snapshot_mgr`, `grich`, `stdio_root`, `threadpool_wait`). There is no
observe/control lease: `fgui action=act` and the mutating `fgui action=screen`
actions write directly.

## fgui action=snapshot

`{ref?, max_depth?=6, max_nodes?=250, filter?: "interactive", mode?: "diff"}`.
Returns `epoch`, `size` (`{w,h}` from root width/height or x/y), `count`,
`truncated`, `nodes` (with `depth`, `interactive`) and, for `mode="diff"`,
`{added, removed, changed}` as uid lists. The first call after load has no
previous snapshot, so `diff` is null. Diff only compares snapshots with the
same sampling scope (`max_nodes`, `max_depth`, `root`, `filter`); when the
scope changes it returns `scope_changed=true, comparable=false` and no fake
added/removed lists.

`root` selects the tree to walk: `all` iterates every FGUI root (`groot`, `miniuiscene`,
`fgui`) and prefixes paths with the root name (`miniuiscene/3/0`), so refs from such a snapshot
resolve back through the same prefix.

## fgui action=find

`{name?, id?, text?, cls?, limit?=200, depth?=16, max_nodes?}` — plain substring
matching (`string.find` with `plain=true`). `max_nodes` defaults to
`max(20000, limit*100)`. Returns `matches` and `count`.

## fgui action=hit

`{x, y}` — `GRoot:getObjByPos({x,y})` returns the topmost node a real touch lands on, as a ref.
Use it before clicking when a node's handler may live on a child (hub cards) or when a full-screen
guide may be eating the touch.

## fgui action=act

`{target: ref, op: "click"|"set"|"focus"|"scroll"|"back"|"invoke"|"emit", text?, confirm?, notify?, blur?, settle_ms?, method?, event?, data?, x?, y?}`.

`op` is the node action; `action` is the facade selector (`action=act`).
`click` uses `GRoot:getInputProcessor():simulateClick(node)`; `set` writes both
`setText`/`setTitle` and the native `getFuiInput():setText` buffer (when
present), and with `notify=true` dispatches `UIEventType_TextChange` +
`UIEventType_LostFocus` via `GObject:dispatchEvent` (falling back to keyed
dispatcher calls, reported as `fired.dispatch_via`). `focus` uses `setFocus`,
`scroll` uses the node's scroll pane, `back` ignores the target and calls
`MiniUIManager:OnAccelKey_Escape`. `invoke` calls `node[method](node, text?)`;
`emit` dispatches `event` (name or id) with optional `data`. Guarded words
(购买/充值/支付/删除/发布/退出/分享/解散/举报/清空 in text or name) require
`confirm=true`, and dangerous invoke methods also require `confirm=true`.
There is no observe/control gate: writing works directly.

## fgui action=wait

`{target, condition: "exists"|"visible"|"gone"|"text", text?, timeout_ms?=2000}`.
`target` 传 `snapshot`/`find` 返回的整条 `{ref, path}` 对象；只带 `ref` 时按 uid 全树搜
（预算 20000），过期 ref 回 `STALE_REF`，重新 `find` 再传。
Condition is validated before target resolution; an invalid condition is an
`INVALID_PARAMS` failure. The game attempts a frame-yielding wait; when
`threadpool.wait` does not yield the reply carries `supported: false` and a
hint to poll `fgui action=probe` from the host. Timeout is clamped to 30s.

## fgui action=shot

`{scope: "ui"|"node"|"screen", target?, overlay?=false, hide_ui?=false, inline?=true, width?, height?}`.
`ui` and `screen` use `Snapshot:doSnapshotWithCompress` with UI (a
`capture_node` fallback runs if the snapshot never lands); `screen` honors
`hide_ui=true` to capture without FGUI; `node` rasterizes the target's display
object via `ccUtils.captureNode`. Default `width`/`height` come from
`GRoot:getSize()` (`x`/`y` or `width`/`height`), falling back to 1280×720.
The PNG lands at
`<LuaInterface:getStdioRoot()>data/http/fgui_<ts>_<seq>.png`. With `overlay`
the game draws numbered `GGraph` boxes on the root, waits two frames, captures,
then removes them. `inline` defaults to true: the Lua client schedules the
capture, waits for the complete PNG (up to 5s, `path` then `fallback_path`) and
returns the PNG bytes as base64 in the same response (`image_base64`,
`image_mime`, `bytes`, `pending=false`); encoding prefers
`Rainbow.Crypto.CryptoCodec.EncodeBase64` (falling back to pure Lua when
unavailable or returning false). The host validates the PNG, strips the
base64 from the text summary and returns an MCP image block plus
`structuredContent` with `bytes`, `sha256`, `width` and `height`; it never
reads capture files from disk. Large images are sent as
`miniworld_mcp_image_chunk` events before the final response and reassembled by
the host, so they stay below the server's per-frame message limit. After the
PNG has been read the Lua client deletes the temporary capture files and sets
`cleaned=true`; a late fallback capture is suppressed. Failed or timed-out
captures are left on disk for inspection.
`inline=false` skips the wait, returns the path envelope (`pending=true`) and
leaves the files for polling. The envelope carries `stdio_root`,
`host_access=false` and `path_note`: the `path` is game-side, so callers on
the Linux host should prefer `inline=true` for PNG bytes. When capture times
out, the envelope carries `inline_error` instead of an image.

## fgui action=events

`{op: "poll"|"clear"|"subscribe"|"unsubscribe"}` (`op` is the sub-action; `action`
is the facade selector). One `TouchBegin` listener on GRoot records
`{at, type, target}` into a 64-entry ring buffer; `poll` drains it and reports
`dropped`, `clear` empties it and reports `cleared`, and `subscribe`/`unsubscribe`
install or remove the listener.

## fgui action=screen

`{op: "list"|"open"|"close"|"show"|"hide", name?, pkgpath?, classlua?, param?}`.
An unknown `op` is `INVALID_PARAMS` before any name check.
`list` returns `screens` from `MiniUIManager`'s managed UI registries
(`FGUI`/legacy `uiOpenList`) and `strata` from GRoot's children. Mutations go
through `MiniUIManager`; `open` needs the `pkgpath` and `classlua` the game's
own `MiniUIManager:OpenUI` call uses. `close`/`show`/`hide` return `NOT_FOUND`
for unknown screens and verify that the screen state actually changed.

## key 输入（action=key，2026-12-19 真机实测）

`{key? | keys? | text?, via?="engine"}` — 三条游戏内路径（实现在 `38_ui_key.lua`），同步派发，
不依赖宿主 `xdotool` 或窗口焦点（桌面场景优先 computer use）：

- `via="engine"`（默认）：给 `ClientCurGame:OnInputEvent` 喂合成的 `Rainbow::InputEvent`（FFI 填
  0x40 字节结构，`tolua.cast(newproxy(), "Rainbow::InputEvent")` 后改写 userdata payload 指针；
  `type=4/5`、`+0x2A` 使用 SDL `InputKeyCode`、`+0x38` 是 up 标志）。`text` 逐字符映射成 SDL 键码
  tap。真机实测（2026-12-19，大厅）：`Escape` 打开/关闭 `SettingV2AutoGen`；GRoot KeyDown 探针
  收到 `keys=["1","8","0"]` → 49/56/48，`text="1.8"` → 49/46/56。合成事件 `char=0`，无
  `WM_CHAR`/IME，且大厅 ESC 开关面板的原生监听不走 Lua 监听；世界内玩法轮询
  （`pcCtrl:GetKeyDown(27)` → `AccelKey_Escape`）是否经 `OnInputEvent` 更新未单独验证。
- `via="win_post_message"`：Windows / Wine 专用。在游戏进程内用 FFI 加载 `user32.dll` /
  `kernel32.dll`，找当前进程可见窗口（`EnumWindows` + pid/可见，回退前台/活动窗口与
  `FindWindowA("noace.exe")`），发 `PostMessageA(hwnd, WM_KEYDOWN=0x100 / WM_KEYUP=0x101, vk,
  lParam)`；键名映射 Windows VK，lParam 含 `MapVirtualKeyA` 扫描码、扩展键 bit24、up 的
  bit30/31。非 Windows/Wine 返回 `TOOL_UNAVAILABLE`。真机实测（Wine，窗口 `0x10066`）：
  `Escape` 打开并关闭 `SettingV2AutoGen`；`keys`/`text` 探针命中与 engine 相同（49/56/48 与
  49/46/56）。`text` 只有 US 布局 ASCII 键码（无 IME）；按 `keyboard_input_chain.md` §7.6，
  `PostMessageA` 不更新 `GetAsyncKeyState/GetKeyState/RawInput`。
- `via="lua"`：不走原生事件，手动触发链路上的 Lua 事件：按 key id 升序对
  `MiniUIEventDispatcher.key2Type` 中 `UIEventType_KeyDown/KeyUp` 的监听构造伪 context
  （`getType`/`getDataValue`/`preventDefault`/`stopPropagation`/`captureTouch` 等）并调
  `MiniUIEventDispatcher:response(GRoot, key, ctx)`，遇 `stopPropagation` 提前结束；若
  `UGCCommon` 的 GRoot 监听未安装则回退直接调 `UGCCommon:KeyCodeEvent(code, isDown)`。
  真机实测（2026-12-19）：`keys=["1","8","0"]`、`text="1.8"` 命中 GRoot 探针，并触发临时
  `UGCCommon:RegKeyboardEvents` 回调 12 次 down/up（49/56/48 与 49/46/56）——就是
  `SettingNumberInput` 数字面板用的键码链。它不触发原生 `GObject:on` 监听和玩法轮询，因此大厅
  ESC 开关 `SettingV2` 这类原生快捷键要用 engine 或 win_post_message；返回 `events`/`listeners`
  计数。

三条路径都无 `delay_ms` 参数：命令同步派发，多键按数组顺序执行；真 `GTextInput` 打字用
`act op=set`（`text` 是键码 tap，不是 IME 字符输入）。

`action=act op=back` 只调 `MiniUIManager:OnAccelKey_Escape()` 弹 FGUI 历史帧，**不等于按 ESC 键**：
它不会触发引擎的全局快捷键（场景编辑器 `SceneEditor_AccelKeyEsc`、世界内 `AccelKey_Escape`）。
要呼出 ESC 菜单/触发全局快捷键请用 `action=key key="Escape"`。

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

## 场景编辑器（UGC）的实测约束（1.61，2026-12-19）

- **数字属性输入框（宽/高/x/y 等）不吃 `op=set notify`，但可以用键盘输入**：`*_input_txt`（如
  `width_input_txt`）只是显示节点，`op=set` 写下 text 只改显示值，节点实际尺寸/坐标不变
  （属性面板刷新时也会把显示值改回 attrs）。真正提交路径：
  1. 点 `*_input_mask`（如 `width_input_mask`）→ `PropertyLabelArrange:ShowNumberInputPanel`
     打开九宫格 `SettingNumberInput`：`btnList` 是数字/`.`/`-`，`backBtn` 删位，`numText` 显示当前串
     （初值是当前值，如 `55`）。`RegisterEvent` 用 `UGCCommon:AutoRegKeyboardEvents` 监听
     数字/小数点/负号/BackSpace：先发 `fgui action=key keys=["BackSpace","BackSpace"]`
     清掉旧数字，再 `keys=["1","8","0"]` 或 `text="180"`（不要在旧值后面直接追加；
     默认 `via="engine"` 或 `via="lua"` 都能送 SDL 数字键码）；
  2. 点 `numberInputMask` 提交 → `PropertyUIMain:OnMaskPanelClick` 派发
     `set_ui_input_number_result`，按节点的 `customData`（`width`/`height`/`x`/`y`/`rotate`/
     `widthToParent`…）落到 `set_ui_attr_size_ctl` 等消息；
  3. 或直接点步进按钮 `width_add_btn`/`width_sub_btn`（`height`/`x`/`y` 各有 `_add_btn`/`_sub_btn`），
     每点一次立即生效 ±1。
  同一套弹出键盘也被 `PropertyPictureStyle` / `PropertyLabelStyle` 的数值项复用
  （`quick_btn_show_inputNumber` → `TOGGLE_NUMBER_INPUT`，ownerKey=`NUMBER_INPUT_OWNER`）。
- **新元件默认落在画布中心，并嵌套进当前选中的元件**：`UIEditorModel:addNewNode` 以
  `getCurrentNodeData()` 作为父节点（`param.baddchild` 控制）；每个元件的根外面套一层
  `GComponent`，名字是 `<id>_outC`（`UIEditorComponentNode:createRootNode`），所以连续在选中
  节点下添加会串出多层 `*_outC`。要加到最顶层：先点画布空白处清空选中（`UIEditorModel:setCurrentNode()`
  无参）再添加；模板窗口的 `checkbutton` 默认勾选「添加到选中节点」（`isAddChild=true`），
  取消勾选后 `QuickAddNode:OnAddTemplate` 传 `isAddToRoot=true`，模板挂到根上。位置默认画布中点。
- **资源改名输入框的回显可能被截断**：`MINIUIMessageBox:ShowRenameBox` 把完整名 `setText` 到
  `edit`（GTextInput），代码里没有截断；窄控件上中文是宽字形，回显可能只剩前 7 个字符
  （如「FGUI试作界」），但 `getText()` 与保存值是完整的「FGUI试作界面」。不要按回显判断写丢：
  看 `op=set` 返回的 `text_after`、snapshot 的 `text`，或保存后看列表里的名字。
- **旧 ref 会过期**：`fgui action=wait|act|shot` 的 `target` 用最新 `find`/`snapshot` 返回的整条
  `{ref, path}`；只给旧 `ref` 回 `STALE_REF`（`resolve` 会先按 path，再按 uid 全树搜）。
  截图要等图回来时，`fgui action=shot` 默认 inline 已经把 PNG 作为图像块随同一次返回，文本信封里
  `pending=false`；只有 `inline=false` 才是两阶段（先 `pending=true`，再由调用方轮询 `path`/`fallback_path`）。
