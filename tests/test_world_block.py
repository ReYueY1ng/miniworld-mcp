"""Offline behaviour tests for the world block tools.

The bundle runs as one chunk against a fake current world: a block map keyed
by coordinate, the UGC framework `Service.Block`/`Service.World` pair the
editor's own AI building executor uses, and the direct `CurWorld` fallback.
No real game client is involved.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import harness
import pytest

import merged_tools
import tool_defs
from handler_factory import _finish, native_schema

CLIENT_LUA = harness.PLUGIN_ROOT / "client.lua"

FIXTURE_LUA = r"""
local F = {}
F.blocks = {}
F.datas = {}
F.world_id = 1001
F.set_calls = 0
F.destroy_calls = 0
F.archived = 0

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
    F.set_calls = F.set_calls + 1
    F.last_flag = flag
    F.blocks[key(x, y, z)] = tonumber(id) or id
    F.datas[key(x, y, z)] = tonumber(data) or 0
    return true
end
function World:destroyBlockEx(x, y, z, drop)
    F.destroy_calls = F.destroy_calls + 1
    F.last_drop = drop
    F.blocks[key(x, y, z)] = nil
    F.datas[key(x, y, z)] = nil
    return true
end
function World:isBlockSolid(x, y, z) return (F.blocks[key(x, y, z)] or 0) ~= 0 end
function World:isBlockLiquid(x, y, z) return false end
function World:isBlockAir(x, y, z) return (F.blocks[key(x, y, z)] or 0) == 0 end

local ServiceBlock = {}
function ServiceBlock:GetBlockID(x, y, z)
    F.service_reads = (F.service_reads or 0) + 1
    return F.blocks[key(x, y, z)] or 0
end
function ServiceBlock:GetBlockData(x, y, z) return F.datas[key(x, y, z)] or 0 end
function ServiceBlock:SetBlockAll(x, y, z, id, data, worldId, btrigger)
    F.service_writes = (F.service_writes or 0) + 1
    F.last_world_id = worldId
    F.last_btrigger = btrigger
    F.blocks[key(x, y, z)] = tonumber(id) or id
    F.datas[key(x, y, z)] = tonumber(data) or 0
    return true
end
function ServiceBlock:DestroyBlock(x, y, z, drop, worldId, btrigger)
    F.service_destroys = (F.service_destroys or 0) + 1
    F.blocks[key(x, y, z)] = nil
    F.datas[key(x, y, z)] = nil
    F.last_drop = drop
    return true
end
function ServiceBlock:GetBlockDefName(id) return "block-" .. tostring(id) end
function ServiceBlock:IsSolidBlock(x, y, z) return (F.blocks[key(x, y, z)] or 0) ~= 0 end
function ServiceBlock:IsLiquidBlock() return false end
function ServiceBlock:IsAirBlock(x, y, z) return (F.blocks[key(x, y, z)] or 0) == 0 end

function F.seed(x, y, z, id, data)
    F.blocks[key(x, y, z)] = id
    F.datas[key(x, y, z)] = data or 0
end

function F.install(opts)
    opts = opts or {}
    F.world = setmetatable({}, World)
    _G.CurWorld = F.world
    _G.WorldArchiveMgr = {
        OnBlockChangedByManual = function() F.archived = F.archived + 1 end,
    }
    _G.BlockDefCsv = {
        get = function(_, id) return { Name = "csv-" .. tostring(id) } end,
    }
    if opts.service == false then
        _G.Service = nil
    else
        _G.Service = {
            World = {
                GetWorldById = function() return F.world end,
                GetCurMapId = function() return F.world_id end,
            },
            Block = ServiceBlock,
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


def test_world_block_tools_are_registered(client) -> None:
    registered = {name for name, _ in client.mw.tools.items()}
    assert {"get_block", "set_block", "destroy_block", "fill_blocks"} <= registered


def test_get_block_returns_id_name_data_and_flags(client) -> None:
    client.fix.seed(3, 40, -2, 101, 7)
    info = _call(client, "get_block", {"x": 3, "y": 40, "z": -2})
    assert info == {
        "x": 3,
        "y": 40,
        "z": -2,
        "world_id": 1001,
        "block_id": 101,
        "block_name": "block-101",
        "data": 7,
        "solid": True,
        "liquid": False,
        "air": False,
    }

    air = _call(client, "get_block", {"x": 0, "y": 0, "z": 0})
    assert air["block_id"] == 0
    assert air["block_name"] == "air"
    assert air["air"] is True


def test_get_block_floors_fractional_coordinates(client) -> None:
    client.fix.seed(2, 5, 7, 42)
    info = _call(client, "get_block", {"x": 2.9, "y": 5.2, "z": 7.6})
    assert info["block_id"] == 42
    assert (info["x"], info["y"], info["z"]) == (2, 5, 7)


def test_set_block_writes_through_service_and_verifies(client) -> None:
    client.fix.seed(1, 2, 3, 7, 1)
    result = _call(client, "set_block", {"x": 1, "y": 2, "z": 3, "block_id": 101, "data": 2})
    assert result["block_id"] == 101
    assert result["block_name"] == "block-101"
    assert result["data"] == 2
    assert result["previous"]["block_id"] == 7
    assert result["verified"] is True
    assert client.fix.last_world_id == 1001
    assert client.fix.last_btrigger is True


def test_set_block_zero_requires_confirm(client) -> None:
    client.fix.seed(1, 2, 3, 7)
    code, message = _error(client, "set_block", {"x": 1, "y": 2, "z": 3, "block_id": 0})
    assert code == "CONFIRM_REQUIRED"
    assert "confirm=true" in message

    result = _call(client, "set_block", {"x": 1, "y": 2, "z": 3, "block_id": 0, "confirm": True})
    assert result["verified"] is True
    assert result["block_id"] == 0
    assert client.fix.blocks[client.fix.key(1, 2, 3)] is None


def test_destroy_block_requires_confirm_and_clears(client) -> None:
    client.fix.seed(4, 5, 6, 33, 1)
    code, _ = _error(client, "destroy_block", {"x": 4, "y": 5, "z": 6})
    assert code == "CONFIRM_REQUIRED"

    result = _call(client, "destroy_block", {"x": 4, "y": 5, "z": 6, "drop": True, "confirm": True})
    assert result["destroyed"] is True
    assert result["drop"] is True
    assert result["previous"]["block_id"] == 33
    assert client.fix.last_drop is True
    assert client.fix.blocks[client.fix.key(4, 5, 6)] is None


def test_destroy_air_is_a_noop(client) -> None:
    result = _call(client, "destroy_block", {"x": 0, "y": 1, "z": 2, "confirm": True})
    assert result["destroyed"] is False
    assert result["already_air"] is True
    assert client.fix.service_destroys is None


def test_fill_blocks_fills_inclusive_box(client) -> None:
    result = _call(
        client,
        "fill_blocks",
        {
            "x1": 0,
            "y1": 0,
            "z1": 0,
            "x2": 1,
            "y2": 1,
            "z2": 1,
            "block_id": 101,
            "data": 4,
            "confirm": True,
        },
    )
    assert result["volume"] == 8
    assert result["placed"] == 8
    assert result["cleared"] == 0
    assert result["failed"] == 0
    assert as_list(result["sample_failures"]) == []
    assert client.fix.service_writes == 8
    for x in (0, 1):
        for y in (0, 1):
            for z in (0, 1):
                assert client.fix.blocks[client.fix.key(x, y, z)] == 101


def test_fill_blocks_normalizes_corners_and_clears(client) -> None:
    client.fix.seed(1, 1, 1, 101)
    client.fix.seed(2, 1, 2, 101)
    result = _call(
        client,
        "fill_blocks",
        {
            "x1": 2,
            "y1": 1,
            "z1": 2,
            "x2": 1,
            "y2": 1,
            "z2": 1,
            "block_id": 0,
            "confirm": True,
        },
    )
    assert result["volume"] == 4
    assert result["cleared"] == 4
    assert client.fix.blocks[client.fix.key(1, 1, 1)] is None
    assert client.fix.blocks[client.fix.key(2, 1, 2)] is None


def test_fill_blocks_refuses_region_over_max_blocks(client) -> None:
    code, message = _error(
        client,
        "fill_blocks",
        {
            "x1": 0,
            "y1": 0,
            "z1": 0,
            "x2": 31,
            "y2": 31,
            "z2": 31,
            "block_id": 101,
            "confirm": True,
        },
    )
    assert code == "INVALID_PARAMS"
    assert "exceeds max_blocks" in message


def test_fill_blocks_costs_one_call_per_block(client) -> None:
    _call(
        client,
        "fill_blocks",
        {
            "x1": 0,
            "y1": 0,
            "z1": 0,
            "x2": 3,
            "y2": 0,
            "z2": 0,
            "block_id": 7,
            "max_blocks": 4,
            "confirm": True,
        },
    )
    assert client.fix.service_writes == 4


def test_curworld_fallback_when_service_is_missing(client) -> None:
    client.fix.install({"service": False})
    client.fix.seed(9, 9, 9, 55)
    info = _call(client, "get_block", {"x": 9, "y": 9, "z": 9})
    assert info["block_id"] == 55

    result = _call(client, "set_block", {"x": 9, "y": 9, "z": 9, "block_id": 77})
    assert result["block_id"] == 77
    assert client.fix.set_calls == 1
    assert client.fix.last_flag == 3
    assert client.fix.archived >= 1

    client.fix.seed(8, 8, 8, 5)
    destroyed = _call(client, "destroy_block", {"x": 8, "y": 8, "z": 8, "confirm": True})
    assert destroyed["destroyed"] is True
    assert client.fix.destroy_calls == 1


def test_missing_world_is_a_session_error(client) -> None:
    client.lua.execute("_G.CurWorld = nil; _G.Service = nil")
    code, message = _error(client, "get_block", {"x": 0, "y": 0, "z": 0})
    assert code == "SESSION_UNAVAILABLE"
    assert "world" in message


def test_bad_coordinates_and_block_ids_are_refused(client) -> None:
    code, _ = _error(client, "get_block", {"x": 1, "y": 2})
    assert code == "INVALID_PARAMS"

    code, _ = _error(client, "set_block", {"x": 1, "y": 2, "z": 3})
    assert code == "INVALID_PARAMS"

    code, _ = _error(client, "set_block", {"x": 1, "y": 2, "z": 3, "block_id": -1})
    assert code == "INVALID_PARAMS"


class _RecordingRM:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def send_event(self, event, data=None, timeout=30.0, **_):  # noqa: ASYNC109 - mirrors RequestManager
        self.calls.append((event, dict(data or {})))
        return {"success": True, "result": {"ok": True}}


def _facade():
    facades, _ = merged_tools.build_facades(
        tool_defs.TOOL_DEFS,
        tool_defs.BRIDGED_TOOL_DEFS,
        native_schema,
        tool_defs._UNSET,
        tool_defs.ScriptSourceType,
    )
    return next(facade for facade in facades if facade.name == "world_block")


def test_world_block_facade_routes_every_action() -> None:
    facade = _facade()
    assert [selector for selector, _ in facade.targets] == ["get", "set", "destroy", "fill"]

    expected = {
        "get": ("get_block", {"x": 1, "y": 2, "z": 3}),
        "set": ("set_block", {"x": 1, "y": 2, "z": 3, "block_id": 101}),
        "destroy": ("destroy_block", {"x": 1, "y": 2, "z": 3, "confirm": True}),
        "fill": (
            "fill_blocks",
            {"x1": 0, "y1": 0, "z1": 0, "x2": 1, "y2": 1, "z2": 1, "block_id": 5, "confirm": True},
        ),
    }
    for action, (event, kwargs) in expected.items():
        rm = _RecordingRM()
        handler = merged_tools.make_handler(facade, rm, _finish)
        asyncio.run(handler(action=action, **kwargs))
        assert rm.calls[0][0] == event
        payload = rm.calls[0][1]
        assert {key: payload[key] for key in kwargs} == kwargs


def test_world_block_facade_refuses_unknown_action_and_undeclared_param() -> None:
    facade = _facade()
    rm = _RecordingRM()
    result = asyncio.run(merged_tools.make_handler(facade, rm, _finish)(action="explode"))
    envelope = result if isinstance(result, dict) else result.structured_content
    assert envelope["success"] is False
    assert envelope["error"]["code"] == "INVALID_PARAMS"
    assert not rm.calls

    rm = _RecordingRM()
    result = asyncio.run(
        merged_tools.make_handler(facade, rm, _finish)(action="get", x=1, y=2, z=3, nope=1)
    )
    envelope = result if isinstance(result, dict) else result.structured_content
    assert envelope["success"] is False
    assert envelope["error"]["code"] == "INVALID_PARAMS"
    assert not rm.calls


def test_world_block_facade_documents_per_action_requirements() -> None:
    description = _facade().description
    assert "- get: x, y, z" in description
    assert "- set: x, y, z, block_id" in description
    assert "- destroy: x, y, z" in description
    assert "- fill: x1, y1, z1, x2, y2, z2, block_id" in description
