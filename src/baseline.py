"""기준선(평소 상태) 리포트: `--observe-only`로 쌓은 측정값으로 임계값의 근거를 만든다.

    python -m src.baseline
"""
import sys

from src.config import POLL_INTERVAL_SECONDS, THRESHOLDS
from src.storage.db import SAMPLE_COLUMNS, get_samples, init_db

PERCENTILES = (1, 5, 50, 95, 99)
MIN_SAMPLES_FOR_SUGGESTION = 120  # 30초 주기 기준 약 1시간


def percentile(sorted_values: list[float], p: float) -> float:
    """nearest-rank 백분위수. sorted_values는 오름차순, 비어 있지 않아야 한다."""
    rank = max(1, round(p / 100 * len(sorted_values)))
    return sorted_values[min(rank, len(sorted_values)) - 1]


def summarize(values: list[float]) -> dict:
    ordered = sorted(values)
    return {
        "count": len(ordered),
        "min": ordered[0],
        "max": ordered[-1],
        **{f"p{p}": percentile(ordered, p) for p in PERCENTILES},
    }


def breach_ratio(values: list[float], metric: str) -> float:
    threshold = THRESHOLDS[metric]
    return sum(threshold.breached(v) for v in values) / len(values) * 100


def suggest(stats: dict, metric: str) -> tuple[float, float]:
    """평소 분포의 바깥쪽 1%를 열기, 5%를 닫기 참고값으로 삼는다 (나쁜 방향 기준)."""
    if THRESHOLDS[metric].direction == "above":
        return stats["p99"], stats["p95"]
    return stats["p1"], stats["p5"]


def build_report(samples: list) -> str:
    if not samples:
        return "기준선 데이터가 없습니다. 먼저 `python -m src.main --observe-only`로 측정값을 쌓으세요."

    first, last = samples[0]["sampled_at"], samples[-1]["sampled_at"]
    lines = [
        f"기간: {first[:16]} ~ {last[:16]} (UTC), 샘플 {len(samples)}개 (주기 {POLL_INTERVAL_SECONDS}초)",
        "",
        f"{'지표':<26}{'min':>7}{'p1':>7}{'p5':>7}{'p50':>7}{'p95':>7}{'p99':>7}{'max':>7}",
    ]
    stats_by_metric = {}
    for column in SAMPLE_COLUMNS:
        values = [row[column] for row in samples if row[column] is not None]
        if not values:
            lines.append(f"{column:<26}  (측정값 없음)")
            continue
        stats = summarize(values)
        stats_by_metric[column] = (stats, values)
        lines.append(
            f"{column:<26}"
            + "".join(f"{stats[k]:>7.1f}" for k in ("min", "p1", "p5", "p50", "p95", "p99", "max"))
        )

    lines += ["", "현재 임계값 점검:"]
    for metric, threshold in THRESHOLDS.items():
        if metric not in stats_by_metric:
            continue
        stats, values = stats_by_metric[metric]
        line = f"- {threshold.describe()}: 샘플의 {breach_ratio(values, metric):.1f}%가 열기 기준을 넘음"
        if stats["count"] >= MIN_SAMPLES_FOR_SUGGESTION:
            open_ref, close_ref = suggest(stats, metric)
            line += f" | 데이터 참고값: 열기 {open_ref:.1f} / 닫기 {close_ref:.1f}"
        lines.append(line)

    if len(samples) < MIN_SAMPLES_FOR_SUGGESTION:
        lines += ["", f"샘플이 {MIN_SAMPLES_FOR_SUGGESTION}개 미만이라 참고값은 계산하지 않았습니다."]
    lines += [
        "",
        "참고값은 평소 분포의 바깥쪽 1%(열기)·5%(닫기)입니다. 수집 기간에 실제 장애가 있었다면 그 구간이 섞여",
        "참고값이 느슨해지니, 기간 중 느려진 순간이 있었는지 함께 보고 결정하세요.",
    ]
    return "\n".join(lines)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    init_db()
    print(build_report(get_samples()))


if __name__ == "__main__":
    main()
