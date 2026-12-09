"""本地 Bot API Server（--local）的配置解析、URL 构建与进程管理。"""

import socket

import pytest

from adapters.telegram import local_bot_api as mod
from adapters.telegram.local_bot_api import (
    DEFAULT_LOCAL_API_PORT,
    LocalBotApiConfig,
    LocalBotApiServer,
    build_bot_api_urls,
    parse_local_bot_api_config,
)


# ---------------------------------------------------------------------------
# 配置解析
# ---------------------------------------------------------------------------

def test_disabled_when_no_credentials():
    cfg = parse_local_bot_api_config({"bot_token": "x"})
    assert cfg.enabled is False


def test_enabled_implicitly_when_id_and_hash_present():
    cfg = parse_local_bot_api_config({"api_id": "123", "api_hash": "abc"})
    assert cfg.enabled is True
    assert cfg.api_id == "123"
    assert cfg.api_hash == "abc"
    assert cfg.port == DEFAULT_LOCAL_API_PORT


def test_enabled_explicit_block_with_port():
    cfg = parse_local_bot_api_config(
        {
            "bot_token": "x",
            "local_bot_api": {
                "enabled": True,
                "api_id": "9",
                "api_hash": "h",
                "port": 9000,
            },
        }
    )
    assert cfg.enabled is True
    assert cfg.port == 9000


def test_enabled_requires_both_credentials():
    # 只填 api_id 不填 api_hash -> 不启用
    cfg = parse_local_bot_api_config({"api_id": "123"})
    assert cfg.enabled is False


def test_explicit_disable_overrides_credentials():
    cfg = parse_local_bot_api_config(
        {"api_id": "1", "api_hash": "2", "local_bot_api": {"enabled": False}}
    )
    assert cfg.enabled is False


def test_auto_start_and_dir_fields():
    cfg = parse_local_bot_api_config(
        {
            "api_id": "1",
            "api_hash": "2",
            "local_bot_api_auto_start": False,
            "local_bot_api_dir": "/tmp/botapi",
        }
    )
    assert cfg.auto_start is False
    assert cfg.data_dir == "/tmp/botapi"


def test_invalid_port_falls_back_to_default():
    cfg = parse_local_bot_api_config({"api_id": "1", "api_hash": "2", "port": "not-a-port"})
    assert cfg.port == DEFAULT_LOCAL_API_PORT


# ---------------------------------------------------------------------------
# URL 构建
# ---------------------------------------------------------------------------

def test_build_urls_default_root():
    cfg = LocalBotApiConfig(enabled=True, api_id="1", api_hash="2", port=8081)
    base_url, base_file_url = build_bot_api_urls(cfg)
    assert base_url == "http://127.0.0.1:8081/bot"
    assert base_file_url == "http://127.0.0.1:8081/file/bot"


def test_build_urls_custom_root():
    cfg = LocalBotApiConfig(enabled=True, api_id="1", api_hash="2", port=9090, api_root="http://10.0.0.5")
    base_url, base_file_url = build_bot_api_urls(cfg)
    assert base_url == "http://10.0.0.5:9090/bot"
    assert base_file_url == "http://10.0.0.5:9090/file/bot"


# ---------------------------------------------------------------------------
# 进程管理
# ---------------------------------------------------------------------------

def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_ensure_running_false_when_disabled():
    server = LocalBotApiServer(LocalBotApiConfig(enabled=False))
    assert server.ensure_running() is False


def test_ensure_running_false_when_binary_missing(monkeypatch):
    monkeypatch.setattr(mod, "_port_in_use", lambda port, host="127.0.0.1": False)
    cfg = LocalBotApiConfig(enabled=True, api_id="1", api_hash="2", port=_free_port(), binary="")
    server = LocalBotApiServer(cfg)
    assert server.ensure_running() is False


def test_reuse_existing_server_without_spawn(monkeypatch):
    """端口已被占用时应复用，不拉起新进程，且 stop 不误杀。"""
    monkeypatch.setattr(mod, "_port_in_use", lambda port, host="127.0.0.1": True)

    def _boom():  # 不应被调用
        raise AssertionError("reuse 分支不应拉起进程")

    cfg = LocalBotApiConfig(enabled=True, api_id="1", api_hash="2", port=8081, binary="/bin/x")
    server = LocalBotApiServer(cfg)
    monkeypatch.setattr(server, "_spawn", _boom)

    assert server.ensure_running() is True
    assert server._owns_process is False
    server.stop()  # 无自建进程，应是 no-op
    assert server.is_running is False


def test_ensure_running_false_when_auto_start_disabled(monkeypatch):
    monkeypatch.setattr(mod, "_port_in_use", lambda port, host="127.0.0.1": False)
    cfg = LocalBotApiConfig(
        enabled=True, api_id="1", api_hash="2", port=_free_port(), binary="/bin/x", auto_start=False
    )
    server = LocalBotApiServer(cfg)
    assert server.ensure_running() is False


def test_spawn_failure_returns_false(monkeypatch):
    monkeypatch.setattr(mod, "_port_in_use", lambda port, host="127.0.0.1": False)

    def _raise(*a, **k):
        raise OSError("no such file")

    monkeypatch.setattr(mod.subprocess, "Popen", _raise)
    cfg = LocalBotApiConfig(enabled=True, api_id="1", api_hash="2", port=_free_port(), binary="/bin/x")
    server = LocalBotApiServer(cfg)
    assert server._spawn() is False
    assert server._owns_process is False


def test_build_command_includes_local_and_dir():
    cfg = LocalBotApiConfig(
        enabled=True, api_id="42", api_hash="hh", port=8081, binary="/bin/telegram-bot-api", data_dir="/data"
    )
    cmd = LocalBotApiServer(cfg)._build_command()
    assert cmd[0] == "/bin/telegram-bot-api"
    assert "--local" in cmd
    assert "--api-id=42" in cmd
    assert "--api-hash=hh" in cmd
    assert "--dir" in cmd and "/data" in cmd
