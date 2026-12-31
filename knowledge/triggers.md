# 3.0 VisualCode 组件触发器

`visualcode` 门面只编辑 **3.0 创作工具**的组件触发器（`ActorType > 999`）。
2.0 旧触发器车道（`ActorType <= 999`）会被明确拒绝；它使用另一套
`CodeBlockConfig`/`VisualCodeApiProxy`/`VCGenerateCode`，本工具不混用两套表。

## 模型

- 一个触发器是 `VCTriggerBlock`，`children.event/condition/action` 三列；
- 每个子项是 `{activate=boolean, block=VCBlock}`；
- 积木参数是 `block.messages[i].args[j]`，参数自身也有 `id`、`paramid`、`valuetype`、`check`、`value`、`enumid`；
- 3.0 保存由 `VCActor:Save()` 完成：actor/function/trigger DB、workspace.db，再走
  `ToComponentCode()` → `UGCMapResourceMgr:SaveContent` → `ComponentsMgr:ReLoadMapComponent`。

## 门面动作

| action | 作用 |
|--------|------|
| `projects` | 列出已知的 3.0 触发器组件工程 |
| `list` | 读当前画布的触发器摘要（事件/条件/动作及参数） |
| `get` | 读 `detail=triggers|tree|flat|code|all` |
| `catalog` | 分页浏览 3.0 `CmpCodeBlockConfig`；`branch` 取 event/condition/action |
| `describe` | 查 `kind=block|event|enum|param` 的 id/默认值/参数说明 |
| `create` | 新建空触发器；没有画布时可自动建一个 |
| `add` | 预处理定义 → 建块 → 插入分支 → 填参数；失败会先拔插再回滚 |
| `set` | 改名、启停、移动、写一个或多个参数 |
| `remove` | 先拔插再删除；删触发器会级联删除三条分支（需 `confirm=true`） |
| `generate` | 只预览 3.0 `Component` Lua，不落盘 |
| `save` | 保存 actor/workspace/trigger 并重新生成组件 Lua |
| `validate` | 查悬空引用、失效积木、空槽和分支类型不匹配 |
| `workspaces` / `workspace` | 列出/新建/复制/改名/激活/选择/删除画布 |
| `comments` | 列出/添加/修改/删除画布注释 |
| `open` | 在游戏内打开指定组件工程的 VisualCode 编辑器 |
| `symbols` | 列出变量、自定义消息和自定义函数，供选参数 |

## 参数要点

- `uiid`：3.0 组件 id。编辑页打开时可省略；关闭时必须提供。
- `actor_type`：`ObjType + 1000`（世界作用域 `1003`），关闭编辑器时必填。工具会拒绝
  `<= 999` 的值，避免误写 2.0。
- `workspace_id`：画布 id；默认用当前附加画布，否则用最近修改的画布。
- `add` 的定义选择：`def_id`（推荐）、`block_type` 或 `message`（面板文本片段）。
- `params`：按 message/arg 位置写值；每项可为裸值或
  `{index, message, value, enumid, valuetype}`。
- option 参数（`valuetype=5`）必须给数字枚举 id；工具会写入编辑器约定的
  “显示文本 + 数字 id”，只写裸文本会让代码生成出坏语句。
- `remove`、`workspace op=delete`、`comments op=delete` 都需要 `confirm=true`。
- 修改默认只在内存中；`save=true` 或 `action=save` 才落盘。

## 安全边界

- 删除已插入的积木时必须先 `UnPlugFromTrigger` 再 `DeleteBlockById`；
  运行时 `DeleteBlockById` 不会自动清掉 trigger 的 children 槽，否则会留下
  `(none)` 幽灵并生成 `World:SetHours()` 之类的坏代码。
- 新增积木必须走 `VisualCodeDataManager:ChangeCfgDefBeforeCreate`，与编辑器
  `VisualCodeCmdAddBlock` 一致；直接 `CreateTopBlock` 可能保留未声明的变量/消息引用。
- 编辑页打开时用 `VisualCodeMsgHandler:dispatcher(RESET_WORKSPACE, {forceBlockId=...})`
  重建舞台；结果里的 `refreshed`/`refresh_error` 表示是否真的刷新。
- 模型级编辑不进 `VisualCodeCmdManager` 撤销栈；需要撤销时在编辑器内手动操作。
- 真机操作应短暂、非阻塞；大范围扫描或阻塞调用会把游戏主线程拖到心跳超时。

## 典型流程

```text
visualcode action=create uiid=<id> actor_type=<type> name=<name>
visualcode action=add trigger_id=<trigger> branch=event def_id=1001
visualcode action=add trigger_id=<trigger> branch=action def_id=2001 params=["hello"]
visualcode action=generate uiid=<id> actor_type=<type>
visualcode action=save uiid=<id> actor_type=<type>
```

生成结果以 `local Component = {}` 开头；保存后可用
`component_code action=get component_id=<id>` 检查落盘 Lua。
