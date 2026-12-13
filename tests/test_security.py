"""Security and shutdown guards for the MCP endpoint and request manager."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import plugin as plugin_mod
import request_manager


def test_token_configures_bearer_verification(monkeypatch: Any) -> None:
    monkeypatch.setenv("MWRC_MCP_TOKEN", "local-secret")
    instance = plugin_mod.MiniWorldMCPPlugin()

    assert instance._mcp.auth is not None
    accepted = asyncio.run(instance._mcp.auth.verify_token("local-secret"))
    rejected = asyncio.run(instance._mcp.auth.verify_token("wrong"))
    assert accepted is not None
    assert rejected is None


def test_non_loopback_bind_without_token_is_refused(monkeypatch: Any) -> None:
    monkeypatch.setenv("MWRC_MCP_HOST", "0.0.0.0")
    monkeypatch.delenv("MWRC_MCP_TOKEN", raising=False)
    instance = plugin_mod.MiniWorldMCPPlugin()

    instance.on_enable()

    assert instance.server_running is False
    assert instance._thread is None
    assert instance.bind_error is not None
    assert "MWRC_MCP_TOKEN" in instance.bind_error


def test_loopback_host_is_recognised(monkeypatch: Any) -> None:
    for host in ("127.0.0.1", "localhost", "::1", "127.0.0.2"):
        assert plugin_mod._is_loopback_host(host) is True
    assert plugin_mod._is_loopback_host("0.0.0.0") is False


def test_send_after_shutdown_returns_without_waiting(app_context: Any) -> None:
    app_context.active_client = object()
    manager = request_manager.RequestManager()
    manager.init()
    manager.shutdown()

    started = time.monotonic()
    result = asyncio.run(manager.send_event("ping", {}, timeout=30))
    elapsed = time.monotonic() - started

    assert result["error"]["code"] == "CLIENT_DISCONNECTED"
    assert result["error"]["outcome"] == "not_started"
    assert elapsed < 1.0
