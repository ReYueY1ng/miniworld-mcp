# UGC 3.0 Quickstart

Remote control Mini World through MWRC to execute Lua scripts using the UGC 3.0 API.

## 1. Connect MWRC

MWRC is a Python WebSocket server paired with an in-game Lua client.

```bash
pip install -r requirements.txt
python main.py
```

The server listens on `127.0.0.1:11455` (WebSocket). Inject `MWRCClient.lua` into the Mini World client. It connects automatically and you can start executing Lua remotely.

```
MWRC Server (Python) ←→ WebSocket (port 11455) ←→ Game Client (Lua)
```

## 2. Basic Lua Execution (loadstring)

MWRC provides the `execute_lua` tool, wrapping the `/loadstring` command. The client runs code through `genv.loadstring()` in a sandboxed environment.

```
MCP tool → execute_lua → MWRC server → WebSocket → client loadstring()
```

```bash
/loadstring return 1 + 1        # Returns: [true, 2]
/loadstring -q return 1 + 1     # Silent mode, no print output
```

## 3. Common UGC 3.0 Script Patterns

### Create and Find Objects

```lua
-- Spawn a prefab at world coordinates
local objs = GameObject:CreatePrefab(ObjType.Actor, "prefab_id", 100, 60, 200, 1)

-- Find an existing object by ID
local obj = GameObject:FindObject("some_obj_id")
```

### Register Events

```lua
-- Listen to game events via Component:AddEvent
local cmp = {}
cmp.openFnArgs = { OnStart = true }

function cmp:OnStart()
    self:AddEvent(TriggerEvent.GameAnyPlayerEnterGame, function(self, params)
        Player:NotifyGameInfo2Self(params.eventobjid, "Welcome!")
    end)
end
```

Common trigger events: `GameAnyPlayerEnterGame`, `GameAnyPlayerLeaveGame`, `PlayerAddItem`.

### Read and Write Blocks

```lua
local hostUin = Player:GetHostUin()
local blockId = Block:GetBlockID(100, 60, 200)       -- read block type
Block:PlaceBlock(57, 100, 60, 200)                     -- place block
Block:SetBlockAll(100, 60, 200, 57, 0)                 -- set with data param
Block:DestroyBlock(100, 60, 200, true)                  -- destroy (with drop)
Block:SetBlockDir(100, 60, 200, FaceDir.South)         -- set direction
```

## 4. Editor Workflow Overview

Mini World's editors form a pipeline from scene design to executable logic:

```
UGC Editor (main entry)
  ├── Map Editor       → terrain, scene objects, camera
  ├── Script Editor    → Blockly visual programming → Lua output
  ├── Trigger Editor   → AI behavior trees, event-driven blocks
  ├── Component Editor → UI layout and custom components
  └── Particle Editor  → effects and parameters
```

Trigger editor fires events, script editor generates Lua, component editor builds UI, particle editor crafts effects. All editors share one resource library. MWRC injects generated Lua at runtime via `loadstring`, bypassing the normal packaging flow.

## 5. Component Script Quickstart

Components in UGC 3.0 use `propertys` for metadata and lifecycle methods for behavior.

```lua
local MyComponent = {}

-- Editor-visible properties
MyComponent.propertys = {
    speed = { sort = 1, type = "number", default = 5, displayName = "Move Speed" },
    enabled = { sort = 2, type = "bool", default = true, displayName = "Active" },
}

MyComponent.openFnArgs = { OnStart = true, OnUpdate = true }

function MyComponent:OnStart()
    self.gameObject = self:GetGameObject()
    self:AddEvent(TriggerEvent.GameAnyPlayerEnterGame, function(self, params)
        Player:NotifyGameInfo2Self(params.eventobjid, "Component active!")
    end)
end

function MyComponent:OnUpdate(dt) end

return MyComponent
```

- `propertys` defines editor-visible config: `sort`, `type`, `default`, `displayName`
- `openFnArgs` declares which lifecycle hooks the component uses
- `OnStart()` fires when `gameObject` is available
- `AddEvent()` / `PushCustomEvent()` handle inter-component communication

## 6. Error Troubleshooting

| Error | Symptom | Fix |
|-------|---------|-----|
| Compilation | `syntax error near ...` | Check brackets, quotes, syntax |
| Runtime | `attempt to index a nil value` | Verify object exists; check API name |
| No connection | "Client was not connected" | Confirm client is injected and connected |
| Bad argument | `bad argument #1 to ...` | Match parameter types and order |
| Sandbox | `io` / `os` / `debug` unavailable | Use UGC API: `Player`, `Block`, `World`, `GameObject` |

The UGC 3.0 sandbox disables `io`, `os`, `debug`, `ffi`, `jit`, and `package`. Use `Player:GetHostUin()` instead of `os.getenv()`, and `World:GetHours()` instead of `os.date()`.

## References

- [MWRC Project Docs](../../../AGENTS.md) · [UGC 3.0 Types](../miniworld-code-3.0/AGENTS.md) · [UGC Wiki](https://dev-wiki.mini1.cn/ugc-wiki/)
