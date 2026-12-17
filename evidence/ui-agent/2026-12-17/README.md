# 2026-12-17 — the 3.0 editors are FGUI after all

Retracts the 2026-12-16 claim that the trigger editor is a CEF page.

`miniui/module/ugc/visualcode/` is pure Lua (`visualcodemainview/*`,
`visualcodearrangeworkspace.lua`, `visualcodedragnode.lua`), and with the editor open
`ui_snapshot` shows `VisualCodeMainViewAutoGen` as a direct child of GRoot at path `7`
with 33 children. The earlier empty snapshot was a mis-click: `ui_hit` landed on
`btn_vscode`'s icon child, so the button's own handler never ran and the view was never
created. Clicking the ref `3/15/1/0` directly opens it every time.

Driven entirely through `ui_act` (no X11):

| step | ref | result |
|---|---|---|
| open editor | `3/15/1/0` | `VisualCodeMainViewAutoGen` at path `7` |
| add trigger | `7/0/2` AddEventBtn | palette opens (3101 nodes), `7/19/3/1/0/3` = 当游戏创建 |
| pick event | `7/19/3/1/0/3` | block `7/0/3/0` with `blockName` = 当游戏创建1 |
| add action | `7/0/3/0/5` | palette, `7/33/1/2/9/0/2/1/0/2` = 输出日志 |
| pick action | that ref | block gains `0/5/2 输出` + `0/5/3/2 日志` + `0/5/4/3 日志输出框` |

Files: `01-trigger-block-fgui.png` (screen), `vc.json` (editor subtree), `blk2.json`
(the finished block).
