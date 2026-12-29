# 触发器系统 (Trigger System)

## 触发器概念

迷你世界 UGC 触发器采用 **事件→条件→动作 (Event→Condition→Action)** 模式。当游戏内发生特定事件时，系统检查是否满足预设条件，然后执行对应的回调动作。

```
事件发生 → 条件判断 → 执行动作
   ↓           ↓          ↓
Player.Join  队伍==红方   给予武器
```

触发器是 UGC 模组的核心机制，让创作者无需编写代码即可实现复杂的游戏逻辑。触发器编辑器生成的可视化积木最终会被转换为 Lua 脚本执行。

## 触发器编辑器使用方式

触发器编辑器是迷你世界编辑器内置的可视化编程工具，位于编辑器工具栏的"触发器"面板。

| 步骤 | 操作 | 说明 |
|------|------|------|
| 1 | 打开触发器面板 | 点击编辑器顶部"触发器"按钮 |
| 2 | 新建触发器 | 点击"+"创建空白触发器 |
| 3 | 添加事件 | 从事件列表选择触发条件 |
| 4 | 添加条件 | 设置额外判断（可选） |
| 5 | 添加动作 | 选择要执行的操作 |
| 6 | 保存测试 | 保存后进入游戏模式测试 |

编辑器将可视化积木自动编译为 Lua 代码，运行在 GameVM 沙箱中。

## 常用触发器事件类型

| 事件分类 | 事件名 | 参数 | 说明 |
|----------|--------|------|------|
| 游戏流程 | `Game.Load` | 无 | 游戏加载完成 |
| 游戏流程 | `Game.Start` | 无 | 游戏开始 |
| 游戏流程 | `Game.End` | 无 | 游戏结束 |
| 游戏流程 | `Game.TimeOver` | 无 | 游戏时间结束 |
| 玩家 | `Player.Init` | objid | 玩家初始化完成 |
| 玩家 | `Player.Die` | objid | 玩家死亡 |
| 玩家 | `Player.Revive` | objid | 玩家复活 |
| 玩家 | `Player.JoinTeam` | objid, teamid | 玩家加入队伍 |
| 玩家 | `Game.AnyPlayer.EnterGame` | uin | 任意玩家进入 |
| 玩家 | `Game.AnyPlayer.LeaveGame` | uin | 任意玩家离开 |
| 方块 | `Block.Add` | blockid, x, y, z | 方块被添加 |
| 方块 | `Block.Remove` | blockid, x, y, z | 方块被移除 |
| 方块 | `Block.PlaceBy` | blockid, objid | 玩家放置方块 |
| 方块 | `Block.DestroyBy` | blockid, objid | 玩家破坏方块 |
| 物品 | `Player.AddItem` | objid, itemid | 获得物品 |
| 生物 | `Actor.Die` | objid | 生物死亡 |
| UI | `CustomUI.Click` | uielement | 自定义界面点击 |

> 完整事件列表请参考 events.md。

## 触发器与脚本的关系

触发器是脚本的上层抽象。编辑器中的可视化积木最终生成 Lua 代码，通过 GameVM 沙箱执行。

```
触发器编辑器 → Lua 脚本 → GameVM 沙箱 → Trigger 系统 → API 层
```

**关键点：**
- 触发器生成的代码运行在沙箱环境中，不能访问系统 API
- 每个触发器对应一个事件监听器，多个触发器可以监听同一事件
- 触发器支持条件分支，条件不满足时不会执行动作
- 生成的代码通过 `registerEvent_NoSSMod()` 注册到事件系统

## Lua 注册触发器

触发器系统底层通过 `ScriptSupportEvent` 类注册事件监听。以下是手动注册触发器的 Lua 代码示例：

```lua
-- 获取事件系统实例
local SSEvent = GameVM.ScriptSupportEvent

-- 注册简单事件（无条件）
SSEvent:registerEvent_NoSSMod("Player.Die", function(param)
    local objid = param.objid
    print("玩家 " .. objid .. " 死亡了")
    GameVM.Player:reviveToPos(objid, 0, 0, 0)
end)

-- 注册带条件的方块事件（按方块ID过滤）
SSEvent:registerEvent_NoSSMod("Block.PlaceBy", function(param)
    local objid = param.objid
    local blockid = param.blockid
    print("玩家 " .. objid .. " 放置了方块 " .. blockid)
end, {1, 2, 3})  -- 条件：只监听方块ID为1,2,3

-- 批量注册
local events = {
    event_player_dead = function(param) print("玩家死亡") end,
    event_player_revived = function(param) print("玩家复活") end,
}
SSEvent:register(events)
```

**事件参数结构：**
| 参数名 | 类型 | 说明 |
|--------|------|------|
| `objid` | number | 对象ID |
| `blockid` | number | 方块类型ID |
| `x, y, z` | number | 坐标位置 |
| `uin` | string | 玩家唯一标识 |
| `teamid` | number | 队伍ID |
| `itemid` | number | 物品ID |

## 通过 MCP 操作触发器

触发器**积木图本身**可以通过 `trigger` 门面直接编辑，不需要点开面板拖积木：

| action | 作用 |
|--------|------|
| `list` | 读取画布上的触发器：名称、启停、事件/条件/动作及其参数值 |
| `catalog` | 分页浏览积木定义（`branch=event/condition/action`，`query` 匹配文本） |
| `create` | 新建空触发器（没有画布时自动建一个） |
| `add` | 给触发器加事件/条件/动作，`params` 按位置填参数 |
| `set` | 改名、启停、写参数 |
| `remove` | 删除积木；删触发器会连同三条分支一起删 |
| `save` | 落盘 workspace.db / trigger.db / actor.db 并重新生成 Lua |

修改默认留在内存里（等同“在编辑器里改完但还没保存”）；打开着的触发器编辑页会在
每次修改后自动重建（`RESET_WORKSPACE` 全量重绘舞台并刷新事件列表），返回体里
`refreshed` 表示这一步是否真的刷了页面。

底层仍然落成原来的结构：一个触发器是 `VCTriggerBlock`，三个分支
（`children.event/condition/action`）挂事件、布尔条件与动作积木，参数是挂在
积木 `messages[1].args` 上的参数块（`paramid` + `valuetype` + `value`）。
与 `registerEvent_NoSSMod()` 的动态注册是两条路径：后者是运行时脚本，前者是
编辑器里可见、可继续手动修改的积木。

**其它方式：**

**1. 生成触发器代码**
MCP 也可以直接生成 Lua 代码，通过 `exec_lua` 注入游戏执行（不进入积木图）。

**2. 查询运行状态**
运行期是否触发、触发了什么，用 `read_debug_log` 查 VisualCode 调试缓存。

**3. 与可视化积木协同**
积木图与手写脚本共享同一个事件分发系统；积木保存后由编辑器生成 Lua 并持久化。
