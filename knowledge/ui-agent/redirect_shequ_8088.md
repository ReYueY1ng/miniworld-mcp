# 社区接口 8081 → 8088：1.61.0 的 UGC 3.0 能建图了

2026-12-16 实测（instabox-app-testing，客户端 1.61.0(171233)）。

## 现象与原因

| 检查 | 结果 |
|---|---|
| `curl https://shequ.mini1.cn:8081/` | `(28) timed out after 10 s` |
| `curl https://shequ.mini1.cn:8088/` | `HTTP 404`，0.6-0.9 s（**活着**） |
| 8080 / 8087 | 也超时 |
| 运行时 `g_http_root` | `https://shequ.mini1.cn:8081/`（`g_http_root_map` 同值） |
| `ClientUrl:GetUrlList("Http")` | `shequ.mini1.cn:8081:true` |

登录页的「网络较差 / 检查配置中 ..」就是 8081 超时的表现。8081 不可达时，创作工具 3.0 的
模板目录永远为空：`tablist` / `maplist` 子节点都是 0，点「开始创作」无反应，日志报
`Comp_NewArchiveStoreCtrl.lua:267: attempt to index local 'topPageCfg' (a nil value)`。

## URL 从哪来

`miniui/module/commoncomp/globaldata.lua:229 InitServerUrls()`：

```lua
g_http_root     = ClientUrl:GetUrlString("Http")
g_http_root_map = get_version_ma_map_url() or ClientUrl:GetUrlString("HttpMap")
```

`ClientUrl` 是原生类（`ui/mobile/clienturl/clienturl.lua` 只是 Lua 包装，值来自 C++）；
两个 `g_http_root*` 是全局变量，Lua 侧 498 处直接读它们，其余走 `ns_http.func.*`。

## 运行期重定向（可行，已验证）

在客户端里把 8081 改写为 8088，两条路一起打：改全局 + 包一层 `ns_http.func`（覆盖直接
拼 URL 的调用点，例如 `mapservice.getserver() .. "/miniw/..."`）。

```lua
local function fix(s)
  return (s:gsub("shequ%.mini1%.cn:8081", "shequ.mini1.cn:8088"))
end
if not ns_http._fix8088 then
  local orig = ns_http.func
  ns_http.func = setmetatable({}, { __index = function(t, k)
    local f = orig[k]
    if type(f) ~= "function" then return f end
    local w = function(...)
      local a = { ... }
      for i = 1, #a do
        if type(a[i]) == "string" then a[i] = fix(a[i]) end
      end
      return f(unpack(a))
    end
    t[k] = w
    return w
  end })
  ns_http._fix8088 = true
end
g_http_root     = fix(g_http_root)
g_http_root_map = fix(g_http_root_map)
```

通过 MWRC 的 `loadstring` 执行后返回值：
`https://shequ.mini1.cn:8088/ | https://shequ.mini1.cn:8088/`。

**注意时序**：`InitServerUrls()` 在进登录页时跑一次，覆盖全局。所以在登录之后再执行本补丁，
或者把补丁挂在登录之后的第一帧（本轮是登录进大厅后执行），否则 `g_http_root` 会被重置回 8081。

## 重定向之后

- 大厅 → 开始游戏 → 地图库 → 创建新地图 → 选择玩法 → **创作工具** → 版本选择 → **测试版(ugc3)**：
  `ParamFrame3.tablist` **2** 个子节点（全部 / 活动玩法）、`ParamFrame3.maplist` **8** 个模板：
  随机地形、**平坦草地**、迷你国风集市、枪械地图、拼豆工坊、浮空小岛、纯白画布、平坦水域。
  重定向前这两个列表都是 0。
- `info` 面板：`nameEdit` = 地图名（默认 `TestAgent的玩法`）、`mapInfo/name`、`introTxt`、`modList`。
- 选「平坦草地」+ 名字 `UiAgent3GrassFlat` + `Start`(开始创作) → 进入 **SceneEditorMainframeAutoGen**，
  地图就是一张草方块平坦地图（`GameWaterMark` 显示「未审核」，即 UGC 工程）。
- 未提交 3.0 工程时没有再触发 `topPageCfg` 报错。

## 3.0 编辑器全是 FGUI（更正）

第一版结论写成「触发器编辑器是 CEF 网页」是错的：它的源码就在 `miniui/module/ugc/visualcode/`
（`visualcodemainview/*`、`visualcodearrangeworkspace.lua`、`visualcodedragnode.lua`，另有
`uieditor/`、`resourcelib/`、`blueprint/`、`newtriggerstore/` 等纯 Lua 模块），打开后是 GRoot 的
**直接子节点** `VisualCodeMainViewAutoGen`（path `7`，33 个子节点），`stageLayer` / `AddTemplate` /
`AddEventBtn` / `BlockRootNode` / `scriptEdit` / `attributeRoot` 全在 FGUI 树里。

之前看到「打开后没有任何新节点」的真正原因是**点错了对象**：`fgui action=hit` 落在 `btn_vscode` 的图标子节点上，
事件没到按钮本身，视图没被创建。按 ref 直接 `fgui action=act op="click"`（`3/15/1/0`）之后视图立刻出现。

所以这一层完全能用 fgui facade 驱动，实测（全程 `fgui action=act`，没有 X11 点击）：

| 动作 | 结果 |
|---|---|
| `3/15/1/0` btn_vscode | `VisualCodeMainViewAutoGen` 出现在 path `7` |
| `7/0/2` AddEventBtn | 事件面板打开，3101 个节点；`7/19/3/1/0/3` = 「当游戏创建」 |
| 点它 | `7/0/3/0` 生成块：`blockName` = `当游戏创建1`，事件槽 `当游戏创建` |
| `7/0/3/0/5`（块内加号，位于 25,722） | 动作面板：`7/33/1/2/9/0/2/1/0/2` = 「输出日志」 |
| 点它 | 块内出现 `0/5/2 输出` + `0/5/3/2 日志` + `0/5/4/3 日志输出框` |

截图里看到的是渲染结果，FGUI 树里能读到的就是同一套对象；截图只用于给人看。

`fgui action=shot scope="screen" hide_ui=true` 截不含 FGUI 的帧；默认 `scope="ui"`/`screen` 截带 UI 的合成帧。
整窗证据用 `mwctl shot`（X11 抓窗）。

## 触发器里实际做出来的东西

`触发器` → 画布「世界组件1」→ 添加触发器 → 事件「当游戏创建」→ 动作「输出日志」→ 动作
「设置游戏时间为 0」，形成：

```
当游戏创建1
  输出 日志 → 日志输出框
  设置游戏时间为 0
```

截图见 `evidence/2026-12-16/ugc3/`。搭建模式里点地面是**挖方块**（我误挖了一个坑，撤销按钮
`buttonRevoke` 能撤，但镜头停在坑里没有恢复），放置方块的入口尚未确认。
