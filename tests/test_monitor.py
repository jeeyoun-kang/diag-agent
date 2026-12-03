import json

import pytest

from src import main
from src.config import Threshold
from src.storage import db


class FakeCollector:
    def __init__(self, cpu=10.0, available=50.0, commit=50.0, disk=10.0):
        self.cpu, self.available, self.commit, self.disk = cpu, available, commit, disk

    def get_cpu_percent(self):
        return self.cpu

    def get_memory_detail(self):
        return {"available_percent": self.available, "commit_percent": self.commit}

    def get_disk_usage(self):
        return {"percent": self.disk}


SAMPLE_DIAGNOSIS = {
    "summary": "테스트 프로세스가 CPU 과점유",
    "root_cause": "원인: 테스트",
    "evidence": ["get_top_processes: stress 98%"],
    "confidence": "high",
    "action": {"description": "stress 프로세스 종료", "risk_level": "high"},
}


def make_thresholds(cpu_sustain=1):
    # 기본값(.env/config)과 무관하게 동작을 검증하도록 테스트용 임계값을 고정한다
    return {
        "cpu_percent": Threshold("CPU", "above", 90, 80, cpu_sustain),
        "memory_available_percent": Threshold("여유 메모리", "below", 5, 8, 1),
        "commit_percent": Threshold("커밋", "above", 95, 90, 1),
        "disk_percent": Threshold("디스크", "above", 90, 85, 1),
    }


@pytest.fixture(autouse=True)
def thresholds(monkeypatch):
    monkeypatch.setattr(main, "THRESHOLDS", make_thresholds())


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()


@pytest.fixture
def fake_diagnose(monkeypatch):
    calls = []

    def _diagnose(collector, summary):
        calls.append(summary)
        return {
            "status": "ok",
            "result": SAMPLE_DIAGNOSIS,
            "tool_calls": [{"tool": "get_cpu_percent", "input": {}, "result": 99, "is_error": False}],
        }

    monkeypatch.setattr(main, "ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(main, "diagnose", _diagnose)
    return calls


def poll(collector, streaks=None, times=1):
    streaks = {} if streaks is None else streaks
    for _ in range(times):
        main.poll_once(collector, streaks)
    return streaks


def incident_count():
    with db.get_connection() as conn:
        return conn.execute("SELECT COUNT(*) FROM incidents").fetchone()[0]


def test_breach_opens_incident_and_stores_diagnosis(temp_db, fake_diagnose):
    poll(FakeCollector(cpu=99.0))

    incident = db.get_open_incident("cpu_percent")
    assert incident["trigger_value"] == 99.0
    assert json.loads(incident["diagnosis"])["root_cause"] == "원인: 테스트"
    assert json.loads(incident["action_proposed"]) == SAMPLE_DIAGNOSIS["action"]
    assert json.loads(incident["tool_calls_json"])[0]["tool"] == "get_cpu_percent"
    assert len(fake_diagnose) == 1
    assert "CPU 99.0%" in fake_diagnose[0]


def test_sustained_breach_does_not_duplicate(temp_db, fake_diagnose):
    poll(FakeCollector(cpu=99.0), times=3)

    assert len(fake_diagnose) == 1
    assert incident_count() == 1


def test_brief_spike_below_sustain_is_ignored(temp_db, fake_diagnose, monkeypatch):
    monkeypatch.setattr(main, "THRESHOLDS", make_thresholds(cpu_sustain=3))
    collector = FakeCollector(cpu=99.0)
    streaks = poll(collector, times=2)

    assert incident_count() == 0
    assert streaks["cpu_percent"] == 2

    poll(collector, streaks)
    assert incident_count() == 1
    assert len(fake_diagnose) == 1


def test_dip_resets_streak(temp_db, fake_diagnose, monkeypatch):
    monkeypatch.setattr(main, "THRESHOLDS", make_thresholds(cpu_sustain=3))
    collector = FakeCollector(cpu=99.0)
    streaks = poll(collector, times=2)

    collector.cpu = 50.0
    poll(collector, streaks)
    collector.cpu = 99.0
    poll(collector, streaks, times=2)

    assert incident_count() == 0
    assert streaks["cpu_percent"] == 2


def test_value_between_close_and_open_keeps_incident_open(temp_db, fake_diagnose):
    collector = FakeCollector(cpu=99.0)
    streaks = poll(collector)

    collector.cpu = 85.0  # close(80) <= 85 < open(90): 히스테리시스 구간
    poll(collector, streaks, times=3)

    assert db.get_open_incident("cpu_percent") is not None
    assert len(fake_diagnose) == 1


def test_recovery_resolves_then_new_breach_reopens(temp_db, fake_diagnose):
    collector = FakeCollector(cpu=99.0)
    streaks = poll(collector)
    first_id = db.get_open_incident("cpu_percent")["id"]

    collector.cpu = 20.0
    poll(collector, streaks)
    assert db.get_open_incident("cpu_percent") is None
    assert db.get_incident(first_id)["resolved_at"] is not None

    collector.cpu = 95.0
    poll(collector, streaks)
    assert db.get_open_incident("cpu_percent")["id"] != first_id
    assert len(fake_diagnose) == 2


def test_low_available_memory_opens_and_recovery_closes(temp_db, fake_diagnose):
    collector = FakeCollector(available=3.0)
    streaks = poll(collector)
    assert db.get_open_incident("memory_available_percent")["trigger_value"] == 3.0

    collector.available = 6.0  # open(5) <= 6 < close(8): 아직 회복 아님
    poll(collector, streaks)
    assert db.get_open_incident("memory_available_percent") is not None

    collector.available = 9.0
    poll(collector, streaks)
    assert db.get_open_incident("memory_available_percent") is None


def test_unmeasurable_metric_is_skipped(temp_db, fake_diagnose):
    poll(FakeCollector(commit=None))

    assert incident_count() == 0


def test_diagnosis_failure_keeps_incident(temp_db, monkeypatch):
    def _boom(collector, summary):
        raise RuntimeError("api down")

    monkeypatch.setattr(main, "ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(main, "diagnose", _boom)

    poll(FakeCollector(available=2.0))

    incident = db.get_open_incident("memory_available_percent")
    assert incident is not None
    assert incident["diagnosis"] is None


def test_missing_api_key_skips_diagnosis(temp_db, monkeypatch):
    monkeypatch.setattr(main, "ANTHROPIC_API_KEY", "")
    monkeypatch.setattr(main, "diagnose", lambda *_: pytest.fail("diagnose should not be called"))

    poll(FakeCollector(disk=99.0))

    assert db.get_open_incident("disk_percent")["diagnosis"] is None


def test_update_incident_rejects_unknown_column(temp_db):
    incident_id = db.insert_incident("2026-01-01T00:00:00+00:00", "cpu_percent", 90.0)
    with pytest.raises(ValueError):
        db.update_incident(incident_id, trigger_value=0)


def test_incomplete_diagnosis_keeps_tool_calls_only(temp_db, monkeypatch):
    monkeypatch.setattr(main, "ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(
        main,
        "diagnose",
        lambda *_: {"status": "max_steps", "result": None, "tool_calls": [{"tool": "get_cpu_percent"}]},
    )

    poll(FakeCollector(cpu=99.0))

    incident = db.get_open_incident("cpu_percent")
    assert incident["diagnosis"] is None
    assert incident["action_proposed"] is None
    assert json.loads(incident["tool_calls_json"]) == [{"tool": "get_cpu_percent"}]


def test_connections_are_closed_after_use(temp_db):
    # 열린 연결이 남아 있으면 Windows에서는 DB 파일 삭제가 PermissionError로 실패한다
    incident_id = db.insert_incident("2026-01-01T00:00:00+00:00", "cpu_percent", 90.0)
    db.update_incident(incident_id, resolved_at="2026-01-01T00:01:00+00:00")
    db.get_incident(incident_id)

    db.DB_PATH.unlink()


@pytest.mark.parametrize(
    "direction, value, breached, recovered",
    [
        ("above", 90, True, False),  # open 경계 포함
        ("above", 85, False, False),  # 히스테리시스 구간
        ("above", 79, False, True),
        ("below", 4.9, True, False),
        ("below", 6, False, False),
        ("below", 8, False, True),  # close 경계 포함
    ],
)
def test_threshold_directions(direction, value, breached, recovered):
    threshold = (
        Threshold("x", "above", 90, 80, 1) if direction == "above" else Threshold("x", "below", 5, 8, 1)
    )

    assert threshold.breached(value) is breached
    assert threshold.recovered(value) is recovered


USAGE = {"api_calls": 4, "input_tokens": 9260, "output_tokens": 1630}


@pytest.mark.parametrize("status, result", [("ok", SAMPLE_DIAGNOSIS), ("max_steps", None)])
def test_token_usage_is_stored_even_when_diagnosis_fails(temp_db, monkeypatch, status, result):
    monkeypatch.setattr(main, "ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(
        main, "diagnose", lambda *_: {"status": status, "result": result, "tool_calls": [], "usage": USAGE}
    )

    poll(FakeCollector(cpu=99.0))

    incident = db.get_open_incident("cpu_percent")
    assert (incident["api_calls"], incident["input_tokens"], incident["output_tokens"]) == (4, 9260, 1630)
