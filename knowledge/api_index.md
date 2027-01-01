# 迷你世界 API 分类索引

本文档提供 UGC 框架 API 分类索引。完整 API 面在 dump 的 `luascript/` 下：客户端入口是 `luascript/api_init.lua`，UGC 逻辑在 `luascript/ugc/`，服务实现在 `luascript/services/`。路径由 `MINIWORLD_MCP_DUMPS`（兼容旧名 `MWRC_DUMPS`）指向。

## 与当前工具面的关系

本索引描述引擎层 API，不是 MCP 工具清单。当前（3.2）的 `tools/list` 总计 **47 个工具**：33 个 action/kind 门面加 14 个独立工具（其中 2 个是宿主侧文件工具 `workspace_file`、`asset_io`）。底层仍注册 **106 个原生工具** 和 **68 个桥接工具**，由门面按选择器转发。另有 **14 个官方名**折叠成适配行，不出现在 `tools/list`。工具面的兼容映射见 `knowledge/compat-map.md`。

## API 分类索引
| 分类 | 中文名 | 服务模块 | 说明 |
|------|--------|----------|------|
| World API | 世界操作 | `world.lua` | 创建/销毁方块, 世界信息 |
| Player API | 玩家操作 | `player.lua` | 位置/状态/inventory |
| Block API | 方块操作 | `block.lua` | 放置/移除/查询, 属性 |
| Actor API | 实体操作 | `actor.lua` | NPC/生物管理, 动画 |
| Item API | 物品操作 | `item.lua` | 创建/使用/属性 |
| UI API | 界面操作 | `customui.lua` | 显示/隐藏/更新 |
| Event API | 事件操作 | `gameeventque.lua` | 注册/触发/取消 |
| Math API | 数学工具 | 内置函数 | 向量/随机/计算 |

## 世界操作 (World API)
| 函数签名 | 说明 |
|----------|------|
| `GetWorld()` | 获取当前世界对象 |
| `GetWorldId(worldId)` | 获取世界 ID |
| `CreateBlock(pos, blockid, face, worldId)` | 创建方块 |
| `PlaceBlock(blockid, x, y, z, face, color, worldId)` | 放置方块 |
| `GetBlockID(x, y, z, worldId)` | 获取方块 ID |
| `SetBlockAll(x, y, z, blockid, data, worldId)` | 设置方块全部属性 |
| `GetBlockSwitchStatus(x, y, z, worldId)` | 获取开关状态 |

## 玩家操作 (Player API)
| 函数签名 | 说明 |
|----------|------|
| `GetPlayer()` | 获取当前玩家对象 |
| `GetPlayerByUin(objid)` | 根据 UIN 获取玩家 |
| `GetPlayerTotal(alive)` | 获取玩家总数 |
| `SetPlayerAttrState(option, value)` | 设置属性状态 |
| `AddItem(playerid, itemid, num, prioritytype)` | 给玩家添加物品 |
| `GetItemNum(playerid, itemid, isAddEquip)` | 获取物品数量 |
| `SetPlayerGamePermits(uin, mode, val)` | 设置游戏权限 |

## 方块操作 (Block API)
| 函数签名 | 说明 |
|----------|------|
| `CreateBlock(pos, blockid, face, worldId)` | 创建方块 |
| `PlaceBlock(blockid, x, y, z, face, color, worldId)` | 放置方块 |
| `GetBlockID(x, y, z, worldId)` | 获取方块 ID |
| `GetBlockDefName(blockid)` | 获取方块定义名 |
| `GetBlockDir(x, y, z, worldId)` | 获取方块方向 |
| `SetBlockColor(x, y, z, color, worldId)` | 设置方块颜色 |
| `GetBlockToolType(blockid)` | 获取方块工具类型 |

## 实体操作 (Actor API)
| 函数签名 | 说明 |
|----------|------|
| `GetActorByObjid(objid, objType)` | 根据 ObjID 获取实体 |
| `GetActorName(objid)` | 获取实体名称 |
| `GetActorID(objid)` | 获取实体 ID |
| `GetActorDir(objid, itype)` | 获取实体方向 |
| `SetActorDir(objid, itype, value)` | 设置实体方向 |
| `GetActorFacade(objid, bhasequip)` | 获取实体外观 |
| `SetActorControl(objid, b)` | 设置控制状态 |

## 物品操作 (Item API)
| 函数签名 | 说明 |
|----------|------|
| `AddItem(num, itemid, data)` | 添加物品 |
| `RemoveItem(data, itemnum, itemid)` | 移除物品 |
| `GetItemData(libobjid)` | 获取物品数据 |
| `GetItemId(objid)` | 获取物品 ID |
| `GetItemType(itemid)` | 获取物品类型 |
| `GetItemStackMax(itemid)` | 获取最大堆叠数 |
| `AddItemToContainer(x, y, z, itemid, num, worldId)` | 向容器添加物品 |

## 界面操作 (UI API)
| 函数签名 | 说明 |
|----------|------|
| `ShowMsgBox()` | 显示消息框 |
| `RegisterEvent(eventName, func)` | 注册事件 |
| `UI.Grid.Click` | 网格点击事件 |
| `UI.SpineComplete` | Spine 动画完成 |
| `UI.Show` | 界面显示事件 |
| `ItemTips.Open` | 物品提示打开 |
| `MiniMapIconClick` | 小地图图标点击 |

## 事件操作 (Event API)
| 函数签名 | 说明 |
|----------|------|
| `AddEvent(cmp, object, event, fn, priority, ...)` | 添加事件监听 |
| `RemoveEvent()` | 移除事件 |
| `RegisterEvent(eventName, funcName, bSvr)` | 注册事件处理 |
| `Block.PlaceBy` | 方块放置事件 |
| `Block.Remove` | 方块移除事件 |
| `Block.Dig.Begin` | 方块挖掘开始 |
| `Player.Collide.Begin` | 玩家碰撞事件 |

## 数学工具 (Math API)
| 函数签名 | 说明 |
|----------|------|
| `Vec3(x, y, z)` | 创建三维向量 |
| `Vec2(x, y)` | 创建二维向量 |
| `math.random(a, b)` | 生成随机数 |
| `math.abs(x)` | 绝对值 |
| `math.sqrt(x)` | 平方根 |
| `math.floor(x)` | 向下取整 |
| `math.ceil(x)` | 向上取整 |
| `math.max(a, b)` | 取最大值 |

## 函数命名规则
| 规则 | 示例 | 说明 |
|------|------|------|
| PascalCase | `CreateBlock`, `GetPlayerID` | 首字母大写驼峰 |
| Get/Set 前缀 | `GetBlockID`, `SetBlockColor` | 读写操作 |
| Add/Remove 前缀 | `AddItem`, `RemoveEvent` | 增删操作 |
| 命名空间点分隔 | `Block.PlaceBy`, `Player.Collide` | 事件使用命名空间 |
| ObjID 参数 | `GetActorByObjid(objid)` | 实体统一使用 ObjID |

## API 入口与旧版函数表

当前 dump 没有独立的扁平函数表。旧版反编译树附带的 genv.txt 不在当前 dump 中，所以按模块搜索。`luascript/api_init.lua` 是客户端 Lua 入口，`luascript/services/` 下 44 个模块按 World、Player、Block 等拆分，`luascript/ugc/` 放 UGC 触发器和组件逻辑。

**使用方法**:
1. 在 `luascript/services/` 中搜索服务函数（如 `FindEcosystem`）
2. 在 `luascript/ugc/` 中搜索触发器 API 和组件实现
3. `self` 参数表示属于某个服务对象
**示例**:
```lua
FindEcosystem = function(self, x, y, z, biomeid)
    -- ...
end,
```
**服务模块**: `luascript/services/` 目录下 44 个模块提供 Lua 层 API 封装。
