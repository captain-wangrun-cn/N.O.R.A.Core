"""自建 Telegram Bot API Server（--local）的配置与进程管理。

官方云端 Bot API 对 ``getFile`` 下载（收）和 ``sendVideo``/``sendDocument`` 上传（发）
都有硬性大小限制，且不可调。自建 ``telegram-bot-api --local`` 可把两者都放宽到约 2000MB。

用户只需在 ``adapters/telegram/config.json`` 里填 ``api_id`` / ``api_hash``（my.telegram.org
申请），adapter 会自动拉起/复用本地服务进程；不填则完全维持云端行为，不影响既有部署。
"""

from __future__ import annotations

import logging
import os
import shutil
import socket
import subprocess
from dataclasses import dataclass
from typing import Any, Mapping, Optional

logger = logging.getLogger(__name__)

DEFAULT_LOCAL_API_PORT = 8081
DEFAULT_BINARY_NAMES = ("telegram-bot-api",)
DEFAULT_STARTUP_TIMEOUT = 30.0
DEFAULT_API_ROOT = "http://127.0.0.1"


@dataclass
class LocalBotApiConfig:
    """本地 Bot API Server 的解析结果。"""

    enabled: bool = False
    api_id: str = ""
    api_hash: str = ""
    port: int = DEFAULT_LOCAL_API_PORT
    binary: str = ""
    data_dir: str = ""
    auto_start: bool = True
    api_root: str = DEFAULT_API_ROOT


def _as_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value or "").strip().lower()
    if not text:
        return default
    return text in {"1", "true", "yes", "on", "enabled"}


def _resolve_binary(explicit: str) -> str:
    """返回 telegram-bot-api 可执行文件路径；找不到返回空串。"""
    explicit = str(explicit or "").strip()
    if explicit:
        if os.path.isfile(explicit):
            return explicit
        resolved = shutil.which(explicit)
        return resolved or ""
    for name in DEFAULT_BINARY_NAMES:
        resolved = shutil.which(name)
        if resolved:
            return resolved
    return ""


def parse_local_bot_api_config(adapter_config: Mapping[str, Any]) -> LocalBotApiConfig:
    """从 adapter config 解析本地 Bot API 配置。

    支持两种写法：
    1. 嵌套块 ``{"local_bot_api": {"enabled": true, "api_id": ..., "api_hash": ...}}``
    2. 顶层扁平字段 ``{"api_id": ..., "api_hash": ...}``（便于用户随手填）
    """
    block = adapter_config.get("local_bot_api")
    block: Mapping[str, Any] = block if isinstance(block, Mapping) else {}
    source: dict[str, Any] = {}
    source.update(adapter_config)
    source.update(block)

    api_id = str(source.get("api_id") or "").strip()
    api_hash = str(source.get("api_hash") or "").strip()
    port_raw = source.get("local_bot_api_port", source.get("port", DEFAULT_LOCAL_API_PORT))
    try:
        port = int(port_raw)
    except (TypeError, ValueError):
        port = DEFAULT_LOCAL_API_PORT

    binary = _resolve_binary(str(source.get("local_bot_api_binary") or source.get("binary") or ""))

    enabled_raw = source.get("local_bot_api_enabled", source.get("enabled"))
    # 未显式给出 enabled 时，填了 id+hash 即视为启用
    if enabled_raw is None:
        enabled = bool(api_id and api_hash)
    else:
        enabled = _as_bool(enabled_raw)

    auto_start = _as_bool(source.get("local_bot_api_auto_start", source.get("auto_start")), default=True)
    data_dir = str(
        source.get("local_bot_api_dir")
        or source.get("data_dir")
        or source.get("dir")
        or ""
    ).strip()
    api_root = str(source.get("local_bot_api_root") or source.get("api_root") or DEFAULT_API_ROOT).strip().rstrip("/")

    return LocalBotApiConfig(
        enabled=enabled and bool(api_id and api_hash),
        api_id=api_id,
        api_hash=api_hash,
        port=port,
        binary=binary,
        data_dir=data_dir,
        auto_start=auto_start,
        api_root=api_root,
    )


def build_bot_api_urls(cfg: LocalBotApiConfig) -> tuple[str, str]:
    """返回 (base_url, base_file_url)，末尾都不带 token（PTB 会自己拼）。

    注意：PTB 的 ``Bot(base_url=...)`` 会在其后直接拼接 token，
    所以这里给出的形如 ``http://127.0.0.1:8081/bot``。
    """
    root = cfg.api_root or DEFAULT_API_ROOT
    base_url = f"{root}:{cfg.port}/bot"
    base_file_url = f"{root}:{cfg.port}/file/bot"
    return base_url, base_file_url


def _port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


class LocalBotApiServer:
    """管理 telegram-bot-api --local 子进程。

    - 端口已被占用（例如另一个实例已经起好服务）时直接复用，不重复拉起；
    - 只有自己拉起的进程才会在 ``stop()`` 时被终止，复用别人的进程绝不误杀。
    """

    def __init__(self, cfg: LocalBotApiConfig, *, startup_timeout: float = DEFAULT_STARTUP_TIMEOUT):
        self.cfg = cfg
        self.startup_timeout = startup_timeout
        self._proc: Optional[subprocess.Popen] = None
        self._owns_process = False

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _build_command(self) -> list[str]:
        cmd = [
            self.cfg.binary,
            "--local",
            f"--api-id={self.cfg.api_id}",
            f"--api-hash={self.cfg.api_hash}",
            "--http-port",
            str(self.cfg.port),
        ]
        if self.cfg.data_dir:
            cmd.extend(["--dir", self.cfg.data_dir])
        return cmd

    def ensure_running(self) -> bool:
        """确保本地服务可用。返回 True 表示可切到本地模式。

        失败（binary 缺失、拉起失败、未就绪）时返回 False，调用方应回退云端模式。
        """
        if not self.cfg.enabled:
            return False
        if _port_in_use(self.cfg.port):
            logger.info(
                "[telegram] 本地 Bot API 端口 %s 已有服务，复用现有进程",
                self.cfg.port,
            )
            self._owns_process = False
            return True
        if not self.cfg.auto_start:
            logger.warning("[telegram] 本地 Bot API 未运行且 auto_start=false，回退云端 Bot API")
            return False
        if not self.cfg.binary:
            logger.warning(
                "[telegram] 未找到 telegram-bot-api 可执行文件，回退云端 Bot API（可在 config.json 用 "
                "local_bot_api_binary 指定路径）"
            )
            return False
        return self._spawn()

    def _spawn(self) -> bool:
        cmd = self._build_command()
        logger.info("[telegram] 启动本地 Bot API Server（端口 %s）", self.cfg.port)
        try:
            self._proc = subprocess.Popen(  # noqa: S603 - 参数已拆列表，非 shell 执行
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.STDOUT,
                close_fds=True,
            )
            self._owns_process = True
        except OSError as exc:
            logger.error("[telegram] 本地 Bot API Server 启动失败: %s，回退云端 Bot API", exc)
            self._proc = None
            self._owns_process = False
            return False

        import time

        deadline = time.monotonic() + self.startup_timeout
        while time.monotonic() < deadline:
            if self._proc.poll() is not None:
                logger.error(
                    "[telegram] 本地 Bot API Server 退出（code=%s），回退云端 Bot API",
                    self._proc.returncode,
                )
                self._proc = None
                self._owns_process = False
                return False
            if _port_in_use(self.cfg.port):
                logger.info("[telegram] 本地 Bot API Server 就绪（端口 %s）", self.cfg.port)
                return True
            time.sleep(0.3)

        logger.error("[telegram] 本地 Bot API Server 启动超时（%.0fs），回退云端 Bot API", self.startup_timeout)
        self.stop()
        return False

    def stop(self) -> None:
        """终止自己拉起的进程；复用别人的进程不做处理。"""
        if not self._owns_process or self._proc is None:
            return
        proc = self._proc
        self._proc = None
        self._owns_process = False
        if proc.poll() is not None:
            return
        logger.info("[telegram] 停止本地 Bot API Server")
        try:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        except OSError as exc:
            logger.debug("[telegram] 停止本地 Bot API Server 出错: %s", exc)
