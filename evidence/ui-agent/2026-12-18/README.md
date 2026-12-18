# 2026-12-18 — in-world run through the merged `fgui` facade

Client 1.61.0(171233), wine, single MCP port `127.0.0.1:11460` (ui-agent plugin removed).
Logged in by hand (password login does work on the noace client — an earlier automated attempt
failed on the CEF input, not on auth; `SecureSession … login_flow res=missing` is logged on
successful logins too).

## Shot semantics, verified inside a world

| file | call | what it shows |
|---|---|---|
| `01-world-ui.png` | `fgui shot action=shot scope=ui` | composited frame, UI + world (973 239 B) |
| `02-world-screen.png` | `scope=screen` | same frame, `hide_ui` false → with UI (972 159 B) |
| `03-world-screen-hide_ui.png` | `scope=screen hide_ui=true` | **world only, no FGUI** (892 211 B) |
| `04-world-overlay.png` | `scope=screen overlay=true` | world + numbered red boxes, UI forced back in (888 666 B) |

`ui` and `screen` differ from `screen+hide_ui` by roughly the weight of the HUD, and the overlay
draws only when the frame includes the FGUI layer — both defects from 12-17 are gone.

## Trigger built through `fgui` only

1. hub → 开始游戏 → 地图库 → 创建新地图 → 创作工具 → 测试版(ugc3) → 开始创作 → `SceneEditorMainframeAutoGen`
2. `btn_vscode` (`fgui act`) → `VisualCodeMainViewAutoGen` at path `0/11` (33 children)
3. the canvas had been panned, so `AddEventBtn` sat at x≈-422; clicking the canvas centre
   (`ui_hit 640,360` → `fgui act`) opened the same palette
4. `当游戏创建` (`0/11/19/3/1/0/3`) → block `1_1_v179757425910004`, `blockName = 当游戏创建1`
5. block `+` (`0/11/0/3/0/5`) → action palette → 通用 header (`0/11/33/1/2/9/0/2/0/0`) → `输出日志`
   (`0/11/33/1/2/9/0/2/1/0/2`) → block gains `输出` / `日志` / `日志输出框` (`05-trigger-block.png`)

Not exercised this run: choosing 平坦草地 in the 3.0 template list (the run clicked 开始创作 before the
template was picked, so the map used the default terrain — the world in the screenshots is a forest).
The list itself works (`maplist` 8 items) once the 8088 redirect is applied after login.
