-- 13_tools_component.lua — component/property/schema/array operations
-- Dependencies: 00_util (make_success, make_error), 02_session (Resolver, with_session), 01_registry (MiniWorldMCP)
-- Registers: add_component, remove_component, list_node_components, set_property, get_component_schema_for_node, array_op

 ---------------------------------------------------------------------------
-- Tools: Component Operations (add_component, remove_component, list_node_components)
---------------------------------------------------------------------------

local MiniWorldMCP = M.MiniWorldMCP
local make_success = M.make_success
local make_error = M.make_error
local JsonArray = M.JsonArray
local with_session = M.with_session
local Resolver = M.Resolver

MiniWorldMCP.register('add_component', with_session(function(args)
    local prefab, node, err = Resolver.ResolveNode(args)
    if err then return make_error(err) end

    if not args.component_name or args.component_name == "" then
        return make_error("Missing component_name", "INVALID_PARAMS")
    end

    if node:GetComponentByName(args.component_name) then
        return make_error("Component already exists on node: " .. args.component_name, "INVALID_PARAMS")
    end

    local comp = node:CreateComponent(args.component_name)
    if not comp then
        return make_error("CreateComponent failed; check that component name is valid", "INVALID_PARAMS")
    end
    if type(M.MarkPrefabDirty) == "function" then M.MarkPrefabDirty(prefab) end

    return make_success({ component = Resolver.ComponentMeta(comp) })
end))

MiniWorldMCP.register('remove_component', with_session(function(args)
    if not args or args.confirm ~= true then
        return make_error("remove_component requires confirm=true", "CONFIRM_REQUIRED")
    end

    local prefab, node, err = Resolver.ResolveNode(args)
    if err then return make_error(err) end

    if not args.component_name or args.component_name == "" then
        return make_error("Missing component_name", "INVALID_PARAMS")
    end

    if not node:GetComponentByName(args.component_name) then
        return make_error("Component not found on node: " .. args.component_name, "NOT_FOUND")
    end

    local ok = node:DeleteComponentByName(args.component_name)
    if not ok then
        return make_error("DeleteComponentByName returned false", "EXEC_FAILED")
    end
    if type(M.MarkPrefabDirty) == "function" then M.MarkPrefabDirty(prefab) end

    return make_success({
        removed = true,
        component_name = args.component_name,
        node_uuid = node.uuid or args.node_uuid,
    })
end))

MiniWorldMCP.register('list_node_components', with_session(function(args)
    local prefab, node, err = Resolver.ResolveNode(args)
    if err then return make_error(err) end

    local list = {}
    if node.components then
        for i = 1, #node.components do
            list[#list + 1] = Resolver.ComponentMeta(node.components[i])
        end
    end

    return make_success({
        node_uuid = node.uuid or args.node_uuid,
        node_path = Resolver.NodePath(node),
        node_index = node.index,
        components = list,
        total = #list,
    })
end))

 ---------------------------------------------------------------------------
-- Tools: set_property, get_component_schema_for_node, array_op
---------------------------------------------------------------------------

-- CSV-backed property helpers (lazy-loads UGCCsvToPrefabToolMgr)

local function GetCsvToPrefabMgr()
    if type(GetInst) ~= "function" then return nil end

    if ClassList and not ClassList.UGCCsvToPrefabToolMgr
        and LuaInterface and type(LuaInterface.dofile) == "function" then
        pcall(function()
            LuaInterface:dofile("luascript/ugc/utils/UGCCsvToPrefabToolMgr.lua")
        end)
    end

    local ok, mgr = pcall(function()
        return GetInst("UGCCsvToPrefabToolMgr")
    end)

    return ok and mgr or nil
end

local function GetCsvPropertyInfo(componentName, propertyName)
    local mgr = GetCsvToPrefabMgr()
    if not mgr or not mgr.data or not mgr.data.propertyoriginalnone then return nil end
    if type(mgr.GetComponentPropertyMap) ~= "function" then return nil end

    local ok, propertyMap = pcall(function()
        return mgr:GetComponentPropertyMap(componentName)
    end)
    if not ok or not propertyMap or not propertyMap[propertyName] then return nil end

    local defs = mgr.data.propertyoriginalnone[componentName]
    if type(defs) ~= "table" then return nil end

    for _, propertyInfo in pairs(defs) do
        if propertyInfo.name == propertyName then
            return propertyInfo
        end
    end

    return nil
end

local function EnsureCsvBackedProperty(comp, componentName, propertyName)
    if not comp or not comp.GetProperty then return nil, false end

    local property = comp:GetProperty(propertyName)
    if property then return property, false end

    local propertyInfo = GetCsvPropertyInfo(componentName, propertyName)
    if not propertyInfo then return nil, false end

    local mgr = GetCsvToPrefabMgr()
    if not mgr or type(mgr.AddPropertyToPrefab) ~= "function" then return nil, false end

    local ok = pcall(function()
        mgr:AddPropertyToPrefab(comp, propertyInfo)
    end)
    if not ok then return nil, false end

    property = comp:GetProperty(propertyName)
    return property, property ~= nil
end

-- Array property helpers

local function IsArrayProperty(property)
    if not property then return false end
    local arrayType = SceneTreeDefine and SceneTreeDefine.DataType
        and SceneTreeDefine.DataType.Array and SceneTreeDefine.DataType.Array.type
    return property.__type__ == "Array"
        or (arrayType ~= nil and property.__type__ == arrayType)
        or type(property.CreateItem) == "function"
        or type(property.GetItems) == "function"
end

local function ResolveArrayProperty(args)
    local prefab, node, err, comp = Resolver.ResolveNodeAndComp(args)
    if err then return nil, nil, nil, nil, err end

    if args.property_name == nil or args.property_name == "" then
        return nil, nil, nil, nil, "property_name required"
    end

    local property = comp:GetProperty(args.property_name)
    if not property then
        return nil, nil, nil, nil,
            string.format("property '%s' not found on component '%s'", args.property_name, args.component_name)
    end

    if not IsArrayProperty(property) then
        return nil, nil, nil, nil,
            string.format("property '%s.%s' is not a SceneDataArray", args.component_name, args.property_name)
    end

    return prefab, node, comp, property, nil
end

local function ArrayItems(property)
    if property and property.GetItems then
        local ok, items = pcall(function() return property:GetItems() end)
        if ok and type(items) == "table" then return items end
    end
    if property and type(property.value) == "table" then return property.value end
    return {}
end

local function ItemValueForJson(item)
    if type(item) == "table" and item.GetBaseTypeValue then
        local ok, value = pcall(function() return item:GetBaseTypeValue() end)
        if ok then return Resolver.SanitizeForJson(value) end
    end
    if type(item) == "table" and item.GetValue then
        local ok, value = pcall(function() return item:GetValue() end)
        if ok then return Resolver.SanitizeForJson(value) end
    end
    if type(item) == "table" and item.value ~= nil then
        return Resolver.SanitizeForJson(item.value)
    end
    return Resolver.SanitizeForJson(item)
end

local function ArrayMeta(property, includeCustomDef)
    local items = ArrayItems(property)
    local out = {}
    for i = 1, #items do
        local item = items[i]
        out[#out + 1] = {
            index = i,
            type = type(item) == "table" and item.__type__ or type(item),
            value = ItemValueForJson(item),
        }
    end

    local itemType
    if property.GetItemtype then
        local ok, value = pcall(function() return property:GetItemtype() end)
        if ok then itemType = value end
    end
    itemType = itemType or property.itemtype or property.itemType

    local meta = {
        name = property.name,
        type = property.__type__,
        itemType = itemType,
        items = JsonArray(out),
        total = #out,
    }
    if includeCustomDef == true then
        meta.customDef = Resolver.SanitizeForJson(property.customDef)
    end
    return meta
end

local function IsCustomDataArrayItem(property, item)
    if property and ScriptParamType and property.itemtype == ScriptParamType.CustomData then
        return true
    end
    if type(item) == "table" and item.__type__ == "CustomData" then
        return true
    end
    if type(item) == "table" and item.GetType then
        local customType = SceneTreeDefine and SceneTreeDefine.DataType
            and SceneTreeDefine.DataType.CustomData
            and SceneTreeDefine.DataType.CustomData.type
        local ok, itemType = pcall(function() return item:GetType() end)
        if ok and customType ~= nil and itemType == customType then return true end
    end
    return false
end

local function ApplyItemMembers(property, index, value)
    if type(value) ~= "table" then return true, {} end
    local applied = {}
    for key, memberValue in pairs(value) do
        local ok, result = pcall(function()
            return property:SetItemMemberValue(index, key, memberValue)
        end)
        if not ok then return false, tostring(result), applied end
        if result == false then
            return false, "SetItemMemberValue returned false for member: " .. tostring(key), applied
        end
        applied[#applied + 1] = tostring(key)
    end
    table.sort(applied)
    return true, applied
end

local function SetArrayItemPlainValue(property, index, item, value)
    if IsCustomDataArrayItem(property, item) and type(value) == "table" then
        return ApplyItemMembers(property, index, value)
    end
    if property.SetItemValue then
        local ok, result = pcall(function()
            return property:SetItemValue(index, value)
        end)
        if not ok then return false, tostring(result) end
        return true, {}
    end
    if type(item) == "table" and item.SetValue then
        local ok, result = pcall(function() return item:SetValue(value) end)
        if not ok then return false, tostring(result) end
        if result == false then return false, "item:SetValue returned false" end
        return true, {}
    end
    return false, "array item does not support plain value assignment"
end

local function ValidateArrayIndex(index, required, maxIndex, displayLength)
    if index == nil then
        if required then return nil, "index required" end
        return nil
    end
    if type(index) ~= "number" or index < 1 or index ~= math.floor(index) then
        return nil, "index must be a 1-based positive integer"
    end
    if maxIndex ~= nil and index > maxIndex then
        local length = displayLength ~= nil and displayLength or maxIndex
        return nil, string.format("index %d out of range (array length %d)", index, length)
    end
    return index
end

-- set_property

local function IsFiniteNumber(value)
    return type(value) == "number" and value == value
        and value ~= math.huge and value ~= -math.huge
end

local function NormalizeVector(value, keys)
    if type(value) ~= "table" then return nil, false end
    local out = {}
    for index, key in ipairs(keys) do
        local component = value[key]
        if component == nil then component = value[index] end
        if not IsFiniteNumber(component) then return nil, false end
        out[key] = component
    end
    return out, true
end

local function NormalizeColor(value)
    if type(value) ~= "table" then return nil, false end
    local r, g, b = value.r, value.g, value.b
    if r == nil then r = value[1] end
    if g == nil then g = value[2] end
    if b == nil then b = value[3] end
    if not (IsFiniteNumber(r) and IsFiniteNumber(g) and IsFiniteNumber(b)) then
        return nil, false
    end
    local a = value.a or value[4] or 255
    if not IsFiniteNumber(a) then return nil, false end
    return { r = r, g = g, b = b, a = a }, true
end

local COPYID_COMPONENTS = {
    BlockEdit = true, ItemEdit = true, MonsterEdit = true,
    StatusEdit = true, CraftingEdit = true, BiomeEdit = true,
}

local function SyncPrefabCopyId(prefab, componentName, propertyName, value)
    if propertyName ~= "copyid" or not COPYID_COMPONENTS[componentName] then
        return nil
    end
    local copyId = tonumber(value)
    if not copyId then
        return false, "copyid is not numeric"
    end
    if not prefab or type(prefab.SetCopyId) ~= "function" then
        return false, "prefab:SetCopyId unavailable"
    end
    local ok, err = pcall(function() prefab:SetCopyId(copyId) end)
    if not ok then
        return false, tostring(err)
    end
    return true
end

local PASS_THROUGH_TYPES = {
    Array = true, Group = true, Action = true, CheckList = true,
    Model = true, Material = true, ModelAction = true, Picture = true,
    Item = true, Block = true, Effect = true, Sound = true, Buff = true,
    Blueprint = true, CustomUI = true, Emitter = true, EntityModel = true,
}

local function GetEnumDefForProperty(comp, componentName, propertyName, property)
    local def = property and property.enumDef or nil
    if type(def) == "table" and next(def) ~= nil then return def end

    if comp and type(comp.enumDef) == "table" and next(comp.enumDef) ~= nil then
        return comp.enumDef
    end

    local SchemaExporter = UGCGetInst("SchemaExporter")
    if SchemaExporter and SchemaExporter.BuildComponentCatalog then
        local ok, catalog = pcall(function() return SchemaExporter:BuildComponentCatalog() end)
        local registry = ok and type(catalog) == "table" and catalog[componentName] or nil
        local regProp = registry and registry.properties and registry.properties[propertyName] or nil
        if type(regProp) == "table" and type(regProp.enumDef) == "table"
            and next(regProp.enumDef) ~= nil then
            return regProp.enumDef
        end
    end
    return nil
end

local function ValidateEnumValue(enumDef, value, label)
    local names = {}
    local values = {}
    local labels = {}

    local function addPair(name, numeric)
        if type(numeric) ~= "number" or numeric ~= numeric then return end
        local key = tostring(numeric)
        if values[key] == nil then values[key] = numeric end
        if type(name) == "string" and name ~= "" then
            names[string.lower(name)] = numeric
            labels[#labels + 1] = string.format("%s(%s)", name, key)
        elseif labels[#labels + 1] == nil then
            labels[#labels + 1] = key
        end
    end

    if type(enumDef) == "table" then
        for key, entry in pairs(enumDef) do
            if type(entry) == "number" then
                addPair(type(key) == "string" and key or nil, entry)
            elseif type(entry) == "string" and type(key) == "number" then
                addPair(entry, key)
            elseif type(entry) == "table" then
                local numeric = entry.value or entry.Value or entry.id or entry.ID
                local name = entry.name or entry.displayName or entry.Name
                    or (type(key) == "string" and key or nil)
                addPair(name, tonumber(numeric))
            end
        end
    end

    if next(values) == nil then
        if not IsFiniteNumber(value) then
            return nil, string.format("value for %s must be a number", label)
        end
        return value
    end

    if type(value) == "string" then
        local mapped = names[string.lower(value)]
        if mapped == nil then
            local num = tonumber(value)
            if num ~= nil then mapped = values[tostring(num)] end
        end
        if mapped ~= nil then return mapped end
        return nil, string.format("value for %s is not a valid enum value; expected one of: %s",
            label, table.concat(labels, ", "))
    end

    if not IsFiniteNumber(value) then
        return nil, string.format("value for %s must be a number or enum name; expected one of: %s",
            label, table.concat(labels, ", "))
    end
    if values[tostring(value)] == nil then
        return nil, string.format("value %s for %s is outside the enum; expected one of: %s",
            tostring(value), label, table.concat(labels, ", "))
    end
    return value
end

local function ValidatePropertyValue(property, value, enumDef)
    local typeName = property and property.__type__ or nil
    local label = string.format("'%s'", tostring(property and property.name or "?"))

    if typeName == "Enum" then
        return ValidateEnumValue(enumDef, value, label)
    end
    if typeName == "Number" then
        if not IsFiniteNumber(value) then
            return nil, string.format("value for %s must be a number", label)
        end
        return value
    end
    if typeName == "Bool" or typeName == "Boolean" then
        if type(value) ~= "boolean" then
            return nil, string.format("value for %s must be a boolean", label)
        end
        return value
    end
    if typeName == "String" then
        if type(value) ~= "string" then
            return nil, string.format("value for %s must be a string", label)
        end
        return value
    end
    if typeName == "Vector3" or typeName == "Vec3" then
        local vec, ok = NormalizeVector(value, { "x", "y", "z" })
        if not ok then
            return nil, string.format("value for %s must be {x,y,z} or [x,y,z]", label)
        end
        return vec
    end
    if typeName == "Vector2" or typeName == "Vec2" then
        local vec, ok = NormalizeVector(value, { "x", "y" })
        if not ok then
            return nil, string.format("value for %s must be {x,y} or [x,y]", label)
        end
        return vec
    end
    if typeName == "Color" then
        local color, ok = NormalizeColor(value)
        if not ok then
            return nil, string.format("value for %s must be {r,g,b} or {r,g,b,a}", label)
        end
        return color
    end
    if PASS_THROUGH_TYPES[typeName] then
        return value
    end
    return value
end

MiniWorldMCP.register('set_property', with_session(function(args)
    local prefab, node, err, comp = Resolver.ResolveNodeAndComp(args)
    if err then return make_error(err) end

    if args.property_name == nil or args.property_name == "" then
        return make_error("property_name required")
    end

    local property, csvPropertyAdded = EnsureCsvBackedProperty(comp, args.component_name, args.property_name)
    if not property then
        return make_error(string.format("property '%s' not found on component '%s'",
            args.property_name, args.component_name))
    end

    if IsArrayProperty(property) then
        return make_error(string.format(
            "property '%s' is a SceneDataArray; use array_op instead",
            args.property_name
        ), "INVALID_PARAMS")
    end

    local previous = Resolver.PropertyValueForJson(property)
    local enumDef = nil
    if property.__type__ == "Enum" then
        enumDef = GetEnumDefForProperty(comp, args.component_name, args.property_name, property)
    end
    local value, valueErr = ValidatePropertyValue(property, args.value, enumDef)
    if valueErr then
        return make_error(valueErr, "INVALID_PARAMS")
    end

    property:SetValue(value)

    local copyIdSynced, copyIdSyncError =
        SyncPrefabCopyId(prefab, args.component_name, args.property_name, args.value)
    if type(M.MarkPrefabDirty) == "function" then M.MarkPrefabDirty(prefab) end

    return make_success({
        applied = {
            component = args.component_name,
            property = args.property_name,
            value = Resolver.PropertyValueForJson(property),
            previous_value = previous,
            csv_property_added = csvPropertyAdded == true,
            copyid_synced = copyIdSynced == true,
            copyid_sync_error = copyIdSyncError,
        },
        component = Resolver.ComponentMeta(comp),
    })
end))

-- get_component_schema_for_node

MiniWorldMCP.register('get_component_schema_for_node', with_session(function(args)
    local prefab, node, err, comp = Resolver.ResolveNodeAndComp(args)
    if err then return make_error(err) end

    local SchemaExporter = UGCGetInst("SchemaExporter")
    if not SchemaExporter then return make_error("SchemaExporter not available") end

    local catalog = SchemaExporter:BuildComponentCatalog()
    local registry = catalog and catalog[args.component_name] or {}
    local properties = {}

    if comp.properties then
        for i = 1, #comp.properties do
            local p = comp.properties[i]
            local regProp = registry.properties and registry.properties[p.name] or {}
            properties[p.name] = {
                type = p.__type__,
                current_value = Resolver.PropertyValueForJson(p),
                default = Resolver.SanitizeForJson(regProp.default),
                sptype = regProp.sptype,
                sptype_name = regProp.sptype_name,
                enumDef = Resolver.SanitizeForJson(regProp.enumDef),
                itemType = regProp.itemType,
                itemType_name = regProp.itemType_name,
                customDef = Resolver.SanitizeForJson(regProp.customDef),
            }
        end
    end

    return make_success({
        component_name = args.component_name,
        displayName = comp.displayName or registry.displayName,
        properties = properties,
    })
end))

-- array_op: unified action-based array operations

MiniWorldMCP.register('array_op', with_session(function(args)
    local prefab, node, comp, property, err = ResolveArrayProperty(args or {})
    if err then return make_error(err) end

    local includeCustomDef = args.include_custom_def == true
    local action = args.action
    if not action or action == "" then
        return make_error("action required: add/set_member/remove/clear/list", "INVALID_PARAMS")
    end

    if action == "list" then
        return make_success({ array = ArrayMeta(property, includeCustomDef) })
    end

    if action == "add" then
        local beforeItems = ArrayItems(property)
        local beforeCount = #beforeItems
        local index, indexErr = ValidateArrayIndex(args.index, false, beforeCount + 1, beforeCount)
        if indexErr then return make_error(indexErr, "INVALID_PARAMS") end

        local ok, itemOrErr = pcall(function()
            if index then
                return property:CreateItem(index, args.replace_when_index_equal_size == true)
            end
            return property:CreateItem()
        end)
        if not ok then return make_error(tostring(itemOrErr)) end
        if not itemOrErr then return make_error("CreateItem returned nil") end

        local afterItems = ArrayItems(property)
        local afterCount = #afterItems
        local newIndex = index or afterCount
        if afterCount ~= beforeCount + 1 or afterItems[newIndex] == nil then
            return make_error(string.format(
                "CreateItem did not insert a contiguous item (before=%d, after=%d, index=%s)",
                beforeCount, afterCount, tostring(newIndex)), "EXEC_FAILED")
        end

        local valueApplied = false
        local appliedMembers = {}
        if args.value ~= nil then
            local appliedOk, appliedOrErr, partial = SetArrayItemPlainValue(
                property, newIndex, itemOrErr, args.value)
            if not appliedOk then return make_error(tostring(appliedOrErr)) end
            valueApplied = true
            appliedMembers = (type(partial) == "table" and partial)
                or (type(appliedOrErr) == "table" and appliedOrErr)
                or {}
        end

        if type(M.MarkPrefabDirty) == "function" then M.MarkPrefabDirty(prefab) end
        return make_success({
            added = true,
            index = newIndex,
            value_applied = valueApplied,
            applied_members = JsonArray(appliedMembers),
            item = {
                index = newIndex,
                type = type(itemOrErr) == "table" and itemOrErr.__type__ or type(itemOrErr),
                value = ItemValueForJson(itemOrErr),
            },
            array = ArrayMeta(property, includeCustomDef),
        })
    end

    if action == "set_member" then
        local beforeCount = #ArrayItems(property)
        local index, indexErr = ValidateArrayIndex(args.index, true, beforeCount)
        if indexErr then return make_error(indexErr, "INVALID_PARAMS") end

        if not args.member_name or args.member_name == "" then
            return make_error("member_name required", "INVALID_PARAMS")
        end

        local item = ArrayItems(property)[index]
        local valueTable = type(item) == "table" and type(item.value) == "table" and item.value or nil
        if valueTable ~= nil and next(valueTable) ~= nil
            and valueTable[args.member_name] == nil then
            return make_error("unknown member_name for array item: " .. tostring(args.member_name),
                "INVALID_PARAMS")
        end

        local ok, result = pcall(function()
            return property:SetItemMemberValue(index, args.member_name, args.value, args.extraData)
        end)
        if not ok then return make_error(tostring(result)) end
        if result == false then return make_error("SetItemMemberValue returned false") end
        if type(M.MarkPrefabDirty) == "function" then M.MarkPrefabDirty(prefab) end

        return make_success({
            applied = true,
            index = index,
            member_name = args.member_name,
            value = Resolver.SanitizeForJson(args.value),
            array = ArrayMeta(property, includeCustomDef),
        })
    end

    if action == "remove" then
        local beforeCount = #ArrayItems(property)
        local index, indexErr = ValidateArrayIndex(args.index, true, beforeCount)
        if indexErr then return make_error(indexErr, "INVALID_PARAMS") end

        local ok, result = pcall(function()
            if property.RemoveItem then return property:RemoveItem(index) end
            if property.DeleteItemByIndex then return property:DeleteItemByIndex(index) end
            return false
        end)
        if not ok then return make_error(tostring(result)) end
        local afterCount = #ArrayItems(property)
        if result == false and afterCount >= beforeCount then
            return make_error("RemoveItem returned false", "EXEC_FAILED")
        end
        if type(M.MarkPrefabDirty) == "function" then M.MarkPrefabDirty(prefab) end

        return make_success({
            removed = true,
            index = index,
            runtime_synced = result ~= false,
            array = ArrayMeta(property, includeCustomDef),
        })
    end

    if action == "clear" then
        local before = #ArrayItems(property)
        local runtimeSynced = true
        local ok, clearErr = pcall(function()
            if property.RemoveItem then
                for i = before, 1, -1 do
                    local result = property:RemoveItem(i)
                    if result == false then runtimeSynced = false end
                end
            elseif property.ClearAllItem then
                property:ClearAllItem()
                runtimeSynced = false
            else
                error("array property has no RemoveItem/ClearAllItem method")
            end
        end)
        if not ok then return make_error(tostring(clearErr)) end
        if type(M.MarkPrefabDirty) == "function" then M.MarkPrefabDirty(prefab) end

        return make_success({
            cleared = true,
            removed_count = before,
            runtime_synced = runtimeSynced,
            array = ArrayMeta(property, includeCustomDef),
        })
    end

    return make_error("unknown action: " .. tostring(action) .. "; expected: add/set_member/remove/clear/list", "INVALID_PARAMS")
end))
