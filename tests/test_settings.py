"""Config file and environment precedence for the plugin settings."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import merged_tools
import plugin
import settings


def _write(path: Path, data: Any) -> Path:
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_committed_config_file_is_valid() -> None:
    config_path = Path(settings.__file__).with_name("config.json")
    assert config_path.is_file()

    loaded = settings.load_settings(config_path.parent, env={})

    assert loaded.config_loaded is True
    assert loaded.host == "127.0.0.1"
    assert loaded.port == 11460
    assert loaded.token == ""
    assert loaded.allowed_hosts == ()
    assert loaded.allow_global_exec is False
    assert loaded.text == "auto"


def test_config_file_values_and_env_precedence(tmp_path: Path) -> None:
    config_path = _write(
        tmp_path / "config.json",
        {
            "host": "127.0.0.2",
            "port": 12000,
            "token": "file-token",
            "allowed_hosts": ["a.example"],
            "allow_global_exec": True,
            "text": "summary",
        },
    )
    loaded = settings.load_settings(tmp_path, env={})
    assert loaded.config_path == config_path
    assert loaded.host == "127.0.0.2"
    assert loaded.port == 12000
    assert loaded.token == "file-token"
    assert loaded.allowed_hosts == ("a.example",)
    assert loaded.allow_global_exec is True
    assert loaded.text == "summary"

    overridden = settings.load_settings(
        tmp_path,
        env={
            "MINIWORLD_MCP_HOST": "0.0.0.0",
            "MINIWORLD_MCP_PORT": "12001",
            "MINIWORLD_MCP_TOKEN": "env-token",
            "MINIWORLD_MCP_ALLOWED_HOSTS": "a.example, b.example",
            "MINIWORLD_MCP_ALLOW_GLOBAL_EXEC": "0",
            "MINIWORLD_MCP_TEXT": "json",
        },
    )
    assert overridden.host == "0.0.0.0"
    assert overridden.port == 12001
    assert overridden.token == "env-token"
    assert overridden.allowed_hosts == ("a.example", "b.example")
    assert overridden.allow_global_exec is False
    assert overridden.text == "json"


def test_legacy_environment_names_fill_in_when_new_names_are_absent(tmp_path: Path) -> None:
    _write(
        tmp_path / "config.json",
        {"host": "127.0.0.2", "port": 12000, "token": "file-token"},
    )

    loaded = settings.load_settings(
        tmp_path,
        env={
            "MWRC_MCP_HOST": "127.0.0.3",
            "MWRC_MCP_PORT": "12002",
            "MWRC_MCP_TOKEN": "legacy-token",
            "MWRC_MCP_TEXT": "summary",
            "MWRC_MCP_ALLOW_GLOBAL_EXEC": "1",
        },
    )

    assert loaded.host == "127.0.0.3"
    assert loaded.port == 12002
    assert loaded.token == "legacy-token"
    assert loaded.text == "summary"
    assert loaded.allow_global_exec is True


def test_new_environment_name_wins_over_legacy_and_config(tmp_path: Path) -> None:
    _write(tmp_path / "config.json", {"token": "file-token"})

    loaded = settings.load_settings(
        tmp_path,
        env={"MINIWORLD_MCP_TOKEN": "new-token", "MWRC_MCP_TOKEN": "legacy-token"},
    )

    assert loaded.token == "new-token"


def test_invalid_config_and_environment_are_reported(tmp_path: Path) -> None:
    with pytest.raises(settings.SettingsError, match="port must be between"):
        _write(tmp_path / "bad-port.json", {"port": 70000})
        settings.load_settings(tmp_path, env={"MINIWORLD_MCP_CONFIG": "bad-port.json"})

    with pytest.raises(settings.SettingsError, match="unknown key"):
        _write(tmp_path / "unknown.json", {"mystery": 1})
        settings.load_settings(tmp_path, env={"MINIWORLD_MCP_CONFIG": "unknown.json"})

    with pytest.raises(settings.SettingsError, match="text must be one of"):
        _write(tmp_path / "bad-text.json", {"text": "fancy"})
        settings.load_settings(tmp_path, env={"MINIWORLD_MCP_CONFIG": "bad-text.json"})

    with pytest.raises(settings.SettingsError, match="MINIWORLD_MCP_PORT"):
        settings.load_settings(tmp_path, env={"MINIWORLD_MCP_PORT": "oops"})


def test_plugin_reads_config_file_and_env_override(tmp_path: Path, monkeypatch: Any) -> None:
    config_path = _write(
        tmp_path / "plugin-config.json",
        {"token": "file-secret", "allow_global_exec": True, "text": "summary"},
    )
    monkeypatch.setenv("MINIWORLD_MCP_CONFIG", str(config_path))
    monkeypatch.delenv("MWRC_MCP_TOKEN", raising=False)
    monkeypatch.delenv("MINIWORLD_MCP_TOKEN", raising=False)
    monkeypatch.delenv("MWRC_MCP_ALLOW_GLOBAL_EXEC", raising=False)
    monkeypatch.delenv("MINIWORLD_MCP_ALLOW_GLOBAL_EXEC", raising=False)

    instance = plugin.MiniWorldMCPPlugin()

    assert instance._token == "file-secret"
    assert merged_tools.global_exec_enabled() is True
    assert plugin._load_sibling("settings").text_mode() == "summary"


def test_file_roots_size_and_audit_settings_validate_and_override(tmp_path: Path) -> None:
    defaults = settings.load_settings(tmp_path, env={})
    assert defaults.file_roots == (str(Path.home()),)
    assert defaults.file_max_bytes == 4 * 1024 * 1024
    assert defaults.audit_file == "logs/audit.jsonl"
    assert defaults.audit_console is False

    _write(
        tmp_path / "config.json",
        {
            "file_roots": [str(tmp_path / "work"), str(tmp_path / "alt")],
            "file_max_bytes": 2048,
            "audit_file": "audit/calls.jsonl",
            "audit_console": True,
        },
    )
    configured = settings.load_settings(tmp_path, env={})
    assert configured.file_roots == (str(tmp_path / "work"), str(tmp_path / "alt"))
    assert configured.file_max_bytes == 2048
    assert configured.audit_file == "audit/calls.jsonl"
    assert configured.audit_console is True

    overridden = settings.load_settings(
        tmp_path,
        env={
            "MINIWORLD_MCP_FILE_ROOTS": f"{tmp_path / 'one'},{tmp_path / 'two'}",
            "MINIWORLD_MCP_FILE_MAX_BYTES": "4096",
            "MINIWORLD_MCP_AUDIT_FILE": "",
            "MINIWORLD_MCP_AUDIT_CONSOLE": "0",
        },
    )
    assert overridden.file_roots == (str(tmp_path / "one"), str(tmp_path / "two"))
    assert overridden.file_max_bytes == 4096
    assert overridden.audit_file == ""
    assert overridden.audit_console is False

    with pytest.raises(settings.SettingsError, match="file_roots"):
        _write(tmp_path / "bad-roots.json", {"file_roots": [1]})
        settings.load_settings(tmp_path, env={"MINIWORLD_MCP_CONFIG": "bad-roots.json"})
    with pytest.raises(settings.SettingsError, match="file_max_bytes"):
        _write(tmp_path / "bad-size.json", {"file_max_bytes": 0})
        settings.load_settings(tmp_path, env={"MINIWORLD_MCP_CONFIG": "bad-size.json"})
    with pytest.raises(settings.SettingsError, match="MINIWORLD_MCP_FILE_MAX_BYTES"):
        settings.load_settings(tmp_path, env={"MINIWORLD_MCP_FILE_MAX_BYTES": "nope"})

    resolved = settings.audit_file_path(tmp_path, env={})
    assert resolved == tmp_path / "audit/calls.jsonl"
    assert settings.audit_file_path(tmp_path, env={"MINIWORLD_MCP_AUDIT_FILE": ""}) is None
