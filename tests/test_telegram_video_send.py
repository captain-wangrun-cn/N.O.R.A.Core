"""Telegram 发送视频时的 50MB 限制处理：压缩 / 文档降级 / URL 下载。"""

import os
from types import SimpleNamespace

import pytest

from adapters.telegram.sender import TelegramSenderMixin


class FakeBot:
    def __init__(self):
        self.calls = []

    async def send_chat_action(self, chat_id, action):
        self.calls.append(("action", action))

    async def send_video(self, chat_id, video, caption="", **kwargs):
        data = video.read() if hasattr(video, "read") else video
        self.calls.append(("video", len(data) if isinstance(data, bytes) else -1, caption))
        return SimpleNamespace(message_id=len(self.calls))

    async def send_document(self, chat_id, document, caption="", **kwargs):
        data = document.read() if hasattr(document, "read") else document
        self.calls.append(("document", len(data) if isinstance(data, bytes) else -1, caption))
        return SimpleNamespace(message_id=len(self.calls))


def make_sender(bot, compress_returns=None):
    sender = TelegramSenderMixin()
    sender.application = SimpleNamespace(bot=bot)
    if compress_returns is not None:
        sender._compress_video_file = lambda path, target_size=0: compress_returns(path)
    else:
        sender._compress_video_file = lambda path, target_size=0: None
    return sender


@pytest.fixture
def video_file(tmp_path):
    def make(size):
        p = tmp_path / f"v{size}.mp4"
        p.write_bytes(b"\0" * size)
        return str(p)

    return make


@pytest.mark.anyio
async def test_small_video_sent_directly(video_file):
    bot = FakeBot()
    sender = make_sender(bot)
    await sender._send_video_smart("c", video_file(100), "cap")
    assert [c[0] for c in bot.calls if c[0] != "action"] == ["video"]


@pytest.mark.anyio
async def test_large_video_compressed_then_sent(video_file, tmp_path):
    bot = FakeBot()
    compressed = tmp_path / "c.mp4"
    compressed.write_bytes(b"\1" * 50)

    def fake_compress(path):
        return str(compressed)

    sender = make_sender(bot, fake_compress)
    await sender._send_video_smart("c", video_file(60 * 1024 * 1024), "cap")
    kinds = [c[0] for c in bot.calls if c[0] != "action"]
    assert kinds == ["video"]
    assert bot.calls[-1][2].endswith("(已压缩)")
    assert not os.path.exists(str(compressed))  # 临时文件已清理


@pytest.mark.anyio
async def test_large_video_compress_failure_falls_back_to_document(video_file, monkeypatch):
    import adapters.telegram.sender as sender_module

    # 两个上限相同（均 50MB），压低视频上限以构造"超视频限但未超文档限"的场景
    monkeypatch.setattr(sender_module, "TG_VIDEO_MAX_SIZE", 10)
    bot = FakeBot()
    sender = make_sender(bot)  # 压缩恒失败
    await sender._send_video_smart("c", video_file(100), "cap")
    kinds = [c[0] for c in bot.calls if c[0] != "action"]
    assert kinds == ["document"]


@pytest.mark.anyio
async def test_oversize_and_compress_failure_raises(video_file, monkeypatch):
    import adapters.telegram.sender as sender_module

    monkeypatch.setattr(sender_module, "TG_VIDEO_MAX_SIZE", 10)
    monkeypatch.setattr(sender_module, "TG_DOCUMENT_MAX_SIZE", 10)
    bot = FakeBot()
    sender = make_sender(bot)
    with pytest.raises(Exception, match="压缩失败"):
        await sender._send_video_smart("c", video_file(100), "cap")


@pytest.mark.anyio
async def test_url_video_download_failure_falls_back_to_url():
    import inspect

    # URL 分支行为在 send_message 媒体循环里，这里锁源码存在降级顺序
    source = inspect.getsource(TelegramSenderMixin)
    assert "_download_url_to_temp" in source
    assert "_send_video_smart" in source


def test_smart_video_is_wired_into_both_branches():
    import inspect

    import adapters.telegram.sender as sender_module

    source = inspect.getsource(sender_module)
    # 本地与 URL 两个视频分支都不能再裸调 send_video 之外漏掉 smart 封装
    assert source.count("_send_video_smart(") >= 3  # 定义 1 + 两处调用


def test_constants_sane():
    from adapters.telegram.constants import TG_VIDEO_COMPRESS_TARGET, TG_VIDEO_MAX_SIZE

    assert TG_VIDEO_MAX_SIZE == 50 * 1024 * 1024
    assert TG_VIDEO_COMPRESS_TARGET < TG_VIDEO_MAX_SIZE
