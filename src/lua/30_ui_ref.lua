-- 30_ui_ref.lua — ported from ui-agent 10_ui_ref.lua; registered as fgui_* tools by 19_tools_fgui.lua.
-- Dependencies: 00_util (make_success/make_error), 30_ui_ref for M.ui.
-- Exports via M: ui

local ui = {}

---@param obj any
---@param method string
---@return any
local function call(obj, method, ...)
    if obj == nil then
        return nil
    end
    local fn = obj[method]
    if type(fn) ~= "function" then
        return nil
    end
    local ok, value = pcall(fn, obj, ...)
    if ok then
        return value
    end
    return nil
end
ui.call = call

---@return any
function ui.groot()
    local groot = rawget(_G, "GRoot")
    if groot and type(groot.getInstance) == "function" then
        local ok, root = pcall(groot.getInstance)
        if ok and root then
            return root
        end
    end
    local director = rawget(_G, "Director")
    if director and type(director.getInstance) == "function" then
        local ok, scene = pcall(function()
            return director:getInstance():getRunningScene()
        end)
        if ok and scene and type(scene.getRoot) == "function" then
            local okRoot, root = pcall(scene.getRoot, scene)
            if okRoot and root then
                return root
            end
        end
    end
    return nil
end

---@return table list of { name = string, node = any }
--- Every FGUI root this client exposes: the global GRoot, the running scene's
--- root, the MiniUI scene root and the FGUI manager's scene root. They are all
--- the same object on the lobby screens and differ inside the UGC editor, so
--- callers that want to reach any of them walk this list.
function ui.roots()
    local list, seen = {}, {}
    local function add(name, node)
        if node == nil or not ui.is_valid(node) then
            return
        end
        local key = ui.uid(node) or tostring(node)
        if seen[key] then
            return
        end
        seen[key] = true
        list[#list + 1] = { name = name, node = node }
    end

    add("groot", ui.groot())

    local getinst = rawget(_G, "GetInst")
    if type(getinst) == "function" then
        local okScene, sceneMgr = pcall(getinst, "MiniUISceneMgr")
        if okScene and sceneMgr and type(sceneMgr.getCurrentSceneRootNode) == "function" then
            local okRoot, node = pcall(sceneMgr.getCurrentSceneRootNode, sceneMgr)
            if okRoot then
                add("miniuiscene", node)
            end
        end
        local okUI, uiMgr = pcall(getinst, "MiniUIManager")
        if okUI and uiMgr and type(uiMgr.GetFGUIMgr) == "function" then
            local okF, fguiMgr = pcall(uiMgr.GetFGUIMgr, uiMgr)
            if okF and fguiMgr then
                local inner = rawget(fguiMgr, "innerInterface")
                if inner and type(inner.GetCurSceneRootNode) == "function" then
                    local okRoot, node = pcall(inner.GetCurSceneRootNode, inner)
                    if okRoot then
                        add("fgui", node)
                    end
                end
            end
        end
    end

    return list
end

---@param name string
---@return any|nil
function ui.root_by_name(name)
    for _, entry in ipairs(ui.roots()) do
        if entry.name == name then
            return entry.node
        end
    end
    return nil
end

---@return any
function ui.scene()
    local director = rawget(_G, "Director")
    if director and type(director.getInstance) == "function" then
        local ok, scene = pcall(function()
            return director:getInstance():getRunningScene()
        end)
        if ok then
            return scene
        end
    end
    return nil
end

---@param obj any
---@return boolean
function ui.is_valid(obj)
    if obj == nil then
        return false
    end
    local tolua = rawget(_G, "tolua")
    if tolua and type(tolua.isnull) == "function" then
        local ok, null = pcall(tolua.isnull, obj)
        if ok then
            return not null
        end
    end
    return true
end

---@param obj any
---@return string|nil
function ui.uid(obj)
    local value = call(obj, "getUid")
    if value == nil then
        return nil
    end
    return tostring(value)
end

---@param obj any
---@return string
function ui.name(obj)
    local value = call(obj, "getName")
    if type(value) == "string" then
        return value
    end
    return ""
end

---@param obj any
---@return string
function ui.id(obj)
    local value = call(obj, "id")
    if value == nil then
        value = call(obj, "getId")
    end
    if value == nil then
        return ""
    end
    return tostring(value)
end

---@param obj any
---@return string
function ui.cls(obj)
    local tolua = rawget(_G, "tolua")
    if tolua and type(tolua.type) == "function" then
        local ok, name = pcall(tolua.type, obj)
        if ok and type(name) == "string" and name ~= "" then
            return name
        end
    end
    return "GObject"
end

---@param obj any
---@return string
function ui.text(obj)
    local value = call(obj, "getText")
    if type(value) == "string" and value ~= "" then
        return value
    end
    -- Input widgets keep the typed value in an inner text field on some
    -- screens (the page editor's property inputs did), so fall back to the
    -- first child that carries text.
    local count = call(obj, "numChildren") or 0
    for index = 0, count - 1 do
        local child = call(obj, "getChildAt", index)
        local childText = call(child, "getText")
        if type(childText) == "string" and childText ~= "" then
            return childText
        end
    end
    if type(value) == "string" then
        return value
    end
    return ""
end

---@param obj any
---@return {x:number,y:number}
function ui.global_pos(obj)
    -- localToGlobal is the canonical FGUI transform and avoids broken
    -- getLogicalGlobalPos values on containers under PERMANENT strata.
    local okLocal, localPos = pcall(function() return obj:localToGlobal({ x = 0, y = 0 }) end)
    if okLocal and localPos ~= nil and type(localPos.x) == "number"
        and type(localPos.y) == "number" then
        return { x = localPos.x, y = localPos.y }
    end
    local pos = call(obj, "getLogicalGlobalPos")
    if pos and type(pos.x) == "number" and type(pos.y) == "number" then
        return { x = pos.x, y = pos.y }
    end
    local x, y = 0, 0
    local cursor = obj
    local guard = 0
    while cursor ~= nil and guard < 64 do
        local localPos = call(cursor, "getPosition")
        if localPos and type(localPos.x) == "number" then
            x = x + localPos.x
            y = y + localPos.y
        end
        cursor = call(cursor, "getParent")
        guard = guard + 1
    end
    return { x = x, y = y }
end

local function own_rect(obj)
    local pos = ui.global_pos(obj)
    local size = call(obj, "getSize")
    local w, h = 0, 0
    if size then
        w = size.x or size.width or 0
        h = size.y or size.height or 0
    end
    return { x = pos.x, y = pos.y, w = w, h = h }
end

local function rect_union(a, b)
    if a == nil then return { x = b.x, y = b.y, w = b.w, h = b.h } end
    local x1 = math.min(a.x, b.x)
    local y1 = math.min(a.y, b.y)
    local x2 = math.max(a.x + a.w, b.x + b.w)
    local y2 = math.max(a.y + a.h, b.y + b.h)
    return { x = x1, y = y1, w = x2 - x1, h = y2 - y1 }
end

local function rect_overlap(a, b)
    local x1 = math.max(a.x, b.x)
    local y1 = math.max(a.y, b.y)
    local x2 = math.min(a.x + a.w, b.x + b.w)
    local y2 = math.min(a.y + a.h, b.y + b.h)
    local w = math.max(0, x2 - x1)
    local h = math.max(0, y2 - y1)
    return w * h
end

---@param obj any
---@return {x:number,y:number,w:number,h:number}
function ui.rect(obj)
    local own = own_rect(obj)
    local count = call(obj, "numChildren") or 0
    if count > 0 then
        local childUnion = nil
        for index = 0, math.min(count, 64) - 1 do
            local child = call(obj, "getChildAt", index)
            if child ~= nil and ui.is_valid(child)
                and call(child, "isVisible") ~= false then
                local childRect = own_rect(child)
                if childRect.w > 0 and childRect.h > 0 then
                    childUnion = rect_union(childUnion, childRect)
                end
            end
        end
        if childUnion ~= nil then
            local unionArea = childUnion.w * childUnion.h
            if own.w <= 0 or own.h <= 0
                or rect_overlap(own, childUnion) < unionArea * 0.5 then
                return childUnion
            end
        end
    end
    return own
end

---@param obj any
---@param root any|nil
---@return string indexPath, string namePath
function ui.path(obj, root)
    local indexPath, namePath = {}, {}
    local cursor = obj
    local top = root or ui.groot()
    local guard = 0
    while cursor ~= nil and cursor ~= top and guard < 64 do
        local parent = call(cursor, "getParent")
        if parent == nil then
            break
        end
        local index = call(parent, "getChildIndex", cursor)
        table.insert(indexPath, 1, tostring(index or 0))
        table.insert(namePath, 1, ui.name(cursor))
        cursor = parent
        guard = guard + 1
    end
    return table.concat(indexPath, "/"), table.concat(namePath, "/")
end

---@param obj any
---@param root any|nil
---@return table
function ui.make(obj, root)
    if not ui.is_valid(obj) then
        return nil
    end
    local indexPath, namePath = ui.path(obj, root)
    return {
        ref = ui.uid(obj),
        path = indexPath,
        name_path = namePath,
        name = ui.name(obj),
        id = ui.id(obj),
        cls = ui.cls(obj),
        text = ui.text(obj),
        rect = ui.rect(obj),
        visible = call(obj, "isVisible") ~= false,
        touchable = call(obj, "isTouchable") ~= false,
        children = call(obj, "numChildren") or 0,
    }
end

---@param path string
---@param root any|nil
---@return any|nil, string|nil
function ui.by_path(path, root)
    if type(path) ~= "string" or path == "" then
        return nil, "empty path"
    end
    local cursor = root or ui.groot()
    if cursor == nil then
        return nil, "no GRoot"
    end
    for piece in string.gmatch(path, "[^/]+") do
        local index = tonumber(piece)
        if index == nil then
            return nil, "bad path segment: " .. tostring(piece)
        end
        cursor = call(cursor, "getChildAt", index)
        if cursor == nil then
            return nil, "path not found: " .. path
        end
    end
    return cursor
end

---@param root any
---@param uid string
---@param limit number|nil
---@return any|nil
function ui.by_uid(root, uid, limit)
    local budget = limit or 20000
    local queue = { root }
    local head = 1
    while head <= #queue and budget > 0 do
        local node = queue[head]
        head = head + 1
        budget = budget - 1
        if ui.uid(node) == uid then
            return node
        end
        local count = call(node, "numChildren") or 0
        for index = 0, count - 1 do
            local child = call(node, "getChildAt", index)
            if child ~= nil then
                queue[#queue + 1] = child
            end
        end
    end
    return nil
end

---@param ref any
---@param root any|nil
---@return any|nil, string|nil
function ui.resolve(ref, root)
    local top = root or ui.groot()
    if top == nil then
        return nil, "no GRoot"
    end
    local wantUid, wantPath
    if type(ref) == "string" then
        wantUid = ref
    elseif type(ref) == "table" then
        wantUid = ref.ref or ref.uid
        wantPath = ref.path
    else
        return nil, "missing ref"
    end
    if wantUid ~= nil then
        wantUid = tostring(wantUid)
    end

    -- A snapshot taken with root="all" prefixes paths with the root name
    -- ("miniuiscene/3/0"), so the ref itself says which root to descend from.
    local namedRoot
    if wantPath then
        local name, rest = string.match(wantPath, "^(%a[%w_]*)/(.*)$")
        if name then
            namedRoot = ui.root_by_name(name)
            if namedRoot then
                top = namedRoot
                wantPath = rest
            end
        end
    end

    local target
    if wantPath and wantPath ~= "" then
        target = ui.by_path(wantPath, top)
    end
    if target == nil and wantUid then
        target = ui.by_uid(top, wantUid)
    end
    if target == nil and wantUid and root == nil then
        for _, entry in ipairs(ui.roots()) do
            if entry.node ~= top then
                target = ui.by_uid(entry.node, wantUid)
                if target ~= nil then
                    break
                end
            end
        end
    end
    if target == nil then
        if wantUid and not wantPath then
            return nil, "STALE_REF: ref not found; pass the fresh {ref, path} from fgui action=snapshot/find"
        end
        return nil, "STALE_REF: node is gone; call fgui action=snapshot again"
    end
    if not ui.is_valid(target) then
        return nil, "STALE_REF: node was destroyed; call fgui action=snapshot again"
    end
    if wantUid and ui.uid(target) ~= wantUid then
        return nil, "STALE_REF: uid mismatch; call fgui action=snapshot again"
    end
    return target
end

local function node_depth(node)
    local depth, cursor, guard = 0, node, 0
    while cursor ~= nil and guard < 64 do
        cursor = call(cursor, "getParent")
        if cursor == nil then break end
        depth = depth + 1
        guard = guard + 1
    end
    return depth
end

local function node_is_mask_like(node)
    local cursor, guard = node, 0
    while cursor ~= nil and guard < 32 do
        local name = string.lower(ui.name(cursor) or "")
        local cls = string.lower(ui.cls(cursor) or "")
        if string.find(name, "watermark", 1, true)
            or string.find(cls, "watermark", 1, true) then
            return true
        end
        if name == "bg_mask" or name == "mask" or name == "n3" then
            return true
        end
        cursor = call(cursor, "getParent")
        guard = guard + 1
    end
    return false
end

local function node_is_layer(node)
    local name = string.lower(ui.name(node) or "")
    local cls = string.lower(ui.cls(node) or "")
    if name == "root" or name == "groot" or name == "permanent" or name == "perm" then
        return true
    end
    if name:sub(1, 12) == "fgui_strata_" then return true end
    if string.find(cls, "groot", 1, true) then return true end
    return false
end

local function hit_candidate(node)
    if node == nil or not ui.is_valid(node) then return nil end
    local visible = call(node, "isVisible") ~= false
    if not visible then return nil end
    local rect = ui.rect(node)
    if rect.w <= 0 or rect.h <= 0 then return nil end
    local cls = ui.cls(node)
    local touchable = call(node, "isTouchable") ~= false
    local mask = node_is_mask_like(node)
    local children = call(node, "numChildren") or 0
    local depth = node_depth(node)
    local score = depth * 2
    if touchable then score = score + 10 end
    if string.find(cls, "Button", 1, true) then score = score + 3 end
    if not mask then score = score + 5 end
    if children == 0 or ui.text(node) ~= "" then score = score + 1 end
    return {
        node = node, score = score, depth = depth, rect = rect,
        touchable = touchable, mask = mask, layer = node_is_layer(node),
        zpath = nil, reason = "",
    }
end

local function node_zpath_from_root(node, stopRoot)
    local parts = {}
    local cursor, guard = node, 0
    while cursor ~= nil and cursor ~= stopRoot and guard < 64 do
        local parent = call(cursor, "getParent")
        if parent == nil then break end
        local index = call(parent, "getChildIndex", cursor)
        table.insert(parts, 1, tonumber(index) or 0)
        cursor = parent
        guard = guard + 1
    end
    return parts
end

local function z_above(a, b)
    local pa, pb = a.zpath or {}, b.zpath or {}
    for index = 1, math.min(#pa, #pb) do
        if pa[index] ~= pb[index] then return pa[index] > pb[index] end
    end
    return #pa > #pb
end

---@param x number
---@param y number
---@return any|nil
function ui.hit(x, y)
    local roots = ui.roots()
    if #roots == 0 then
        local root = ui.groot()
        if root ~= nil then roots = { { name = "groot", node = root } } else return nil end
    end
    local candidates = {}
    local seen = {}
    local function consider(node, reason, zpath)
        if node == nil then return end
        local candidate = hit_candidate(node)
        if candidate == nil then return end
        local r = candidate.rect
        if x < r.x or y < r.y or x > r.x + r.w or y > r.y + r.h then return end
        local key = ui.uid(node) or tostring(node)
        if seen[key] then return end
        seen[key] = true
        candidate.reason = reason
        candidate.zpath = zpath or {}
        candidates[#candidates + 1] = candidate
    end

    for rootIndex, entry in ipairs(roots) do
        local root = entry.node
        local hit = ui.call(root, "getObjByPos", { x = x, y = y })
        if hit ~= nil then
            local zpath = { rootIndex }
            for _, index in ipairs(node_zpath_from_root(hit, root)) do
                zpath[#zpath + 1] = index
            end
            consider(hit, "getObjByPos:" .. tostring(entry.name), zpath)
        end
        local stack = { { node = root, depth = 0, zpath = { rootIndex } } }
        local budget = 6000
        while #stack > 0 and budget > 0 do
            budget = budget - 1
            local item = table.remove(stack)
            local node = item.node
            if call(node, "isVisible") ~= false then
                consider(node, "traverse:" .. tostring(entry.name), item.zpath)
                if item.depth < 24 then
                    local count = call(node, "numChildren") or 0
                    for index = 0, math.min(count, 200) - 1 do
                        local child = call(node, "getChildAt", index)
                        if child ~= nil then
                            local childPath = {}
                            for i = 1, #item.zpath do childPath[i] = item.zpath[i] end
                            childPath[#childPath + 1] = index
                            stack[#stack + 1] = {
                                node = child, depth = item.depth + 1, zpath = childPath,
                            }
                        end
                    end
                end
            end
        end
    end

    local hasTouchable = false
    for _, candidate in ipairs(candidates) do
        if candidate.touchable then hasTouchable = true; break end
    end
    local hasNonMask = false
    for _, candidate in ipairs(candidates) do
        if not candidate.mask and (not hasTouchable or candidate.touchable) then
            hasNonMask = true
            break
        end
    end

    local function eligible(candidate)
        return (not hasTouchable or candidate.touchable)
            and (not hasNonMask or not candidate.mask)
    end
    local hasNonLayer = false
    for _, candidate in ipairs(candidates) do
        if eligible(candidate) and not candidate.layer then
            hasNonLayer = true
            break
        end
    end

    local best = nil
    for _, candidate in ipairs(candidates) do
        if eligible(candidate) and (not hasNonLayer or not candidate.layer) then
            if best == nil then
                best = candidate
            else
                local above = z_above(candidate, best)
                local below = z_above(best, candidate)
                if above or (not below and (candidate.score > best.score
                    or (candidate.score == best.score and candidate.depth > best.depth))) then
                    best = candidate
                end
            end
        end
    end
    return best and best.node or nil
end

---@param node any
---@param root any|nil
---@return table|nil
function ui.clickable_target(node, root)
    if node == nil then return nil end
    local top = root or ui.groot()
    local cursor, firstTouchable, guard = node, nil, 0
    while cursor ~= nil and cursor ~= top and guard < 48 do
        local visible = call(cursor, "isVisible") ~= false
        local touchable = call(cursor, "isTouchable") ~= false
        if visible and touchable then
            local cls = ui.cls(cursor)
            if string.find(cls, "Button", 1, true) then
                local made = ui.make(cursor, top)
                if made then return made end
            end
            if firstTouchable == nil then firstTouchable = cursor end
        end
        cursor = call(cursor, "getParent")
        guard = guard + 1
    end
    if firstTouchable ~= nil then return ui.make(firstTouchable, top) end
    return nil
end

---@param selector table
---@param root any|nil
---@return table
function ui.find(selector, root)
    selector = selector or {}
    local roots = {}
    if root ~= nil then
        roots[1] = { name = nil, node = root }
    else
        local listed = ui.roots()
        for _, entry in ipairs(listed) do
            roots[#roots + 1] = entry
        end
        if #roots == 0 then
            local top = ui.groot()
            if top ~= nil then roots[1] = { name = nil, node = top } end
        end
    end
    if #roots == 0 then return {} end
    local matches = {}
    local limit = tonumber(selector.limit) or 200
    local maxDepth = tonumber(selector.depth) or 16
    local namePat = selector.name
    local idPat = selector.id
    local textPat = selector.text
    local clsPat = selector.cls
    local multiRoot = root == nil and #roots > 1

    local function hit(node)
        local name = ui.name(node)
        local id = ui.id(node)
        local text = ui.text(node)
        local cls = ui.cls(node)
        if namePat and namePat ~= "" and not string.find(name, namePat, 1, true) then
            return false
        end
        if idPat and idPat ~= "" and not string.find(id, idPat, 1, true) then
            return false
        end
        if textPat and textPat ~= "" and not string.find(text, textPat, 1, true) then
            return false
        end
        if clsPat and clsPat ~= "" and not string.find(cls, clsPat, 1, true) then
            return false
        end
        if selector.visible ~= nil and (ui.call(node, "isVisible") ~= false) ~= selector.visible then
            return false
        end
        return true
    end

    local function prefixPath(path, name)
        if not multiRoot or not name then return path end
        if path == nil or path == "" then return name end
        return name .. "/" .. path
    end

    local budget = tonumber(selector.max_nodes) or math.max(20000, limit * 100)
    for _, entry in ipairs(roots) do
        local top = entry.node
        if top ~= nil then
            local queue = { { node = top, depth = 0 } }
            local head = 1
            while head <= #queue and #matches < limit and budget > 0 do
                local item = queue[head]
                head = head + 1
                budget = budget - 1
                local node = item.node
                if item.depth > 0 and hit(node) then
                    local made = ui.make(node, top)
                    if made ~= nil then
                        made.path = prefixPath(made.path, entry.name)
                        local clickable = ui.clickable_target(node, top)
                        if clickable ~= nil then
                            made.click_ref = clickable.ref
                            made.click_path = prefixPath(clickable.path, entry.name)
                            made.click_target = {
                                ref = clickable.ref,
                                path = made.click_path,
                                name = clickable.name,
                                cls = clickable.cls,
                            }
                        end
                        matches[#matches + 1] = made
                    end
                end
                if item.depth < maxDepth then
                    local count = ui.call(node, "numChildren") or 0
                    for index = 0, count - 1 do
                        local child = ui.call(node, "getChildAt", index)
                        if child ~= nil then
                            queue[#queue + 1] = { node = child, depth = item.depth + 1 }
                        end
                    end
                end
            end
        end
        if #matches >= limit or budget <= 0 then break end
    end
    return matches
end

M.ui = ui