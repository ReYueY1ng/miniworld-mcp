"""Offline behaviour tests for the resource import/upload surface.

The bundle runs against a fake 3.0 resource library: a current map, tool-3
source maps, cloud folders/resources, and the upload managers.  Host files are
transferred through ``resource_transfer_chunk`` into a temporary stdio root and
then imported with the same task shapes ResourceImportV3 uses.
"""

from __future__ import annotations

# ruff: noqa: ASYNC109, E501, RUF015
import asyncio
import base64
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import harness
import pytest

import merged_tools
import tool_defs
from handler_factory import native_schema

CLIENT_LUA = harness.PLUGIN_ROOT / "client.lua"


FIXTURE_LUA = r"""
local F = {}

F.calls = {}
function F.record(name, value)
    F.calls[name] = F.calls[name] or {}
    table.insert(F.calls[name], value)
end

function F.make_base(opts)
    local base = {
        logic_id = opts.logicId or opts.logic_id,
        name = opts.name or "res",
        asset_type = opts.assetType or 5,
        folder_idx = opts.folderIdx or 0,
        server_id = opts.serverId or "",
        upload_version = opts.uploadVersion or 0,
        status = opts.status or 0,
        file_path = opts.filePath or "",
        modify = opts.modify == true,
        size = opts.size or 0,
        hidden = opts.hidden == true,
    }
    function base:GetLogicId() return self.logic_id end
    function base:GetName() return self.name end
    function base:GetAssetType() return self.asset_type end
    function base:GetFolderIdx() return self.folder_idx end
    function base:GetServerId() return self.server_id end
    function base:GetUploadVersion() return self.upload_version end
    function base:GetStatus() return self.status end
    function base:GetFilePath() return self.file_path end
    function base:GetFileSize() return self.size end
    function base:GetIsHideResource() return self.hidden end
    function base:GetThumbUrl() return "" end
    function base:GetAuthor() return 10001 end
    function base:GetCreateTime() return 0 end
    function base:GetPrefabType() return 0 end
    function base:GetFirstClassId() return 0 end
    function base:GetCurMod() return "" end
    function base:GetOriginModId() return "" end
    function base:GetDesc() return "" end
    function base:GetModsStr() return "" end
    function base:GetHttpVersion() return 3 end
    function base:GetEditInfo() return nil end
    function base:GetExtraMeta() return "" end
    function base:GetResUrl() return "" end
    function base:HasOpFlags() return self.modify end
    function base:SetName(v) self.name = v end
    function base:SetFolderIdx(v) self.folder_idx = v end
    function base:SetServerId(v) self.server_id = v end
    function base:SetUploadVersion(v) self.upload_version = v end
    return base
end

function F.make_map(opts)
    local map = {
        owid = opts.owid,
        fromOwid = tostring(opts.owid),
        mapName = opts.name or ("map-" .. tostring(opts.owid)),
        resources = opts.resources or {},
    }
    function map:GetMapResPoint() return self end
    function map:GetResourceInfo(id)
        for _, base in ipairs(self.resources) do
            if tostring(base.logic_id) == tostring(id) then return base end
        end
        return nil
    end
    function map:GetResCount(asset_type)
        local count = 0
        for _, base in ipairs(self.resources) do
            if base.asset_type == asset_type then count = count + 1 end
        end
        return count
    end
    function map:GetResBase(asset_type, index)
        local seen = 0
        for _, base in ipairs(self.resources) do
            if base.asset_type == asset_type then
                if seen == index then return base end
                seen = seen + 1
            end
        end
        return nil
    end
    function map:ResToAssetType(base) return base end
    function map:ConverResBaseToLibdef(base, mod_owner_list)
        local info = {
            resId = base.logic_id,
            resourceID = base.logic_id,
            resourceName = base.name,
            assetType = base.asset_type,
            resType = UGCResourceDef.AssetTypeToResType[base.asset_type],
            firstClassify = UGCResourceDef.AssetTypeToResType[base.asset_type],
            secondClassify = base.folder_idx,
            isOwner = base:GetCurMod() == "" or base:GetCurMod() == "map",
            modify = base.modify,
            serverId = base.server_id,
            uploadVersion = base.upload_version,
            filePath = base.file_path,
            resourceSize = base.size,
            pType = base:GetPrefabType(),
        }
        return info
    end
    function map:DelaySave() F.record("delay_save", self.owid) end
    function map:Save() F.record("save", self.owid) end
    function map:InitResourceStateV3(justPass, cb) if cb then cb() end end
    return map
end

function F.install(tmp)
    F.root = tmp
    local root = tmp

    _G.UgcAssetType = {
        UNKOWN = 0, TEXTURE = 5, AUDIO = 6, MIDI = 9, PREFAB = 7, GAMEOBJECT = 16,
        EFFECT = 20, MATERIAL = 21, SPINE = 25, ENVSET = 17, FILTERSET = 18,
        EMITTERSET = 22, SCRIPT = 11, TRIGGER = 12, AI = 100, BLUEPRINT = 19,
        SANDBOX_TIMELINE = 23, UITEPLATE = 14, UITEMPLATE = 15,
    }
    _G.UGCResourceDef = {
        EnterWorldType = { None = 0, local_self = 1, local_other = 2, remote = 3 },
        AssetTypeToResType = {
            [5] = 13, [6] = 14, [9] = 14, [16] = 11, [7] = 16, [21] = 29, [20] = 28,
            [25] = 33, [17] = 19, [18] = 20, [22] = 30, [11] = 21, [12] = 21,
            [100] = 24, [19] = 15, [23] = 31, [14] = 5,
        },
        ResTypeToAssetType = {
            [11] = { 16 }, [13] = { 5 }, [14] = { 6 }, [16] = { 7 }, [21] = { 11, 12 },
            [29] = { 21 }, [28] = { 20 }, [33] = { 25 },
        },
    }
    _G.SceneEditorResourceDef = {
        firstClassType = {
            all = 0, block = 1, actor = 2, item = 3, play = 4, UI = 5, buff = 6,
            npcPlot = 7, craft = 8, furnace = 9, modPackage = 10, model = 11,
            motion = 12, pic = 13, music = 14, blueprint = 15, object = 16,
            projectile = 17, player = 18, skybox = 19, skyboxfilter = 20,
            objectcomponent = 21, blockcomponent = 22, effectcomponent = 23,
            aitree = 24, worldcomponent = 25, uicomponent = 26, itemcomponent = 27,
            effect = 28, material = 29, emitter = 30, sandboxTimeline = 31,
            planet = 32, spine = 33, textureResPackage = 50, audioResPackage = 51,
            modelResPackage = 52, resPackage = 60, common = 10000,
        },
    }
    _G.ResourceDef = {
        uploadModelType = { none = 0, fbx = 1, customModel = 2, fullyCustom = 3, obj = 4, bbmodel = 5, gltf = 6, item = 7 },
    }
    _G.ns_version = { ugc_import_resource_v3 = { music_file_size = 10485760 } }

    local function full(rel) return root .. rel end
    function _G.gFunc_makeStdioDir(rel)
        os.execute("mkdir -p '" .. full(rel) .. "'")
        return true
    end
    function _G.gFunc_isStdioFileExist(rel)
        local f = io.open(full(rel), "rb")
        if f then f:close(); return true end
        return false
    end
    function _G.gFunc_getStdioFileSize(rel)
        local f = io.open(full(rel), "rb")
        if not f then return 0 end
        local data = f:read("*a")
        f:close()
        return #data
    end
    function _G.gFunc_getBigFileMd5(rel)
        local f = io.open(full(rel), "rb")
        if not f then return "" end
        local data = f:read("*a")
        f:close()
        return "md5-" .. tostring(#data)
    end
    function _G.gFunc_renameStdioPath(from, to)
        return os.rename(full(from), full(to)) ~= nil
    end
    function _G.gFunc_copyWritePathFileOrDir(from, to)
        local src = io.open(full(from), "rb")
        if not src then return false end
        local data = src:read("*a")
        src:close()
        local dst = io.open(full(to), "wb")
        if not dst then return false end
        dst:write(data)
        dst:close()
        return true
    end
    function _G.gFunc_deleteStdioFile(rel)
        os.remove(full(rel))
        return true
    end
    _G.LuaInterface = {
        getStdioRoot = function() return root end,
    }
    _G.UgcAssetMgr = {
        ImportTexture = function(self, logic_id, width, height)
            F.record("import_texture", { logicId = logic_id, width = width, height = height })
            if F.import_texture_result ~= nil then
                local r = F.import_texture_result
                return r.ok, r.width, r.height
            end
            return true, 64, 64
        end,
    }
    _G.FmodSoundSystemEX = {
        GetSingletonPtr = function()
            return {
                CheckAndGetSound2DDuration = function(self, path, flag)
                    F.record("sound_duration", { path = path, flag = flag })
                    if F.sound_invalid then return false, 0 end
                    return true, 12.5
                end,
            }
        end,
    }
    _G.UIActorBodyManager = {
        getUgcTempModelBody = function(self, path, asset_type, whitelist, compress)
            F.record("temp_model_body", { path = path, assetType = asset_type })
            local body = { path = path }
            function body:isLoadModelFinished() return true end
            function body:getModel() return body end
            function body:ModelImport_SetPackageName(name)
                F.record("model_pkg_name", name)
            end
            return body
        end,
    }
    _G.threadpool = {
        work = function(self, fn)
            fn()
            return true
        end,
        wait = function(self, seconds) end,
    }

    F.account = { uin = 10001 }
    function F.account:getUin() return self.uin end
    function F.account:getNickName() return "Fake" end
    function F.account:findWorldDesc(owid) return { worldname = "Map" .. tostring(owid), worldid = owid } end
    _G.AccountManager = F.account

    F.mod_mgr = {
        GetModOwnerList = function(self, owid) return {} end,
    }
    F.data_mgr = {
        LibraryType = { MAP = 1, RES = 2 },
        GetDefaultSecondClassifyId = function(self, fc, lib)
            if fc == 13 then return 150 end
            if fc == 11 then return 120 end
            if fc == 14 then return 130 end
            return 100
        end,
        SetReloadResourceDataState = function(self, v) F.record("reload_state", v) end,
    }
    F.ugc_mgr = {
        GetCurOwid = function(self) return F.cur_map.owid end,
    }
    F.cur_map = F.make_map({
        owid = 1001,
        name = "Current",
        resources = {
            F.make_base({ logicId = "s_worldObject_edit", name = "世界节点", assetType = 7, filePath = "data/w1001/rule.uprefab" }),
            F.make_base({ logicId = "s_local_mat", name = "本地材质", assetType = 21, filePath = "data/w1001/mat.asset" }),
            F.make_base({ logicId = "s_cloud_tex", name = "云贴图", assetType = 5, serverId = "AssetId://500&v=10", uploadVersion = 10 }),
        },
    })
    F.source_map = F.make_map({
        owid = 2002,
        name = "SourceMap",
        resources = {
            F.make_base({ logicId = "s_src_model", name = "源模型", assetType = 16, folderIdx = 120 }),
            F.make_base({ logicId = "s_src_pic", name = "源图片", assetType = 5, folderIdx = 150 }),
            F.make_base({ logicId = "s_src_modified", name = "已修改", assetType = 5, modify = true }),
            F.make_base({ logicId = "s_src_other", name = "非本人", assetType = 5, modify = false }),
        },
    })
    F.source_map.resources[4].GetCurMod = function() return "mod_x" end
    F.maps = { [1001] = F.cur_map, [2002] = F.source_map }

    F.mgr = {
        GetCurMap = function(self) return F.cur_map end,
        GetMapResourceList = function(self, owid) return F.maps[tonumber(owid) or owid] end,
        LoadTool3Map = function(self, curOwid)
            F.record("load_tool3_map", curOwid)
            return { [2002] = F.source_map }
        end,
        GetMapList = function(self) return F.maps end,
        GetDirByType = function(self, asset_type, enter_type)
            if asset_type == 5 then return "data/ugc/resource/assets/pic/" end
            if asset_type == 6 then return "data/ugc/resource/assets/audio/" end
            if asset_type == 16 then return "data/w" .. tostring(F.cur_map.owid) .. "/ugc/scene/assets/" end
            return "data/ugc/resource/assets/other/"
        end,
        GetDefaultFileName = function(self, logic_id, asset_type) return tostring(logic_id) .. ".uasset" end,
        ImportFromMap = function(self, res_infos, folder_idx)
            F.record("import_from_map", { infos = res_infos, folderIdx = folder_idx })
            for _, item in ipairs(res_infos or {}) do
                local src = F.source_map:GetResourceInfo(item.logicId)
                if src then
                    local copy = F.make_base({
                        logicId = src.logic_id, name = src.name, assetType = src.asset_type,
                        folderIdx = folder_idx, filePath = src.file_path,
                    })
                    table.insert(F.cur_map.resources, copy)
                end
            end
        end,
    }
    F.rf = {
        ImportFromMapV3 = function(self, owid, infos, fc, folder_idx)
            F.record("import_from_map_v3", { owid = owid, infos = infos, firstClassify = fc, folderIdx = folder_idx })
            for _, info in ipairs(infos or {}) do
                local src = F.source_map:GetResourceInfo(info.resourceID or info.resId)
                if src then
                    table.insert(F.cur_map.resources, F.make_base({
                        logicId = src.logic_id, name = src.name, assetType = src.asset_type,
                        folderIdx = folder_idx, filePath = src.file_path,
                    }))
                end
            end
        end,
    }
    F.cloud = {
        _hasPulledUin = 0,
        totalUploadData = { total_count = 0 },
        GetFolderPathByUploadInfo = function(self, task)
            if task.assetType == 5 then return "root/ugc/texture/自定义/" end
            if task.assetType == 6 then return "root/ugc/music/自定义/" end
            if task.assetType == 16 then return "root/ugc/model/自定义/" end
            return "root/ugc/other/自定义/"
        end,
        EnsureModelImportFolders = function(self) F.record("ensure_model_folders", true) end,
        PullCloudData = function(self, force, sync)
            F.record("pull_cloud", { force = force, sync = sync })
            self._hasPulledUin = AccountManager:getUin()
            F.sync_cloud_server()
        end,
        GetFolderRootByFirstClassifyID = function(self, fc)
            local roots = {
                [13] = "root/ugc/texture/", [11] = "root/ugc/model/", [14] = "root/ugc/music/",
                [28] = "root/ugc/effect/", [29] = "root/ugc/material/", [33] = "root/ugc/spine/",
            }
            return roots[fc]
        end,
        ConverResBaseToResourceItem = function(self, base, library)
            return {
                resourceID = base:GetLogicId(),
                id = base:GetLogicId(),
                resourceName = base:GetName(),
                name = base:GetName(),
                assetType = base:GetAssetType(),
                serverId = base:GetServerId(),
                uploadVersion = base:GetUploadVersion(),
                resourceStatus = base:GetStatus(),
                resourceSize = 123,
                firstClassify = UGCResourceDef.AssetTypeToResType[base:GetAssetType()],
            }
        end,
        ImportResToMap = function(self, items, fc, second)
            F.record("import_cloud", { items = items, firstClassify = fc, secondClassify = second })
            local allowed = { [13] = true, [11] = true, [14] = true, [10000] = true, [28] = true, [29] = true, [33] = true }
            if not allowed[fc] then return 0 end
            local count = 0
            for _, item in ipairs(items or {}) do
                local cloud_base = F.cloud_lookup(item.resourceID)
                if cloud_base then
                    local new_id = string.gsub(item.resourceID, "c_", "s_")
                    table.insert(F.cur_map.resources, F.make_base({
                        logicId = new_id,
                        name = cloud_base:GetName(),
                        assetType = cloud_base:GetAssetType(),
                        folderIdx = second,
                        serverId = cloud_base:GetServerId(),
                        uploadVersion = cloud_base:GetUploadVersion(),
                    }))
                    count = count + 1
                end
            end
            return count
        end,
    }
    F.cloud_bases = {}
    function F.add_cloud(id, name, asset_type, folder_path)
        local base = F.make_base({
            logicId = "c_" .. tostring(id),
            name = name or ("cloud-" .. tostring(id)),
            assetType = asset_type or 5,
            serverId = "AssetId://" .. tostring(id) .. "&v=10",
            uploadVersion = 10,
            status = 2,
        })
        base.folder_path = folder_path or "root/ugc/texture/自定义/"
        table.insert(F.cloud_bases, base)
        return base
    end
    function F.cloud_lookup(logic_id)
        for _, base in ipairs(F.cloud_bases) do
            if base.logic_id == logic_id then return base end
        end
        return nil
    end
    function F.sync_cloud_server()
        _G.UgcResServerMgr = {
            GetResListSize = function(self, folder)
                local count = 0
                for _, base in ipairs(F.cloud_bases) do
                    if base.folder_path == folder then count = count + 1 end
                end
                return count
            end,
            GetResBase = function(self, folder_or_id, index)
                if index == nil then
                    return F.cloud_lookup(folder_or_id)
                end
                local seen = 0
                for _, base in ipairs(F.cloud_bases) do
                    if base.folder_path == folder_or_id then
                        if seen == index then return base end
                        seen = seen + 1
                    end
                end
                return nil
            end,
            GetSubFolderCount = function(self, folder)
                if folder == "root/ugc/texture/" or folder == "root/ugc/model/" then return 1 end
                return 0
            end,
            GetResParentFolder = function(self, folder, index)
                if index == 0 and (folder == "root/ugc/texture/" or folder == "root/ugc/model/") then
                    return { folderName = "自定义" }
                end
                return nil
            end,
        }
    end
    F.sync_cloud_server()

    F.server = {
        UploadFile = function(self, task)
            F.record("upload_file", task)
            if F.upload_fail then
                if task.callBack then task.callBack(task, false, "upload failed") end
                return
            end
            local logic_id = tostring(601000000000000000 + #(F.calls.upload_file or {}))
            local info = {
                logicId = logic_id,
                name = task.name,
                serverId = "AssetId://" .. logic_id .. "&v=10",
                uploadVersion = 10,
                folderIndex = task.folderIndex,
            }
            table.insert(F.cur_map.resources, F.make_base({
                logicId = "s_" .. logic_id, name = task.name, assetType = task.assetType,
                folderIdx = task.folderIndex, serverId = info.serverId, uploadVersion = 10,
            }))
            if F.defer_upload then
                F.pending_upload = { task = task, info = info }
            elseif task.callBack then
                task.callBack(info, true, nil)
            end
        end,
        CheckFileMd5Exist = function(self, md5)
            if F.md5_exists then return true end
            return false
        end,
    }
    F.legacy = {
        UploadResource = function(self, logic_id, owid, cb)
            F.record("legacy_upload", { logicId = logic_id, owid = owid })
            local base = F.cur_map:GetResourceInfo(logic_id)
            local server_id = "AssetId://777&v=1"
            if base then base.server_id = server_id; base.upload_version = 1 end
            if cb then cb(F.legacy_fail ~= true, { serverId = server_id, version = 1 }) end
        end,
    }
    F.upload_mgr = {
        UpdateResouceListV3 = function(self, ids, finish_cb, calc_cb, progress_cb, owid, just_modify)
            F.record("update_resource_list_v3", { ids = ids, owid = owid, justModify = just_modify })
            local total = #ids + (F.package_extra_deps or 0)
            if calc_cb then calc_cb(total) end
            if progress_cb then progress_cb(total, total) end
            if F.package_fail then
                if finish_cb then finish_cb(0, total, ids, {}) end
            else
                if finish_cb then finish_cb(total, total, {}, ids) end
            end
        end,
        WantUploadResouceV3 = function(self) F.record("want_upload", true) end,
        GetV3Uploading = function(self) return F.package_busy == true end,
    }

    F.instances = {
        UGCMapResourceMgr = F.mgr,
        ResourceDataMgr = F.data_mgr,
        ModPacksDataManager = F.mod_mgr,
        UGCMgr = F.ugc_mgr,
        ResourceFunction = F.rf,
        ResourceCloudData = F.cloud,
        UGCResourceServerV3 = F.server,
        UGCResourceServer = F.legacy,
        UGCMapResourceUpload = F.upload_mgr,
    }
    _G.UGCGetInst = function(name)
        if name == "ResourceFunction" then return nil end
        return F.instances[name]
    end
    _G.GetInst = function(name)
        if name == "ResourceFunction" then return F.rf end
        return F.instances[name]
    end
    return F
end

function F.flush_upload()
    local pending = F.pending_upload
    if not pending then return false end
    F.pending_upload = nil
    if pending.task.callBack then
        pending.task.callBack(pending.info, true, nil)
    end
    return true
end

function F.map_has_res(id)
    return F.cur_map:GetResourceInfo(id) ~= nil
end

function F.map_res_server_id(id)
    local base = F.cur_map:GetResourceInfo(id)
    return base and base.server_id or nil
end

return F
"""


def to_py(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    items = getattr(value, "items", None)
    if items is not None:
        data = dict(items())
        if data.get("__mcp_empty_array"):
            return []
        if all(isinstance(key, int) for key in data) and data:
            return [to_py(data[key]) for key in sorted(data)]
        return {str(key): to_py(item) for key, item in data.items()}
    return value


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


def _call(client: SimpleNamespace, tool: str, args: dict[str, Any]) -> dict[str, Any]:
    result = _dispatch(client, tool, args)
    assert result["success"] is True, f"{tool} failed: {result['result']}"
    return to_py(result["result"])


def _error(client: SimpleNamespace, tool: str, args: dict[str, Any]) -> tuple[str, str]:
    result = _dispatch(client, tool, args)
    assert result["success"] is False, f"{tool} unexpectedly succeeded"
    error = to_py(result["error"])
    return error["code"], error["message"]


def _finish(rm, facade, payload, result, started):
    return result


@pytest.fixture
def client(lua_runtime, fake_engine, tmp_path):
    fake_engine.install(lua_runtime.globals())
    root = str(tmp_path) + "/"
    for rel in (
        "data/ugc/resource/assets/pic/temp/",
        "data/ugc/resource/assets/audio/temp/",
        "data/ugc/resource/assets/other/temp/",
        "data/w1001/ugc/scene/assets/temp/",
        "data/ugc/resource/import_staging/",
    ):
        Path(root + rel).mkdir(parents=True, exist_ok=True)
    fixture = lua_runtime.execute(FIXTURE_LUA)
    fixture.install(root)
    lua_runtime.execute(
        "package.loaded['cjson'] = {"
        " encode = function() return '{}' end,"
        " decode = function() return {} end }"
    )
    mw = lua_runtime.execute(Path(CLIENT_LUA).read_text(encoding="utf-8"), name="client.lua")
    return SimpleNamespace(lua=lua_runtime, mw=mw, fix=fixture, root=Path(root), tmp_path=tmp_path)


def test_resource_handlers_are_registered(client) -> None:
    registered = {name for name, _ in client.mw.tools.items()}
    assert registered >= {
        "list_resource_sources",
        "list_resource_source_items",
        "list_cloud_resources",
        "import_local_resource",
        "import_resource_from_map",
        "import_resource_from_cloud",
        "upload_resource_to_cloud",
        "resource_job_status",
        "resource_transfer_chunk",
    }


def test_list_resource_sources_counts_and_filters(client) -> None:
    result = _call(client, "list_resource_sources", {"asset_kind": "all"})
    assert result["source"] == "tool3"
    assert result["total"] == 1
    row = result["maps"][0]
    assert row["owid"] == 2002
    assert row["name"] == "SourceMap"
    assert row["counts"]["model"] == 1
    assert row["counts"]["image"] == 3
    filtered = _call(client, "list_resource_sources", {"asset_kind": "audio"})
    assert filtered["total"] == 0
    named = _call(client, "list_resource_sources", {"name_contains": "source"})
    assert named["total"] == 1


def test_list_resource_source_items_filters_owner_and_modified(client) -> None:
    result = _call(client, "list_resource_source_items", {"owid": 2002})
    names = {row["name"] for row in result["resources"]}
    assert names == {"源模型", "源图片"}
    assert result["total"] == 2
    all_rows = _call(
        client,
        "list_resource_source_items",
        {"owid": 2002, "include_modified": True, "include_non_owner": True},
    )
    assert all_rows["total"] == 4
    images = _call(client, "list_resource_source_items", {"owid": 2002, "asset_kind": "image"})
    assert {row["name"] for row in images["resources"]} == {"源图片"}
    missing_code, _ = _error(client, "list_resource_source_items", {"owid": 9999})
    assert missing_code == "NOT_FOUND"
    invalid_code, _ = _error(client, "list_resource_source_items", {})
    assert invalid_code == "INVALID_PARAMS"


def test_import_resource_from_map_v3_and_direct(client) -> None:
    result = _call(
        client,
        "import_resource_from_map",
        {"source_owid": 2002, "ids": ["s_src_model", "s_src_pic"], "folderIdx": 77},
    )
    assert result["imported"] == 2
    assert result["method"] == "v3"
    calls = [to_py(item) for item in client.fix.calls["import_from_map_v3"].values()]
    assert len(calls) == 2
    assert all(call["owid"] == 2002 and call["folderIdx"] == 77 for call in calls)
    assert {info["resourceID"] for call in calls for info in call["infos"]} == {
        "s_src_model",
        "s_src_pic",
    }
    assert client.fix.map_has_res("s_src_model") is True

    direct = _call(
        client,
        "import_resource_from_map",
        {"source_owid": 2002, "asset_kind": "image", "include_dependencies": False},
    )
    assert direct["method"] == "direct"
    assert direct["imported"] == 1
    direct_call = to_py(list(client.fix.calls["import_from_map"].values())[0])
    assert direct_call["folderIdx"] == 150
    assert direct_call["infos"][0]["logicId"] == "s_src_pic"

    missing_code, _ = _error(
        client, "import_resource_from_map", {"source_owid": 2002, "ids": ["nope"]}
    )
    assert missing_code == "NOT_FOUND"
    same_code, _ = _error(client, "import_resource_from_map", {"source_owid": 1001})
    assert same_code == "INVALID_PARAMS"


def test_list_cloud_resources_and_import(client) -> None:
    client.fix.add_cloud(501, "云模型", 16, "root/ugc/model/自定义/")
    client.fix.add_cloud(502, "云图片", 5, "root/ugc/texture/自定义/")
    listed = _call(client, "list_cloud_resources", {"refresh": True})
    assert listed["cloud_pulled"] is True
    assert listed["total"] == 2
    ids = {row["resource_id"] for row in listed["resources"]}
    assert ids == {"c_501", "c_502"}
    models = _call(client, "list_cloud_resources", {"asset_kind": "model"})
    assert [row["name"] for row in models["resources"]] == ["云模型"]

    imported = _call(
        client, "import_resource_from_cloud", {"ids": ["501", "c_502"], "folderIdx": 88}
    )
    assert imported["imported"] == 2
    assert imported["requested"] == 2
    assert client.fix.map_has_res("s_501") is True
    assert client.fix.map_has_res("s_502") is True
    calls = list(client.fix.calls["import_cloud"].values())
    assert {call["firstClassify"] for call in calls} == {11, 13}
    assert all(call["secondClassify"] == 88 for call in calls)

    missing_code, _ = _error(client, "import_resource_from_cloud", {"ids": ["c_999"]})
    assert missing_code == "NOT_FOUND"


def test_upload_resource_to_cloud_paths(client) -> None:
    rule_file = client.root / "data/w1001/rule.uprefab"
    rule_file.parent.mkdir(parents=True, exist_ok=True)
    rule_file.write_bytes(b"prefab")
    result = _call(
        client,
        "upload_resource_to_cloud",
        {"ids": ["s_local_mat", "s_worldObject_edit", "s_cloud_tex"]},
    )
    assert result["state"] == "partial"
    assert result["succeeded"] == 2
    assert result["failed"] == 1
    items = {item["id"]: item for item in result["items"]}
    assert items["s_local_mat"]["status"] == "updated_package"
    assert items["s_worldObject_edit"]["status"] == "unsupported"
    assert items["s_worldObject_edit"]["error_code"] == "TOOL_UNAVAILABLE"
    assert items["s_cloud_tex"]["status"] == "already_uploaded"
    pkg_calls = [to_py(item) for item in client.fix.calls["update_resource_list_v3"].values()]
    assert pkg_calls[0]["ids"] == ["s_local_mat"]
    assert "legacy_upload" not in client.fix.calls

    client.fix.package_fail = True
    failed = _call(client, "upload_resource_to_cloud", {"ids": ["s_local_mat"]})
    assert failed["state"] == "failed"
    assert failed["errors"][0]["id"] == "s_local_mat"
    client.fix.package_fail = False

    client.fix.package_extra_deps = 2
    with_deps = _call(client, "upload_resource_to_cloud", {"ids": ["s_local_mat"]})
    assert with_deps["state"] == "completed"
    assert with_deps["succeeded"] == 1
    assert with_deps["meta"]["upload_total"] == 3
    client.fix.package_extra_deps = 0


def test_local_import_image_audio_and_model(client) -> None:
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 40
    staged = "data/ugc/resource/assets/pic/temp/stage.png"
    (client.root / staged).write_bytes(png)
    result = _call(
        client,
        "import_local_resource",
        {
            "uploads": [
                {
                    "path": staged,
                    "file_name": "hero.png",
                    "asset_kind": "image",
                    "size": len(png),
                    "md5": "m1",
                }
            ],
            "name": "英雄图片",
        },
    )
    assert result["state"] == "completed"
    assert result["succeeded"] == 1
    item = result["items"][0]
    assert item["asset_kind"] == "image"
    assert item["name"] == "英雄图片"
    upload_task = list(client.fix.calls["upload_file"].values())[0]
    assert upload_task["assetType"] == 5
    assert upload_task["width"] == 64 and upload_task["height"] == 64
    assert upload_task["folderIndex"] == 150
    assert upload_task["folderPath"] == "root/ugc/texture/自定义/"
    assert not (client.root / staged).exists()
    assert list(client.fix.calls["import_texture"].values())[0]["logicId"] == upload_task["logicId"]

    audio_staged = "data/ugc/resource/assets/audio/temp/stage.wav"
    (client.root / audio_staged).write_bytes(b"RIFF....WAVE")
    audio = _call(
        client,
        "import_local_resource",
        {
            "uploads": [
                {"path": audio_staged, "file_name": "bgm.wav", "asset_kind": "audio", "size": 12}
            ]
        },
    )
    assert audio["state"] == "completed"
    audio_task = list(client.fix.calls["upload_file"].values())[1]
    assert audio_task["assetType"] == 6
    assert audio_task["duration"] == 12.5
    assert audio_task["name"] == "bgm"

    model_staged = "data/w1001/ugc/scene/assets/temp/stage.obj"
    (client.root / model_staged).write_bytes(b"v 0 0 0\n")
    model = _call(
        client,
        "import_local_resource",
        {
            "uploads": [
                {"path": model_staged, "file_name": "chair.obj", "asset_kind": "model", "size": 8}
            ]
        },
    )
    assert model["state"] == "completed"
    model_task = list(client.fix.calls["upload_file"].values())[2]
    assert model_task["assetType"] == 16
    assert model_task["modelType"] == 4
    assert model_task["filename"] == "chair"
    assert model_task["filePath"].endswith(".obj")


def test_local_import_validation_errors(client) -> None:
    client.fix.import_texture_result = {"ok": True, "width": 32, "height": 32}
    staged = "data/ugc/resource/assets/pic/temp/big.png"
    (client.root / staged).write_bytes(b"x" * (3 * 1024 * 1024 + 16))
    result = _call(
        client,
        "import_local_resource",
        {
            "uploads": [
                {"path": staged, "file_name": "big.png", "asset_kind": "image", "size": 5000000}
            ],
            "wait": False,
        },
    )
    assert result["state"] == "failed"
    assert result["errors"][0]["error_code"] == "INVALID_PARAMS"

    client.fix.md5_exists = True
    staged2 = "data/ugc/resource/assets/pic/temp/dup.png"
    (client.root / staged2).write_bytes(b"x")
    dup = _call(
        client,
        "import_local_resource",
        {
            "uploads": [
                {
                    "path": staged2,
                    "file_name": "dup.png",
                    "asset_kind": "image",
                    "size": 10,
                    "md5": "same",
                }
            ]
        },
    )
    assert dup["state"] == "failed"
    assert "already" in dup["errors"][0]["error"]
    client.fix.md5_exists = False

    unsupported = _call(
        client,
        "import_local_resource",
        {"uploads": [{"path": staged, "file_name": "a.spine", "asset_kind": "spine", "size": 1}]},
    )
    assert unsupported["state"] == "failed"
    assert unsupported["errors"][0]["error_code"] == "TOOL_UNAVAILABLE"


def test_transfer_chunk_stages_file_and_job_status(client) -> None:
    payload = b"chunk-one-" + b"A" * 100 + b"chunk-two"
    mid = len(payload) // 2
    first = _call(
        client,
        "resource_transfer_chunk",
        {
            "transfer_id": "t1",
            "index": 1,
            "total": 2,
            "data": base64.b64encode(payload[:mid]).decode("ascii"),
            "file_name": "pic.png",
            "asset_kind": "image",
        },
    )
    assert first["complete"] is False
    second = _call(
        client,
        "resource_transfer_chunk",
        {
            "transfer_id": "t1",
            "index": 2,
            "total": 2,
            "data": base64.b64encode(payload[mid:]).decode("ascii"),
            "file_name": "pic.png",
            "asset_kind": "image",
        },
    )
    assert second["complete"] is True
    staged = client.root / second["path"]
    assert staged.read_bytes() == payload
    assert second["bytes"] == len(payload)
    assert second["md5"] == f"md5-{len(payload)}"

    client.fix.defer_upload = True
    started = _call(
        client,
        "import_local_resource",
        {
            "uploads": [{"path": second["path"], "file_name": "pic.png", "asset_kind": "image"}],
            "wait": False,
        },
    )
    assert started["pending"] is True
    status = _call(client, "resource_job_status", {"job_id": started["job_id"]})
    assert status["pending"] is True
    client.fix.flush_upload()
    done = _call(client, "resource_job_status", {"job_id": started["job_id"]})
    assert done["state"] == "completed"
    assert done["items"][0]["server_id"].startswith("AssetId://")
    jobs = _call(client, "resource_job_status", {})
    assert jobs["total"] >= 1
    missing_code, _ = _error(client, "resource_job_status", {"job_id": "nope"})
    assert missing_code == "NOT_FOUND"


def test_resource_facade_builds_and_local_host_transfer(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("MINIWORLD_MCP_FILE_ROOTS", str(tmp_path))
    facades, covered = merged_tools.build_facades(
        tool_defs.TOOL_DEFS,
        tool_defs.BRIDGED_TOOL_DEFS,
        native_schema,
        tool_defs._UNSET,
        tool_defs.ScriptSourceType,
    )
    facade = next(item for item in facades if item.name == "resource")
    assert set(facade.resolved) == {
        "maps",
        "map_resources",
        "cloud_resources",
        "local",
        "map",
        "cloud",
        "upload",
        "status",
    }
    assert "resource_transfer_chunk" in covered
    assert "uploads" in facade.parameters["properties"]
    assert "file" in facade.parameters["properties"]

    host_file = tmp_path / "hero.png"
    data = b"\x89PNG\r\n\x1a\n" + b"Z" * (300 * 1024)
    host_file.write_bytes(data)

    events: list[tuple[str, dict[str, Any]]] = []

    class FakeRM:
        async def send_event(self, event_type, data=None, timeout=30.0, mutating=True):
            events.append((event_type, dict(data or {})))
            if event_type == "resource_transfer_chunk":
                if data["index"] == data["total"]:
                    return {
                        "success": True,
                        "result": {
                            "path": f"data/ugc/resource/assets/pic/temp/{data['transfer_id']}_hero.png",
                            "md5": "md5-host",
                            "complete": True,
                        },
                    }
                return {"success": True, "result": {"complete": False}}
            if event_type == "import_local_resource":
                return {"success": True, "result": {"job_id": "res-1", "state": "completed"}}
            raise AssertionError(f"unexpected event {event_type}")

    handler = merged_tools.make_handler(facade, FakeRM(), _finish)
    result = asyncio.run(handler(action="local", file=str(host_file), name="Hero"))
    assert result["success"] is True
    chunk_events = [item for item in events if item[0] == "resource_transfer_chunk"]
    assert len(chunk_events) == 2
    assert chunk_events[0][1]["index"] == 1
    assert chunk_events[0][1]["asset_kind"] == "image"
    assert chunk_events[0][1]["file_name"] == "hero.png"
    reassembled = b"".join(base64.b64decode(item[1]["data"]) for item in chunk_events)
    assert reassembled == data
    import_event = [item for item in events if item[0] == "import_local_resource"][0][1]
    assert import_event["name"] == "Hero"
    assert import_event["uploads"][0]["file_name"] == "hero.png"
    assert import_event["uploads"][0]["asset_kind"] == "image"
    assert import_event["uploads"][0]["md5"] == "md5-host"
    assert import_event["uploads"][0]["size"] == len(data)


def test_resource_local_rejects_bad_host_inputs(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("MINIWORLD_MCP_FILE_ROOTS", str(tmp_path))
    facades, _ = merged_tools.build_facades(
        tool_defs.TOOL_DEFS,
        tool_defs.BRIDGED_TOOL_DEFS,
        native_schema,
        tool_defs._UNSET,
        tool_defs.ScriptSourceType,
    )
    facade = next(item for item in facades if item.name == "resource")

    class FakeRM:
        async def send_event(self, event_type, data=None, timeout=30.0, mutating=True):
            raise AssertionError("no event expected for refused input")

    handler = merged_tools.make_handler(facade, FakeRM(), _finish)
    both = asyncio.run(handler(action="local", file="a.png", files=["b.png"]))
    assert both["error"]["code"] == "INVALID_PARAMS"
    none = asyncio.run(handler(action="local"))
    assert none["error"]["code"] == "INVALID_PARAMS"
    outside = asyncio.run(handler(action="local", file="/etc/passwd"))
    assert outside["error"]["code"] == "INVALID_PARAMS"
    missing = asyncio.run(handler(action="local", file=str(tmp_path / "nope.png")))
    assert missing["error"]["code"] == "NOT_FOUND"
    bad_files = asyncio.run(handler(action="local", files=[]))
    assert bad_files["error"]["code"] == "INVALID_PARAMS"
