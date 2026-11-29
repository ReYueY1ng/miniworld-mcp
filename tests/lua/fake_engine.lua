-- tests/lua/fake_engine.lua
-- Minimal, driveable stand-in for the Mini World Lua engine used by tests.
--
-- Load it from Python with:
--   local lib = lua.execute(read("tests/lua/fake_engine.lua"))
--   local engine = lib.new({ uin = 10001, world_id = 1001 })
--   engine:install()
--
-- Every stub method records its call in engine.calls.  Tests can override a
-- stub with engine:inject(name, fn) and clear recordings with engine:reset().

local FakeEngine = {}

local function next_uuid(engine, prefix)
    engine._seq = engine._seq + 1
    return string.format("%s-%04d", prefix, engine._seq)
end

function FakeEngine.new(opts)
    opts = opts or {}

    local engine = {
        calls = {},
        handlers = {},
        instances = {},
        classes = {},
        prefabs = {},
        _seq = 0,
    }

    -- Recording ------------------------------------------------------------

    function engine:record(name, args)
        local call = { name = name, args = args or {} }
        self.calls[#self.calls + 1] = call
        return call
    end

    function engine:reset()
        self.calls = {}
        self.handlers = {}
        return self
    end

    function engine:reset_state()
        self:reset()
        self.prefabs = {}
        self._seq = 0
        return self
    end

    function engine:calls_for(name)
        local found = {}
        for i = 1, #self.calls do
            if self.calls[i].name == name then
                found[#found + 1] = self.calls[i]
            end
        end
        return found
    end

    function engine:last_call(name)
        for i = #self.calls, 1, -1 do
            if self.calls[i].name == name then
                return self.calls[i]
            end
        end
        return nil
    end

    function engine:inject(name, fn)
        self.handlers[name] = fn
        return self
    end

    function engine:dispatch(name, ...)
        local fn = self.handlers[name]
        if fn then
            return fn(...)
        end
        self:record(name, { ... })
        return nil
    end

    function engine:set_instance(name, instance)
        self.instances[name] = instance
        return instance
    end

    function engine:register_class(name, class)
        self.classes[name] = class
        return class
    end

    -- Stub methods ---------------------------------------------------------

    local function recorded(name, impl)
        return function(self, ...)
            engine:record(name, { ... })
            local fn = engine.handlers[name]
            if fn then
                return fn(self, ...)
            end
            if impl then
                return impl(self, ...)
            end
            return nil
        end
    end

    local AccountManager = {
        uin = opts.uin or 10001,
        nickname = opts.nickname or "FakePlayer",
    }
    AccountManager.getUin = recorded("AccountManager:getUin", function(self)
        return self.uin
    end)
    AccountManager.getNickName = recorded("AccountManager:getNickName", function(self)
        return self.nickname
    end)

    local WorldMgr = {
        world_id = opts.world_id or 1001,
        world_name = opts.world_name or "FakeWorld",
    }
    WorldMgr.getFromWorldID = recorded("WorldMgr:getFromWorldID", function(self)
        return self.world_id
    end)
    WorldMgr.getCurWorldName = recorded("WorldMgr:getCurWorldName", function(self)
        return self.world_name
    end)

    local ScenePrefabMgr = { logoned = true }
    ScenePrefabMgr.getPrefab = recorded("ScenePrefabMgr:getPrefab", function(self, uuid)
        return engine.prefabs[uuid]
    end)
    ScenePrefabMgr.listPrefabs = recorded("ScenePrefabMgr:listPrefabs", function(self)
        local out = {}
        for _, prefab in pairs(engine.prefabs) do
            out[#out + 1] = prefab
        end
        return out
    end)
    ScenePrefabMgr.getCurrentPrefab = recorded("ScenePrefabMgr:getCurrentPrefab", function(self)
        for _, prefab in pairs(engine.prefabs) do
            return prefab
        end
        return nil
    end)

    local SchemaExporter = {
        componentTypes = opts.component_types or {
            { name = "Transform" },
            { name = "ScriptComponent" },
        },
        sceneDataTypes = opts.scene_data_types or { { name = "SceneData" } },
        schemas = opts.schemas or {},
    }
    SchemaExporter.listComponentTypes = recorded("SchemaExporter:listComponentTypes", function(self)
        return self.componentTypes
    end)
    SchemaExporter.listSceneDataTypes = recorded("SchemaExporter:listSceneDataTypes", function(self)
        return self.sceneDataTypes
    end)
    SchemaExporter.getComponentSchema = recorded("SchemaExporter:getComponentSchema", function(self, name)
        return self.schemas[name]
    end)

    local UGCMapResourceMgr = {}
    UGCMapResourceMgr.getMapRes = recorded("UGCMapResourceMgr:getMapRes", function(self)
        return nil
    end)

    local defaults = {
        AccountManager = AccountManager,
        WorldMgr = WorldMgr,
        ScenePrefabMgr = ScenePrefabMgr,
        SchemaExporter = SchemaExporter,
        UGCMapResourceMgr = UGCMapResourceMgr,
    }
    for name, instance in pairs(defaults) do
        engine.instances[name] = instance
        engine.classes[name] = {
            GetInst = function()
                engine:record("UGCClassList." .. name .. ":GetInst", {})
                return instance
            end,
        }
    end

    local UGCClassList = setmetatable({}, {
        __index = function(_, key)
            return engine.classes[key]
        end,
    })
    local ClassList = UGCClassList

    local function lookup_instance(name)
        local instance = engine.instances[name]
        if instance ~= nil then
            return instance
        end
        local class = engine.classes[name]
        if class and class.GetInst then
            return class.GetInst(class)
        end
        return nil
    end

    local function GetInst(name)
        local fn = engine.handlers["GetInst"]
        if fn then
            return fn(name)
        end
        engine:record("GetInst", { name })
        return lookup_instance(name)
    end

    local function UGCGetInst(name)
        local fn = engine.handlers["UGCGetInst"]
        if fn then
            return fn(name)
        end
        engine:record("UGCGetInst", { name })
        return lookup_instance(name)
    end

    -- Prefab / node factory ------------------------------------------------

    function engine:create_prefab(name_or_opts)
        local o = type(name_or_opts) == "table" and name_or_opts or { name = name_or_opts }
        local uuid = o.uuid or next_uuid(self, "prefab")
        local prefab = {
            uuid = uuid,
            name = o.name or "FakePrefab",
            nodes = {},
            node_order = {},
            root_uuid = nil,
        }
        self.prefabs[uuid] = prefab
        self:record("create_prefab", { uuid = uuid, name = prefab.name })
        return prefab
    end

    function engine:add_node(prefab_or_uuid, node_opts)
        local prefab = type(prefab_or_uuid) == "string" and self.prefabs[prefab_or_uuid] or prefab_or_uuid
        assert(prefab and prefab.nodes, "add_node: prefab not found")

        local o = node_opts or {}
        local uuid = o.uuid or next_uuid(self, "node")
        local node = {
            uuid = uuid,
            name = o.name or "Node",
            node_type = o.node_type or "Node",
            parent_uuid = o.parent_uuid,
            children = {},
            components = {},
        }
        prefab.nodes[uuid] = node
        prefab.node_order[#prefab.node_order + 1] = uuid
        if node.parent_uuid then
            local parent = prefab.nodes[node.parent_uuid]
            if parent then
                parent.children[#parent.children + 1] = uuid
            end
        elseif not prefab.root_uuid then
            prefab.root_uuid = uuid
        end
        self:record("add_node", {
            prefab_uuid = prefab.uuid,
            node_uuid = uuid,
            name = node.name,
        })
        return node
    end

    function engine:add_component(prefab_or_uuid, node_or_uuid, component)
        local prefab = type(prefab_or_uuid) == "string" and self.prefabs[prefab_or_uuid] or prefab_or_uuid
        assert(prefab and prefab.nodes, "add_component: prefab not found")
        local node = type(node_or_uuid) == "string" and prefab.nodes[node_or_uuid] or node_or_uuid
        assert(node and node.components, "add_component: node not found")

        local comp = type(component) == "table" and component or { name = component }
        comp.__name = comp.__name or comp.name or "Component"
        node.components[#node.components + 1] = comp
        self:record("add_component", {
            prefab_uuid = prefab.uuid,
            node_uuid = node.uuid,
            name = comp.__name,
        })
        return comp
    end

    -- Installation ---------------------------------------------------------

    function engine:install(env)
        env = env or _G
        env.UGCClassList = UGCClassList
        env.ClassList = ClassList
        env.GetInst = GetInst
        env.UGCGetInst = UGCGetInst
        env.AccountManager = AccountManager
        env.WorldMgr = WorldMgr
        env.ScenePrefabMgr = ScenePrefabMgr
        self.env = env
        return self
    end

    function engine:uninstall()
        local env = self.env
        if not env then
            return self
        end
        env.UGCClassList = nil
        env.ClassList = nil
        env.GetInst = nil
        env.UGCGetInst = nil
        env.AccountManager = nil
        env.WorldMgr = nil
        env.ScenePrefabMgr = nil
        self.env = nil
        return self
    end

    engine.AccountManager = AccountManager
    engine.WorldMgr = WorldMgr
    engine.ScenePrefabMgr = ScenePrefabMgr
    engine.SchemaExporter = SchemaExporter
    engine.UGCMapResourceMgr = UGCMapResourceMgr
    engine.UGCClassList = UGCClassList
    engine.ClassList = ClassList
    engine.GetInst = GetInst
    engine.UGCGetInst = UGCGetInst

    return engine
end

return FakeEngine
