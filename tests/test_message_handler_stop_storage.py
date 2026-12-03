import asyncio

import pytest

from adapters.delivery import DeliveryContext
from core.message_handler import MessageHandlerMixin
from core.conversation_identity import build_identity_from_parts
from core.controller import NoraController
from core.polling import PollingMixin


class _DummyAdapter:
    platform_name = "telegram"

    async def send_message(self, chat_id, text, **kwargs):
        return ["msg-1"]


class _DummyHistory:
    def __init__(self):
        self.calls = []

    def add_message(self, **kwargs):
        self.calls.append(kwargs)


class _DummyController(MessageHandlerMixin):
    def __init__(self):
        self.adapter = _DummyAdapter()
        self.message_history = _DummyHistory()
        self.generation_tasks = {}
        self.sessions = {}
        self.task_queues = {}
        self.worker_status = {}
        self._followup_timers = {}
        self._followup_delay_override = {}
        self._followup_suspended_until_idle = {}
        self.front_brain_tasks = {}
        self.conversation_identities = {}
        identity = build_identity_from_parts(
            platform="telegram",
            chat_id="chat-1",
            user_id="user-1",
            chat_type="private",
        )
        self.conversation_identities[identity.runtime_key] = identity

    def _identity_for_runtime_key(self, key):
        return self.conversation_identities[key]

    _scope_key_for_identity = NoraController._scope_key_for_identity
    _scope_key_for_runtime_key = NoraController._scope_key_for_runtime_key
    _get_scope_queue_for_runtime = NoraController._get_scope_queue_for_runtime
    _runtime_keys_for_scope = NoraController._runtime_keys_for_scope
    get_busy_backend_runtime = NoraController.get_busy_backend_runtime
    _has_pending_task = NoraController._has_pending_task
    _has_pending_front_task = NoraController._has_pending_front_task
    get_active_runtime_keys = NoraController.get_active_runtime_keys

    def _platform_chat_id(self, key):
        return self._identity_for_runtime_key(key).platform_chat_id

    async def _send_platform_message(self, key, text, **kwargs):
        return await self.adapter.send_message(self._platform_chat_id(key), text, **kwargs)

    def _cancel_followup_timer(self, chat_id):
        self._followup_delay_override.pop(chat_id, None)


def test_cmd_stop_private_writes_storage_id_not_platform_chat_id():
    controller = _DummyController()

    asyncio.run(controller._cmd_stop("telegram:chat-1", chat_type="private", user_id="user-1"))

    assert controller.message_history.calls
    call = controller.message_history.calls[0]
    assert call["platform"] == "telegram"
    assert call["chat_id"] == "user-1"


class _PollingStopController(PollingMixin, MessageHandlerMixin):
    def __init__(self):
        self.adapter = _DummyAdapter()
        self.message_history = _DummyHistory()
        self.generation_tasks = {}
        self.sessions = {}
        self.task_queues = {}
        self.worker_status = {}
        self._followup_timers = {}
        self._followup_delay_override = {}
        self._followup_suspended_until_idle = {}
        self.front_brain_tasks = {}
        self.conversation_identities = {}
        self.sent_kwargs = []
        self.review_called = False
        self.pending_processed = False
        self.cancelled_images = []
        self.cancelled_voices = []

        qq_identity = build_identity_from_parts(
            platform="qqbot",
            chat_id="qq-user-1",
            user_id="qq-user-1",
            chat_type="private",
        )
        tg_identity = build_identity_from_parts(
            platform="telegram",
            chat_id="tg-chat-1",
            user_id="tg-user-1",
            chat_type="private",
        )
        self.conversation_identities[qq_identity.runtime_key] = qq_identity
        self.conversation_identities[tg_identity.runtime_key] = tg_identity

    def _identity(self, context):
        platform = context.get("platform", "qqbot")
        chat_id = context.get("chat_id", "qq-user-1")
        return self.conversation_identities[f"{platform}:{chat_id}"]

    def _identity_for_runtime_key(self, key):
        return self.conversation_identities[key]

    _scope_key_for_identity = NoraController._scope_key_for_identity
    _scope_key_for_runtime_key = NoraController._scope_key_for_runtime_key
    _get_scope_queue_for_runtime = NoraController._get_scope_queue_for_runtime
    _runtime_keys_for_scope = NoraController._runtime_keys_for_scope
    get_busy_backend_runtime = NoraController.get_busy_backend_runtime
    _has_pending_task = NoraController._has_pending_task
    _has_pending_front_task = NoraController._has_pending_front_task
    get_active_runtime_keys = NoraController.get_active_runtime_keys
    _was_interrupted = NoraController._was_interrupted

    def _platform_chat_id(self, key):
        return self._identity_for_runtime_key(key).platform_chat_id

    async def _send_platform_message(self, key, text, **kwargs):
        self.sent_kwargs.append((key, text, kwargs))
        return await self.adapter.send_message(self._platform_chat_id(key), text, **kwargs)

    async def _send_debug(self, chat_id, message):
        return None

    def _cancel_followup_timer(self, chat_id):
        self._followup_delay_override.pop(chat_id, None)

    def cancel_appearance_image_task(self, key):
        self.cancelled_images.append(key)
        return False

    def cancel_voice_task(self, key):
        self.cancelled_voices.append(key)
        return False

    async def _process_pending_messages(self, chat_id):
        self.pending_processed = True

    async def _front_brain_review(self, context, backend_result, new_user_texts):
        self.review_called = True
        return {"action": "continue", "user_reply": "next", "task_instruction": "more"}


@pytest.mark.anyio
async def test_cmd_stop_stops_polling_back_brain_without_entering_review():
    controller = _PollingStopController()
    started = asyncio.Event()

    async def fake_generate_response(context):
        identity = controller._identity(context)
        controller.sessions.setdefault(identity.runtime_key, {"history": []})[
            "_polling_backend_history"
        ] = [{"role": "assistant", "content": "partial work"}]
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            # 模拟 core/back_brain.py::_generate_response 捕获 CancelledError 后正常返回
            return

    controller._generate_response = fake_generate_response
    task = asyncio.create_task(
        controller._run_polling_loop({
            "platform": "qqbot",
            "chat_id": "qq-user-1",
            "user_id": "qq-user-1",
            "chat_type": "private",
            "text": "run long task",
        })
    )
    controller.generation_tasks["qqbot:qq-user-1"] = task
    await started.wait()

    delivery_ctx = DeliveryContext("qqbot", "qq-user-1", "private", ("msg-stop",))
    await controller._cmd_stop(
        "qqbot:qq-user-1",
        chat_type="private",
        user_id="qq-user-1",
        delivery_context=delivery_ctx,
    )

    assert task.done()
    assert not controller.review_called
    assert not controller.pending_processed
    assert "qqbot:qq-user-1" not in controller.generation_tasks
    assert controller.sent_kwargs[0][2]["delivery_context"] == delivery_ctx


@pytest.mark.anyio
async def test_cmd_stop_from_qqbot_stops_cross_platform_busy_backend():
    controller = _PollingStopController()
    started = asyncio.Event()

    async def fake_generate_response(context):
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            return

    controller._generate_response = fake_generate_response
    task = asyncio.create_task(
        controller._run_polling_loop({
            "platform": "telegram",
            "chat_id": "tg-chat-1",
            "user_id": "tg-user-1",
            "chat_type": "private",
            "text": "run long task",
        })
    )
    controller.generation_tasks["telegram:tg-chat-1"] = task
    await started.wait()

    await controller._cmd_stop("qqbot:qq-user-1", chat_type="private", user_id="qq-user-1")

    assert task.done()
    assert not controller.review_called
    assert not controller.pending_processed
    assert "telegram:tg-chat-1" not in controller.generation_tasks
    assert "telegram:tg-chat-1" in controller.cancelled_images
    assert "telegram:tg-chat-1" in controller.cancelled_voices
