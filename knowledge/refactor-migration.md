# miniworld-mcp 2.0 迁移说明

本文档记录 2.0.0 相对旧版 MCP 协议的破坏性变更、架构变化和开发流程，2.1.0 的参数对齐见「2.1.0 变更」，3.0.0 的门面合并见「3.0.0 变更」，3.1.0 的表面修复与安全加固见「3.1.0 变更」，3.2.0 的错误语义与大结果收敛见「3.2.0 变更」，3.3.0 的方块工具重写见「3.3.0 变更」。完整的工具面兼容契约见 `knowledge/compat-map.md`。

## 2.0 工具面

3.0.0 的 `tools/list` 总计 **47 个工具**：33 个门面加 14 个独立工具（含 2 个宿主侧文件工具）。底层仍注册 **106 个原生工具**（`tool_defs.TOOL_DEFS`）和 **68 个桥接工具**（`contract/official_catalog.json` 中 `surface == "bridged"` 的条目），由 `merged_tools.py` 按选择器转发。

另有 **14 个官方名**折叠成适配行。它们保留在兼容映射里，但不会出现在 `tools/list`，调用方需要按 `knowledge/compat-map.md` 换成对应的原生工具。

工具数量不再靠文档手工维护。`tools/check_docs.py` 从 `tool_defs.py` 和官方目录读取真实数字，任何文档里的计数过期都会让 `tools/check.sh` 失败。

## 破坏性变更

### 1. MCP 服务器默认绑定地址 (P3 安全)

- **以前**：绑定 `0.0.0.0:11460`，局域网或远程客户端可以直接连接。
- **现在**：默认绑定 `127.0.0.1:11460`，只监听本机。
- **恢复远程访问**：在 `config.json` 设置 `host`/`port`，或用环境变量 `MINIWORLD_MCP_HOST=0.0.0.0`、`MINIWORLD_MCP_PORT=11460` 覆盖（旧名 `MWRC_MCP_HOST`/`MWRC_MCP_PORT` 仍兼容）。

> 这个插件暴露 `exec_code` / `exec_ugc_code` 任意代码执行能力，默认收口到回环地址是有意的安全改进。确实需要远程使用时，请先确认网络环境可信。

### 2. 工具错误返回格式 (P1)

- **以前**：分发失败返回普通结果 `{"success": false, "result": "..."}`，客户端要在成功响应里检查 `success`。
- **现在**：`success` 不是 `true` 的结果统一变成 MCP tool error，协议层带 `isError: true`。结构化内容仍保留 `success` 和 `result`，并增加一个机器可读的 `error` 对象，字段为 `code`、`message`、`outcome`、`retryable`、`upstream_code` 和 `upstream_message`。

工具内部的业务结果（例如 `save_component_code` 的校验失败）仍然以 `{"success": false, ...}` 返回，只是外层信封会映射成 `isError: true`。依赖旧格式解析的提示词可能需要调整。

### 4. 成功结果的文本块改为可读渲染

`structuredContent` 不变，仍是 `{"success": true, "result": <payload>}`。变化只在模型直接读到的 `content[0].text`：

- 小结果输出完整的美化 JSON（缩进换行），不再是一行紧凑 JSON；
- 大结果输出摘要（关键字段、条目数）加一段预览，末尾提示完整数据在 `structuredContent`；
- 字符串结果（例如组件源码）原样返回，不再加 JSON 引号；
- 失败结果仍保持 `CODE: message` 文本和 `isError: true`。

需要旧格式的客户端可以设置 `MINIWORLD_MCP_TEXT=json`（旧名 `MWRC_MCP_TEXT` 兼容）；`summary` 则强制所有成功结果都走摘要。渲染只发生在 MCP 传输层，游戏和 `client.lua` 的返回值不变。

### 3. 折叠工具名不再注册

`set_node_props`、`set_transform`、`array_add_item` 等 14 个旧名不再出现在 `tools/list`。迁移方法写在 `knowledge/compat-map.md` 的适配表里，每个旧名都对应一个可直接调用的新工具。

### 5. 官方参数补齐

官方目录的 118 条记录里有 8 个同名工具带项目缺少的参数，现在都已接受，底层 handler 仍是 137 个，对外门面是 43 个：

| 工具 | 新增参数 | 行为 |
|---|---|---|
| `create_script_component` | `attach_to_world` | true 且 scope=world 时整次调用委托官方 `ComponentAssetTools`（挂世界节点 + 保存 world rule） |
| `create_ui_project` | `keep_open` | 无头创建后不关闭工程，可直接 `add_ui_node` |
| `create_ui_project` | `template` | 用官方内置布局模板；带该参数时委托官方 `EditorProjectAssetTools` |
| `create_preset_batch` | `name_prefix` | 无名称的项命名为 `前缀_预设id` |
| `create_preset_batch` | `allow_open_editor` | 转发为 `create_args.open_editor`，允许预设步骤打开编辑器 |
| `list_blueprints` / `place_blueprint` | `type` | `blueprint_type` 的官方别名 |

`create_trigger_component.open_editor` 也按官方改为必填（handler 本就只接受 `true`，省缺时从协议层直接拒绝）。两条委托路径在官方模块缺失时返回 `TOOL_UNAVAILABLE`，其余参数仍走原生实现。

## 架构变化（对使用者透明）

| 组件 | 以前 | 现在 |
|---|---|---|
| `plugin.py` | 大量手写工具闭包 | 数据驱动 `tool_defs.py` 加 handler 工厂 |
| `request_manager.py` | 模块级全局状态 | `RequestManager` 类，负责订阅、退订、日志和取消 |
| `client.lua` | 手写单文件 | `src/lua/` 多个模块拼接出的构建产物 |
| 官方工具 | 未接入 | 68 个桥接工具在游戏进程内运行，schema 来自官方目录 |

修复的旧 bug：`ScriptSourceType.DevTrigger = (2,)`（一元组）改成 `2`。

## 为什么不走游戏内置的 HTTP MCP

插件不通过游戏内置 MCP 的 HTTP 端口（默认 `localhost:7800`）通信。这个边界是设计选择，不是临时缺口：

1. 端口、鉴权和生命周期由游戏控制。旧版本或未启用 MCP 的客户端上，插件不能假设这个服务存在。
2. 多一次 HTTP 跳会多出超时、重试和错误映射三层边界。插件需要统一的 `isError` 语义和固定超时，直接调用更容易保证。
3. 插件独有的能力（组件脚本、调试日志、MWRC 集成）根本不在官方目录里。

2.0 的桥接仍然遵守这个边界。`src/lua/21_bridge_dispatch.lua` 在游戏进程内直接调用官方模块的 `run(args)`，参数按官方 `inputSchema` 校验，schema 数据由 `tools/gen_official_contract.py` 生成到 `src/lua/21_tool_contract.lua`。整个过程不经过官方 HTTP 服务。

UI 编辑器工具集（官方模块 `luascript.ugc.mcp.tools.UINodeTools`）也通过同一层桥接注册。旧版游戏没有这个模块时，工具仍然可见，调用会返回 "UINodeTools module not available" 错误，插件本身不会崩溃。

## 开发流程

### Lua 侧

`client.lua` 是构建产物。MWRC 热重载只监听这个文件，所以不要直接编辑它。改游戏端逻辑请编辑 `src/lua/` 下的模块，然后运行：

```bash
python tools/build_client.py   # 拼接 + 语法校验 + 写回 client.lua
```

构建顺序是 `00_util`、`01_registry`、`02_session`、`10_tools_query`、`11_tools_prefab`、`12_tools_node`、`13_tools_component`、`14_tools_asset`、`15_tools_preset`、`16_tools_validation`、`17_tools_blueprint`、`18_tools_debuglog`、`21_tool_contract`、`21_bridge_dispatch`。跨模块共享符号通过拼接产物里的 `M` 表传递：模块内 `M.xxx = ...` 导出，依赖方用 `local xxx = M.xxx` 导入。

### Python 工具契约

工具定义在 `tool_defs.py` 的 `TOOL_DEFS` 表。修改参数或新增工具后，用测试文件自带的生成器刷新基线：

```bash
python tests/test_tool_snapshot.py    # 写回 tests/tool_snapshot.json
python -m pytest tests/ -q
```

`tests/test_tool_snapshot.py` 是唯一快照生成器。它覆盖 43 个对外工具的 name、selector、target、参数、schema 哈希和 annotations，并验证运行时 `tools/list` 与快照一致；底层 69+68 个 handler 由 `test_contract.py` 锁定。

### 官方契约

官方工具的 schema 和折叠关系落在 `contract/official_catalog.json`。需要重新提取时：

```bash
python tools/gen_official_contract.py          # 重新生成 JSON 和 Lua 数据表
python tools/gen_official_contract.py --check  # 只校验，不写文件
```

`--check` 始终验证 Lua 表是否由 JSON 纯派生。设置了 `MINIWORLD_MCP_DUMPS`（旧名 `MWRC_DUMPS` 兼容）时，它还会从 dump 重新提取并逐字节比较；没设置时跳过 dump 部分，离线仓库仍可校验这一对文件。

### 文档检查

```bash
python tools/check_docs.py
bash tools/check.sh
```

`tools/check_docs.py` 检查 `knowledge/` 下的 Markdown 文件和 `README.md` 里的路径引用与工具计数。它已经接入 `tools/check.sh`，在 ruff、pytest、客户端构建和官方契约检查之后运行。

## dump 布局

`MINIWORLD_MCP_DUMPS`（兼容旧名 `MWRC_DUMPS`）指向反编译客户端 dump 的根目录。仓库里不记录机器相关的绝对路径，也不保留 dump 副本或硬链接。

文档里的 dump 路径都相对这个根目录：

- `luascript/api_init.lua`：客户端 Lua 入口。
- `luascript/services/`：44 个游戏服务模块。
- `luascript/ugc/`：UGC 框架、触发器和组件逻辑。
- `luascript/ugc/mcp/mcpserver.lua`：官方 MCP 注册入口。
- `luascript/ugc/mcp/tools/`：官方工具实现。

旧版文档提到的扁平函数表 genv.txt 不在当前 dump 中，已从路径列表移除。

没有设置 `MINIWORLD_MCP_DUMPS`（旧名 `MWRC_DUMPS` 兼容）时，依赖 dump 的测试和 `tools/check_docs.py` 会明确跳过 dump 引用，仓库内的路径仍然照常校验。这样离线 checkout 不会因为缺 dump 而误报。

## 工具数量口径

`mcp_tools_design.md` 里的分类统计只统计底层原生 handler，所以合计是 106。底层 handler 面是 174，等于 106 个原生工具加 68 个桥接工具；对外 `tools/list` 是 47 个门面/独立工具（含 2 个宿主侧工具）。任何地方要写总数，都以 registry 为准，不再维护第二套手写数字。

## 2.1.0 变更

- 8 个官方同名工具的官方参数全部接受（`attach_to_world`、`keep_open`、
  `template`、`name_prefix`、`allow_open_editor`、`type`），底层 handler 仍是 174 个，对外门面 47 个。
- `create_trigger_component.open_editor` 改为必填，与官方 schema 一致；
  这是 2.1.0 唯一的破坏性变更，省略该参数的调用会得到 `INVALID_PARAMS`。
- `attach_to_world` 与 `template` 通过 `M.official_tool` 委托官方模块，
  官方模块缺失时返回 `TOOL_UNAVAILABLE`。
- 版本号同步到 `manifest.json`、`pyproject.toml` 与 `uv.lock`。

## 3.3.0 变更

方块工具重写，**破坏性**：

- `world_block` 从「读+写」收窄为只读门面：`action=get|region|find|catalog|icon`。
  新增区域读取（palette/heightmap/grid）、按 id 找位置、方块目录（含描述与 icon key）
  与方块图标/形状查询。
- 新增写入门面 `world_edit`：`action=set|fill|replace|clear|clone|apply|undo|status`。
  旧的 `world_block(action=set|destroy|fill)` 调用不再有效：`set`/`fill` 改到 `world_edit`，
  `destroy` 并入 `clear`。
- 去掉 `confirm`：所有方块写操作都不再要求 `confirm=true`，旧调用里多余的 `confirm`
  参数会被门面的 unknown-parameter 检查拒绝。
- 写入路径可选：`path=native`（默认，`CurWorld` 当帧写）、`area`（`AreaManager`
  区域批量，晚帧生效，用 `settled` 回报回读结果）、`service`（UGC 框架过滤）、
  `auto`（超过 4096 格选 area）。
- 新增撤销：`world_edit(action=undo)`，写前快照进日志（8 步 / 262144 格上限），
  `snapshot=false` 可关闭；不再提供手动 save（区块由游戏保存）。
- 新增切片任务：大范围写按 `slice_ms`/`max_cells` 分段，`pending` 回 `job_id`，
  `world_edit(action=status)` 推进，批大小按实测耗时自适应，进度写游戏内提示。
- 工具面计数：47 个工具（33 门面 + 14 独立）、106 原生 + 68 桥接共 174 handler。

## 3.2.0 变更

- 错误语义拆分：业务失败（`INVALID_PARAMS`、`CONFIRM_REQUIRED`、`NOT_FOUND`、
  `VALIDATION_FAILED`、`REVISION_MISMATCH`、`SESSION_UNAVAILABLE`、
  `TOOL_UNAVAILABLE`、`UNKNOWN_TOOL`、`EXEC_FAILED`）仍是正常工具结果，
  `isError=false`，带 `success=false` 和结构化 `error`；只有传输/执行失败
  （`CLIENT_DISCONNECTED`、`TIMEOUT`、`UPSTREAM_ERROR`、`INTERNAL_ERROR`、
  `RAW_LOADER_MISSING`）标 `isError=true`。
- 错误码来源收敛：`contract/error_codes.json` 是 Python 的闭集与
  transport/business 划分；Lua `make_error` 在未显式传 code 时按
  “required/provide→INVALID_PARAMS、not found→NOT_FOUND、其余 EXEC_FAILED”
  分类，结构化 `error.code` 不再依赖 Python 文本前缀回推。
- `list_component_types` 默认只返回组件名（`detail=names`），全量 schema
  需要 `include_schema=true`；`read_debug_log` 的 `_debug_cache_keys`
  改为 `include_cache_keys=true` 才返回。
- 删除操作收敛到 `delete_asset`：新增 `kind=node|component|ui_node`，
  `prefab_node`/`node_component`/`ui_node` 不再含 `remove`，这些门面不再被
  整体标成 destructive；`skill`/`timeline` 也移除了重复的 `delete`。
- `exec_code` 与 `exec_ugc_code` 统一返回 `{returns = [...]}`（全局模式不再
  只返回第一个值），`exec_lua` 的两种 mode 具有相同结果形状。
- 版本号同步到 `manifest.json`、`pyproject.toml` 与 `uv.lock`。

## 3.1.0 变更

- 修复门面联合 schema 丢类型：同名参数在所有目标上声明一致时保留
  `type`/`items`/`enum` 等校验键，描述合并去重；`prefab_node` 等高频工具
  不再是“无类型参数”。所有门面的 description 自动附带每个 selector 的
  必填参数清单。
- 14 个官方折叠名现在可调用：Lua 分发注册别名（`array_*` 注入对应
  `action`），MCP 中间件把旧名改写为门面/独立工具；`tools/list` 仍只有
  47 个工具。
- 安全：`MINIWORLD_MCP_TOKEN` 启用 Bearer 鉴权（旧名 `MWRC_MCP_TOKEN` 兼容）；Host/Origin 防护默认开启；
  非回环绑定无 token 时拒绝启动。`exec_lua mode=global` 默认关闭，需
  `MINIWORLD_MCP_ALLOW_GLOBAL_EXEC=1`（旧名 `MWRC_MCP_ALLOW_GLOBAL_EXEC` 兼容）且 `confirm=true`，注解改为
  `openWorldHint=true`。
- 门面行为：`prefab_session open` 只在探测明确报告 `memory_ready=false`
  时返回 `NOT_FOUND`，传输失败继续调用 `open_prefab`；移除 `ai_tree` 的
  额外预探测；finalize 重试只在“must be finalized”文本出现时触发；缺失
  目标工具只禁用一个 selector，不再令插件加载失败。
- 审计日志对超过 160 字符的参数只记长度标记，避免 Lua 源码整段落盘。
- `RequestManager._pending` 改为显式锁，`_closing` 改为 `threading.Event`，
  shutdown 后到达的请求立即返回 `CLIENT_DISCONNECTED`。
- 版本号同步到 `manifest.json`、`pyproject.toml` 与 `uv.lock`。

## 3.0.0 变更

- `tools/list` 从 120 个逐操作工具收窄为 47 个：33 个门面加 14 个独立工具（含 2 个宿主侧工具）。
  底层 106 原生与 68 桥接 handler 仍注册在游戏内，由门面按
  `action`/`kind`/`section`/`target`/`source`/`detail`/`domain`/`mode` 转发。
- 旧工具名不再出现在 `tools/list`；门面映射见 `knowledge/compat-map.md` 的
  Facade map。门面按目标 schema 校验必填与未知参数，并在成功结果回显
  `action` 与 `target_tool`。
- 运行时修复：`set_property` 按 SceneData 类型校验；空 prefab 自动建根；
  `delete_prefab` 同时清理库、资源索引与当前会话；`list_resources` 跨库去重；
  缺失 prefab 打开返回 `NOT_FOUND`；`remove_ui_node` 缺 `confirm` 返回
  `CONFIRM_REQUIRED`；`save_component_code` 返回保存摘要；AI `save` 自动
  finalize；UI 工程在批量验收中按资源处理；`read_debug_log` 提示改为可操作。
  `screenshot_prefab` 退役。
- 版本号同步到 `manifest.json`、`pyproject.toml` 与 `uv.lock`。
