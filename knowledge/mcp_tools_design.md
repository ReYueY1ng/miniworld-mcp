# MCP Tools Design for UGC 3.0

本文档描述 miniworld-mcp 服务器的集成工具设计。

## 工具面（3.3.0）

3.3.0 的 `tools/list` 总计 **47 个工具**：33 个 action/kind 门面加 14 个独立工具（含 2 个宿主侧文件工具 `workspace_file`、`asset_io`）。底层仍注册 **106 个原生工具** 和 **68 个桥接工具**，桥接工具的 schema 来自 `contract/official_catalog.json`，由 `src/lua/21_tool_contract.lua` 承载，`src/lua/21_bridge_dispatch.lua` 负责分发。另有 **14 个官方名**折叠成适配行，不出现在 `tools/list`，映射见 `knowledge/compat-map.md`。本文以下按底层 handler 说明参数；对外调用方应使用 `merged_tools.py` 的门面与选择器。

## 架构

```
plugin.py (FastMCP)
    ↓ WebSocket
request_manager.py
    ↓
client.lua (Game Client, built from src/lua/)
    ↓
直接调用游戏引擎 API
(ScenePrefabMgr / ComponentsMgr / UGCMapResourceMgr / ...)
```

**不通过游戏内置 MCP 的 HTTP 端口 (localhost:7800) 通信。** 原生逻辑在 `client.lua` 里直接调用引擎 API；官方工具在游戏进程内通过桥接层调用模块的 `run(args)`。端口和生命周期不受游戏内 MCP 服务影响，错误和超时也能统一到同一套 `isError` 语义。

工具结果以 `structuredContent` 的 `{"success": true, "result": ...}` 为权威数据；模型直接读到的文本块是它的可读渲染（小结果美化 JSON，大结果摘要加预览）。`MINIWORLD_MCP_TEXT=json` 可恢复旧的一行紧凑信封。

## 核心设计原则

1. **自动会话** - 地图 ID 自动获取，首次调用时自动初始化 ScenePrefabMgr；`init_session` 只用于强制重新登录
2. **confirm 守卫** - 破坏性工具要求 `confirm=true`，缺失时返回 `CONFIRM_REQUIRED`
3. **工具统一** - 合并相似功能，减少工具数量
4. **直接实现** - 调用游戏引擎 API，不依赖可能被移除的官方 HTTP MCP；2.0 只复用官方模块和 schema，不经过 HTTP 服务

## dump 路径

文档里的 dump 引用都相对 `MINIWORLD_MCP_DUMPS`（兼容旧名 `MWRC_DUMPS`）指向的根目录。下面的参考实现路径都以 `luascript/ugc/mcp/tools/` 开头，不再保留仓库内的 dump 副本。没有设置 dump 环境变量时，`tools/check_docs.py` 会跳过这些引用，仓库路径仍然校验。

## 参考实现

游戏内置 MCP 的工具实现可作为参考，逻辑可复用：

| 工具 | 参考文件 |
|------|----------|
| Prefab CRUD | `luascript/ugc/mcp/tools/prefabtools.lua` |
| 节点操作 | `luascript/ugc/mcp/tools/nodetools.lua` |
| 组件操作 | `luascript/ugc/mcp/tools/componenttools.lua` |
| 引用操作 | `luascript/ugc/mcp/tools/refertools.lua` |
| 模板创建 | `luascript/ugc/mcp/tools/prefabtemplatetools.lua` |
| 资源创建 | `luascript/ugc/mcp/tools/assetcreationtools.lua` |
| 组件资源 | `luascript/ugc/mcp/tools/componentassettools.lua` |
| 编辑器项目 | `luascript/ugc/mcp/tools/editorprojectassettools.lua` |
| 资源管理 | `luascript/ugc/mcp/tools/resourceassettools.lua` |
| 预设 | `luascript/ugc/mcp/tools/prefabpresettools.lua` |
| 验证 | `luascript/ugc/mcp/tools/validationtools.lua` |
| 验收 | `luascript/ugc/mcp/tools/batchacceptancetools.lua` |
| 蓝图 | `luascript/ugc/mcp/tools/blueprinttools.lua` |

## 关键单例

| 单例 | 访问方式 | 用途 |
|------|----------|------|
| ScenePrefabMgr | `UGCGetInst("ScenePrefabMgr")` 或 `GetInst("ScenePrefabMgr")` | Prefab 库管理、CRUD |
| SceneProjectMgr | `GetInst("SceneProjectMgr")` | 项目树、序列化 |
| ComponentsMgr | `UGCGetInst("ComponentsMgr")` | 组件类型注册 |
| UGCMapResourceMgr | `UGCGetInst("UGCMapResourceMgr")` | 资源持久化 |
| ResourceDataMgr | `UGCGetInst("ResourceDataMgr")` | 资源元数据 |
| SceneTreeUUIDMgr | 游戏引擎内部 | UUID 生成 |
| ModPackEditorMgr | `ModPackEditorMgr:GetInstancePtr()` | Mod 定义 ID |
| WorldRuleMgr | `UGCGetInst("WorldRuleMgr")` | 世界规则、脚本挂载 |
| UGCCommon | `GetInst("UGCCommon")` | 组件 ID 生成 |
| UGCBluePrintMgrIns | 全局变量 | 蓝图管理 |

## 自动会话管理

```lua
-- client.lua 内部逻辑
local session_initialized = false

local function ensure_session()
    if session_initialized then return true end
    
    local mgr = ScenePrefabMgrLoader.Ensure()
    if not mgr then return false, "ScenePrefabMgr not available" end
    
    if not mgr.logoned then
        local uin = get_current_uin()
        mgr:LogOn(uin)
    end
    
    local owid = get_current_owid()
    mgr:PlugMapDefaultLib(owid)
    
    session_initialized = true
    return true
end

-- 每个需要地图上下文的工具调用前自动执行
local function with_session(fn)
    return function(args)
        local ok, err = ensure_session()
        if not ok then return make_error(err) end
        return fn(args)
    end
end
```

---

## 原生工具列表（106 个）

### 1. 查询工具（5 个）

#### `ping`
健康检查。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| （无参数） | | | |

**输出格式：**
```json
{
  "pong": "ok",
  "server_time": 1700000000
}
```

---

#### `mcp_status`
报告 MCP 服务器状态。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| （无参数） | | | |

**输出格式：**
```json
{
  "uin": 12345,
  "prefab_logged_on": true,
  "current_prefab": null,
  "libs": { "data/w12345/prefab/": { "count": 10 } }
}
```

---

#### `get_state`
获取当前游戏状态。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| （无参数） | | | |

**输出格式：**
```json
{
  "uin": 12345,
  "name": "玩家名称",
  "mapid": 67890,
  "mapname": "我的地图",
  "owid": 1001
}
```

---

#### `list_component_types`
列出当前运行时所有组件类型。默认只返回名称；需要属性 schema 时显式传 `include_schema=true`。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `name_filter` | string | 可选 | 组件名称子串过滤（不区分大小写） |
| `limit` | integer | 可选 | 最多返回多少项（1–1000，默认 100） |
| `include_schema` | boolean | 可选 | 返回完整属性 schema（默认 false，避免数百 KB 结果） |

**输出格式（默认 names）：**
```json
{
  "components": ["Transform", "Script"],
  "detail": "names",
  "total": 150,
  "truncated": true
}
```

`include_schema=true` 时 `components` 恢复为以组件名为键的对象，`detail` 为 `full`。
```

**实现：** `SchemaExporter:BuildComponentCatalog()`

**实现细节：**
- **调用的 API：** `SchemaExporter:GetInst():BuildComponentCatalog()`
- **参考代码位置：** `luascript/ugc/mcp/tools/schematools.lua` 第 19-42 行
- **核心逻辑：** 调用 `SchemaExporter:BuildComponentCatalog()` 获取组件目录表，支持 `name_filter` 参数进行大小写不敏感的子串过滤
- **数据来源：** `ComponentsMgr` 注册的所有组件类型，通过 `SchemaExporter` 统一导出为 JSON Schema 格式

```lua
-- schematools.lua 核心实现
local catalog = SchemaExporter:GetInst():BuildComponentCatalog()
if args.name_filter ~= "" then
    local needle = args.name_filter:lower()
    local filtered = {}
    for name, entry in pairs(catalog) do
        if name:lower():find(needle, 1, true) then
            filtered[name] = entry
        end
    end
    return { components = filtered, total = count(filtered) }
end
```

---

#### `list_scene_data_types`
列出所有 SceneData 原始类型。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| （无参数） | | | |

**输出格式：**
```json
{
  "types": {
    "Number": { "type": 1 },
    "Vector3": { "type": 2 },
    "Color": { "type": 3 }
  }
}
```

**实现：** `SchemaExporter:BuildSceneDataTypeList()`

**实现细节：**
- **调用的 API：** `SchemaExporter:GetInst():BuildSceneDataTypeList()`
- **参考代码位置：** `luascript/ugc/mcp/tools/schematools.lua` 第 44-57 行
- **核心逻辑：** 导出 `SceneTreeDefine.DataType` 中所有注册的 SceneData 原始类型
- **数据来源：** `SceneTreeDefine.DataType` 表，包含 Number/Vector3/Color/Enum/Array 等类型的定义

```lua
-- schematools.lua 核心实现
return {
    types = SchemaExporter:GetInst():BuildSceneDataTypeList()
}
```

---

### 2. Prefab 工具（6 个）

#### `list_prefabs`
列出当前地图库中的所有 prefab。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID（省略时使用当前地图） |
| `libdir` | string | 可选 | 显式指定 lib 目录（覆盖 owid） |
| `limit` | integer | 可选 | 最多返回数量（1-1000，默认 200） |

**输出格式：**
```json
{
  "libdir": "data/w12345/prefab/",
  "prefabs": [
    { "uuid": "abc-123", "name": "方块", "classType": "Block", "nodecount": 3 }
  ],
  "total": 1,
  "truncated": false
}
```

**实现：** 遍历 `ScenePrefabMgr.LibDB[libdir]`

**实现细节：**
- **调用的 API：** `ScenePrefabMgr:GetPrefabByUUID()`、`ScenePrefabMgr.LibDB`
- **参考代码位置：** `luascript/ugc/mcp/tools/prefabtools.lua` 第 385-425 行
- **核心逻辑：** 先通过 `ResolveLibDir()` 解析 lib 目录（优先使用 `args.libdir`，其次用 `mgr:GenMapDefaultLibDir(owid)`），然后遍历 `mgr.LibDB[libdir]` 获取所有 prefab
- **辅助函数：** `PrefabMeta(prefab)` 提取 uuid/name/classType/libdir/uin/version/nodecount 元数据

```lua
-- prefabtools.lua 核心实现
local bucket = mgr.LibDB and mgr.LibDB[libdir]
local list = {}
for _, prefab in pairs(bucket) do
    list[#list + 1] = PrefabMeta(prefab)
end
table.sort(list, function(a, b) return (a.uuid or "") < (b.uuid or "") end)
```

---

#### `create_prefab`
创建 prefab（统一入口）。UUID 由 SceneTreeUUIDMgr 自动生成。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID（libdir 省略时必填） |
| `libdir` | string | 可选 | 显式指定 lib 目录 |
| `name` | string | 可选 | 显示名称，默认 `new_prefab` |
| `template_id` | string | 可选 | 原生模板 ID，如 `templateBasicBlock` |
| `classType` | string/integer | 可选 | `Entity`/`Block`/`Mob`/`Item`/`Pos`/`Area`/`Empty`/`DropItem`/`Projectile`，默认 `Entity` |
| `official_cfgid` | integer | 可选 | 官方模板 cfgid（通过 SceneProjectMgr:CreateProjectByOfficialTemplate） |
| `official_mod_type` | string | 可选 | 官方 mod 类型（与 official_cfgid 搭配，如 `item`） |
| `official_fallback_template_id` | string | 可选 | 官方模板无 prefab 时的回退模板 ID |
| `official_fallback_classType` | string | 可选 | 回退创建空 prefab 时使用的 classType |

**输出格式：**
```json
{
  "prefab": {
    "uuid": "abc-123",
    "name": "方块",
    "classType": "Block",
    "nodecount": 1
  },
  "created_from_template": true,
  "created_from_official": false,
  "used_official_fallback": false
}
```

**实现：**
- 有 official_cfgid → `SceneProjectMgr:CreateProjectByOfficialTemplate(modType, cfgid)`
- 有 template_id → `SceneProjectMgr:CreateProjectByTemplate(template_id)`
- 其他 → `SceneProjectMgr:NewPrefab(true, classType)`

**实现细节：**
- **调用的 API：** `SceneProjectMgr:NewPrefab()`、`SceneProjectMgr:CreateProjectByTemplate()`、`SceneProjectMgr:CreateProjectByOfficialTemplate()`、`ScenePrefabMgr:AddPrefab()`、`SceneProjectMgr:AddProject()`、`ScenePrefabMgr:OnPrefabCreated()`
- **参考代码位置：** `luascript/ugc/mcp/tools/prefabtools.lua` 第 565-664 行
- **核心逻辑：**
  1. 通过 `ResolveClassType()` 将字符串 classType（如 "Block"）转换为 `ObjType` 枚举值
  2. 通过 `ResolveModType()` 将字符串 official_mod_type 转换为 `Mod_*` 枚举值
  3. 根据参数选择创建方式（official → template → 空 prefab）
  4. 调用 `ApplyPrefabName()` 设置名称，同步更新 root 节点和 BlockEdit.name
  5. 调用 `mgr:AddPrefab(libdir, prefab)` 加入库
  6. 调用 `projMgr:AddProject(libdir, prefab)` 注册到项目树
  7. 调用 `mgr:OnPrefabCreated(prefab)` 触发创建回调

```lua
-- prefabtools.lua 核心创建流程
local prefab
if args.official_cfgid and projMgr.CreateProjectByOfficialTemplate then
    prefab = projMgr:CreateProjectByOfficialTemplate(modType, args.official_cfgid)
    if not prefab then
        -- 回退到模板或空 prefab
        prefab = projMgr:CreateProjectByTemplate(args.official_fallback_template_id)
            or projMgr:NewPrefab(true, classType)
    end
elseif args.template_id and projMgr.CreateProjectByTemplate then
    prefab = projMgr:CreateProjectByTemplate(args.template_id)
else
    prefab = projMgr:NewPrefab(true, classType)
end
ApplyPrefabName(prefab, args.name)
mgr:AddPrefab(libdir, prefab)
projMgr:AddProject(libdir, prefab)
mgr:OnPrefabCreated(prefab)
```

---

#### `save_prefab`
保存 prefab 到 .uprefab 文件。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `libdir` | string | 可选 | 显式 lib 目录 |
| `uuid` | string | 必填 | Prefab UUID |

**输出格式：**
```json
{
  "saved": true,
  "uuid": "abc-123",
  "bytes": 1024,
  "save_status": {
    "uuid": "abc-123",
    "memory_ready": true,
    "resource_data_ready": true,
    "ready": true
  }
}
```

**实现：** `SceneProjectMgr:SerializeObject → SceneTreeFileMgr:table2json → UGCMapResourceMgr:SaveContent`

**实现细节：**
- **调用的 API：** `SceneProjectMgr:SerializeObject()`、`SceneTreeFileMgr:table2json()`、`UGCMapResourceMgr:SaveContent()`、`DependencyScanner.Scan()`、`ResourceUIHelp:SetNewPrefabCallBack()`
- **参考代码位置：** `luascript/ugc/mcp/tools/prefabtools.lua` 第 304-366 行（`_forceSavePrefab` 函数）
- **核心逻辑：**
  1. 检查 `mgr.uin == prefab.uin` 确保所有权
  2. 调用 `projMgr:SerializeObject(prefab, SceneTreeDefine.SerializeType.NormalSerialize)` 序列化 prefab 为描述表
  3. 调用 `fileMgr:table2json(desc)` 将描述表转为 JSON 字符串
  4. 调用 `DependencyScanner.Scan(prefab)` 扫描外部资源依赖
  5. 调用 `RegisterResourceBackpackCallback(prefab, prefabType)` 注册资源背包回调（处理 ModPackEditorMgr 注册）
  6. 调用 `resMgr:SaveContent(uuid, UgcAssetType.PREFAB, json, false, dependIds, prefabType, extendData)` 持久化到磁盘
- **extendData 字段：** `{ needReloadRes, name, displayName, firstClassId, folderIdx, createTime }`

```lua
-- prefabtools.lua 核心保存流程
local desc = projMgr:SerializeObject(prefab, SceneTreeDefine.SerializeType.NormalSerialize)
local json = fileMgr:table2json(desc)
local dependIds = DependencyScanner.Scan(prefab)
resMgr:SaveContent(prefab.uuid, UgcAssetType.PREFAB, json, false, dependIds, prefabType, extendData)
```

---

#### `delete_prefab`
删除 prefab。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `libdir` | string | 可选 | 显式 lib 目录 |
| `uuid` | string | 必填 | Prefab UUID |

**输出格式：**
```json
{
  "deleted": true,
  "uuid": "abc-123",
  "libdir": "data/w12345/prefab/"
}
```

**实现：** `ScenePrefabMgr:DeletePrefab(libdir, uuid)`

---

#### `get_prefab_tree`
获取完整 prefab 树（JSON 格式，NormalSerialize）。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `libdir` | string | 可选 | 显式 lib 目录 |
| `uuid` | string | 必填 | Prefab UUID |

**输出格式：**
```json
{
  "tree": {
    "uuid": "abc-123",
    "name": "方块",
    "classType": 1,
    "root": { "name": "root_node", "uuid": "node-1", "components": [] }
  }
}
```

**实现：** `SceneProjectMgr:SerializeObject(prefab, SceneTreeDefine.SerializeType.NormalSerialize)`

---

#### `get_prefab_dependencies`
列出 prefab 依赖的外部资源 ID（不含内置数字 ID）。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `libdir` | string | 可选 | 显式 lib 目录 |
| `uuid` | string | 必填 | Prefab UUID |

**输出格式：**
```json
{
  "uuid": "abc-123",
  "dependIds": ["model-123", "material-456"],
  "total": 2
}
```

**实现：** `DependencyScanner.Scan(prefab)`

---

### 3. 节点工具（4 个）

#### `add_node`
向 prefab 添加节点。如果 prefab 无 root，省略 parent_uuid 即创建根节点。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `libdir` | string | 可选 | 显式 lib 目录 |
| `prefab_uuid` | string | 必填 | Prefab UUID |
| `parent_uuid` | string | 可选 | 父节点 UUID（创建根节点时省略） |
| `name` | string | 可选 | 节点名称，默认 `new_node` |
| `node_type` | string | 可选 | `emptynode`/`scene`/`mob`/`area`/`pos`，默认 `emptynode` |

**输出格式：**
```json
{
  "node": { "uuid": "node-1", "name": "my_node", "parent_uuid": null },
  "is_root": true
}
```

**实现：** `prefab:CreateNode(nodeType, parent)`

**实现细节：**
- **调用的 API：** `prefab:CreateNode(nodeType, parent)`、`node:SetName()`、`PrefabResolver.FindNodeByUUID()`
- **参考代码位置：** `luascript/ugc/mcp/tools/nodetools.lua` 第 42-83 行
- **核心逻辑：**
  1. 通过 `Resolver.ResolvePrefab(args)` 解析 prefab（内部调用 `ScenePrefabMgr:GetPrefabByUUID()`）
  2. 判断 prefab 是否有 root：若有则需要 `parent_uuid`，若无则创建根节点
  3. 调用 `Resolver.FindNodeByUUID(prefab, parent_uuid)` 查找父节点
  4. 调用 `prefab:CreateNode(nodeType, parent)` 创建节点，nodeType 默认为 `SceneTreeDefine.NodeType.Empty`
  5. 若提供 `name` 参数，调用 `node:SetName(args.name)` 设置节点名称

```lua
-- nodetools.lua 核心实现
local nodeType = args.node_type or SceneTreeDefine.NodeType.Empty
local parent
if prefab.root then
    parent = Resolver.FindNodeByUUID(prefab, args.parent_uuid)
end
local node = prefab:CreateNode(nodeType, parent)
if args.name and args.name ~= "" then
    node:SetName(args.name)
end
```

---

#### `remove_node`
删除节点及其子树。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `libdir` | string | 可选 | 显式 lib 目录 |
| `prefab_uuid` | string | 必填 | Prefab UUID |
| `node_uuid` | string | 必填 | 要删除的节点 UUID |

**输出格式：**
```json
{
  "removed": true,
  "was_root": false,
  "node_uuid": "node-1"
}
```

**实现：** `node.parent:RemoveChild(node)`；若为根节点则 `prefab.root = nil`

---

#### `list_nodes`
列出 prefab 中所有节点（扁平列表，含 parent_uuid 表示层级）。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `libdir` | string | 可选 | 显式 lib 目录 |
| `prefab_uuid` | string | 必填 | Prefab UUID |

**输出格式：**
```json
{
  "nodes": [
    { "uuid": "root-1", "name": "root", "parent_uuid": null },
    { "uuid": "child-1", "name": "child", "parent_uuid": "root-1" }
  ],
  "total": 2,
  "root_uuid": "root-1"
}
```

**实现：** 递归遍历 `prefab.root`

---

#### `update_node`
更新节点属性（统一 set_node_props 和 set_transform）。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `libdir` | string | 可选 | 显式 lib 目录 |
| `prefab_uuid` | string | 必填 | Prefab UUID |
| `node_uuid` | string | 必填 | 节点 UUID |
| `name` | string | 可选 | 新节点名称 |
| `active` | boolean | 可选 | 节点是否激活 |
| `position` | array[3] | 可选 | 位置 `[x, y, z]`（世界坐标） |
| `rotation` | array[3] | 可选 | 旋转 `[x, y, z]`（欧拉角度） |
| `scale` | array[3] | 可选 | 缩放 `[x, y, z]` |

**输出格式：**
```json
{
  "node": { "uuid": "node-1", "name": "updated", "parent_uuid": "root-1" },
  "applied": { "name": "updated", "position": [10, 0, 5] }
}
```

**实现：** `node:SetName` / `node.active` / `node:SetPosition` / `node:SetRotation` / `node:SetScale`；若无 Transform 组件则自动创建

**实现细节：**
- **调用的 API：** `node:GetComponentByName("Transform")`、`node:CreateComponent("Transform")`、`node:SetPosition()`、`node:SetRotation()`、`node:SetScale()`、`node:SetName()`、`node.active`
- **参考代码位置：** `luascript/ugc/mcp/tools/nodetools.lua` 第 245-287 行（set_transform）、第 177-207 行（set_node_props）
- **核心逻辑：**
  1. `set_transform`：先检查节点是否有 Transform 组件，没有则自动调用 `node:CreateComponent("Transform")` 创建
  2. 对 position/rotation/scale 参数，使用闭包函数 `apply(axis, fn)` 统一处理：检查参数为长度>=3的数组，调用对应的 `node:SetPosition/SetRotation/SetScale(x, y, z)`
  3. `set_node_props`：直接调用 `node:SetName()` 和 `node.active = value`
  4. 两个工具都通过 `Resolver.NodeMeta(node)` 返回节点元数据

```lua
-- nodetools.lua set_transform 核心实现
if not node:GetComponentByName("Transform") then
    node:CreateComponent("Transform")
end
local function apply(axis, fn)
    local v = args[axis]
    if type(v) == "table" and #v >= 3 then
        fn(node, v[1], v[2], v[3])
    end
end
apply("position", node.SetPosition)
apply("rotation", node.SetRotation)
apply("scale", node.SetScale)
```

---

### 4. 组件工具（10 个）

#### `add_component`
向节点添加组件。默认属性值自动合并。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `libdir` | string | 可选 | 显式 lib 目录 |
| `prefab_uuid` | string | 必填 | Prefab UUID |
| `node_uuid` | string | 必填 | 节点 UUID |
| `component_name` | string | 必填 | 组件名称（如 `Transform`、`Model`、`Physics`） |

**输出格式：**
```json
{
  "component": {
    "name": "Transform",
    "displayName": "Transform",
    "properties": [ { "name": "position", "type": "Vector3" } ]
  }
}
```

**实现：** `node:CreateComponent(componentName)`

**实现细节：**
- **调用的 API：** `node:GetComponentByName()`、`node:CreateComponent(componentName)`
- **参考代码位置：** `luascript/ugc/mcp/tools/componenttools.lua` 第 425-458 行
- **核心逻辑：**
  1. 通过 `Resolver.ResolvePrefab(args)` 和 `Resolver.FindNodeByUUID()` 定位 prefab 和 node
  2. 调用 `node:GetComponentByName(args.component_name)` 检查组件是否已存在，已存在则返回错误
  3. 调用 `node:CreateComponent(args.component_name)` 创建组件，引擎自动合并默认属性值
  4. 返回 `ComponentMeta(comp)` 包含组件名称、显示名称、属性列表

```lua
-- componenttools.lua 核心实现
if node:GetComponentByName(args.component_name) then
    return Router().MakeError(Router().ERR.APP_ERROR, "component already exists")
end
local comp = node:CreateComponent(args.component_name)
if not comp then
    return Router().MakeError(Router().ERR.APP_ERROR, "CreateComponent failed")
end
return { component = ComponentMeta(comp) }
```

---

#### `remove_component`
从节点删除组件。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `libdir` | string | 可选 | 显式 lib 目录 |
| `prefab_uuid` | string | 必填 | Prefab UUID |
| `node_uuid` | string | 必填 | 节点 UUID |
| `component_name` | string | 必填 | 要删除的组件名称 |

**输出格式：**
```json
{
  "removed": true,
  "component_name": "Transform",
  "node_uuid": "node-1"
}
```

**实现：** `node:DeleteComponentByName(componentName)`

---

#### `list_node_components`
列出节点上所有组件及当前属性值。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `libdir` | string | 可选 | 显式 lib 目录 |
| `prefab_uuid` | string | 必填 | Prefab UUID |
| `node_uuid` | string | 必填 | 节点 UUID |

**输出格式：**
```json
{
  "node_uuid": "node-1",
  "components": [
    { "name": "Transform", "displayName": "Transform", "properties": [...] }
  ],
  "total": 1
}
```

**实现：** 遍历 `node.components`

---

#### `set_property`
设置组件属性值。SceneDataArray 类型不可用此工具，需用 array_op 系列。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `libdir` | string | 可选 | 显式 lib 目录 |
| `prefab_uuid` | string | 必填 | Prefab UUID |
| `node_uuid` | string | 必填 | 节点 UUID |
| `component_name` | string | 必填 | 组件名称 |
| `property_name` | string | 必填 | 属性名称 |
| `value` | any | 必填 | 属性值（类型取决于 SceneData 类型） |

**输出格式：**
```json
{
  "applied": {
    "component": "BlockEdit",
    "property": "name",
    "value": "新名称",
    "csv_property_added": false
  },
  "component": { "name": "BlockEdit", "properties": [...] }
}
```

**实现：** `comp:GetProperty(propertyName):SetValue(value)`；Array 类型返回 `INVALID_PARAMS` 并提示改用 `array_op`

**实现细节：**
- **调用的 API：** `comp:GetProperty()`、`property:SetValue()`、`EnsureCsvBackedProperty()`、`SyncPrefabCopyId()`
- **参考代码位置：** `luascript/ugc/mcp/tools/componenttools.lua` 第 604-646 行
- **核心逻辑：**
  1. 通过 `ResolveNodeAndComp(args)` 解析 prefab/node/component 三层引用
  2. 调用 `EnsureCsvBackedProperty(comp, componentName, propertyName)` 确保 CSV 支持的属性存在（若属性不存在但 CSV 定义中有，自动调用 `UGCCsvToPrefabToolMgr:AddPropertyToPrefab()` 添加）
  3. 检查属性是否为 `SceneDataArray` 类型（通过 `__type__ == "Array"` 或 `CreateItem` 方法存在性判断），Array 类型直接返回提示使用 array_op 工具
  4. 调用 `property:SetValue(args.value)` 设置属性值
  5. 调用 `SyncPrefabCopyId()` 同步 copyid 到 prefab（仅当 componentName 是 BlockEdit/ItemEdit/MonsterEdit 等且 property_name 是 "copyid" 时）

```lua
-- componenttools.lua 核心实现
local property, csvPropertyAdded = EnsureCsvBackedProperty(comp, args.component_name, args.property_name)
if not property then
    return error("property not found")
end
if IsArrayProperty(property) then
    return { note = "use array_add_item / array_set_item_member instead" }
end
property:SetValue(args.value)
local copyIdSynced = SyncPrefabCopyId(prefab, args.component_name, args.property_name, args.value)
```

---

#### `get_component_schema_for_node`
获取组件的合并 Schema（属性名 + 类型 + 当前值 + 默认值 + 枚举定义）。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `libdir` | string | 可选 | 显式 lib 目录 |
| `prefab_uuid` | string | 必填 | Prefab UUID |
| `node_uuid` | string | 必填 | 节点 UUID |
| `component_name` | string | 必填 | 组件名称 |

**输出格式：**
```json
{
  "component_name": "BlockEdit",
  "displayName": "BlockEdit",
  "properties": {
    "name": {
      "type": "String",
      "current_value": "方块",
      "default": "",
      "sptype": 1,
      "enumDef": null
    }
  }
}
```

**实现：** `SchemaExporter:BuildComponentCatalog()` + `comp.properties`

**实现细节：**
- **调用的 API：** `SchemaExporter:GetInst():BuildComponentCatalog()`、`comp.properties`
- **参考代码位置：** `luascript/ugc/mcp/tools/componenttools.lua` 第 1060-1096 行
- **核心逻辑：**
  1. 通过 `SchemaExporter:BuildComponentCatalog()` 获取组件注册表（包含所有组件的属性定义、默认值、枚举定义）
  2. 遍历 `comp.properties` 获取当前组件实例的属性列表
  3. 对每个属性，合并注册表信息：`type`（SceneData 类型）、`current_value`（当前值）、`default`（默认值）、`sptype`/`enumDef`/`itemType`/`customDef`（类型元数据）
  4. 使用 `Resolver.PropertyValueForJson()` 和 `Resolver.SanitizeForJson()` 确保 JSON 安全

```lua
-- componenttools.lua 核心实现
local catalog = SchemaExporter:GetInst():BuildComponentCatalog()
local registry = catalog[args.component_name] or {}
for i = 1, #comp.properties do
    local p = comp.properties[i]
    local regProp = registry.properties and registry.properties[p.name] or {}
    properties[p.name] = {
        type = p.__type__,
        current_value = Resolver.PropertyValueForJson(p),
        default = Resolver.SanitizeForJson(regProp.default),
        sptype = regProp.sptype,
        enumDef = Resolver.SanitizeForJson(regProp.enumDef),
    }
end
```

---

#### `array_op`
SceneDataArray 属性操作（统一入口）。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `prefab_uuid` | string | 必填 | Prefab UUID |
| `node_uuid` | string | 必填 | 节点 UUID |
| `component_name` | string | 必填 | 组件名称 |
| `property_name` | string | 必填 | 数组属性名称 |
| `action` | string | 必填 | 操作类型：`add` / `set_member` / `remove` / `clear` |
| `index` | integer | 可选 | 1-based 元素索引（add 时省略则追加） |
| `member_name` | string | 可选 | 成员名称（set_member 时必填） |
| `value` | any | 可选 | 值（add/set_member 时使用） |
| `extraData` | any | 可选 | 运行时 extraData（set_member 时传递） |
| `include_custom_def` | boolean | 可选 | 返回数组元数据时附带 `customDef`（默认 false，避免响应体过大） |

**action=add 输出格式：**
```json
{
  "added": true,
  "index": 1,
  "item": { "index": 1, "type": "CustomData", "value": {} },
  "applied_members": ["color", "size"],
  "array": { "name": "gears", "type": "Array", "items": [...], "total": 1 }
}
```

**action=set_member 输出格式：**
```json
{
  "applied": true,
  "index": 1,
  "member_name": "color",
  "value": { "r": 255, "g": 0, "b": 0 },
  "array": { "name": "gears", "type": "Array", "items": [...] }
}
```

**action=remove 输出格式：**
```json
{
  "removed": true,
  "index": 1,
  "runtime_synced": true,
  "array": { "name": "gears", "type": "Array", "items": [], "total": 0 }
}
```

**action=clear 输出格式：**
```json
{
  "cleared": true,
  "removed_count": 3,
  "runtime_synced": true,
  "array": { "name": "gears", "type": "Array", "items": [], "total": 0 }
}
```

**实现：**
- add → `property:CreateItem(index)`；index 限制在 `1..#items+1`，否则返回 `INVALID_PARAMS`，写入后校验数组无空洞
- set_member → `property:SetItemMemberValue(index, memberName, value, extraData)`
- remove → `property:RemoveItem(index)` 或 `property:DeleteItemByIndex(index)`；引擎在无运行时 parent 时仍返回 `false` 但数组长度已减少，此时按实际删除成功处理并标记 `runtime_synced=false`
- clear → 循环 `property:RemoveItem(i)` 或 `property:ClearAllItem()`
- 未知 action 返回 `INVALID_PARAMS`

---

#### `get_component_info`
获取组件信息（MWRC 专属）。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `component_id` | string | 必填 | 组件 ID |
| `mod_id` | string | 可选 | Mod ID |

**输出格式：**
```json
{
  "uiid": "s_script_123",
  "sourceType": "ScriptDev",
  "selectType": [3],
  "displayName": "我的脚本"
}
```

**实现：** `ComponentsMgr:GetComponentInfo(componentId)`

---

#### `get_component_code`
获取组件代码（MWRC 专属）。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `component_id` | string | 必填 | 组件 ID |
| `mod_id` | string | 可选 | Mod ID |

**输出格式：**
```json
{
  "component_id": "s_script_123",
  "content": "-- Lua 代码内容...",
  "exists": true
}
```

**实现：** 读取组件 Lua 文件

---

#### `save_component_code`
保存组件代码（MWRC 专属）。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `component_id` | string | 必填 | 组件 ID |
| `content` | string | 必填 | Lua 代码内容 |
| `select_type` | array[integer] | 可选 | ComponentsMgr selectType 覆盖 |
| `display_name` | string | 可选 | 组件显示名称 |

**输出格式：**
```json
{
  "saved": true,
  "component_id": "s_script_123"
}
```

**实现：** `ComponentsMgr:SaveScript(componentId, content)`

---

### 5. 引用工具（4 个）

#### `add_prefab_refer`
添加 PrefabRefer 引用。拒绝自引用和循环引用。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `libdir` | string | 可选 | 显式 lib 目录 |
| `prefab_uuid` | string | 必填 | 当前 prefab UUID |
| `node_uuid` | string | 必填 | 当前 prefab 中的节点 UUID |
| `target_prefab_uuid` | string | 必填 | 被引用的目标 prefab UUID |

**输出格式：**
```json
{
  "attached": true,
  "node_uuid": "node-1",
  "target_prefab_uuid": "target-abc",
  "target_root_index": 0
}
```

**实现：** `node:CreatePrefabRefer(target.uuid, rootIndex)`

**实现细节：**
- **调用的 API：** `node:CreatePrefabRefer()`、`target:IsReferPrefab()`、`ScenePrefabMgr:GetPrefabByUUID()`
- **参考代码位置：** `luascript/ugc/mcp/tools/refertools.lua` 第 67-112 行
- **核心逻辑：**
  1. 通过 `Resolver.ResolvePrefab()` 定位当前 prefab，`ResolveTargetPrefab()` 定位目标 prefab
  2. 检查自引用：`target.uuid == prefab.uuid` 时拒绝
  3. 检查循环引用：调用 `target:IsReferPrefab(prefab.uuid)` 检测目标是否已引用当前 prefab
  4. 检查节点是否已有引用：`node.prefabrefer` 存在则拒绝（需先调用 `remove_prefab_refer`）
  5. 获取目标 root 的 index：`target.root and target.root.index or 0`
  6. 调用 `node:CreatePrefabRefer(target.uuid, rootIndex)` 创建引用

```lua
-- refertools.lua 核心实现
if target.uuid == prefab.uuid then
    return error("cannot refer to self")
end
if target.IsReferPrefab and target:IsReferPrefab(prefab.uuid) then
    return error("cycle detected")
end
if node.prefabrefer then
    return error("node already has PrefabRefer")
end
local rootIndex = targetRoot and targetRoot.index or 0
node:CreatePrefabRefer(target.uuid, rootIndex)
```

---

#### `remove_prefab_refer`
删除 PrefabRefer 引用（节点保留，仅移除引用）。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `libdir` | string | 可选 | 显式 lib 目录 |
| `prefab_uuid` | string | 必填 | Prefab UUID |
| `node_uuid` | string | 必填 | 节点 UUID |

**输出格式：**
```json
{
  "removed": true,
  "node_uuid": "node-1",
  "prev_target_uuid": "target-abc"
}
```

**实现：** `node:DisconnectFromPrefab()`

---

#### `get_prefab_refer`
获取节点的 PrefabRefer 信息。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `libdir` | string | 可选 | 显式 lib 目录 |
| `prefab_uuid` | string | 必填 | Prefab UUID |
| `node_uuid` | string | 必填 | 节点 UUID |

**输出格式：**
```json
{
  "has_refer": true,
  "target_prefab_uuid": "target-abc",
  "target_root_index": 0,
  "target_exists_in_lib": true
}
```

**实现：** `node:GetComponentByName("PrefabRefer")`

---

#### `find_prefab_refers`
遍历 prefab 列出所有 PrefabRefer，标记目标是否在库中存在。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `libdir` | string | 可选 | 显式 lib 目录 |
| `prefab_uuid` | string | 必填 | Prefab UUID |

**输出格式：**
```json
{
  "refers": [
    {
      "node_uuid": "node-1",
      "node_name": "socket",
      "target_prefab_uuid": "target-abc",
      "target_root_index": 0,
      "dangling": false
    }
  ],
  "total": 1
}
```

**实现：** 递归遍历所有节点，查找 PrefabRefer 组件

---

### 6. 资源创建工具（3 个）

#### `create_config_asset`
创建配置资源（skybox/filter/emitter），无需打开编辑器。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `asset_kind` | string | 必填 | `skybox`、`filter` 或 `emitter` |
| `name` | string | 可选 | 显示名称（默认使用模板名） |
| `folderIdx` | integer | 可选 | 资源背包文件夹 ID（默认 skybox/filter=150, emitter=109） |
| `template_index` | integer | 可选 | 模板索引（默认 1） |
| `version` | string | 可选 | 配置版本覆盖 |
| `properties` | object | 可选 | 合并到生成配置数据的 fileData 覆盖 |
| `reload` | boolean | 可选 | 创建后刷新 ResourceDataMgr（默认 true） |
| `include_fileData` | boolean | 可选 | 返回原始 config fileData（默认 false） |

**输出格式：**
```json
{
  "asset": {
    "uuid": "res-123",
    "name": "我的天空盒",
    "assetType": "ENVSET",
    "folderIdx": 150,
    "reloaded": true
  }
}
```

**实现：** `ResourceDataMgr:NewAssetFileData(data, assetTypeId, folderIdx)`

**实现细节：**
- **调用的 API：** `ResourceDataMgr:NewAssetFileData()`、`ResourceDataMgr:ReloadMapResData()`、`EnvSetData:GetSkyTemplateDataByIdx()`、`EnvSetData:GetPostProcessTemplateByIdx()`、`EmitterEdit:GetDefaultData()`
- **参考代码位置：** `luascript/ugc/mcp/tools/assetcreationtools.lua` 第 417-489 行
- **核心逻辑：**
  1. 通过 `AssetTypeId(kind)` 映射 asset_kind 到 `UgcAssetType` 枚举：skybox→ENVSET, filter→FILTERSET, emitter→EMITTERSET
  2. 根据 kind 调用对应的 Build 函数生成模板数据：
     - skybox: `EnvSetData:GetSkyTemplateDataByIdx(templateIndex)` + 深拷贝
     - filter: `EnvSetData:GetPostProcessTemplateByIdx(templateIndex)` + 深拷贝
     - emitter: `EmitterEdit:GetDefaultData(version)`
  3. 合并用户 `properties` 覆盖到模板数据（递归 Merge）
  4. 调用 `resourceDataMgr:NewAssetFileData(data, assetTypeId, folderIdx)` 创建资源
  5. 可选调用 `resourceDataMgr:ReloadMapResData({ uuid, name })` 刷新资源数据

```lua
-- assetcreationtools.lua 核心实现
local data = BuildAssetData(kind, args)  -- 根据 kind 生成模板数据
Merge(data, args.properties)             -- 合并用户覆盖
local itemData = resourceDataMgr:NewAssetFileData(data, assetTypeId, folderIdx)
if args.reload ~= false then
    resourceDataMgr:ReloadMapResData({ uuid = id, name = itemData.resourceName })
end
```

---

#### `create_material_asset`
创建材质资源（异步，需用 wait_saved 轮询状态）。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `name` | string | 可选 | 显示名称 |
| `material_kind` | string | 可选 | `object`、`effect` 或 `block`（默认 `object`） |
| `folderIdx` | integer | 可选 | 文件夹 ID |

**输出格式：**
```json
{
  "asset_kind": "material",
  "pending": true,
  "note": "Creation is asynchronous; call wait_resource_saved with request_id.",
  "request_id": "mcp_material_1700000000_123456",
  "assetType": "MATERIAL",
  "material_kind": "object",
  "materialType": 1
}
```

**实现：** `UGCResourceServerV3:UploadDefaultAsset(assetTypeId, callback, materialType)`

---

#### `create_effect_asset`
创建粒子特效资源（异步，需用 wait_saved 轮询状态）。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `name` | string | 可选 | 显示名称 |
| `folderIdx` | integer | 可选 | 文件夹 ID |

**输出格式：**
```json
{
  "asset_kind": "effect",
  "pending": true,
  "note": "Creation is asynchronous; call wait_resource_saved with request_id.",
  "request_id": "mcp_effect_1700000000_123456",
  "assetType": "EFFECT",
  "assetTypeId": 5
}
```

**实现：** `UGCResourceServerV3:UploadDefaultAsset(assetTypeId, callback)`

---

### 7. 组件资源工具（2 个）

#### `create_script_component`
创建开发者脚本组件（默认无头创建，写入默认脚本文件）。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `name` | string | 可选 | 组件显示名称 |
| `component_scope` | string | 可选 | `world`/`entity`/`mob`/`player`/`block`/`item`/`ui`/`area`/`pos`/`projectile`/`drop_item`（默认 `world`） |
| `code` | string | 可选 | Lua 代码覆盖（省略则使用默认模板） |
| `run_env` | string | 可选 | 运行环境：`only_run`/`only_edit`/`run_and_edit` |
| `attach_to_world` | boolean | 可选 | 挂载到世界节点并保存 world rule（默认 false） |
| `open_editor` | boolean | 可选 | 创建后打开 VisualCode（默认 false） |
| `run_in_editor` | boolean | 可选 | 标记为 RunAndEdit 以便编辑器内运行验证 |
| `uiid` | string | 可选 | 显式组件 ID（省略则自动生成） |
| `selectType` | array[integer] | 可选 | ComponentsMgr selectType 覆盖 |
| `objType` | integer | 可选 | 原始 ObjType 覆盖 |

**输出格式：**
```json
{
  "component": {
    "uiid": "s_script_123",
    "name": "我的脚本",
    "component_kind": "script",
    "assetType": "SCRIPT"
  },
  "default_file_created": true,
  "attached_to_world": false,
  "resource_found": true
}
```

**实现：** `ComponentsMgr:AddMapScriptInfo` + `ComponentsMgr:CreateScriptDefalutFile` / `SaveScript`

**`attach_to_world`：** 该参数为 true 时整次调用委托给官方 `ComponentAssetTools.create_script_component`（世界节点挂载与 world rule 持久化只在官方模块里实现）；官方模块缺失时返回 `TOOL_UNAVAILABLE`。

**实现细节：**
- **调用的 API：** `UGCCommon:CreateTriggerScriptID()`、`ComponentsMgr:AddMapScriptInfo()`、`ComponentsMgr:CreateScriptDefalutFile()`、`ComponentsMgr:SaveScript()`、`VisualCodeInterface:OpenVisualCode()`、`WorldRuleMgr:ReadData()`、`WorldRuleMgr:WriteData()`
- **参考代码位置：** `luascript/ugc/mcp/tools/componentassettools.lua` 第 866-996 行（`CreateComponent` 函数）、第 718-801 行（`AttachScriptToWorld` 函数）
- **核心逻辑：**
  1. 通过 `UGCCommon:CreateTriggerScriptID()` 生成组件 ID（或使用用户指定的 `uiid`）
  2. 调用 `NormalizeSelectType(args)` 解析 component_scope 到 ObjType 枚举
  3. 调用 `ComponentsMgr:AddMapScriptInfo(uiid, sourceType, selectType, displayName)` 注册组件
  4. 若有 `code` 参数，调用 `ComponentsMgr:SaveScript(uiid, code, selectType, displayName)` 保存自定义代码；否则调用 `ComponentsMgr:CreateScriptDefalutFile(uiid, selectType, displayName)` 创建默认脚本文件
  5. 可选调用 `VisualCodeInterface:OpenVisualCode(param)` 打开编辑器
  6. 可选调用 `AttachScriptToWorld(uiid)` 将脚本挂载到世界节点（通过 `WorldRuleMgr`）

```lua
-- componentassettools.lua 核心流程
local uiid = ugcCommon:CreateTriggerScriptID()
componentsMgr:AddMapScriptInfo(uiid, sourceType, selectType, displayName)
if args.code and args.code ~= "" then
    componentsMgr:SaveScript(uiid, args.code, selectType, displayName)
else
    componentsMgr:CreateScriptDefalutFile(uiid, selectType, displayName)
end
-- 可选：挂载到世界
if args.attach_to_world == true and IsWorldScope(scope, objType, selectType) then
    worldAttach = AttachScriptToWorld(uiid)
end
```

---

#### `create_trigger_component`
创建开发者触发器组件（需 open_editor=true）。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `name` | string | 可选 | 组件显示名称 |
| `component_scope` | string | 可选 | 同上（默认 `world`） |
| `open_editor` | boolean | 必填 | 必须为 `true`，打开 VisualCode 创建触发器项目 |
| `uiid` | string | 可选 | 显式组件 ID |
| `selectType` | array[integer] | 可选 | ComponentsMgr selectType 覆盖 |
| `objType` | integer | 可选 | 原始 ObjType 覆盖 |

**输出格式：**
```json
{
  "component": {
    "uiid": "s_trigger_456",
    "name": "我的触发器",
    "component_kind": "trigger",
    "assetType": "TRIGGER"
  },
  "requires_editor_save_for_visual_project": true
}
```

**实现：** `ComponentsMgr:AddMapScriptInfo` + `VisualCodeInterface:OpenVisualCode`

---

### 8. 编辑器项目工具（2 个）

#### `create_ui_project`
创建 UI 项目（默认无头创建，可选打开 UI 编辑器）。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `name` | string | 可选 | UI 项目显示名称 |
| `folderIdx` | integer | 可选 | 资源背包文件夹 ID（默认 150） |
| `template` | string | 可选 | 内置布局模板：`shop_panel`/`hud_status_panel`/`evaluation_panel`/`quest_tracker`/`inventory_panel`/`dialog_panel` |
| `open_editor` | boolean | 可选 | 创建后打开 UI 编辑器（默认 false） |
| `auto_add_trigger` | boolean | 可选 | 打开编辑器时自动添加触发器（默认 true） |
| `bind_to_scene` | boolean | 可选 | 绑定到 UIObjectMgr（默认 true） |
| `register_resource` | boolean | 可选 | 强制在非 Tool3 世界注册资源 |
| `close_after_create` | boolean | 可选 | 创建后关闭隐藏的 UI 编辑器 |
| `keep_open` | boolean | 可选 | 无头创建后保持工程打开，便于立即 `add_ui_node` / `set_ui_*`（默认 false） |

**输出格式：**
```json
{
  "ui_project": {
    "uiid": "ui_789",
    "uuid": "ui_789",
    "name": "我的UI",
    "prefabType": 3,
    "opened_editor": false,
    "registered_resource": true,
    "bound_to_scene": true
  },
  "template_report": {
    "applied": true,
    "template": "shop_panel",
    "node_count": 25
  }
}
```

**实现：** `UIEditorModelManager:addEditorModel`；带 `template` 时委托官方 `EditorProjectAssetTools.create_ui_project`（内置布局模板只在官方模块里），并刷新 MAP 库与资源索引。`keep_open=true` 时即使 `open_editor` 不为 true 也不关闭工程。

---

#### `open_ui_project`
重新打开已关闭的 UI 工程到常驻编辑模型，便于继续 `add_ui_node` / `set_ui_*`；`open_editor=true` 时同时显示 UI 编辑器窗口。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `uiid` | string | 必填 | UI 工程 id |
| `owid` | integer | 可选 | 地图 ID |
| `open_editor` | boolean | 可选 | 是否显示 UI 编辑器（默认 false） |
| `name` | string | 可选 | 可选显示名称 |

**实现：** `UIEditorModelManager:openMapAndModModel(uiid)`；`ui_project close` 在存在编辑器窗口时先通过 `UIEditorNode:closeNode` 完成保存与窗口退出，并等待异步 `closeEditorProject` 完成再返回。

---

#### `create_ai_tree`
创建 AI 行为树项目。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `name` | string | 可选 | AI 行为树显示名称 |
| `open_editor` | boolean | 可选 | 创建后进入 AI 编辑器（默认 false） |
| `libdir` | string | 可选 | AI 项目库目录（默认当前地图 CustomAI lib） |
| `fromId` | integer | 可选 | AI 编辑器 source id（默认 1） |

**输出格式：**
```json
{
  "ai_tree": {
    "uuid": "ai_101",
    "name": "怪物AI",
    "libdir": "data/w12345/CustomAI"
  }
}
```

**实现：** AIProjectManager 相关 API

---

### 9. 资源管理工具（3 个）

#### `list_resources`
列出地图资源（统一 list_map_resources 和 get_resource_info）。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `uuid` | string | 可选 | 存在时返回单个资源详情（此时相当于 get_resource_info） |
| `include_fileData` | boolean | 可选 | 返回原始 fileData（默认 false） |
| `asset_kind` | string | 可选 | 资源类型过滤：`all`/`prefab`/`skybox`/`filter`/`emitter`/`material`/`effect`/`script`/`trigger`/`ui`/`ai` |
| `name` | string | 可选 | 精确名称匹配 |
| `name_prefix` | string | 可选 | 名称前缀匹配 |
| `name_contains` | string | 可选 | 名称包含匹配 |
| `owner_only` | boolean | 可选 | 仅显示自己的资源 |
| `dedupe` | boolean | 可选 | 合并重复项（默认 true） |
| `limit` | integer | 可选 | 最大返回数（默认 100，上限 500） |

**输出格式（列表）：**
```json
{
  "resources": [
    { "uuid": "res-1", "name": "方块A", "assetType": "PREFAB", "folderIdx": 19 }
  ],
  "total": 10,
  "returned": 10,
  "deduped": true
}
```

**输出格式（单个）：**
```json
{
  "found": true,
  "source": "ResourceDataMgr",
  "resource": { "uuid": "res-1", "name": "方块A", "assetType": "PREFAB" }
}
```

**实现：** 遍历 `ResourceDataMgr.datas` + `UGCMapResourceMgr.GetCurMap`；优先采用资源行里的真实 UUID（如 prefab 的 `r0_…`，`resourceID`/cfgId 保留在 `cfgId` 与 `aliasIds`），按名称+资源类型与别名合并重复行并过滤 `assetType=nil` 的幽灵行；`uuid=` 查询支持任一别名。

---

#### `wait_saved`
轮询资源保存状态（统一 wait_prefab_saved 和 wait_resource_saved）。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `uuid` | string | 可选 | Prefab 或资源 UUID |
| `request_id` | string | 可选 | 异步创建的 request_id（create_material_asset/create_effect_asset 返回） |
| `name` | string | 可选 | 资源名称 |
| `asset_kind` | string | 可选 | 资源类型过滤 |
| `dedupe` | boolean | 可选 | 合并重复项 |
| `limit` | integer | 可选 | 最大返回数（默认 20） |

**输出格式（Prefab）：**
```json
{
  "uuid": "abc-123",
  "memory_ready": true,
  "resource_data_ready": true,
  "mod_def_ready": true,
  "ready": true
}
```

**输出格式（异步资源）：**
```json
{
  "ready": true,
  "failed": false,
  "request": { "status": "completed", "uuid": "res-123" },
  "resource": { "uuid": "res-123", "name": "材质" }
}
```

**实现：** 检查 `ResourceDataMgr:GetResDataByuuid` 是否有数据

---

#### `delete_resource`
删除非 prefab 地图资源；`asset_kind` 可显式指定 `resource`/`ai_tree`/`ui_template`/`table_var`（`delete_asset` 的 kind 选择器会自动注入），资源索引未命中时也会按 UUID 尝试解析 AI 树、UI 用户模板和表变量。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `uuid` | string | 必填 | 资源 UUID；AI 树/UI 模板/表变量分别为 tree_uuid/template_id/变量 id |
| `confirm` | boolean | 必填 | 必须为 true |
| `allow_prefab` | boolean | 可选 | 允许删除 prefab（默认 false，prefab 用 delete_prefab） |
| `safe_name_prefix` | string | 可选 | 安全守卫：资源名必须以此前缀开头 |
| `asset_kind` | string | 可选 | 资源类型：resource/ai_tree/ui_template/table_var |
| `owid` / `libdir` | integer/string | 可选 | AI 树解析/删除时使用 |

**输出格式：**
```json
{
  "deleted": true,
  "kind": "resource",
  "resource": { "uuid": "res-1", "name": "材质A", "assetType": "MATERIAL" }
}
```

**实现：** `UGCMapResourceMgr:DeleteAsset` 按所有别名清理地图资源，并删除 `ResourceDataMgr` 中匹配别名的全部重复行；prefab 同步删除 `ScenePrefabMgr` 与磁盘文件，UI 工程调用 `UIEditorModelManager:delModOrMapModel`/`UIObjectMgr:DeleteUIProject` 并清理 `customui/userdefault/<uiid>`，UI 模板调用 `UIEditorModelManager:delTemplateModel` 并清理 `customui/template_user/<template_id>`，AI 树调用 `AIProjectManager:DeleteProject` 并清理 `CustomAI/<uuid>`，表变量调用 `VarMgr:DelVar`。

---

### 10. 预设工具（4 个）

#### `list_presets`
列出可用的 prefab 预设。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `category` | string | 可选 | 按类别过滤 |
| `include_steps` | boolean | 可选 | 包含步骤详情 |
| `include_unverified` | boolean | 可选 | 包含未验证预设 |

**输出格式：**
```json
{
  "presets": [
    { "id": "block.cube", "name": "Cube Block", "category": "block" }
  ],
  "total": 10
}
```

**实现：** `PrefabPresetDef.List(args)`

---

#### `get_preset`
获取单个预设定义（含 create 步骤、组件默认值、数组、验收提示）。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `preset_id` | string | 必填 | 预设 ID |
| `include_defaults` | boolean | 可选 | 包含默认值（默认 true） |
| `include_acceptance` | boolean | 可选 | 包含验收提示（默认 true） |

**输出格式：**
```json
{
  "preset": {
    "id": "block.cube",
    "name": "Cube Block",
    "create": { "tool": "create_block_prefab", "args": {} },
    "root": { "required_components": ["BlockEdit"], "properties": {} }
  }
}
```

**实现：** `PrefabPresetDef.Find(presetId)`

---

#### `create_from_preset`
从预设创建、配置、验证并保存。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `libdir` | string | 可选 | 显式 lib 目录 |
| `preset_id` | string | 必填 | 预设 ID |
| `name` | string | 可选 | 显示名称 |
| `overrides` | object | 可选 | 预设覆盖（required_components/remove_components/properties/transform/arrays） |
| `create_args` | object | 可选 | 传给底层 create 工具的额外参数 |
| `validate` | boolean | 可选 | 是否验证（默认 true） |
| `save` | boolean | 可选 | 是否保存（默认 true） |
| `wait_saved` | boolean | 可选 | 是否等待保存完成（默认 true） |
| `accept` | boolean | 可选 | 是否验收 |
| `save_on_validation_error` | boolean | 可选 | 验证失败时仍保存 |

**输出格式：**
```json
{
  "created": true,
  "preset_id": "block.cube",
  "name": "我的方块",
  "prefab": { "uuid": "abc-123", "root_uuid": "root-1" },
  "components": ["BlockEdit"],
  "applied": {
    "components_added": ["BlockEdit"],
    "properties": { "ok": 3, "failed": 0 }
  },
  "saved": true,
  "validation": { "ok": true }
}
```

**实现：** 按预设定义依次调用 create_prefab → add_component → set_property → save_prefab

---

#### `create_preset_batch`
批量创建最多 10 个预设资源（支持 prefab 和非 prefab 预设）。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `libdir` | string | 可选 | 显式 lib 目录 |
| `items` | array | 必填 | 预设创建项数组（每项含 preset_id、name 等） |
| `max_items` | integer | 可选 | 最大数量（默认 10，上限 10） |
| `name_prefix` | string | 可选 | 统一名称前缀；无名称的项取 `前缀 + "_" + preset_id` |
| `allow_open_editor` | boolean | 可选 | 允许预设步骤打开自己的编辑器（转成 `create_args.open_editor`） |
| `validate` | boolean | 可选 | 是否验证 |
| `save` | boolean | 可选 | 是否保存 |
| `wait_saved` | boolean | 可选 | 是否等待保存 |
| `accept` | boolean | 可选 | 是否验收 |
| `continue_on_error` | boolean | 可选 | 出错时继续（默认 true） |

**输出格式：**
```json
{
  "ok": true,
  "summary": { "created": 3, "failed": 0, "total": 3 },
  "items": [ { "created": true, "preset_id": "block.cube" } ]
}
```

**实现：** 循环调用 create_from_preset

---

### 11. 验证工具（1 个）

#### `validate_prefab`
静态验证 prefab：重复 UUID、未知组件、悬空引用、循环引用、非法 SceneData 类型。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `owid` | integer | 可选 | 地图 ID |
| `libdir` | string | 可选 | 显式 lib 目录 |
| `prefab_uuid` | string | 必填 | Prefab UUID |

**输出格式：**
```json
{
  "ok": true,
  "counts": { "nodes": 5, "components": 8, "refers": 1, "errors": 0, "warnings": 1 },
  "errors": [],
  "warnings": [
    { "code": "unknown_component", "path": "/root/components[CustomComp]", "message": "not in runtime whitelist" }
  ],
  "info": ["scanned 5 nodes, 8 components, 1 refers"]
}
```

**实现：** 检查重复 UUID、未知组件、悬空引用、循环引用

**实现细节：**
- **调用的 API：** `SchemaExporter:GetInst():BuildComponentCatalog()`、`SceneTreeDefine.DataType`、`ScenePrefabMgr:GetPrefabByUUID()`、`target:IsReferPrefab()`
- **参考代码位置：** `luascript/ugc/mcp/tools/validationtools.lua` 第 46-193 行
- **核心逻辑：**
  1. 调用 `buildKnownSets()` 构建已知组件集合和数据类型集合
  2. 递归遍历 `prefab.root`，对每个节点检查：
     - UUID 重复：`seenUUID[node.uuid]` 已存在则报 `duplicate_node_uuid` 错误
     - UUID 缺失：`node.uuid` 为空则报 `missing_node_uuid` 错误
     - 未知组件：`comp.name` 不在 `components` 白名单中则报 `unknown_component` 警告
     - 非法属性类型：`p.__type__` 不在 `dataTypes` 中则报 `illegal_property_type` 错误
  3. 对 PrefabRefer 引用检查：自引用、悬空引用（目标不在库中）、循环引用（目标引用当前 prefab）
  4. 返回结构化报告：`{ ok, counts, errors, warnings, info }`

```lua
-- validationtools.lua 核心实现
local function walk(node, path)
    if seenUUID[node.uuid] then
        pushIssue(report.errors, "duplicate_node_uuid", nodePath, "...")
    end
    seenUUID[node.uuid] = true
    if node.components then
        for i = 1, #node.components do
            if not components[comp.name] then
                pushIssue(report.warnings, "unknown_component", compPath, "...")
            end
        end
    end
    if node.prefabrefer then
        local tgt = mgr:GetPrefabByUUID(libdir, target)
        if not tgt then pushIssue(report.warnings, "dangling_refer", ...) end
    end
end
```

---

### 12. 验收工具（1 个）

#### `accept`
验收检查（统一 accept_prefab/accept_resources_by_prefix/run_acceptance_batch）。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `uuid` | string | 可选 | Prefab UUID（验收单个 prefab） |
| `name` | string | 可选 | 资源名称 |
| `name_prefix` | string | 可选 | 名称前缀（按前缀批量验收） |
| `items` | array | 可选 | 显式验收列表 |
| `preset_id` | string | 可选 | 关联预设（获取 expected_components） |
| `expected` | object | 可选 | 预期值（components/ui_hint） |
| `include_components` | boolean | 可选 | 包含组件检查 |
| `owid` | integer | 可选 | 地图 ID |
| `libdir` | string | 可选 | 显式 lib 目录 |
| `asset_kind` | string | 可选 | 资源类型过滤 |
| `include_prefabs` | boolean | 可选 | 包含 prefab 验收（默认 true） |
| `include_non_prefabs` | boolean | 可选 | 包含非 prefab 验收（默认 true） |
| `dedupe` | boolean | 可选 | 合并重复项 |
| `limit` | integer | 可选 | 最大数量（默认 100） |
| `strict` | boolean | 可选 | 严格模式（manual_required 视为失败） |
| `include_details` | boolean | 可选 | 返回详细检查结果 |

**输出格式（单个 prefab）：**
```json
{
  "ok": true,
  "kind": "prefab",
  "uuid": "abc-123",
  "checks": [
    { "name": "validate_prefab", "ok": true },
    { "name": "wait_prefab_saved", "ok": true, "ready": true },
    { "name": "expected_components", "ok": true }
  ],
  "ui_hint": "Block/custom"
}
```

**输出格式（批量）：**
```json
{
  "ok": true,
  "name_prefix": "mcp_",
  "total": 5,
  "summary": { "passed": 5, "failed": 0, "manual_required": 0 },
  "resources": [ ... ]
}
```

**实现：**
- uuid → 单个验收
- name_prefix → 按前缀批量验收
- items → 显式列表验收

---

### 13. 蓝图工具（2 个）

#### `list_blueprints`
列出 UGC 蓝图（只读）。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `blueprint_type` | string | 可选 | `custom`/`official`/`res`/`varlib` 或数字类型 ID |
| `type` | string | 可选 | `blueprint_type` 的官方别名 |
| `key` | string | 可选 | 精确 key 匹配 |
| `name` | string | 可选 | 精确名称匹配 |
| `name_prefix` | string | 可选 | 名称前缀匹配 |
| `name_contains` | string | 可选 | 名称包含匹配 |
| `key_prefix` | string | 可选 | key 前缀匹配 |
| `key_contains` | string | 可选 | key 包含匹配 |
| `limit` | integer | 可选 | 最大返回数（默认 100，上限 500） |

**输出格式：**
```json
{
  "blueprints": [
    { "key": "bp_001", "name": "城堡", "type": 0, "blueprint_type": "custom" }
  ],
  "total": 5,
  "returned": 5
}
```

**实现：** 遍历 `UGCBluePrintMgrIns`

**实现细节：**
- **调用的 API：** `UGCBluePrintMgrIns:GetBluePrintNums(typeId)`、`UGCBluePrintMgrIns:GetBluePrint(typeId, index)`
- **参考代码位置：** `luascript/ugc/mcp/tools/blueprinttools.lua` 第 238-267 行（`ListBlueprints` 函数）
- **核心逻辑：**
  1. 定义蓝图类型映射：custom(0)、official(1)、res(2)、varlib(3)，支持别名（如 "自定义"、"官方"）
  2. 通过 `ResolveTypeList(args)` 解析 `blueprint_type` 参数到类型 ID 列表
  3. 对每个类型调用 `UGCBluePrintMgrIns:GetBluePrintNums(typeId)` 获取蓝图数量
  4. 遍历索引 0 到 count-1，调用 `UGCBluePrintMgrIns:GetBluePrint(typeId, index)` 获取蓝图对象
  5. 通过 `BlueprintMeta(blueprint, typeId, index)` 提取元数据（key/name/modPath/dim）
  6. 应用过滤条件（key/name/name_prefix/name_contains/key_prefix/key_contains）
  7. 支持 limit 参数限制返回数量（默认 100，上限 500）

```lua
-- blueprinttools.lua 核心实现
for _, typeId in ipairs(ResolveTypeList(args, false)) do
    local count = UGCBluePrintMgrIns:GetBluePrintNums(typeId)
    for index = 0, count - 1 do
        local blueprint = UGCBluePrintMgrIns:GetBluePrint(typeId, index)
        local meta = BlueprintMeta(blueprint, typeId, index)
        if Matches(meta, args) then
            out[#out + 1] = meta
        end
    end
end
```

---

#### `place_blueprint`
在指定坐标或玩家前方放置蓝图。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `key` | string | 可选 | 蓝图 key（与 name/name_contains 三选一） |
| `name` | string | 可选 | 蓝图名称 |
| `name_contains` | string | 可选 | 名称包含匹配 |
| `blueprint_type` | string | 可选 | `custom`/`official`/`varlib` 或数字类型 ID |
| `type` | string | 可选 | `blueprint_type` 的官方别名 |
| `modPath` | string | 可选 | Mod 路径 |
| `x` | integer | 可选 | 块坐标 X |
| `y` | integer | 可选 | 块坐标 Y |
| `z` | integer | 可选 | 块坐标 Z |
| `position` | object | 可选 | `{ x, y, z }` 位置对象 |
| `distance` | number | 可选 | 玩家前方距离（默认 6） |
| `rotateAngle` | integer | 可选 | 旋转角度（度） |
| `rotate` | integer | 可选 | rotateAngle 别名 |
| `mirrorX` | boolean | 可选 | X 轴镜像 |
| `replaceAll` | boolean | 可选 | 替换已有蓝图 |

**输出格式：**
```json
{
  "ok": true,
  "placed": true,
  "blueprint": { "key": "bp_001", "name": "城堡", "blueprint_type": "custom" },
  "position": { "x": 10, "y": 5, "z": 20, "source": "explicit" },
  "rotateAngle": 0,
  "mirrorX": false
}
```

**实现：** `UGCBluePrintMgrIns:BuildBluePrintByKeyForTrigger(x, y, z, key, type, rotate, mirror, replaceAll, modPath)`

**实现细节：**
- **调用的 API：** `UGCBluePrintMgrIns:GetBluePrintNums()`、`UGCBluePrintMgrIns:GetBluePrint()`、`UGCBluePrintMgrIns:GetBluePrintByKey()`、`UGCBluePrintMgrIns:BuildBluePrintByKeyForTrigger()`、`CurMainPlayer:GetPlayerControl():getLookDir()`、`CurMainPlayer:getPosition()`
- **参考代码位置：** `luascript/ugc/mcp/tools/blueprinttools.lua` 第 511-565 行（place_blueprint）、第 238-267 行（ListBlueprints）、第 269-299 行（FindBlueprint）
- **核心逻辑：**
  1. 通过 `FindBlueprint(args)` 查找蓝图：先按 key 精确查找，再按 name/name_contains 模糊匹配
  2. 检查蓝图类型是否可放置：`IsPlaceableType(typeId)`，仅 custom/official/varlib 可放置，res 不可
  3. 通过 `ResolvePosition(args, dim)` 计算放置坐标：
     - 有显式 x/y/z 参数则使用块坐标
     - 否则从玩家位置 `CurMainPlayer:getPosition()` 转换为块坐标，沿 `getLookDir()` 方向偏移 `distance`（默认 6 块）
  4. 调用 `UGCBluePrintMgrIns:BuildBluePrintByKeyForTrigger(position.x, position.y, position.z, key, type, rotateAngle, mirrorX, replaceAll, modPath)` 在地图中放置

```lua
-- blueprinttools.lua 核心流程
local blueprint, meta = FindBlueprint(args)
local position = ResolvePosition(args, meta.dim)
UGCBluePrintMgrIns:BuildBluePrintByKeyForTrigger(
    position.x, position.y, position.z,
    tostring(meta.key), tonumber(meta.type),
    rotateAngle, mirrorX, replaceAll, tostring(modPath)
)
```

---

### 14. 代码执行工具（2 个）

#### `exec_ugc_code`
在 UGC 3.0 沙盒环境执行 Lua 代码。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `code` | string | 必填 | Lua 代码 |
| `name` | string | 可选 | 执行名称（默认 `agent_lua`） |
| `mod_id` | string | 可选 | Mod ID |
| `script_source_type` | integer | 可选 | 脚本来源类型（1/2/3） |

**输出格式：**
```json
{
  "result": "执行结果",
  "success": true
}
```

**输出格式：**
```json
{
  "returns": [1, "two"]
}
```

**实现：** UGC 3.0 沙盒执行；返回值去掉 `pcall` 的布尔标志后按顺序放在 `returns` 中

---

#### `exec_code`
在全局环境执行 Lua 代码。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `code` | string | 必填 | Lua 代码 |
| `name` | string | 可选 | 执行名称（默认 `agent_lua`） |

**输出格式：**
```json
{
  "result": { "returns": ["执行结果"] },
  "success": true
}
```

**实现：** 全局 Lua 环境执行；返回值去掉 `pcall` 的布尔标志后按顺序放在 `returns` 中（与 `exec_ugc_code` 一致）

---

### 15. 其他工具（1 个）

#### `get_cur_map_mods`
获取当前地图模组列表。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| （无参数） | | | |

**输出格式：**
```json
{
  "mods": [ { "modId": "mod_1", "name": "模组A" } ],
  "total": 1
}
```

**实现：** 已有

---

### 16. 导入导出工具（3 个）

#### `import_prefab_tree`
从 `get_prefab_tree` 返回的 `result.tree` 序列化表新建 prefab 并保存（会剥离节点 uuid，生成新 uuid）。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `tree` | object | 必填 | 序列化 prefab 表（含 `root`） |
| `name` | string | 可选 | 新 prefab 显示名 |
| `owid` | int | 可选 | 所属地图 id |
| `libdir` | string | 可选 | 显式 lib 目录 |

**输出格式：**
```json
{ "prefab": { "uuid": "...", "name": "..." }, "created": true, "saved": true }
```

#### `export_ai_tree_table`
返回 AI 工程的原始序列化表（`AIProject:ToTable`），供 `asset_io` 导出。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `tree_uuid` | string | 必填 | AI 树 uuid |
| `owid` | int | 可选 | 所属地图 id |
| `libdir` | string | 可选 | 显式 AI 库目录 |

#### `import_ai_tree_table`
从 `export_ai_tree_table` 返回的 `table` 新建 AI 工程。

| 参数 | 类型 | 必填/可选 | 描述 |
|------|------|-----------|------|
| `table` | object | 必填 | AI 序列化工程表 |
| `name` | string | 可选 | 新 AI 工程显示名 |
| `owid` | int | 可选 | 所属地图 id |
| `libdir` | string | 可选 | 显式 AI 库目录 |

### 17. 3.0 VisualCode 组件触发器工具（15 个 handler / 17 个 action）

门面 `visualcode` 用 `action` 选择下列 handler。它只编辑 **3.0 组件车道**
（`ActorType > 999`）；2.0 旧触发器会被拒绝，避免混用 `CodeBlockConfig` 与
`CmpCodeBlockConfig`。修改写入 workspace 模型，编辑页打开时重建页面；默认只在内存里，
`action=save`（或 `save=true`）才落盘。

| action | handler | 作用 |
|--------|---------|------|
| `projects` | `visualcode_list_projects` | 列出 3.0 触发器组件工程 |
| `list` | `visualcode_get_workspace` | 读当前画布的触发器摘要 |
| `get` | `visualcode_get_workspace` | 读 `detail=triggers|tree|flat|code|all` |
| `catalog` | `visualcode_list_blocks` | 浏览 `CmpCodeBlockConfig`，按分支/文本分页 |
| `describe` | `visualcode_describe` | 查积木/事件/枚举/参数元数据 |
| `create` | `visualcode_create_trigger` | 新建空触发器；无画布时自动建一个 |
| `add` | `visualcode_add_block` | 预处理定义、建块、插入分支并填参数 |
| `set` | `visualcode_set_block_param` | 改名、启停、移动或写参数 |
| `remove` | `visualcode_remove_block` | 先拔插再删除；删触发器级联三条分支，需 `confirm=true` |
| `generate` | `visualcode_generate_code` | 只预览 3.0 `Component` Lua，不落盘 |
| `save` | `visualcode_save_workspace` | 保存 actor/workspace/trigger 并重新生成组件 Lua |
| `validate` | `visualcode_validate` | 查悬空引用、失效积木、空槽和分支类型不匹配 |
| `workspaces` | `visualcode_workspace` | `op=list` 列出画布 |
| `workspace` | `visualcode_workspace` | `op=list|create|copy|rename|delete|activate|select` |
| `comments` | `visualcode_comments` | `op=list|add|update|delete` 画布注释 |
| `open` | `visualcode_open_editor` | 在游戏内打开组件工程 |
| `symbols` | `visualcode_symbols` | 列出变量、自定义消息、自定义函数 |

**参数要点：**

- `uiid`：3.0 组件 id；编辑页打开时可省略，关闭时必须提供。
- `actor_type`：`ObjType + 1000`（世界作用域 1003）；关闭编辑器时必填，`<=999` 会被拒绝。
- `workspace_id`：画布 id；默认当前附加画布，否则最近修改的画布。
- `add` 用 `def_id`（推荐）、`block_type` 或 `message` 选定义；`params` 支持裸值或
  `{index, message, value, enumid, valuetype}`。
- option 参数（`valuetype=5`）必须给数字枚举 id；工具写入“显示文本 + 数字 id”。
- `remove`、`workspace op=delete`、`comments op=delete` 需要 `confirm=true`。
- 删除插入的积木先 `UnPlugFromTrigger` 再 `DeleteBlockById`；运行时的
  `DeleteBlockById` 不会清 trigger 的 children 槽，直接删会留下 `(none)` 幽灵。
- 新增积木走 `VisualCodeDataManager:ChangeCfgDefBeforeCreate`，与编辑器
  `VisualCodeCmdAddBlock` 一致。
- 编辑页打开时用 `RESET_WORKSPACE` + `forceBlockId` 重建；返回 `refreshed`/`refresh_error`。

### 18. 世界方块工具（13 个）

方块面拆成两个门面：**只读**的 `world_block` 和**写入**的 `world_edit`，读写都是**当前世界**（场景编辑器里打开的地图，或正在运行的游戏）的方块，与 prefab 节点无关。

**读门面 `world_block`：**

| action | handler | 作用 |
|--------|---------|------|
| `get` | `get_block` | 单格读：id、定义名、描述、data、solid/liquid/air、脚本可用性、该列地表高度 |
| `region` | `read_block_region` | 区域读：`view=summary\|palette\|heightmap\|grid`；palette 优先走 `AreaManager:GetBlockIds/GetBlockNum`，否则按 stride 抽样并回报 `step`/`scan_complete` |
| `find` | `find_blocks` | 在盒内找指定 id 的位置，`limit`/`max_scan`/`cursor` 分页 |
| `catalog` | `list_blocks` | 方块目录：id、名字、描述、icon key、`script_usable`、两格/多格标记、尺寸、`trigger_type`，`offset`/`limit` 分页 |
| `icon` | `get_block_icon` | 返回 icon key 与形状字段（two_size/multi_grids/size/mesh_type） |

**写门面 `world_edit`：**

| action | handler | 作用 |
|--------|---------|------|
| `set` | `set_block` | 单格写，回 `previous` 与 `verified`；`block_id=0` 清格 |
| `fill` | `fill_blocks` | 盒填充；`mode=replace\|keep`（keep 只填空气）；`block_id=0` 清空 |
| `replace` | `replace_blocks` | 把盒内 `ids`（或 `src_id`）换成 `block_id` |
| `clear` | `clear_blocks` | 清空盒内方块，可按 `ids` 过滤，`drop=true` 掉落 |
| `clone` | `clone_blocks` | 盒复制到 `dest_x/y/z`，`clear_source=true` 变成移动 |
| `apply` | `apply_block_ops` | 1–256 个矩形 op（`set\|fill\|replace\|clear`）一次下发，`dry_run` 只估算体积 |
| `undo` | `undo_block_edits` | 回滚最近 N 次编辑（默认 1，最多 8），`list=true` 只列日志 |
| `status` | `block_edit_status` | 推进/查看切片任务；省略 `job_id` 列出活跃任务，`cancel=true` 停止 |

**参数要点：**

- `x/y/z`、`x1..z2`：方块坐标（世界坐标除以 `BLOCK_SIZE` 后向下取整）；两个角点任意顺序，内部会归一化。
- `block_id`：整数方块 id，或自定义方块的 asset id 字符串；**不接收语义名**。
- `path=auto|native|area|service`：`native`（默认）直接走 `CurWorld`，当帧生效；`area` 走 `AreaManager` 的区域批量调用，会晚一帧或更多帧生效，因此响应里用 `settled` 回报回读校验结果；`service` 走 UGC 框架服务（受 `CheckItemScriptUse` 限制，用于自定义 asset id 与两格方块）；`auto` 在体积超过 4096 格时选 `area`，否则 `native`。
- `max_cells`/`slice_ms`/`show_progress`：写操作按切片执行，每次调用最多花 `slice_ms`（默认 8ms）或 `max_cells` 格；没做完就返回 `pending=true` 与 `job_id`，由 `status` 继续推进。切片大小按实测每格耗时自适应，进度写到 GRoot 文本（拿不到就退回 MWRC 控制台标签）。
- `snapshot`：默认开，写前把受影响格快照进撤销日志（上限 8 步、262144 格）；超出预算时响应标 `undoable=false` 并给出原因。

**写入路径：** 默认 `native`：两格方块走 `CurWorld:setBlockEx`，其余 `CurWorld:setBlockAll(..., 3)`（flags 1|2 = 通知 + 标脏），删除走 `destroyBlockEx`；写完用 `CurWorld:markBlockForUpdate(WCoord, WCoord, true)` 标脏矩形。`area` 走 `AreaManager:FillAreaRangeByBlock / ReplaceAreaRangeBlock / ClearAllBlockAreaRange / DestroyBlockAreaRange / CopyAllBlockAreaRangeToArea`。`service` 走 `Service.Block:SetBlockAll/DestroyBlock(..., worldId, true)`，负责脚本可用性检查与 `WorldArchiveMgr:OnBlockChangedByManual()` 通知。

**副作用：** 修改不进编辑器撤销栈，回滚靠 `world_edit(action=undo)`；区块由游戏自己保存，不提供手动 save。
---

## 原生工具统计

这张表只统计底层原生 handler，所以合计是 106。底层 handler 共 174 个（106 原生加 68 桥接）；对外 `tools/list` 暴露 47 个门面/独立工具。桥接工具按官方目录分组，不进入这张表。

| 分类 | 工具数 |
|------|--------|
| 查询 | 5 |
| Prefab | 6 |
| 节点 | 4 |
| 组件 | 12 |
| 引用 | 4 |
| 资源创建 | 3 |
| 组件资源 | 2 |
| 编辑器项目 | 3 |
| 资源管理 | 12 |
| 预设 | 4 |
| 验证 | 1 |
| 验收 | 1 |
| 蓝图 | 2 |
| 代码执行 | 2 |
| 触发器编辑 | 7 |
| 世界方块 | 13 |
| 导入导出 | 3 |
| 其他 | 1 |
| **原生工具总计** | **106** |

---

## 统一对照表

| 原工具 | 统一后 | 统一方式 |
|--------|--------|----------|
| create_block_prefab | create_prefab | kind=block |
| create_item_prefab | create_prefab | kind=item |
| create_object_prefab | create_prefab | kind=object |
| create_prefab_from_template | create_prefab | kind=template |
| create_official_prefab_copy | create_prefab | kind=official |
| set_node_props | update_node | 合并 |
| set_transform | update_node | 合并 |
| array_add_item | array_op | action=add |
| array_set_item_member | array_op | action=set_member |
| array_remove_item | array_op | action=remove |
| array_clear | array_op | action=clear |
| list_array_items | array_op | action=list |
| wait_prefab_saved | wait_saved | 自动识别 |
| wait_resource_saved | wait_saved | 自动识别 |
| list_map_resources | list_resources | 合并 |
| get_resource_info | list_resources | uuid 参数 |
| get_component_schema_for_node | get_component_schema | 合并 |
| accept_prefab | accept | uuid 参数 |
| accept_resources_by_prefix | accept | name_prefix 参数 |
| run_acceptance_batch | accept | items 参数 |
| open_prefab | 删除 | 自动管理 |
| close_prefab | 删除 | 自动管理 |
| init_session | 删除 | 自动处理 |
| 所有 confirm 参数 | 删除 | 直接执行 |
| ping | ping | 保持不变 |
| mcp_status | mcp_status | 保持不变 |
| list_component_types | list_component_types | 保持不变 |
| list_scene_data_types | list_scene_data_types | 保持不变 |
| validate_prefab | validate_prefab | 保持不变 |
| list_blueprints | list_blueprints | 保持不变 |
| place_blueprint | place_blueprint | 保持不变 |
| create_material_asset | create_material_asset | 异步轮询 |
| create_effect_asset | create_effect_asset | 异步轮询 |
| screenshot_prefab | 删除 | MWRC 不需要 |

---

## 实现计划

### 第一阶段：基础框架（P0）
1. client.lua 添加自动 ensure_session 逻辑
2. 实现 get_state, ping, mcp_status（已有部分）
3. 实现 list_prefabs, create_prefab, save_prefab, delete_prefab
4. 实现 get_prefab_tree, get_prefab_dependencies

### 第二阶段：核心 CRUD（P1）
1. 节点工具：add_node, remove_node, list_nodes, update_node
2. 组件工具：add_component, remove_component, list_node_components, set_property
3. 引用工具：add_prefab_refer, remove_prefab_refer, get_prefab_refer, find_prefab_refers

### 第三阶段：高级功能（P2）
1. 数组工具：array_op（统一入口）
2. Schema 工具：list_component_types, list_scene_data_types, get_component_schema
3. 验证工具：validate_prefab

### 第四阶段：资源管理（P3）
1. 资源创建：create_config_asset, create_material_asset, create_effect_asset
2. 组件资源：create_script_component, create_trigger_component
3. 编辑器项目：create_ui_project, create_ai_tree
4. 资源管理：list_resources, wait_saved, delete_resource

### 第五阶段：高级特性（P4）
1. 预设工具：list_presets, get_preset, create_from_preset, create_preset_batch
2. 验收工具：accept
3. 蓝图工具：list_blueprints, place_blueprint

---

## 参考文档

- 游戏内置 MCP 实现参考: `luascript/ugc/mcp/tools/`
- MWRC MCP 服务器: `plugin.py`
- MWRC MCP 客户端: `client.lua`
- UGC 3.0 组件架构: `knowledge/components.md`
