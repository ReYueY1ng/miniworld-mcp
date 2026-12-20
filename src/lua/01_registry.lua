-- 01_registry.lua — MiniWorldMCP table + register/dispatch/OnRequest/OnEnable/OnDisable
-- Dependencies: 00_util (make_success, make_error)
-- Exports via M: MiniWorldMCP

local MiniWorldMCP = {}

local make_error = M.make_error
local DeepNullToNil = M.DeepNullToNil

MiniWorldMCP.tools = {}

function MiniWorldMCP.register(tool_name, handler)
    MiniWorldMCP.tools[tool_name] = handler
end

function MiniWorldMCP.dispatch(tool_name, args)
    local handler = MiniWorldMCP.tools[tool_name]
    if not handler then
        return make_error("unknown tool: " .. tostring(tool_name), "UNKNOWN_TOOL")
    end
    return handler(args)
end

-- Absolute deadline (epoch milliseconds) computed by the Python side.
-- Checked exactly once, before dispatch, so a request that sat in the socket
-- queue while the caller was giving up is never executed late.  A missing,
-- non-numeric or NaN deadline is treated as "no deadline": older clients and
-- malformed payloads keep working, and Python still owns the exact timer.
-- os.time() has second granularity, so this is a coarse backstop only.
local function deadline_expired(data)
    local raw = data and data.deadline_ms
    if raw == nil then return false end
    local deadline = tonumber(raw)
    if deadline == nil or deadline ~= deadline then return false end
    return (os.time() * 1000) > deadline
end

function MiniWorldMCP:OnRequest(data)
    if deadline_expired(data) then
        return {
            success = false,
            result = "TIMEOUT: request deadline expired before dispatch; handler was not started",
            error = {
                code = "TIMEOUT",
                message = "request deadline expired before dispatch",
                outcome = "not_started",
                retryable = false,
            },
        }
    end
    local tool_name = data.tool_name or data.mcp_type
    if not tool_name then
        return make_error("missing tool_name or mcp_type", "INVALID_PARAMS")
    end
    local args = data.tool_name and (data.args or {}) or (data.data or {})
    args = DeepNullToNil(args) or {}
    return self.dispatch(tool_name, args)
end

local function send_response(data, result)
    if type(result) ~= "table" then
        result = make_error("handler returned no result table", "INTERNAL_ERROR")
    end
    if type(data) == "table" then
        result['tag'] = data['tag']
    end
    local ok, ret = pcall(MWRCClient.sendRemoteEvent, MWRCClient, 'miniworld_mcp_response', result)
    if not ok then
        MWRCWebSocket:sendPrintWithTag('miniworld-mcp', 'Failed to encode json: ' .. ret)
        result['result'] = threadpool.env.dumptable(result['result'], false, true)
        MWRCClient:sendRemoteEvent('miniworld_mcp_response', result)
    end
end

function MiniWorldMCP:OnEnable()
    self.eventID = MWRCClient.eventMgr:addEvent('miniworld_mcp_request', function(data)
        local reqok, result = pcall(self.OnRequest, self, data)
        if not reqok then
            send_response(data, make_error(tostring(result), "INTERNAL_ERROR"))
            return
        end
        if type(result) == "table" and type(result.__deferred) == "function" then
            local replied = false
            local function reply(final_result)
                if replied then return end
                replied = true
                send_response(data, final_result)
            end
            local ok, err = pcall(result.__deferred, reply, type(data) == "table" and data.tag or nil)
            if not ok then
                reply(make_error(tostring(err), "INTERNAL_ERROR"))
            end
            return
        end
        send_response(data, result)
    end)
end

function MiniWorldMCP:OnDisable()
    MWRCClient.eventMgr:removeEvent('miniworld_mcp_request', self.eventID)
end

M.MiniWorldMCP = MiniWorldMCP
