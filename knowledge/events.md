# 迷你世界 UGC 事件系统

## 事件体系

- **GameEventType**（沙盒引擎层）：全局事件，用 `SubscribeGameEvent()` 注册
- **ObjectEvent**（UGC 框架层）：对象级事件，用组件的 `self:AddEvent()` 注册

---

## 事件类型分类

| 分类 | 说明 | 典型场景 |
|------|------|----------|
| **玩家事件** | 登录/登出/移动/攻击/死亡 | 联机大厅、战斗系统 |
| **实体事件** | 怪物和 NPC 的生成/销毁/碰撞 | AI 行为、战斗判定 |
| **方块事件** | 方块放置/破坏/容器操作 | 自定义方块、建造工具 |
| **世界事件** | 世界加载/离开/游戏阶段 | 多人联机、地图切换 |
| **UI/输入事件** | 鼠标点击/键盘/快捷栏 | 自定义界面、HUD |
| **任务事件** | 任务更新/完成/成就达成 | 剧情系统、奖励发放 |

---

## 每类 Top-5 常用事件

### 玩家事件 (Player)

| 事件名 | 触发时机 |
|--------|----------|
| `PlayerEnterGame` | 玩家进入游戏 |
| `PlayerLeaveGame` | 玩家离开游戏 |
| `PlayerDie` / `PlayerRevive` | 玩家死亡/复活 |
| `PlayerAttack` / `PlayerBeHurt` | 攻击/受伤 |
| `PlayerUseItem` | 使用物品 |

### 实体事件 (Actor/Mob)

| 事件名 | 触发时机 |
|--------|----------|
| `ActorCreate` / `ActorDie` | 实体生成/死亡 |
| `ActorAttack` / `ActorBeHurt` | 攻击/受伤 |
| `ActorCollide` | 实体碰撞 |
| `ActorAreaIn` / `ActorAreaOut` | 区域进出 |
| `MobCreate` / `MobDie` | 怪物专用 |

### 方块事件 (Block)

| 事件名 | 触发时机 |
|--------|----------|
| `BlockAdd` | 方块被放置 |
| `BlockRemove` / `BlockDestroy` | 方块被移除/破坏 |
| `BlockPlaceBy` | 玩家放置方块 |
| `BlockDigEnd` | 挖掘完成 |
| `BlockContainerChange` | 容器变化 |

### 世界事件 (World)

| 事件名 | 触发时机 |
|--------|----------|
| `OnEnterWorld` / `OnLeaveWorld` | 进入/离开世界 |
| `OnBeforeLeaveWorld` | 离开世界前 |
| `EnterWorld` / `LeaveWorld` | 全局版本 |
| `WorldChange` / `MapLoadedResult` | 世界切换/地图加载 |

### UI/输入事件 (UI/Input)

| 事件名 | 触发时机 |
|--------|----------|
| `OnClick` / `OnMouseDown` / `OnMouseUp` | 鼠标操作 |
| `OnPropertyChange` | 属性变化 |
| `PlayerBackPackChange` | 背包变化 |
| `PlayerSelectShortcut` | 快捷栏选择 |

### 任务事件 (Task)

| 事件名 | 触发时机 |
|--------|----------|
| `TaskUpdate` / `TaskComplete` | 任务更新/完成 |
| `TaskObjectiveUpdate` | 目标更新 |
| `TaskReward` / `AchievementChange` | 奖励/成就变化 |

---

## 事件注册方式

### UGC 组件事件（ObjectEvent）

```lua
function Script:OnStart()
    self:AddEvent(ObjectEvent.BlockRemove, self.OnBlockRemove)
    self:AddEvent(ObjectEvent.OnPropertyChange, self.OnPropertyChange, "demo", "num")
end
function Script:OnBlockRemove(event)
    print("方块被破坏: ", event.x, event.y, event.z)
end
```

### 沙盒引擎事件（GameEventType）

```lua
SubscribeGameEvent(nil, GameEventType.BackPackChange, function(context)
    print("背包已更新")
end)
```

### 自定义事件

```lua
SandboxLua.eventDispatcher:CreateEvent(self, "MyCustomEvent")
SandboxLua.eventDispatcher:SubscribeEvent(self, "MyCustomEvent", self, function(pContent)
    print("收到自定义事件: ", pContent)
end)
```

---

## 事件数据与注意事项

事件回调的 `event` 对象常用字段：坐标（`x`,`y`,`z`）、碰撞目标（`pTarget`）、碰撞点（`point`）、法线（`normal`）、冲量（`impulse`）、是否进入（`bEnter`）。ObjectEvent 键值映射：`BlockRemove → "CE_OnBlockRemove"`、`OnCollide → "CE_OnCollide"`、`ActorDie → "Actor.Die"`

**注意**：ObjectEvent 在 `OnStart()` 注册，GameEventType 可在任意位置；组件事件随销毁自动解绑，GameEventType 需手动管理；高频事件避免重逻辑；部分事件支持参数筛选，如 `self:AddEvent(ObjectEvent.OnPropertyChange, fn, "propName")`
