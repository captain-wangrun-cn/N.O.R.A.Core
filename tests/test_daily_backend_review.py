"""每日总结→后脑待办审查 与 主动消息上下文注入的链路测试。"""

import asyncio
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from core.conversation_identity import build_identity_from_parts
from core.scheduler import ProactiveScheduler
from core.scheduler_mixin import SchedulerMixin


class ReviewProbe(SchedulerMixin):
    def __init__(self, llm_output: str, tmp_dir=None):
        self.identity = build_identity_from_parts(
            platform="telegram", chat_id="6112866979", user_id="owner", chat_type="private"
        )
        self.scheduler = SimpleNamespace(default_chat_id=self.identity.runtime_key)
        self.sessions = {}
        self.generation_tasks = {}
        self.fast_llm = object()
        self.llm_output = llm_output
        self.polled = []
        self.enqueued = []
        self.worker_status = {}

    def _identity_for_runtime_key(self, key):
        return self.identity

    def get_busy_backend_runtime(self, memory_scope_id):
        return None

    def _get_scope_queue_for_runtime(self, runtime_key, create=False):
        return SimpleNamespace(
            size=lambda: len(self.enqueued),
            enqueue=self._enqueue,
        )

    async def _enqueue(self, item):
        self.enqueued.append(item)

    async def _run_polling_loop(self, context):
        self.polled.append(context)

    def _chat_stream_wrapper(self, llm, chat_id, *, system_prompt, user_prompt, history=None, tools=None):
        output = self.llm_output

        async def gen():
            yield {"type": "text", "content": output}

        return gen()


@pytest.fixture
def summary_dir(tmp_path, monkeypatch):
    import core.scheduler_mixin as scheduler_module

    monkeypatch.setattr(
        scheduler_module,
        "get_workspace_manager",
        lambda: SimpleNamespace(data_dir=str(tmp_path)),
    )
    memory_dir = tmp_path / "memory"
    memory_dir.mkdir()
    return memory_dir


@pytest.mark.anyio
async def test_review_dispatches_polling_turn_with_no_reply(summary_dir, monkeypatch):
    import core.scheduler_mixin as scheduler_module

    monkeypatch.setattr(scheduler_module, "_load_daily_summary_file", lambda *a, **k: "用户吐槽了新工作压力很大")
    monkeypatch.setattr(scheduler_module, "_resolve_memory_file", lambda name: "/nonexistent/MEMORY.md")
    probe = ReviewProbe('```json\n[{"action": "把换工作压力写进 MEMORY.md", "why": "长期状态"}]\n```')
    target = date.today() - timedelta(days=1)

    await probe._review_daily_backend_needs(target)
    await asyncio.sleep(0)  # 让 create_task 的后脑轮跑起来

    assert len(probe.polled) == 1
    context = probe.polled[0]
    assert context["no_reply"] is True
    assert context["_front_brain_handled"] is True
    assert "把换工作压力写进 MEMORY.md" in context["text"]
    assert "用户吐槽了新工作压力很大" in context["text"]


@pytest.mark.anyio
async def test_review_empty_list_does_not_start_backend(summary_dir, monkeypatch):
    import core.scheduler_mixin as scheduler_module

    monkeypatch.setattr(scheduler_module, "_load_daily_summary_file", lambda *a, **k: "只是闲聊")
    monkeypatch.setattr(scheduler_module, "_resolve_memory_file", lambda name: "/nonexistent/MEMORY.md")
    probe = ReviewProbe("[]")

    await probe._review_daily_backend_needs(date.today() - timedelta(days=1))

    assert probe.polled == [] and probe.enqueued == []


def test_parse_daily_backend_items_variants():
    assert SchedulerMixin._parse_daily_backend_items(
        '[{"action": "记录偏好", "why": "习惯"}]'
    ) == ["记录偏好（习惯）"]
    assert SchedulerMixin._parse_daily_backend_items('{"items": ["整理记忆"]}') == ["整理记忆"]
    assert SchedulerMixin._parse_daily_backend_items("```json\n[\"设个闹钟\"]\n```") == ["设个闹钟"]
    assert SchedulerMixin._parse_daily_backend_items("不是 JSON") == []
    assert SchedulerMixin._parse_daily_backend_items("") == []
    # 上限 8 条
    many = "[" + ",".join(['"a"'] * 12) + "]"
    assert len(SchedulerMixin._parse_daily_backend_items(many)) == 8


def test_load_recent_daily_summaries_orders_old_to_new_and_skips_missing(summary_dir):
    from core.scheduler_mixin import _load_recent_daily_summaries

    today = date.today()
    (summary_dir / f"{(today - timedelta(days=1)).isoformat()}.md").write_text(
        "# Daily Summary x\n\n昨天的事", encoding="utf-8"
    )
    (summary_dir / f"{(today - timedelta(days=3)).isoformat()}.md").write_text(
        "# Daily Summary x\n\n三天前的事", encoding="utf-8"
    )

    text = _load_recent_daily_summaries(days=3)

    assert text.index("三天前的事") < text.index("昨天的事")
    assert "Daily Summary" not in text


class TriggerProbe:
    def __init__(self, summary_result=True):
        self.summary_result = summary_result
        self.calls = []

    async def summary(self, d):
        self.calls.append("summary")
        if isinstance(self.summary_result, BaseException):
            raise self.summary_result
        return self.summary_result

    async def review(self, d):
        self.calls.append("review")
        raise RuntimeError("review boom")


@pytest.mark.anyio
async def test_summary_trigger_runs_review_after_ok_and_swallows_review_errors(monkeypatch):
    import core.scheduler as scheduler_module

    monkeypatch.setattr(scheduler_module, "datetime", _FixedDatetime)
    probe = TriggerProbe(summary_result=True)
    sched = ProactiveScheduler.__new__(ProactiveScheduler)
    import zoneinfo

    sched.tz = zoneinfo.ZoneInfo("Asia/Shanghai")
    sched._daily_summary_callback = probe.summary
    sched._daily_backend_review_callback = probe.review

    await sched._on_daily_summary_trigger()  # 不抛异常

    assert probe.calls == ["summary", "review"]


@pytest.mark.anyio
async def test_summary_trigger_skips_review_when_summary_nothing_produced(monkeypatch):
    import core.scheduler as scheduler_module

    monkeypatch.setattr(scheduler_module, "datetime", _FixedDatetime)
    probe = TriggerProbe(summary_result=False)
    sched = ProactiveScheduler.__new__(ProactiveScheduler)
    import zoneinfo

    sched.tz = zoneinfo.ZoneInfo("Asia/Shanghai")
    sched._daily_summary_callback = probe.summary
    sched._daily_backend_review_callback = probe.review

    await sched._on_daily_summary_trigger()

    assert probe.calls == ["summary"]


@pytest.mark.anyio
async def test_summary_trigger_skips_review_on_summary_exception(monkeypatch):
    import core.scheduler as scheduler_module

    monkeypatch.setattr(scheduler_module, "datetime", _FixedDatetime)
    probe = TriggerProbe(summary_result=RuntimeError("summary boom"))
    sched = ProactiveScheduler.__new__(ProactiveScheduler)
    import zoneinfo

    sched.tz = zoneinfo.ZoneInfo("Asia/Shanghai")
    sched._daily_summary_callback = probe.summary
    sched._daily_backend_review_callback = probe.review

    await sched._on_daily_summary_trigger()

    assert probe.calls == ["summary"]


class _FixedDatetime:
    @staticmethod
    def now(tz=None):
        from datetime import datetime as real

        return real(2026, 12, 9, 0, 0, 5, tzinfo=tz)


def test_controller_wires_daily_backend_review_callback():
    import inspect

    import core.controller as controller_module

    source = inspect.getsource(controller_module)
    assert "daily_backend_review_callback=self._review_daily_backend_needs" in source


def test_plan_cron_runs_after_summary():
    assert (ProactiveScheduler.DAILY_PLAN_HOUR, ProactiveScheduler.DAILY_PLAN_MINUTE) == (0, 5)


def test_proactive_context_uses_recent_segment_not_full_context():
    import inspect

    import core.scheduler_mixin as scheduler_module

    source = inspect.getsource(scheduler_module.SchedulerMixin._send_proactive_message)
    assert "get_recent_sessions" in source
    assert "get_current_segment_messages" in source  # 无已封闭段时的回退
    assert "recent_hint" in source and "_load_recent_daily_summaries" in source
