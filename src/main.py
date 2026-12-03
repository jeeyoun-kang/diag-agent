import argparse
import json
import time
from datetime import datetime, timedelta, timezone

from src.config import ANTHROPIC_API_KEY, POLL_INTERVAL_SECONDS, POST_CHECK_DELAY_SECONDS, THRESHOLDS
from src.collectors import get_collector
from src.agent.agent_loop import diagnose
from src.bot import notify
from src.bot.messages import build_keyboard, format_incident_alert, format_post_check
from src.storage.db import (
    get_incident,
    get_incidents_due_for_post_check,
    get_open_incident,
    init_db,
    insert_incident,
    insert_sample,
    update_incident,
)


def read_metrics(collector) -> dict[str, float | None]:
    mem = collector.get_memory_detail()
    return {
        "cpu_percent": collector.get_cpu_percent(),
        "memory_available_percent": mem["available_percent"],
        "commit_percent": mem.get("commit_percent"),
        "swap_percent": mem.get("swap_percent"),
        "disk_percent": collector.get_disk_usage()["percent"],
    }


def run_diagnosis(collector, incident_id: int, metric: str, value: float) -> None:
    if not ANTHROPIC_API_KEY:
        print(f"[incident #{incident_id}] ANTHROPIC_API_KEY 미설정, 진단 건너뜀")
        return

    summary = f"{THRESHOLDS[metric].label} {value}% (조건: {THRESHOLDS[metric].describe()})"
    try:
        result = diagnose(collector, summary)
    except Exception as e:  # 진단 실패가 모니터링 루프를 멈추면 안 됨
        print(f"[incident #{incident_id}] 진단 실패: {type(e).__name__}: {e}")
        return

    usage = result.get("usage") or {}
    fields = {
        "tool_calls_json": json.dumps(result["tool_calls"], ensure_ascii=False, default=str),
        # 진단이 실패해도 이미 쓴 토큰은 기록한다
        "api_calls": usage.get("api_calls"),
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),
    }
    steps = len(result["tool_calls"])

    if result["status"] != "ok":
        update_incident(incident_id, **fields)
        print(f"[incident #{incident_id}] 진단 미완료: status={result['status']} ({steps} tool calls)")
        return

    diagnosis = result["result"]
    update_incident(
        incident_id,
        diagnosis=json.dumps(diagnosis, ensure_ascii=False),
        action_proposed=json.dumps(diagnosis["action"], ensure_ascii=False),
        **fields,
    )
    print(f"[incident #{incident_id}] 진단 완료 ({steps} tool calls, confidence={diagnosis['confidence']})")
    print(f"  원인: {diagnosis['root_cause']}")
    print(f"  조치 제안 [{diagnosis['action']['risk_level']}]: {diagnosis['action']['description']}")


def poll_once(collector, streaks: dict[str, int], observe_only: bool = False) -> None:
    """지표별로 연속 초과 횟수를 세어 sustain회를 채우면 인시던트를 열고, close 기준을 회복하면 닫는다.

    streaks는 호출 사이에 유지되는 지표별 연속 초과 횟수다.
    측정값은 매번 기준선 데이터로 저장하고, observe_only면 인시던트·진단 없이 저장만 한다.
    """
    metrics = read_metrics(collector)
    insert_sample(datetime.now(timezone.utc).isoformat(), metrics)
    print("[monitor] " + " ".join(f"{m}={v}" for m, v in metrics.items()))
    if observe_only:
        return

    for metric, threshold in THRESHOLDS.items():
        value = metrics.get(metric)
        if value is None:  # 이 환경에서 측정할 수 없는 지표
            streaks[metric] = 0
            continue

        now = datetime.now(timezone.utc).isoformat()
        open_incident = get_open_incident(metric)

        if open_incident is not None:
            if threshold.recovered(value):
                update_incident(open_incident["id"], resolved_at=now)
                print(f"[incident #{open_incident['id']}] {metric}={value} 정상 복귀, resolved")
            continue

        if not threshold.breached(value):
            streaks[metric] = 0
            continue

        streaks[metric] = streaks.get(metric, 0) + 1
        if streaks[metric] < threshold.sustain:
            print(f"[monitor] {metric}={value} 초과 {streaks[metric]}/{threshold.sustain}회")
            continue

        streaks[metric] = 0
        incident_id = insert_incident(now, metric, value)
        print(f"[incident #{incident_id}] {metric}={value} at {now}")
        run_diagnosis(collector, incident_id, metric, value)
        notify_incident(incident_id)

    run_post_checks(metrics)


def notify_incident(incident_id: int) -> None:
    incident = get_incident(incident_id)
    notify.send(format_incident_alert(incident), build_keyboard(incident))


def run_post_checks(metrics: dict[str, float | None]) -> None:
    """사용자가 '제안대로 조치했음'을 누르고 POST_CHECK_DELAY_SECONDS가 지난 인시던트의 지표를 다시 잰다."""
    cutoff = (datetime.now(timezone.utc) - timedelta(seconds=POST_CHECK_DELAY_SECONDS)).isoformat()
    for incident in get_incidents_due_for_post_check(cutoff):
        metric = incident["trigger_metric"]
        value = metrics.get(metric)
        if value is None or metric not in THRESHOLDS:
            continue
        update_incident(incident["id"], post_check_value=value)
        recovered = THRESHOLDS[metric].recovered(value)
        print(f"[incident #{incident['id']}] 조치 후 {metric}={value} ({'회복' if recovered else '미회복'})")
        notify.send(format_post_check(get_incident(incident["id"]), recovered))


def monitor_loop(observe_only: bool = False) -> None:
    init_db()
    collector = get_collector()
    print(f"[monitor] started with collector={type(collector).__name__}")
    if observe_only:
        print("[monitor] 관찰 모드: 측정값만 기록하고 진단하지 않음 (API 호출 없음)")
    else:
        for threshold in THRESHOLDS.values():
            print(f"[monitor] 진단 조건: {threshold.describe()}")
    streaks: dict[str, int] = {}

    while True:
        poll_once(collector, streaks, observe_only)
        time.sleep(POLL_INTERVAL_SECONDS)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="시스템 지표 모니터링 + AI 진단")
    parser.add_argument(
        "--observe-only",
        action="store_true",
        help="진단 없이 측정값만 기록한다 (기준선 수집용, API 비용 없음)",
    )
    monitor_loop(parser.parse_args().observe_only)
