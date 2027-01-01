"""Offline behaviour tests for the world block surface (read + write facades).

The bundle runs as one chunk against a fake current world: a block map keyed by
coordinate, the native ``CurWorld`` writes, the UGC framework ``Service.Block`` /
``Service.World`` pair, and an ``AreaManager`` binding whose writes can be made
to land late so the "area is not immediate" path is exercised.  No real game
client is involved.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import harness
import pytest

import merged_tools
import tool_defs
from handler_factory import native_schema

CLIENT_LUA = harness.PLUGIN_ROOT / "client.lua"

READ_TOOLS = {
    "get_block",
    "read_block_region",
    "find_blocks",
    "list_blocks",
    "get_block_icon",
}
WRITE_TOOLS = {
    "set_block",
    "fill_blocks",
    "replace_blocks",
    "clear_blocks",
    "clone_blocks",
    "apply_block_ops",
    "block_edit_status",
    "undo_block_edits",
}

FIXTURE_LUA = r"""
local F = {}
F.blocks = {}
F.datas = {}
F.world_id = 1001
F.native_writes = 0
F.native_clears = 0
F.service_writes = 0
F.service_clears = 0
F.marked = 0
F.area_calls = 0
F.area_lag = 0
F.area_queue = {}
F.progress = {}

local function key(x, y, z)
    return tostring(x) .. "," .. tostring(y) .. "," .. tostring(z)
end
F.key = key

local World = {}
World.__index = World

function World:getCurMapID() return F.world_id end
function World:getBlockID(x, y, z) return F.blocks[key(x, y, z)] or 0 end
function World:getBlockData(x, y, z) return F.datas[key(x, y, z)] or 0 end
function World:setBlockAll(x, y, z, id, data, flag)
    F.native_writes = F.native_writes + 1
    F.last_flag = flag
    F.blocks[key(x, y, z)] = tonumber(id) or id
    F.datas[key(x, y, z)] = tonumber(data) or 0
    return true
end
function World:setBlockEx(id, x, y, z, data)
    F.native_writes = F.native_writes + 1
    F.last_ex = true
    F.blocks[key(x, y, z)] = tonumber(id) or id
    F.datas[key(x, y, z)] = tonumber(data) or 0
    return 1
end
function World:destroyBlockEx(x, y, z, drop)
    F.native_clears = F.native_clears + 1
    F.blocks[key(x, y, z)] = nil
    F.datas[key(x, y, z)] = nil
    return true
end
function World:isBlockSolid(x, y, z) return (F.blocks[key(x, y, z)] or 0) ~= 0 end
function World:isBlockLiquid() return false end
function World:isBlockAir(x, y, z) return (F.blocks[key(x, y, z)] or 0) == 0 end
function World:getTopHeight(x, z)
    local top = -1
    for k, id in pairs(F.blocks) do
        local kx, ky, kz = k:match("(-?%d+),(-?%d+),(-?%d+)")
        if tonumber(kx) == x and tonumber(kz) == z and tonumber(ky) > top and tonumber(id) ~= 0 then
            top = tonumber(ky)
        end
    end
    return top
end
function World:markBlockForUpdate(a, b, flag)
    F.marked = F.marked + 1
    return true
end

local ServiceBlock = {}
local Blocks
function ServiceBlock:GetBlockID(x, y, z) return F.blocks[key(x, y, z)] or 0 end
function ServiceBlock:GetBlockData(x, y, z) return F.datas[key(x, y, z)] or 0 end
function ServiceBlock:SetBlockAll(x, y, z, id, data, worldId, btrigger)
    F.service_writes = F.service_writes + 1
    F.blocks[key(x, y, z)] = tonumber(id) or id
    F.datas[key(x, y, z)] = tonumber(data) or 0
    return true
end
function ServiceBlock:DestroyBlock(x, y, z, drop, worldId, btrigger)
    F.service_clears = F.service_clears + 1
    F.blocks[key(x, y, z)] = nil
    F.datas[key(x, y, z)] = nil
    return true
end
function ServiceBlock:GetBlockDefName(id)
    local def = Blocks:get(tonumber(id) or 0)
    return def and def.Name or ("service-" .. tostring(id))
end

local CustomUI = {}
function CustomUI:GetBlockIcon(id) return "block_" .. tostring(id) .. "|quality_block" end

Blocks = {} -- the forward declaration above owns this table
function Blocks:getNum() return 20 end
function Blocks:get(id)
    local numeric = tonumber(id) or 0
    return {
        ID = numeric,
        Name = numeric == 7 and "stony rock" or ("block-" .. tostring(numeric)),
        Desc = "desc-" .. tostring(numeric),
        MultiGridsBlockType = numeric == 5,
        sMultiSize = numeric == 5 and 2 or 0,
        TriggerType = 3,
        ItemGroup = 0,
        MeshType = 0,
    }
end

local Area = {}
local function apply_now(fn)
    if F.area_lag and F.area_lag > 0 then
        F.area_queue[#F.area_queue + 1] = fn
        return true
    end
    fn()
    return true
end
function F.flush()
    while #F.area_queue > 0 do
        local fn = table.remove(F.area_queue, 1)
        fn()
    end
end
function Area:FillAreaRangeByBlock(worldId, x1, y1, z1, x2, y2, z2, id, face, itype)
    F.area_calls = F.area_calls + 1
    F.last_itype = itype
    return apply_now(function()
        for y = y1, y2 do for x = x1, x2 do for z = z1, z2 do
            F.blocks[key(x, y, z)] = tonumber(id) or id
            F.datas[key(x, y, z)] = 0
        end end end
    end)
end
function Area:ReplaceAreaRangeBlock(worldId, x1, y1, z1, x2, y2, z2, src, dst, face, inair)
    F.area_calls = F.area_calls + 1
    return apply_now(function()
        for y = y1, y2 do for x = x1, x2 do for z = z1, z2 do
            local current = tonumber(F.blocks[key(x, y, z)] or 0)
            if current == tonumber(src) then
                F.blocks[key(x, y, z)] = tonumber(dst) or dst
            end
        end end end
    end)
end
function Area:ClearAllBlockAreaRange(worldId, x1, y1, z1, x2, y2, z2, id, num, trigger)
    F.area_calls = F.area_calls + 1
    return apply_now(function()
        for y = y1, y2 do for x = x1, x2 do for z = z1, z2 do
            local current = tonumber(F.blocks[key(x, y, z)] or 0)
            if tonumber(id) == 0 or current == tonumber(id) then
                F.blocks[key(x, y, z)] = nil
                F.datas[key(x, y, z)] = nil
            end
        end end end
    end)
end
function Area:DestroyBlockAreaRange(worldId, x1, y1, z1, x2, y2, z2, id, n, drop, trigger)
    return self:ClearAllBlockAreaRange(worldId, x1, y1, z1, x2, y2, z2, id, n, trigger)
end
function Area:CopyAllBlockAreaRangeToArea(worldId, x1, y1, z1, x2, y2, z2, dx, dy, dz, itype)
    F.area_calls = F.area_calls + 1
    return apply_now(function()
        local copy = {}
        for y = y1, y2 do for x = x1, x2 do for z = z1, z2 do
            copy[#copy + 1] = { x, y, z, F.blocks[key(x, y, z)], F.datas[key(x, y, z)] }
        end end end
        for _, cell in ipairs(copy) do
            local tx, ty, tz = dx + (cell[1] - x1), dy + (cell[2] - y1), dz + (cell[3] - z1)
            F.blocks[key(tx, ty, tz)] = cell[4]
            F.datas[key(tx, ty, tz)] = cell[5]
        end
    end)
end
function Area:GetBlockNum(worldId, x1, y1, z1, x2, y2, z2, id)
    local count = 0
    for y = y1, y2 do for x = x1, x2 do for z = z1, z2 do
        if tonumber(F.blocks[key(x, y, z)] or 0) == tonumber(id) then count = count + 1 end
    end end end
    return count
end
function Area:GetBlockIds(worldId, x1, y1, z1, x2, y2, z2)
    local seen, parts = {}, {}
    for y = y1, y2 do for x = x1, x2 do for z = z1, z2 do
        local id = tonumber(F.blocks[key(x, y, z)] or 0)
        if not seen[id] then
            seen[id] = true
            parts[#parts + 1] = tostring(id)
        end
    end end end
    return table.concat(parts, "|")
end
function Area:FindBlock(worldId, x1, y1, z1, x2, y2, z2, id)
    for y = y1, y2 do for x = x1, x2 do for z = z1, z2 do
        if tonumber(F.blocks[key(x, y, z)] or 0) == tonumber(id) then return true end
    end end end
    return false
end

function F.seed(x, y, z, id, data)
    F.blocks[key(x, y, z)] = id
    F.datas[key(x, y, z)] = data or 0
end

function F.dump()
    local keys = {}
    for k in pairs(F.blocks) do keys[#keys + 1] = k end
    table.sort(keys)
    local parts = {}
    for _, k in ipairs(keys) do
        parts[#parts + 1] = k .. "=" .. tostring(F.blocks[k])
    end
    return table.concat(parts, ";")
end

function F.install(opts)
    opts = opts or {}
    F.world = setmetatable({}, World)
    _G.CurWorld = F.world
    _G.WorldArchiveMgr = { OnBlockChangedByManual = function() end }
    _G.BlockDefCsv = Blocks
    _G.DefMgr = { getItemDef = function(_, id) return { Desc = "item-desc-" .. tostring(id) } end }
    _G.CheckItemScriptUse = function(id) return tonumber(id) ~= 999 end
    _G.IsColorBlock = function() return false end
    _G.WCoord = function(x, y, z) return { x = x, y = y, z = z } end
    _G.MWRCWebSocket = { sendPrintWithTag = function(_, tag, text)
        F.progress[#F.progress + 1] = text
    end }
    _G.AreaManager = opts.area == false and nil or Area
    if opts.area == false then _G.AreaManager = nil end
    if opts.service == false then
        _G.Service = nil
    else
        _G.Service = {
            World = {
                GetWorldById = function() return F.world end,
                GetCurMapId = function() return F.world_id end,
            },
            Block = ServiceBlock,
            CustomUI = CustomUI,
        }
    end
    return F
end

return F
"""


def to_py(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    items = getattr(value, "items", None)
    if items is not None:
        return {key: to_py(item) for key, item in items()}
    return value


def as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    items = getattr(value, "items", None)
    if items is None:
        return []
    data = dict(items())
    if data.get("__mcp_empty_array"):
        return []
    keys = sorted(key for key in data if isinstance(key, int))
    return [to_py(data[key]) for key in keys]


@pytest.fixture
def client(lua_runtime, fake_engine):
    fake_engine.install(lua_runtime.globals())
    fixture = lua_runtime.execute(FIXTURE_LUA)
    fixture.install()
    lua_runtime.execute(
        "package.loaded['cjson'] = {"
        " encode = function() return '{}' end,"
        " decode = function() return {} end }"
    )
    mw = lua_runtime.execute(Path(CLIENT_LUA).read_text(encoding="utf-8"), name="client.lua")
    return SimpleNamespace(lua=lua_runtime, mw=mw, fix=fixture, engine=fake_engine)


def _tbl(lua, value):
    if isinstance(value, list):
        table = lua.table()
        for index, item in enumerate(value, 1):
            table[index] = _tbl(lua, item)
        return table
    if isinstance(value, dict):
        table = lua.table()
        for key, item in value.items():
            table[key] = _tbl(lua, item)
        return table
    return value


def _dispatch(client: SimpleNamespace, tool: str, args: dict[str, Any]):
    return client.mw.dispatch(tool, _tbl(client.lua, args))


def _call(client, tool, args):
    result = _dispatch(client, tool, args)
    assert result["success"] is True, f"{tool} failed: {result['result']}"
    return to_py(result["result"])


def _error(client, tool, args) -> tuple[str, str]:
    result = _dispatch(client, tool, args)
    assert result["success"] is False, f"{tool} unexpectedly succeeded"
    error = to_py(result["error"])
    return error["code"], error["message"]


def _lua_table(lua, value):
    return _tbl(lua, value)


def _box(x1, y1, z1, x2, y2, z2, **extra):
    payload = {
        "x1": x1,
        "y1": y1,
        "z1": z1,
        "x2": x2,
        "y2": y2,
        "z2": z2,
    }
    payload.update(extra)
    return payload


def test_world_block_tools_are_registered(client) -> None:
    registered = {name for name, _ in client.mw.tools.items()}
    assert registered >= READ_TOOLS
    assert registered >= WRITE_TOOLS
    assert "destroy_block" not in registered


def test_fill_native_writes_every_cell_and_verifies(client) -> None:
    result = _call(client, "fill_blocks", _box(0, 0, 0, 3, 3, 3, block_id=7, path="native"))
    assert result["path"] == "native"
    assert result["pending"] is False
    assert result["placed"] == 64
    assert result["done"] == 64
    assert result["settled"] is True
    assert client.fix.native_writes == 64
    assert client.fix.marked >= 1
    assert client.fix.last_flag == 3

    info = _call(client, "get_block", {"x": 0, "y": 0, "z": 0})
    assert info["block_id"] == 7
    assert info["solid"] is True


def test_fill_keep_mode_only_touches_air(client) -> None:
    client.fix.seed(0, 0, 0, 9)
    result = _call(client, "fill_blocks", _box(0, 0, 0, 1, 0, 1, block_id=7, mode="keep"))
    assert result["done"] == 3
    assert _call(client, "get_block", {"x": 0, "y": 0, "z": 0})["block_id"] == 9
    assert _call(client, "get_block", {"x": 1, "y": 0, "z": 1})["block_id"] == 7


def test_fill_slices_and_status_completes_job(client) -> None:
    first = _call(
        client,
        "fill_blocks",
        _box(0, 0, 0, 3, 3, 3, block_id=8, max_cells=10, slice_ms=5),
    )
    assert first["pending"] is True
    assert 0 < first["done"] < 64
    job_id = first["job_id"]
    view = first
    calls = 0
    while view["pending"] and calls < 20:
        view = _call(client, "block_edit_status", {"job_id": job_id, "slice_ms": 5})
        calls += 1
    assert view["pending"] is False
    assert view["done"] == 64
    assert view["slices"] >= 2
    assert client.fix.progress, "sliced edits publish progress to the log/overlay"


def test_apply_ops_and_undo_restores_map(client) -> None:
    client.fix.seed(0, 0, 0, 3, 1)
    client.fix.seed(5, 0, 5, 4, 2)
    before = client.fix.dump()
    ops = [
        {"op": "fill", "x1": 0, "y1": 0, "z1": 0, "x2": 2, "y2": 2, "z2": 2, "block_id": 11},
        {"op": "set", "x": 5, "y": 0, "z": 5, "block_id": 12, "data": 4},
        {"op": "clear", "x1": 4, "y1": 0, "z1": 4, "x2": 6, "y2": 0, "z2": 6},
    ]
    result = _call(client, "apply_block_ops", {"ops": ops})
    assert result["pending"] is False
    assert result["ops"] == 3
    assert result["volume"] == 27 + 1 + 9
    assert _call(client, "get_block", {"x": 1, "y": 1, "z": 1})["block_id"] == 11
    assert _call(client, "get_block", {"x": 5, "y": 0, "z": 5})["block_id"] == 0

    undo = _call(client, "undo_block_edits", {"steps": 1})
    assert undo["cells"] >= 1
    assert client.fix.dump() == before


def test_region_palette_and_heightmap(client) -> None:
    for x in range(2):
        for z in range(2):
            client.fix.seed(x, 0, z, 7)
    client.fix.seed(0, 3, 0, 9)
    palette = _call(client, "read_block_region", _box(0, 0, 0, 1, 0, 1))
    rows = {row["block_id"]: row["count"] for row in as_list(palette["palette"])}
    assert rows == {7: 4}
    assert palette["via"] == "area"

    top = _call(client, "read_block_region", _box(0, 0, 0, 1, 3, 1, view="heightmap"))
    columns = [as_list(row) for row in as_list(top["columns"])]
    assert columns == [[3, 0], [0, 0]]

    grid = _call(client, "read_block_region", _box(0, 0, 0, 1, 0, 1, view="grid"))
    legend = {entry["block_id"]: entry["symbol"] for entry in as_list(grid["legend"])}
    assert legend[7] == 1


def test_native_region_scan_when_area_manager_is_missing(client) -> None:
    client.fix.install(_lua_table(client.lua, {"area": False}))
    client.fix.seed(0, 0, 0, 7)
    client.fix.seed(1, 0, 0, 7)
    result = _call(client, "read_block_region", _box(0, 0, 0, 1, 0, 0))
    assert result["via"] == "native"
    assert result["scanned"] == 2
    assert {row["block_id"] for row in as_list(result["palette"])} == {7}


def test_auto_path_uses_area_for_large_boxes_and_reports_settled(client) -> None:
    result = _call(client, "fill_blocks", _box(0, 0, 0, 16, 16, 16, block_id=6))
    assert result["path"] == "area"
    assert client.fix.area_calls == 1
    assert result["settled"] is True

    client.fix.area_lag = 1
    late = _call(client, "fill_blocks", _box(0, 0, 0, 16, 16, 16, block_id=5, path="area"))
    assert late["path"] == "area"
    assert late["settled"] is False
    client.fix.flush()
    assert _call(client, "get_block", {"x": 0, "y": 0, "z": 0})["block_id"] == 5


def test_replace_clear_and_clone(client) -> None:
    for x in range(3):
        client.fix.seed(x, 0, 0, 7)
    client.fix.seed(1, 0, 0, 8)
    replaced = _call(client, "replace_blocks", _box(0, 0, 0, 2, 0, 0, block_id=9, ids=[7]))
    assert replaced["done"] == 2
    assert _call(client, "get_block", {"x": 0, "y": 0, "z": 0})["block_id"] == 9
    assert _call(client, "get_block", {"x": 1, "y": 0, "z": 0})["block_id"] == 8

    clone = _call(client, "clone_blocks", _box(0, 0, 0, 2, 0, 0, dest_x=10, dest_y=0, dest_z=0))
    assert clone["pending"] is False
    assert _call(client, "get_block", {"x": 12, "y": 0, "z": 0})["block_id"] == 9

    cleared = _call(client, "clear_blocks", _box(0, 0, 0, 2, 0, 0))
    assert cleared["done"] == 3
    assert _call(client, "get_block", {"x": 0, "y": 0, "z": 0})["block_id"] == 0


def test_set_block_falls_back_to_service_for_asset_ids(client) -> None:
    result = _call(client, "set_block", {"x": 4, "y": 4, "z": 4, "block_id": "asset-abc"})
    assert result["path"] == "native"
    assert client.fix.service_writes == 1
    assert result["verified"] is True


def test_set_block_clears_with_zero_and_snapshots(client) -> None:
    client.fix.seed(1, 2, 3, 7)
    result = _call(client, "set_block", {"x": 1, "y": 2, "z": 3, "block_id": 0})
    assert result["block_id"] == 0
    assert result["undoable"] is True
    _call(client, "undo_block_edits", {"steps": 1})
    assert _call(client, "get_block", {"x": 1, "y": 2, "z": 3})["block_id"] == 7


def test_list_blocks_returns_description_and_pages(client) -> None:
    page = _call(client, "list_blocks", {"query": "stony"})
    items = as_list(page["items"])
    assert len(items) == 1
    assert items[0]["block_id"] == 7
    assert items[0]["description"] == "item-desc-7"
    assert items[0]["icon_key"].startswith("block_7")

    everything = _call(client, "list_blocks", {"limit": 5})
    assert everything["total"] == 20
    assert everything["count"] == 5
    assert everything["next_offset"] == 5
    second = _call(client, "list_blocks", {"limit": 5, "offset": 5})
    assert second["items"][1]["block_id"] != everything["items"][1]["block_id"]


def test_list_blocks_falls_back_to_the_block_service(client) -> None:
    client.fix.install()
    client.lua.execute("_G.BlockDefCsv = nil")
    page = _call(client, "list_blocks", {"query": "stony"})
    items = as_list(page["items"])
    assert page["total"] == 1
    assert items[0]["block_id"] == 7
    assert items[0]["name"] == "stony rock"


def test_get_block_icon_reports_shape_and_no_png(client) -> None:
    icon = _call(client, "get_block_icon", {"block_id": 5})
    assert icon["icon_key"] == "block_5|quality_block"
    assert icon["shape"]["two_size"] is True
    assert icon["shape"]["multi_grids"] is True
    assert icon["image_available"] is False
    assert "icon_key" in icon["image_note"]


def test_find_blocks_returns_positions_and_cursor(client) -> None:
    for y in range(4):
        client.fix.seed(0, y, 0, 7)
    found = _call(client, "find_blocks", _box(0, 0, 0, 0, 3, 0, ids=[7], limit=2))
    assert found["count"] == 2
    assert found["truncated"] is True
    assert found["cursor"] is not None
    rest = _call(
        client,
        "find_blocks",
        _box(0, 0, 0, 0, 3, 0, ids=[7], limit=2, cursor=found["cursor"]),
    )
    assert rest["count"] == 2
    tail = _call(
        client,
        "find_blocks",
        _box(0, 0, 0, 0, 3, 0, ids=[7], limit=2, cursor=rest["cursor"]),
    )
    assert tail["count"] == 0
    assert tail["scan_complete"] is True


def test_invalid_params_and_volume_caps(client) -> None:
    code, _ = _error(client, "get_block", {"x": 1, "y": 2})
    assert code == "INVALID_PARAMS"
    code, _ = _error(client, "set_block", {"x": 1, "y": 2, "z": 3})
    assert code == "INVALID_PARAMS"
    code, _ = _error(client, "set_block", {"x": 1, "y": 2, "z": 3, "block_id": -4})
    assert code == "INVALID_PARAMS"
    code, message = _error(client, "find_blocks", _box(0, 0, 0, 1, 1, 1))
    assert code == "INVALID_PARAMS"
    assert "ids" in message
    code, message = _error(
        client,
        "fill_blocks",
        _box(0, 0, 0, 200, 200, 200, block_id=7),
    )
    assert code == "INVALID_PARAMS"
    assert "cap" in message
    code, _ = _error(client, "undo_block_edits", {})
    assert code == "NOT_FOUND"


def test_missing_world_is_a_session_error(client) -> None:
    client.lua.execute("_G.CurWorld = nil; _G.Service = nil")
    code, message = _error(client, "get_block", {"x": 0, "y": 0, "z": 0})
    assert code == "SESSION_UNAVAILABLE"
    assert "world" in message


def test_two_facades_are_split_and_confirm_is_gone() -> None:
    facades, _ = merged_tools.build_facades(
        tool_defs.TOOL_DEFS,
        tool_defs.BRIDGED_TOOL_DEFS,
        native_schema,
        tool_defs._UNSET,
        tool_defs.ScriptSourceType,
    )
    by_name = {facade.name: facade for facade in facades}
    read = by_name["world_block"]
    write = by_name["world_edit"]

    assert read.read_only is True and read.destructive is False
    assert write.read_only is False and write.destructive is True
    assert [selector for selector, _ in read.targets] == [
        "get",
        "region",
        "find",
        "catalog",
        "icon",
    ]
    assert [selector for selector, _ in write.targets] == [
        "set",
        "fill",
        "replace",
        "clear",
        "clone",
        "apply",
        "undo",
        "status",
    ]
    for facade in (read, write):
        properties = facade.parameters.get("properties", {})
        assert "confirm" not in properties
