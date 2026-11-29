# 脚本系统知识库

本文档说明迷你世界 UGC 脚本的存储结构、类型分类、打包机制，以及通过 MWRC 进行脚本注入和调试的方法。

## 脚本存储结构

脚本通过 `componentsmgr.lua` 进行管理，形成一条完整的加载链：

```
ugc_init.lua
  └── framework_init.lua
       └── components_init.lua
            └── componentsmgr.lua  ← 脚本注册中心
```

框架初始化时，`components_init.lua` 负责聚合所有组件的 `require()` 调用，`componentsmgr.lua` 管理组件生命周期和脚本注册。

## 脚本类型

| 类型 | 中文名 | 说明 | 典型用途 |
|------|--------|------|----------|
| `TriggerScript` | 触发器脚本 | 基于事件驱动的回调脚本 | 玩家加入、方块放置、计时器触发 |
| `ComponentScript` | 组件脚本 | 继承 `ComponentClass` 的实体行为 | 移动、战斗、技能、背包 |
| `CustomScript` | 自定义脚本 | 用户创建的独立脚本 | 独立游戏逻辑、自定义 UI |

触发器脚本在 `logic/trigger/` 目录下，按领域分类（actor、player、block、item 等）。组件脚本在 `framework/components/` 目录下，约 100 个游戏组件。

## 脚本打包机制

迷你世界将脚本**打包成二进制格式**存储在 `.data` / `.data2` 文件中，加载时通过 `loadwwwcache()` 进行 xxtea 解密。

这意味着：

- 直接修改 `.lua` 源文件**无效**，游戏不会读取这些文件
- 脚本文件是逆向导出的结果，不是运行时使用的文件
- 修改需要通过运行时注入，而非文件替换

## 通过 MWRC 注入

MWRC 使用 `loadstring` 机制绕过打包限制，在运行时直接执行 Lua 代码：

```
MWRC 服务器
  → WebSocket 发送 loadstring 消息
    → 游戏客户端接收
      → VM 沙箱执行 Lua 代码
```

注入流程：
1. 在服务器控制台输入 `/loadstring <lua代码>`
2. 服务器通过 WebSocket 发送 `{"type":"loadstring","code":"<lua代码>"}` 消息
3. 客户端 VM 沙箱接收并执行代码
4. 执行结果通过 `print` 返回给服务器

`loadstring -q` 参数可静默执行，不向客户端打印输出。

## 脚本调试方法

MWRC 提供多种脚本调试工具：

| 方法 | 命令 | 用途 |
|------|------|------|
| 执行代码 | `/loadstring <lua>` | 运行任意 Lua 代码并查看返回值 |
| 静默执行 | `/loadstring -q <lua>` | 不打印输出，适合纯副作用代码 |
| 发送消息 | `/showmsg <msg>` | 在游戏内显示提示信息 |
| 聊天输出 | `/say <msg>` | 通过玩家聊天发送消息 |
| 服务端日志 | `print` 函数 | 在服务器控制台查看输出 |

调试技巧：
- 使用 `print(tostring(变量))` 在服务器控制台查看变量值
- 通过 `/showmsg` 在游戏内实时显示调试信息
- 使用 `-q` 参数执行不需要输出的代码

## MCP 工具操作脚本

MCP 插件提供两个核心工具与脚本交互：

### execute_lua 工具

在游戏客户端执行 Lua 代码，功能等同于 `/loadstring` 命令：

```json
{
  "tool": "execute_lua",
  "parameters": {
    "code": "print('Hello from MCP')"
  }
}
```

工具通过 MWRC 服务器转发到客户端执行，返回执行结果。

### get_script 工具

获取指定脚本的源代码内容。用于查看已加载的组件或触发器脚本逻辑。

```json
{
  "tool": "get_script",
  "parameters": {
    "name": "脚本名称"
  }
}
```

两个工具配合使用，可以实现"查看脚本逻辑 → 修改运行时行为"的完整工作流。
