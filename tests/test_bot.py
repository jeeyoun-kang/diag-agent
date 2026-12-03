import json
import sqlite3
from types import SimpleNamespace

import pytest

from src import main
from src.bot import messages, notify, telegram_bot
from src.config import Threshold
from src.storage import db
from tests.test_monitor import SAMPLE_DIAGNOSIS, FakeCollector

NOW = "2026-01-01T00:00:00+00:00"  # 실제 현재 시각보다 과거여야 사후 검증 대기 시간이 지난 것으로 본다
CHAT_ID = "12345"


@pytest.fixture(autouse=True)
def thresholds(monkeypatch):
    fixed = {
        "cpu_percent": Threshold("CPU 사용률", "above", 90, 80, 1),
        "memory_available_percent": Threshold("여유 메모리", "below", 5, 8, 1),
        "commit_percent": Threshold("커밋", "above", 95, 90, 1),
        "disk_percent": Threshold("디스크", "above", 90, 85, 1),
    }
    for module in (main, messages):
        monkeypatch.setattr(module, "THRESHOLDS", fixed)


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()


def diagnosed_incident(metric="memory_available_percent", value=3.0) -> int:
    incident_id = db.insert_incident(NOW, metric, value)
    db.update_incident(
        incident_id,
        diagnosis=json.dumps(SAMPLE_DIAGNOSIS, ensure_ascii=False),
        action_proposed=json.dumps(SAMPLE_DIAGNOSIS["action"], ensure_ascii=False),
    )
    return incident_id


# --- 메시지 문구 / 버튼 ---


def test_alert_shows_cause_evidence_and_suggestion_only(temp_db):
    text = messages.format_incident_alert(db.get_incident(diagnosed_incident()))

    assert "인시던트 #1 — 여유 메모리 3.0%" in text
    assert "원인: 원인: 테스트" in text
    assert "• get_top_processes: stress 98%" in text
    assert "위험도 high" in text
    assert "자동으로 실행하지 않습니다" in text


def test_alert_without_diagnosis_has_no_buttons(temp_db):
    incident = db.get_incident(db.insert_incident(NOW, "cpu_percent", 99.0))

    assert "AI 진단을 완료하지 못했습니다" in messages.format_incident_alert(incident)
    assert messages.build_keyboard(incident) == []


def test_keyboard_marks_chosen_buttons(temp_db):
    incident_id = diagnosed_incident()
    db.update_incident(incident_id, diagnosis_correct=0, action_taken_at=NOW)

    keyboard = messages.build_keyboard(db.get_incident(incident_id))

    labels = [text for row in keyboard for text, _ in row]
    assert labels == ["✅ 진단 맞음", "✔ ❌ 진단 틀림", "✔ 🛠 제안대로 조치했음"]
    assert keyboard[0][0][1] == f"ok:{incident_id}"


@pytest.mark.parametrize("data", ["", "ok", "ok:", "ok:abc", "rm:1", "ok:1:2"])
def test_parse_callback_rejects_bad_data(data):
    with pytest.raises(ValueError):
        messages.parse_callback(data)


# --- 버튼 처리 ---


def test_correct_and_wrong_buttons_record_feedback(temp_db):
    incident_id = diagnosed_incident()

    messages.apply_callback(f"ok:{incident_id}", NOW)
    assert db.get_incident(incident_id)["diagnosis_correct"] == 1

    messages.apply_callback(f"ng:{incident_id}", NOW)  # 다시 누르면 판정을 바꿀 수 있다
    assert db.get_incident(incident_id)["diagnosis_correct"] == 0


def test_applied_button_records_once(temp_db):
    incident_id = diagnosed_incident()

    reply, incident = messages.apply_callback(f"did:{incident_id}", NOW)
    assert "조치 완료로 기록" in reply
    assert incident["action_taken"] == "user_applied"
    assert incident["action_taken_at"] == NOW

    reply, _ = messages.apply_callback(f"did:{incident_id}", "2026-01-01T01:00:00+00:00")
    assert "이미" in reply
    assert db.get_incident(incident_id)["action_taken_at"] == NOW


def test_button_for_missing_incident(temp_db):
    reply, incident = messages.apply_callback("ok:999", NOW)

    assert incident is None
    assert "찾을 수 없습니다" in reply


# --- 모니터링 루프 연동 ---


def test_new_incident_sends_alert_with_buttons(temp_db, monkeypatch, sent_messages):
    monkeypatch.setattr(main, "ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(
        main, "diagnose", lambda *_: {"status": "ok", "result": SAMPLE_DIAGNOSIS, "tool_calls": []}
    )

    main.poll_once(FakeCollector(available=3.0), {})

    assert len(sent_messages) == 1
    assert "인시던트 #1" in sent_messages[0]["text"]
    assert len(sent_messages[0]["keyboard"]) == 2


def test_post_check_after_user_applied_action(temp_db, monkeypatch, sent_messages):
    monkeypatch.setattr(main, "POST_CHECK_DELAY_SECONDS", 0)
    incident_id = diagnosed_incident(value=3.0)
    messages.apply_callback(f"did:{incident_id}", NOW)

    main.poll_once(FakeCollector(available=12.0), {})

    incident = db.get_incident(incident_id)
    assert incident["post_check_value"] == 12.0
    assert "3.0% → 12.0% (회복됨 ✅)" in sent_messages[-1]["text"]

    sent_before = len(sent_messages)
    main.poll_once(FakeCollector(available=12.0), {})  # 사후 검증은 한 번만
    assert len(sent_messages) == sent_before


def test_post_check_waits_for_delay(temp_db, monkeypatch):
    monkeypatch.setattr(main, "POST_CHECK_DELAY_SECONDS", 300)
    incident_id = diagnosed_incident()
    messages.apply_callback(f"did:{incident_id}", "2999-01-01T00:00:00+00:00")  # 방금 누른 것과 같음

    main.poll_once(FakeCollector(available=12.0), {})

    assert db.get_incident(incident_id)["post_check_value"] is None


def test_post_check_reports_not_recovered(temp_db, monkeypatch, sent_messages):
    monkeypatch.setattr(main, "POST_CHECK_DELAY_SECONDS", 0)
    incident_id = diagnosed_incident(value=3.0)
    messages.apply_callback(f"did:{incident_id}", NOW)

    main.poll_once(FakeCollector(available=6.0), {})  # 닫기 기준(8%) 미달

    assert "(아직 기준 밖 ⚠️)" in sent_messages[-1]["text"]


# --- 통계 ---


def test_stats_accuracy_and_recovery(temp_db):
    a, b, c = diagnosed_incident(), diagnosed_incident(), diagnosed_incident()
    db.insert_incident(NOW, "cpu_percent", 99.0)  # 진단 안 된 인시던트
    db.update_incident(a, diagnosis_correct=1, action_taken_at=NOW, post_check_value=12.0)
    db.update_incident(b, diagnosis_correct=0, action_taken_at=NOW, post_check_value=4.0)
    db.update_incident(c, diagnosis_correct=1)

    stats = messages.compute_stats(db.get_all_incidents())

    assert stats == {
        "incidents": 4,
        "diagnosed": 3,
        "rated": 3,
        "correct": 2,
        "applied": 2,
        "post_checked": 2,
        "recovered": 1,
        "costed": 0,
        "total_cost_usd": 0,
    }
    text = messages.format_stats(stats)
    assert "진단 정확도 (사용자 판정): 67% (2/3)" in text
    assert "조치 후 회복률: 50% (1/2)" in text


def test_stats_without_data(temp_db):
    text = messages.format_stats(messages.compute_stats([]))

    assert "진단 정확도 (사용자 판정): 아직 데이터 없음" in text
    assert "진단 비용: 아직 데이터 없음" in text


def test_stats_cost_from_token_usage(temp_db, monkeypatch):
    monkeypatch.setattr(messages, "PRICE_INPUT_PER_MTOK", 2.0)
    monkeypatch.setattr(messages, "PRICE_OUTPUT_PER_MTOK", 10.0)
    a, b = diagnosed_incident(), diagnosed_incident()
    db.insert_incident(NOW, "cpu_percent", 99.0)  # 토큰 기록 없음 -> 비용 계산에서 제외
    db.update_incident(a, api_calls=4, input_tokens=9260, output_tokens=1630)  # $0.03482
    db.update_incident(b, api_calls=3, input_tokens=5000, output_tokens=1000)  # $0.0200

    stats = messages.compute_stats(db.get_all_incidents())

    assert stats["costed"] == 2
    assert stats["total_cost_usd"] == pytest.approx(0.05482)
    assert "진단 비용: 1건 평균 $0.027, 누적 $0.055 (2건)" in messages.format_stats(stats)


# --- DB 마이그레이션 / 전송 ---


def test_init_db_adds_new_column_to_existing_db(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as conn:  # action_taken_at이 없던 예전 스키마
        conn.execute(
            "CREATE TABLE incidents (id INTEGER PRIMARY KEY, triggered_at TEXT NOT NULL, "
            "trigger_metric TEXT NOT NULL, trigger_value REAL NOT NULL, diagnosis TEXT, "
            "tool_calls_json TEXT, action_proposed TEXT, action_approved INTEGER, action_taken TEXT, "
            "post_check_value REAL, diagnosis_correct INTEGER, resolved_at TEXT)"
        )
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    monkeypatch.setattr(db, "DB_PATH", path)

    db.init_db()
    db.init_db()  # 두 번 실행해도 안전

    incident_id = db.insert_incident(NOW, "cpu_percent", 99.0)
    db.update_incident(incident_id, action_taken_at=NOW)
    assert db.get_incident(incident_id)["action_taken_at"] == NOW


def test_real_send_skips_without_config(monkeypatch):
    monkeypatch.undo()  # conftest의 가짜 send를 되돌려 실제 send를 검증
    monkeypatch.setattr(notify, "TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setattr(notify, "TELEGRAM_CHAT_ID", "")

    assert notify.send("hello") is False


def test_to_markup_builds_inline_keyboard():
    markup = notify.to_markup([[("A", "ok:1"), ("B", "ng:1")], [("C", "did:1")]])

    assert [[b.callback_data for b in row] for row in markup.inline_keyboard] == [["ok:1", "ng:1"], ["did:1"]]
    assert notify.to_markup([]) is None


# --- 봇 핸들러 (권한) ---


class FakeQuery:
    def __init__(self, data):
        self.data = data
        self.answers, self.markups = [], []

    async def answer(self, text=None):
        self.answers.append(text)

    async def edit_message_reply_markup(self, markup):
        self.markups.append(markup)


def run(coro):
    """가짜 객체만 await하는 핸들러를 이벤트 루프 없이 실행한다.

    asyncio.run은 Windows에서 이벤트 루프용 소켓을 만들다 환경에 따라 실패할 수 있어 쓰지 않는다.
    """
    try:
        coro.send(None)
    except StopIteration as done:
        return done.value
    raise AssertionError("handler suspended on a real awaitable")


def fake_update(chat_id, data):
    return SimpleNamespace(effective_chat=SimpleNamespace(id=chat_id), callback_query=FakeQuery(data))


def test_button_from_other_chat_is_rejected(temp_db, monkeypatch):
    monkeypatch.setattr(telegram_bot, "TELEGRAM_CHAT_ID", CHAT_ID)
    incident_id = diagnosed_incident()
    update = fake_update(99999, f"ok:{incident_id}")

    run(telegram_bot.on_button(update, None))

    assert update.callback_query.answers == ["권한이 없습니다."]
    assert db.get_incident(incident_id)["diagnosis_correct"] is None


def test_button_from_configured_chat_updates_db_and_markup(temp_db, monkeypatch):
    monkeypatch.setattr(telegram_bot, "TELEGRAM_CHAT_ID", CHAT_ID)
    incident_id = diagnosed_incident()
    update = fake_update(int(CHAT_ID), f"ok:{incident_id}")

    run(telegram_bot.on_button(update, None))

    assert update.callback_query.answers == ["진단 맞음으로 기록했습니다."]
    assert db.get_incident(incident_id)["diagnosis_correct"] == 1
    first_button = update.callback_query.markups[0].inline_keyboard[0][0]
    assert first_button.text == "✔ ✅ 진단 맞음"


def test_new_event_loop_retries_on_os_error(monkeypatch):
    real = notify.asyncio.new_event_loop
    failures = [OSError(10014, "socketpair failed")] * 3

    def flaky():
        if failures:
            raise failures.pop()
        return real()

    monkeypatch.setattr(notify.asyncio, "new_event_loop", flaky)
    monkeypatch.setattr(notify.time, "sleep", lambda _: None)

    loop = notify.new_event_loop()
    loop.close()
    assert failures == []


def test_new_event_loop_gives_up_after_attempts(monkeypatch):
    def always_fail():
        raise OSError(10014, "socketpair failed")

    monkeypatch.setattr(notify.asyncio, "new_event_loop", always_fail)
    monkeypatch.setattr(notify.time, "sleep", lambda _: None)

    with pytest.raises(OSError):
        notify.new_event_loop(attempts=3)
