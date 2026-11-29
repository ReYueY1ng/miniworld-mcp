# 组件系统 (Components)

UGC 框架中所有游戏行为通过 `ComponentClass("Name")` 定义的组件实现。框架内约 100 个内置组件，注册在 `components_init.lua` 中。

## ComponentClass 生命周期

组件从创建到销毁经历五个阶段，部分组件有持久化扩展（OnSave/OnLoad）：

| 阶段 | 方法 | 说明 |
|------|------|------|
| 初始化 | `Init()` | 分配内部状态，不能访问 `gameObject` |
| 启动 | `OnStart(isFirstCreate)` | `gameObject` 就绪。`true`=新创建，`false`=从存档加载 |
| 帧更新 | `OnUpdate(dt)` | 每帧调用，`dt` 为帧间隔 |
| 定时器 | `OnTick(dt)` | 固定频率调用（Status、Task 等使用） |
| 销毁 | `OnDestroy()` | 清理资源 |

调用顺序：`Init() → OnStart() → OnUpdate(dt)/OnTick(dt) → OnDestroy()`，持久化走 `OnSave()→OnLoad(data)`。

## 常用组件类型

| 类型 | 目录 | 说明 | 示例 |
|------|------|------|------|
| 基础 | `base/` | 核心可复用组件 | Transform、Model、Physics、Status、HP |
| 角色 | `actor/` | 实体行为 AI | Move、Fight、Skill、Ride、Tame |
| 方块 | `block/` | 可交互方块 | Door、Chest、Window、Cropblock |
| 特效 | `effect/` | 状态效果 | DoHarm、DoExplode、Recover |
| 世界 | `world/` | 世界规则 | MobGen、Rebirth、Skybox |
| 背包 | `grid/` | 物品栏网格 | GridContainer、EquipGridContainer |
| 玩家 | `player/` | 玩家控制器 | PlayerController |
| AI | `ai/` | 行为树 | BTreeCom |

## propertys 编辑器元数据

`propertys` 表定义组件在编辑器中可见的配置属性：

```lua
propertys = {
    moveSpeed = {
        sort = 1, type = "number", default = 5, displayName = "移动速度",
    },
}
```

| 字段 | 说明 |
|------|------|
| `sort` | 排列顺序，数字越小越靠前 |
| `type` | `number`、`string`、`bool`、`table` 等 |
| `default` | 默认值 |
| `displayName` | 编辑器显示名，可用 `UGCTools.GetS(id)` 本地化 |
| `permission` | `CmpProPermission.Private` 使属性编辑器不可见 |
| `isSave` / `isReset` | 设为 `false` 可禁用存档或重置恢复 |

自定义 Get/Set 可包装原生访问（参考 `transform.lua`、`move.lua`）。枚举下拉框用 `Mini.Enum({ Key = { sort, value, displayName } })`。

## 组件注册方式

所有组件在 `components_init.lua` 中通过 `require()` 按依赖顺序注册：

1. 在对应子目录（`base/`、`actor/`、`block/` 等）创建 `.lua` 文件
2. 用 `ComponentClass("组件名")` 定义组件，实现生命周期方法
3. 在 `components_init.lua` 中添加 `require()` 语句

参考模板：`cmptemplate/templatebase.lua`

## Lua 代码示例

```lua
local ComponentClass = ComponentClass
local Counter = ComponentClass("Counter")

Counter.propertys = {
    count = { sort = 1, type = "number", default = 0, displayName = "初始计数" },
    maxCount = { sort = 2, type = "number", default = 10, displayName = "最大计数" },
}
Counter.openFnArgs = {
    GetCount = { displayName = "获取计数", params = {}, returnType = "number" },
}

function Counter:Init()
    self.m_currentCount = 0
    self.m_elapsed = 0
end

function Counter:OnStart(isFirstCreate)
    if isFirstCreate then
        self.m_currentCount = self.propertys.count or 0
    end
end

function Counter:OnTick(dt)
    self.m_elapsed = self.m_elapsed + dt
    if self.m_elapsed >= 1.0 then
        self.m_elapsed = 0
        self.m_currentCount = self.m_currentCount + 1
        if self.m_currentCount >= (self.propertys.maxCount or 10) then
            self.m_currentCount = 0
        end
    end
end

function Counter:OnDestroy()
    self.m_currentCount = 0
end

function Counter:GetCount()
    return self.m_currentCount
end

return Counter
```

## 注意事项

- 不要在组件表中定义 `propertys`/`openFnArgs` 和生命周期方法之外的字段（框架会校验）
- `demo/` 是死代码，`cmptemplate/` 是编辑器模板，都不在运行时注册
- 空的 `OnStart`/`OnTick` 合法，组件仍会收到生命周期调用
