# 2026-12-16 — in-game drive of MiniWorld 1.61.0 with ui-agent

Client: **1.61.0 (171233)** — login screen top-left, `shots/01-login-network-dialog.png`;
`LuaInterface:getCltVersion()` returns build `81152`.
Stack: new MWRC (IAT `lua_pcall` loader) + `ui-agent` on `127.0.0.1:11461`.
Every UI action below went through `ui_snapshot` / `ui_find` / `ui_hit` / `ui_act`; no OS-level clicks.

## What the run did

| Step | Tool calls | Evidence |
|---|---|---|
| Dismiss the "网络较差" modal by text | `ui_find text=以后再说` → `ui_act click` → `ui_wait gone` | `shots/01` |
| Enter the hub | `ui_find text=进入游戏` → click (270×68 button, ref 536) | `shots/02` |
| Hub map: 148 nodes, 6 strata, cards by name (`btn_myGame`, `btn_mutiplayerLobby`, `btn_sanboxonline`, `btn_workShop`) | `ui_snapshot filter=interactive` | `json/hub-interactive.json` |
| Open the map library | `ui_hit 800,320` → hit `btn_myGame/n52` → click (the button itself did nothing) | `shots/02` |
| Library map: `NewArchiveLobbyMainAutoGen` (my maps, tabs, 发布作品) | `ui_snapshot` | `json/lib2.json`, `json/cards.json` |
| Create flow: 选择玩法 → 版本选择 → 创作工具3.0 | `ui_hit` at each card, click its icon | `shots/04`, `shots/05`, `shots/06` |
| **UGC 3.0 creation is blocked here** | template `tablist` and `maplist` have 0 children in both frames; Start does nothing | `blocked-3.0.txt` |
| Fallback: created **UiAgentFlat**, 创造 + 地形=平坦 | `ui_act set` on `m2_nameInputText`, click 平坦, click 开始游戏 | `shots/08`, `shots/09` |
| In-world HUD map: `PlayMainFrameAutoGen`, `MainInterfaceAutoGen`, `GongNengFrame` | `ui_snapshot filter=interactive` (300 nodes) | `json/hud.json`, `shots/10` (overlay) |
| Opened 系统设置 (退出游戏/恢复默认/客服/反馈/公告/帐号) | `ui_act click settingBtn` | `shots/11`, `json/settings.json` |
| Opened the right-side menu (拍照/录像/播放器/商店/主视角/装扮/隐藏UI) | `ui_act click moreBtn` | `shots/12` |
| Switched 主视角, captured the world | `ui_act click btn_viewSet`, `ui_shot scope=screen` | `shots/13` |

## Findings that matter

1. **Click the hit-tested node, not always the parent button.** `btn_myGame` (GButton) did nothing;
   its child `n52` (GImage) opened the library. Conversely the 3.0 close button only reacted when the
   GButton was clicked, not its `n0` icon. `ui_hit` is what resolves this.
2. **Screen capture needs a size.** `Snapshot:doSnapshotWithCompress(path,-1,-1,0,0,…)` silently writes
   nothing; the tool now falls back to `GRoot:getSize()`.
3. `GTextInput:setFocus` takes a bool; the tool now passes `true`.
4. Invisible-but-touchable full-screen guides exist (`ChooseGameplayFrameAutoGen` stayed on top and ate
   clicks until `m2_closeBtn` itself was clicked).
5. `scope=ui` captures only the FGUI layer (world is white); `scope=screen` includes the 3D frame.

## UGC 3.0 blocker — resolved the same day

`g_http_root = https://shequ.mini1.cn:8081/`; TCP to 8081 times out from this box, so the 3.0 template
catalog never arrived and `Comp_NewArchiveStoreCtrl.lua:267` raised
`attempt to index local 'topPageCfg' (a nil value)` (details in `blocked-3.0.txt`).

Pointing the client at **8088** fixes it: `knowledge/redirect_shequ_8088.md` has the runtime patch
(`g_http_root`/`g_http_root_map` + an `ns_http.func` URL rewriter). After the redirect, the same 3.0
dialog lists 2 tabs and 8 templates and a map was created: **UiAgent3GrassFlat** (平坦草地) opens
`SceneEditorMainframeAutoGen`. `ugc3/` holds that run's screenshots.

**Retracted 2026-12-17**: the 触发器 editor is FGUI, not CEF — `miniui/module/ugc/visualcode/` is Lua
and `VisualCodeMainViewAutoGen` sits under GRoot at path `7` once it is really opened (the first
attempt only hit the button's icon child). See `../2026-12-17/README.md`.
