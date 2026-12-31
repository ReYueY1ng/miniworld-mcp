# 3.0 VisualCode 真机验证（2026-12-31）

目标机：`instabox-app-testing`（SSH alias，游戏 1.62.0，Wine，MWRC 11460）
3.0 世界：`27567189646221`（`TestAgent的玩法`，OpenCode=5）
工件：`s77199794506372125579328`（`世界组件1`，actor_type=1003，workspace=`c179744778510001` `触发器组 1`）

全部调用走已同步的 `miniworld-mcp` `visualcode` 门面；测试用临时触发器/画布/注释均已删除，最终组件脚本已恢复为基线。

## C1 快乐路径

`live_happy.json`（`live_happy.py`）：

- `visualcode action=create name=MCP_VISUALCODE_E2E` → trigger `v179873418410068`
- `add` event `1020001`、action `60300001`（枚举 + 字符串）、condition `60516002`（`[0,0]`）、action `3010002`（`[7]`）
- `get detail=all`：三列分别为 1/1/2，参数值保留
- `generate`/`save` 均以 `local Component = {}` 开头，含 `AddTriggerEvent`，无 `(none)`、无 `World:SetHours()`
- 枚举编码修正后生成 `Trigger:PrintTag(1, [=[VISUALCODE_E2E]=])`（不是未加引号的 `日志`）
- 条件生成 `local ret = reqdisable or (Trigger.ArrayTmp:GetTableValuesByCol(0, [=[0]=]))`
- `saved={actor:true, workspace:true, code:true}`；`component_script_path=data/w27567189646221/ugc/scene/logic/components/triggers/s77199794506372125579328.lua`
- `validate.valid=true`；清理删除返回 trigger 及 4 个子块，随后 `triggers=[]`

## C2 边界

`live_edges.json`（`live_edges.py`）：

- add 多余参数：`params[3] has no matching arg (message 1 has 2 args)`，返回 `INVALID_PARAMS`，触发器 action 列仍为空（回滚且无幽灵）
- 删除已插入 action：先拔插再删除，action 列表为空，代码无 `(none)`，无残留
- `actor_type=8` / `999` → `NOT_SUPPORTED`（2.0 拒绝）；关闭编辑器且缺 `actor_type` → `INVALID_PARAMS`
- 画布 create/rename/select/list/delete；最终 workspace 数回到 1
- 注释 add/list/delete；最终 comments=0
- `validate` 干净工作区 `valid=true`

## C4 辅助面与 UI 刷新

`live_surface.json` / `live_refresh.json`：

- `projects` 返回 `s77199794506372125579328`（source_type=102，actor_type=1003，1 个 workspace）
- `catalog`：event 230、condition 3、action 523。`condition` 只保留有 `actionName` 的可生成积木；`40019/40020/40021` 无 `actionName`，已被分类拒绝，避免生成 `nil`
- `workspace list` 1 个画布；`comments list` 0；`validate` valid（block_count=6）
- `component_code get`：`local Component = {}`，无 `MCP_`、无 `(none)`、无 `World:SetHours()`（最终基线）
- `open` 打开编辑器后 `create`/`remove` 均返回 `refreshed=true`；`get` 不带上下文也可读；随后 `ExitVisualCode(true)` 关闭

## C3 离线门禁

- `tools/check.sh`：ruff 通过，pytest **558 passed / 3 skipped**，`build_client.py --check` 通过，契约/文档计数通过，最终 `PASS`
- `tools/check_host.sh`：**7 passed**
- `tests/test_visualcode.py`：11 passed（含枚举存数字值、参数回滚、删除先拔插、参数审计）

## C5 清理

- 最终 `visualcode get` triggers=[]；workspace=1；comments=0；组件脚本无测试标记
- 真机临时脚本/JSON 在远端 `/var/tmp` 已删除；本地 `RUN_TMP` 在最终交付时删除
- 远端插件备份：`/var/tmp/miniworld-mcp-backup-20261231-160400.tgz`（若需回滚可用；不作为测试状态）
- 测试过程中切换 3.0 世界曾使游戏客户端退出一次（日志 `WorldMgr` nil）；已用 `mwctl launch` 重启并从地图库“编辑模式”重新进入，上述证据均为重启后结果

## 复跑

```bash
# 离线
memsafe 4G .venv/bin/python -m pytest tests/test_visualcode.py -q
memsafe 4G bash tools/check.sh
bash tools/check_host.sh

# 真机（在 app-testing 的 /data/workspace/mwrc-new/.venv 下）
scp evidence/visualcode-3.0-2026-12-31/live_happy.py instabox-app-testing:/var/tmp/
ssh instabox-app-testing '/data/workspace/mwrc-new/.venv/bin/python /var/tmp/live_happy.py'
```
