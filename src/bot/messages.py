"""텔레그램과 무관한 메시지 문구·버튼·피드백 처리. 봇과 모니터링 루프가 함께 쓴다.

조치는 제안만 한다: 버튼은 진단 맞음/틀림 피드백과 "사용자가 직접 조치했음" 표시용이다.
"""
import json

from src.config import PRICE_INPUT_PER_MTOK, PRICE_OUTPUT_PER_MTOK, POST_CHECK_DELAY_SECONDS, THRESHOLDS
from src.storage.db import get_incident, update_incident

# 콜백 데이터: "<action>:<incident_id>" (텔레그램 제한 64바이트)
CORRECT, WRONG, APPLIED = "ok", "ng", "did"

Keyboard = list[list[tuple[str, str]]]  # 행 목록, 각 버튼은 (문구, 콜백 데이터)


def metric_label(metric: str) -> str:
    threshold = THRESHOLDS.get(metric)
    return threshold.label if threshold else metric


def format_incident_alert(incident) -> str:
    lines = [
        f"🚨 인시던트 #{incident['id']} — {metric_label(incident['trigger_metric'])} {incident['trigger_value']}%",
    ]
    threshold = THRESHOLDS.get(incident["trigger_metric"])
    if threshold:
        lines.append(f"조건: {threshold.describe()}")

    if not incident["diagnosis"]:
        lines += ["", "AI 진단을 완료하지 못했습니다. 직접 확인이 필요합니다."]
        return "\n".join(lines)

    diagnosis = json.loads(incident["diagnosis"])
    lines += ["", f"원인: {diagnosis['root_cause']}", "근거:"]
    lines += [f"• {item}" for item in diagnosis["evidence"]]
    lines += [
        f"확신도: {diagnosis['confidence']}",
        "",
        f"💡 조치 제안 (위험도 {diagnosis['action']['risk_level']}): {diagnosis['action']['description']}",
        "※ 자동으로 실행하지 않습니다. 직접 조치했다면 아래 버튼을 눌러 주세요.",
    ]
    return "\n".join(lines)


def build_keyboard(incident) -> Keyboard:
    """DB 상태에 맞춰 버튼을 만든다. 이미 누른 버튼에는 ✔ 표시."""
    if not incident["diagnosis"]:
        return []
    incident_id = incident["id"]
    correct = incident["diagnosis_correct"]
    mark = lambda chosen: "✔ " if chosen else ""
    return [
        [
            (f"{mark(correct == 1)}✅ 진단 맞음", f"{CORRECT}:{incident_id}"),
            (f"{mark(correct == 0)}❌ 진단 틀림", f"{WRONG}:{incident_id}"),
        ],
        [(f"{mark(incident['action_taken_at'])}🛠 제안대로 조치했음", f"{APPLIED}:{incident_id}")],
    ]


def parse_callback(data: str) -> tuple[str, int]:
    action, _, incident_id = data.partition(":")
    if action not in (CORRECT, WRONG, APPLIED) or not incident_id.isdigit():
        raise ValueError(f"invalid callback data: {data!r}")
    return action, int(incident_id)


def apply_callback(data: str, now: str) -> tuple[str, object]:
    """버튼 입력을 DB에 반영하고 (사용자에게 보일 짧은 답, 갱신된 인시던트)를 반환한다."""
    action, incident_id = parse_callback(data)
    incident = get_incident(incident_id)
    if incident is None:
        return f"인시던트 #{incident_id}를 찾을 수 없습니다.", None

    if action in (CORRECT, WRONG):
        update_incident(incident_id, diagnosis_correct=1 if action == CORRECT else 0)
        reply = "진단 맞음으로 기록했습니다." if action == CORRECT else "진단 틀림으로 기록했습니다."
    elif incident["action_taken_at"]:
        reply = "이미 조치 완료로 기록돼 있습니다."
    else:
        update_incident(incident_id, action_taken="user_applied", action_taken_at=now)
        reply = f"조치 완료로 기록했습니다. 약 {POST_CHECK_DELAY_SECONDS // 60}분 뒤 지표를 다시 확인해 알려드릴게요."
    return reply, get_incident(incident_id)


def format_post_check(incident, recovered: bool) -> str:
    label = metric_label(incident["trigger_metric"])
    result = "회복됨 ✅" if recovered else "아직 기준 밖 ⚠️"
    return (
        f"🔎 인시던트 #{incident['id']} 조치 후 확인: "
        f"{label} {incident['trigger_value']}% → {incident['post_check_value']}% ({result})"
    )


def diagnosis_cost_usd(incident) -> float | None:
    if incident["input_tokens"] is None:
        return None
    return (
        incident["input_tokens"] * PRICE_INPUT_PER_MTOK + (incident["output_tokens"] or 0) * PRICE_OUTPUT_PER_MTOK
    ) / 1_000_000


def compute_stats(incidents) -> dict:
    diagnosed = [i for i in incidents if i["diagnosis"]]
    rated = [i for i in diagnosed if i["diagnosis_correct"] is not None]
    checked = [i for i in incidents if i["post_check_value"] is not None]
    recovered = [
        i
        for i in checked
        if i["trigger_metric"] in THRESHOLDS and THRESHOLDS[i["trigger_metric"]].recovered(i["post_check_value"])
    ]
    costs = [c for c in (diagnosis_cost_usd(i) for i in incidents) if c is not None]
    return {
        "incidents": len(incidents),
        "diagnosed": len(diagnosed),
        "rated": len(rated),
        "correct": sum(i["diagnosis_correct"] == 1 for i in rated),
        "applied": sum(bool(i["action_taken_at"]) for i in incidents),
        "post_checked": len(checked),
        "recovered": len(recovered),
        "costed": len(costs),
        "total_cost_usd": sum(costs),
    }


def format_stats(stats: dict) -> str:
    def ratio(part: int, whole: int) -> str:
        return f"{part / whole * 100:.0f}% ({part}/{whole})" if whole else "아직 데이터 없음"

    return "\n".join(
        [
            "📊 진단 에이전트 지표",
            f"인시던트 {stats['incidents']}건, AI 진단 완료 {stats['diagnosed']}건",
            f"진단 정확도 (사용자 판정): {ratio(stats['correct'], stats['rated'])}",
            f"제안대로 조치: {stats['applied']}건",
            f"조치 후 회복률: {ratio(stats['recovered'], stats['post_checked'])}",
            (
                f"진단 비용: 1건 평균 ${stats['total_cost_usd'] / stats['costed']:.3f}, "
                f"누적 ${stats['total_cost_usd']:.3f} ({stats['costed']}건)"
                if stats["costed"]
                else "진단 비용: 아직 데이터 없음"
            ),
        ]
    )
