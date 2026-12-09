"""Telegram 入站超大视频（>20MB getFile 上限）不丢消息、用占位文本转入链路。"""

from types import SimpleNamespace

import pytest
from telegram.error import BadRequest

from adapters.telegram.incoming import TelegramIncomingMixin


class FakeVideo:
    def __init__(self, file_id="vid1", file_size=25 * 1024 * 1024, mime_type="video/mp4"):
        self.file_id = file_id
        self.file_size = file_size
        self.mime_type = mime_type

    async def get_file(self):
        raise BadRequest("File is too big")


class ProbeIncoming(TelegramIncomingMixin):
    def __init__(self, video):
        self.video = video
        self.dispatched = []
        self.saved = []
        self.merged = []
        self.bot_username = "testbot"
        self.workspace_root = "/tmp/ws"
        self._media_group_buffers = {}
        self._media_group_timers = {}

    async def _should_process_message(self, update):
        return True

    async def _extract_reply_info(self, message):
        return ""

    async def _context_from_update_with_group(self, update, text):
        return {"text": text, "chat_type": update.effective_chat.type}

    def _decorate_native_references(self, update, text):
        return text, [], []

    async def _dispatch_normalized_message(self, chat_id, text, context):
        self.dispatched.append((chat_id, text, context))

    def _media_target_dir(self, update, media_type):
        return "/tmp/ws/media"

    def _strip_trigger_mention_if_group(self, update, text):
        return text


def make_update(video, caption=None):
    message = SimpleNamespace(
        video=video,
        video_note=None,
        caption=caption,
        media_group_id=None,
        message_id=1,
    )
    return SimpleNamespace(
        effective_chat=SimpleNamespace(id=123, type="private"),
        message=message,
    )


@pytest.mark.anyio
async def test_oversize_video_dispatches_placeholder_not_exception():
    probe = ProbeIncoming(FakeVideo())
    update = make_update(FakeVideo(), caption="看这个")

    await probe._handle_video(update, None)

    assert len(probe.dispatched) == 1
    chat_id, text, _ = probe.dispatched[0]
    assert chat_id == "123"
    assert "文件过大" in text
    assert "25MB" in text
    assert "看这个" in text


@pytest.mark.anyio
async def test_small_video_get_file_other_error_still_raises():
    class BoomVideo(FakeVideo):
        async def get_file(self):
            raise BadRequest("Bad Request: something else")

    probe = ProbeIncoming(BoomVideo())
    with pytest.raises(BadRequest):
        await probe._handle_video(make_update(BoomVideo()), None)


@pytest.mark.anyio
async def test_oversize_video_no_size_metadata():
    class NoSizeVideo(FakeVideo):
        def __init__(self):
            super().__init__(file_size=None)

    probe = ProbeIncoming(NoSizeVideo())
    await probe._handle_video(make_update(NoSizeVideo()), None)
    assert "20MB" in probe.dispatched[0][1]
