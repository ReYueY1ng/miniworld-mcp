# 触发器编辑 + 编辑页实时刷新（2026-12-29）

按用户要求，本轮**不做真机验证**。真实面取 `client.lua` 单块（MWRC 实际加载的形态）
在假 VisualCode 运行时上的分发结果；假运行时按游戏源码建模：触发器块持
`children.event/condition/action`，参数是可寻址的参数块，插槽会把块从
`topBlockDB` 移出，删除触发器连带删除子块与参数块。

## 分层与判据

HEAVY：新增 `trigger` 门面（7 个原生 handler）直接写 VisualCode 触发器积木图，
并要求打开中的编辑页与模型保持一致（`RESET_WORKSPACE` 全量重绘）。

| # | 判据 | 证据 | 结果 |
|---|------|------|------|
| 1 | 快乐路径：create → add(event/action/condition，带参数) → list 与写入一致；每次修改后页面收到 `resetWorkSpace` + `forceBlockId` | `happy-path.json`（`python evidence/trigger-edit-2026-12-29/happy_path.py`） | PASS：1 个触发器，event/action/condition 各 1，action 参数保留引号与换行；4 次 `resetWorkSpace` |
| 2 | 边界：未知积木引用/分支不匹配/参数越界 → INVALID_PARAMS；未知 block_id → NOT_FOUND；删触发器后 list 为空；空画布 triggers=[]；headless 缺 actor_type 被拒 | `trigger-tests.log` 中 `test_add_refuses_*`、`test_add_rejects_extra_params*`、`test_set_and_remove_report_missing_blocks`、`test_remove_trigger_*`、`test_empty_workspace_*`、`test_headless_edit_requires_actor_type` | PASS（19/19） |
| 3 | 相邻回归：ruff + 全量 pytest + client 构建一致性 + 契约重生成 + 文档计数 | `check.log`、`check_host.log` | PASS：457 passed / 3 skipped；host 7 passed；`tools/check.sh: PASS` |
| 4 | 对抗：分支与积木种类不匹配被拒；参数列表超长报错并回滚；字符串值含引号/换行原样保留 | `trigger-tests.log`、`happy-path.json` | PASS |

## 保存语义

修改默认只在内存里（`refresh` 只重建页面）；`trigger action=save` 调用
`actor:Save()`，同时落 workspace.db、trigger.db、actor.db 并重新生成 Lua。
`happy-path.json` 的 `counts` 记录保存后 `actor_save/workspace_save/code_gen`
各 1 次。

## 工具面

`tools/list` 从 41 → 42 个工具（30 门面 + 12 独立）；底层 63 → 70 原生 handler，
与 68 桥接共 138。`tests/tool_snapshot.json` 已重生成（42 条）。

## 复跑

```bash
source .venv/bin/activate
python -m pytest tests/test_trigger_edit.py -q
python evidence/trigger-edit-2026-12-29/happy_path.py
bash tools/check.sh
bash tools/check_host.sh
```

## 已知限制

- 编辑不进入 `VisualCodeCmdManager` 撤销栈（与 `Triggers2BlocksMgr` 的批量转换一致）。
- 需要 VisualCode 运行时可用：至少打开过一次触发器编辑器（否则返回
  `SESSION_UNAVAILABLE`），或在编辑页关闭时提供 `uiid` + `actor_type`
  （`create_component kind=trigger` 返回的 `actorType`，ObjType+1000）。
  `actor_type` 用于 headless 保存时重算组件作用域，不提供会被拒绝。
- 真机上的 FGUI 渲染效果、参数面板回显未验证（用户要求暂不做）。
