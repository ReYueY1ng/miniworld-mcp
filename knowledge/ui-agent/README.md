# ui-agent（已并入本插件）

这四份文档来自独立的 `ui-agent` 插件，2026-12-17 起其运行时代码作为 `fgui_*` 工具并入
`miniworld-mcp`，对外经 `fgui` facade 暴露（`action=session|snapshot|find|hit|act|wait|shot|events|screen|probe`）。

- `ui_runtime.md` — 工具契约（把 `ui_*` 读成 `fgui_*`）。
- `ui_map_miniworld_161.md` — 1.61.0 客户端屏幕地图（大厅/地图库/建图/HUD/触发器编辑器）。
- `redirect_shequ_8088.md` — 社区接口 8081 已死、需重定向到 8088 才能建 3.0 图。

证据目录在 `evidence/ui-agent/`（截图与 FGUI 树快照）。
