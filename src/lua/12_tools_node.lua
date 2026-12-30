-- 12_tools_node.lua — node operations
-- Dependencies: 00_util (make_success, make_error, WalkPrefab), 02_session (Resolver, with_session), 01_registry (MiniWorldMCP)
-- Registers: add_node, remove_node, list_nodes, update_node

 ---------------------------------------------------------------------------
-- Tools: Node Operations (add_node, remove_node, list_nodes, update_node)
---------------------------------------------------------------------------

local MiniWorldMCP = M.MiniWorldMCP
local make_success = M.make_success
local make_error = M.make_error
local error_code_for = M.error_code_for
local WalkPrefab = M.WalkPrefab
local with_session = M.with_session
local Resolver = M.Resolver

local function mark_prefab_dirty(prefab)
    if type(M.MarkPrefabDirty) == "function" then M.MarkPrefabDirty(prefab) end
end

MiniWorldMCP.register('add_node', with_session(function(args)
    args = args or {}

    local prefab, err = Resolver.ResolvePrefab(args)
    if not prefab then return make_error(err, error_code_for(err)) end

    local parent = nil
    local parentSelector = args.parent_uuid or args.parent_path or args.parent_index or args.parent_name
    if prefab.root then
        if parentSelector == nil or parentSelector == "" then
            return make_error(
                "prefab already has a root; parent_uuid/parent_path/parent_index/parent_name required",
                "INVALID_PARAMS")
        end
        local parentArgs = {
            node_uuid = args.parent_uuid,
            node_path = args.parent_path,
            node_index = args.parent_index,
            node_name = args.parent_name,
        }
        local parentErr
        parent, parentErr = Resolver.ResolveNodeSelector(prefab, parentArgs)
        if not parent then
            return make_error(parentErr or ("parent not found in prefab: " .. tostring(parentSelector)),
                "NOT_FOUND")
        end
    elseif parentSelector ~= nil and parentSelector ~= "" then
        return make_error("prefab has no root yet; omit parent selectors to create the root node", "INVALID_PARAMS")
    end

    local nodeType = args.node_type or "emptynode"
    local node = prefab:CreateNode(nodeType, parent)
    if not node then
        return make_error("CreateNode returned nil", "EXEC_FAILED")
    end

    if args.name and args.name ~= "" then
        node:SetName(args.name)
    end
    mark_prefab_dirty(prefab)

    return make_success({
        node = Resolver.NodeMeta(node),
        is_root = prefab.root == node,
    })
end))

MiniWorldMCP.register('remove_node', with_session(function(args)
    if not args or args.confirm ~= true then
        return make_error("remove_node requires confirm=true", "CONFIRM_REQUIRED")
    end

    local prefab, err = Resolver.ResolvePrefab(args)
    if not prefab then return make_error(err, error_code_for(err)) end

    local node, nodeErr = Resolver.ResolveNodeSelector(prefab, args)
    if not node then
        return make_error(nodeErr or ("node not found: " .. tostring(args.node_uuid)), "NOT_FOUND")
    end

    local wasRoot = prefab.root == node

    if node.parent then
        node.parent:RemoveChild(node)
    end

    if wasRoot then
        prefab.root = nil
    end
    mark_prefab_dirty(prefab)

    return make_success({
        removed = true,
        was_root = wasRoot,
        node_uuid = node.uuid or args.node_uuid,
    })
end))

MiniWorldMCP.register('list_nodes', with_session(function(args)
    local prefab, err = Resolver.ResolvePrefab(args)
    if not prefab then return make_error(err, error_code_for(err)) end

    local out = {}
    WalkPrefab(prefab.root, function(n)
        out[#out + 1] = Resolver.NodeMeta(n)
    end)

    return make_success({
        nodes = out,
        total = #out,
        root_uuid = prefab.root and prefab.root.uuid or nil,
    })
end))

MiniWorldMCP.register('update_node', with_session(function(args)
    args = args or {}

    local prefab, err = Resolver.ResolvePrefab(args)
    if not prefab then return make_error(err, error_code_for(err)) end

    local node, nodeErr = Resolver.ResolveNodeSelector(prefab, args)
    if not node then
        return make_error(nodeErr or ("node not found: " .. tostring(args.node_uuid)), "NOT_FOUND")
    end

    local applied = {}

    -- Node properties (set_node_props)
    if args.name ~= nil then
        node:SetName(args.name)
        applied.name = args.name
    end
    if args.active ~= nil then
        node.active = args.active and true or false
        applied.active = node.active
    end

    -- Transform (set_transform) — auto-create Transform if missing
    local hasTransform = args.position ~= nil or args.rotation ~= nil or args.scale ~= nil
    if hasTransform then
        local function validate_vector(axis, value)
            if value == nil then return nil end
            if type(value) ~= "table" or #value < 3 then
                return axis .. " must be [x, y, z] with 3 finite numbers"
            end
            for index = 1, 3 do
                local number = value[index]
                if type(number) ~= "number" or number ~= number
                    or number == math.huge or number == -math.huge then
                    return axis .. " must contain 3 finite numbers"
                end
            end
            return nil
        end
        for _, axis in ipairs({ "position", "rotation", "scale" }) do
            local vectorError = validate_vector(axis, args[axis])
            if vectorError then
                return make_error(vectorError, "INVALID_PARAMS")
            end
        end
        if not node:GetComponentByName("Transform") then
            node:CreateComponent("Transform")
        end

        local function apply(axis, fn)
            local v = args[axis]
            if v ~= nil then
                fn(node, v[1], v[2], v[3])
                applied[axis] = { v[1], v[2], v[3] }
            end
        end

        apply("position", node.SetPosition)
        apply("rotation", node.SetRotation)
        apply("scale", node.SetScale)
    end

    mark_prefab_dirty(prefab)
    return make_success({
        node = Resolver.NodeMeta(node),
        applied = applied,
    })
end))
