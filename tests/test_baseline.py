import pytest

from src import baseline, main
from src.config import Threshold
from src.storage import db
from tests.test_monitor import FakeCollector


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()


@pytest.fixture(autouse=True)
def thresholds(monkeypatch):
    fixed = {
        "cpu_percent": Threshold("CPU", "above", 90, 80, 1),
        "memory_available_percent": Threshold("여유 메모리", "below", 5, 8, 1),
        "commit_percent": Threshold("커밋", "above", 95, 90, 1),
        "disk_percent": Threshold("디스크", "above", 90, 85, 1),
    }
    monkeypatch.setattr(main, "THRESHOLDS", fixed)
    monkeypatch.setattr(baseline, "THRESHOLDS", fixed)


def test_percentile_nearest_rank():
    values = list(range(1, 101))  # 1..100

    assert baseline.percentile(values, 1) == 1
    assert baseline.percentile(values, 50) == 50
    assert baseline.percentile(values, 99) == 99
    assert baseline.percentile([7.0], 99) == 7.0


def test_observe_only_records_samples_without_incidents(temp_db, monkeypatch):
    monkeypatch.setattr(main, "diagnose", lambda *_: pytest.fail("diagnose must not run in observe-only"))

    main.poll_once(FakeCollector(cpu=99.0, available=1.0), {}, observe_only=True)

    samples = db.get_samples()
    assert len(samples) == 1
    assert samples[0]["cpu_percent"] == 99.0
    assert samples[0]["memory_available_percent"] == 1.0
    with db.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM incidents").fetchone()[0] == 0


def test_normal_poll_also_records_sample(temp_db, monkeypatch):
    monkeypatch.setattr(main, "ANTHROPIC_API_KEY", "")
    main.poll_once(FakeCollector(), {})

    assert len(db.get_samples()) == 1


def test_report_without_samples_explains_how_to_collect(temp_db):
    assert "--observe-only" in baseline.build_report(db.get_samples())


def test_report_counts_breaches_and_suggests_after_enough_samples(temp_db, monkeypatch):
    monkeypatch.setattr(main, "ANTHROPIC_API_KEY", "")
    # 여유 메모리 10%가 평소, 200개 중 4개만 3%로 떨어짐 -> 열기 기준(5% 미만) 초과 2%
    for i in range(200):
        main.poll_once(FakeCollector(available=3.0 if i < 4 else 10.0), {}, observe_only=True)

    report = baseline.build_report(db.get_samples())

    assert "샘플 200개" in report
    assert "샘플의 2.0%가 열기 기준을 넘음" in report
    assert "데이터 참고값: 열기 3.0 / 닫기 10.0" in report


def test_report_skips_suggestion_with_few_samples(temp_db, monkeypatch):
    for _ in range(3):
        main.poll_once(FakeCollector(), {}, observe_only=True)

    report = baseline.build_report(db.get_samples())

    assert "참고값은 계산하지 않았습니다" in report
    assert "데이터 참고값" not in report
