# MiniWorld 1.61.0 — runtime UI map (drive-verified with ui-agent)

Captured 2026-12-16 on instabox-app-testing (wine, 1280×720, account 2089540493).
Every path below is a `fgui action=snapshot` path from `FGUI_STRATA_OUTMAP` downward; screenshots and the raw
trees are in `evidence/2026-12-16/`.

## Root layout

`GRoot` (ref 517, 1280×720) has six strata, children of the root in this order:

| path | name | role |
|---|---|---|
| 0 | `FGUI_STRATA_BACKGROUND` | backdrop |
| 1 | `FGUI_STRATA_OUTMAP` | every lobby / non-world screen |
| 2 | `FGUI_STRATA_INMAP` | in-world HUD and panels |
| 3 | `FGUI_STRATA_PERMANENT` | always-on layers |
| 4 | `FGUI_STRATA_DIALOG` | modal dialogs, load loops |
| 5 | `FGUI_STRATA_TOOLTIP` | tooltips, tips |

`fgui action=screen op="list"` returns these six with refs, rects and child counts.

## Lobby screens (stratum 1)

| Screen | frame | key nodes (path · name) |
|---|---|---|
| Login | `login_homepageAutoGen` (1/0) | `1/0/5` `btn_into_login` (270×68), `btn_security` |
| Hub | `HomePageAutoGen` (1/0) | `1/0/13` `btn_workShop`, `1/0/14` `btn_mutiplayerLobby`, `1/0/15` `btn_myGame`, `1/0/16` `btn_sanboxonline`, `1/0/7/0` `btn_friend`, `1/0/7/1` `btn_dynamics`, `1/0/9` `upperright`, `1/0/18` `bottomright`, `1/0/19` `bottomleft` |
| Map library | `NewArchiveLobbyMainAutoGen` (1/0) | `1/0/17/0/0/2` `m2_archiveList` (cards), `1/0/17/0/0/9..12` `m2_totalTabBtn`/`m2_myselfTabBtn`/`m2_downloadTabBtn`/`m2_collectTabBtn`, `1/0/6..14` `m2_playRecordBtn`/`m2_rentBtn`/`m2_archiveSlotBtn`/`m2_svrBackBtn`/`m2_modPackageBtn`/`m2_uploadBtn`, `1/0/20/3` `btn_createWorld` |
| Create · mode picker | `ChooseGameplayFrameAutoGen` (1/1) | `1/1/4` `m2_packCardsList` — 冒险 / 创造 / 创作工具 cards; `1/1/23` `m2_closeBtn`; `1/1/24` `m2_importCompressWorld` (选择存档文件夹) |
| Create · UGC version | `CreateWorldAutoGen` (1/2) | `1/2/7` `ParamFrame2` (2.0), `1/2/8` `ParamFrame1`, `1/2/9` `ugcmodelselectview` (`ugc2`, `ugc3`), `1/2/10` `ParamFrame3` (3.0), `1/2/11` `Start` (开始创作), `1/2/12` `CloseBtn` |
| Create · classic world | `CreateWorldFrameAutoGen` (1/1) | `1/1/6/2` `m2_nameInputText`, `m2_createTerrainBtnList` (随机/平坦/地形码), `m2_flatTerrainList`, `m2_startGameBtn`, `m2_createInfoNode` |
| Mods | `ModPackageMgrMainFrameAutoGen` (1/2) | `0/5` `project_btn`, `0/9` `my_create_mod_btn`, `0/10` `buy_mod_btn`, `0/11` `atelier_btn`, `0/12` `publishBtn`, `1/*` `template_item` cards |
| Map detail | `NativeArchiveDetailCardAutoGen` (1/1) | `1/1/8` `m2_closeBtn`, 打开地图 / 创建房间, 备份 |

## In-world HUD (stratum 2)

| Frame | key nodes |
|---|---|
| `PlayMainFrameAutoGen` (0/0) | root overlay of the play scene |
| `MainInterfaceAutoGen` (0/6) | `0/6/38` `settingBtn`, `0/6/39` `moreBtn`, `0/6/40` `chatBtn`, `0/6/44` `hpBar`, `0/6/17..22` quick/ride/action/appearance/pet buttons, `0/6/57` `midBottomComponent` (hotbar) |
| `MainInterfaceOperate` (0/1) | `0/1/2` `rocker`, `0/1/4` `useBtnComp`, `0/1/6` `jumpBtnComp` |
| `miniMap` (0/5) | `0/5/7` `title_time`, `0/5/8` `title_location`, trace/position layers |
| `GameWaterMarkAutoGen` (0/2) | `0/2/1` `m2_leftfont` (uin/watermark) |
| `StoreInGameCastAutoGen` (0/3) | in-world cast/store banner |
| `DeveloperUIRoot` (0/4) | developer overlay root |

Panels opened from the HUD:

| Panel | frame | nodes |
|---|---|---|
| 系统设置 | `SettingV2AutoGen` (stratum 4, 2/0) | `2/0/5` `exit_btn`, `2/0/6` `recover_btn`, `2/0/7` `customer_btn`, `2/0/8` `suggestion_btn`, `2/0/9` `notice_btn`, `2/0/10` `account_btn`, `2/0/15` `m2_tip_txt` |
| 右侧更多 | `InMapMoreMainAutoGen` (2/0) | `2/0/2` `btn_photo`, `2/0/3` `btn_record`, `2/0/4` `btn_play`, `2/0/8` `btn_shop`, `2/0/9` `btn_viewSet` (主视角), `2/0/10` `btn_dress`, `2/0/12` `btn_hiddeui` (隐藏UI), `2/0/14` `btn_close` |

## Driving notes

- Prefer `fgui action=hit x=… y=…` at a node's rect centre to find the object a real touch lands on, then click
  that object. Examples: the hub card only opened on its `n52` image; the 3.0 dialog only closed on the
  `m2_closeBtn` button itself.
- Full-screen `*_mask` / `*_guide` components stay on top with `visible=true`; if clicks vanish, snapshot
  the top strata and look for one, or use `fgui action=act op="back"` (routes to
  `MiniUIManager:OnAccelKey_Escape`).
- `fgui action=shot scope="ui"` is the composited FGUI frame; `scope="screen"` uses
  `Snapshot:doSnapshotWithCompress` and honors `hide_ui=true` to capture without FGUI; both default to
  `GRoot:getSize()` dimensions.

## 可视化代码编辑器（触发器）— GRoot 直接子节点

打开方式：`SceneEditorMainframeAutoGen/editorToolFrame/rightFrame/btn_vscode`（`3/15/1/0`）。
**必须按 ref 点按钮本身**，用 `fgui action=hit` 会落到图标子节点、事件不触发，视图就不会创建。

| path | 节点 | 说明 |
|---|---|---|
| `7` | `VisualCodeMainViewAutoGen` | 编辑器根，33 个子节点 |
| `7/0` | `stageLayer` | 画布：`AddTemplate`、`AddEventBtn`、`BlockRootNode` |
| `7/0/3` | `BlockRootNode` | 触发器块都在这里；块内 `blockName`、事件槽、动作槽 |
| `7/19` | 左侧选择器 `ugcselector` | 事件/动作/取值面板（点 `AddEventBtn` 或块内加号后出现） |
| `7/33` | `UGCSelectorMainAutoGen` | 面板本体：`blockList` 里每个条目是可点的行 |
| `7/2` | `scriptEdit` | 脚本输入层 |
| `7/6` | `closeBtn` | 关闭编辑器 |
| `7/8` `7/9` | `readModeBtn` / `ArrangeModeBtn` | 只读 / 排列模式 |
| `7/12` `7/13` | `backBtn` / `forwardBtn` | 撤销 / 重做 |
| `7/14` | `playBtn` | 在编辑器内试运行 |
| `7/15/2` | `actorName/name` | 当前触发器组名（默认「触发器组 1」） |

`fgui action=snapshot root="all"` 会遍历 `ui.roots()` 暴露的所有根（`groot`、`miniuiscene`、`fgui`），
路径前缀是根名；当前的触发器编辑器就在 `groot` 下，不需要额外根，但这个参数能兜住
「UI 挂到另一个 MiniUI scene」的情况。
