import os
import platform
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

POLL_INTERVAL_SECONDS = int(os.getenv("POLL_INTERVAL_SECONDS", 30))
# 진단 비용 계산용 단가 (USD / 100만 토큰). 기본값은 claude-sonnet-5 공시 가격
PRICE_INPUT_PER_MTOK = float(os.getenv("PRICE_INPUT_PER_MTOK", 2.0))
PRICE_OUTPUT_PER_MTOK = float(os.getenv("PRICE_OUTPUT_PER_MTOK", 10.0))
# 사용자가 "제안대로 조치했음"을 누른 뒤 지표를 다시 재기까지 기다리는 시간
POST_CHECK_DELAY_SECONDS = int(os.getenv("POST_CHECK_DELAY_SECONDS", 300))


@dataclass(frozen=True)
class Threshold:
    """open을 sustain회 연속 넘으면 인시던트를 열고, close를 회복하면 닫는다.

    open과 close 사이(히스테리시스 구간)에서는 상태를 유지해 경계선에서 경보가 반복되지 않게 한다.
    direction="below"는 값이 낮을수록 나쁜 지표(예: 여유 메모리)다.
    """

    label: str
    direction: str  # "above" | "below"
    open: float
    close: float
    sustain: int

    def breached(self, value: float) -> bool:
        return value >= self.open if self.direction == "above" else value < self.open

    def recovered(self, value: float) -> bool:
        return value < self.close if self.direction == "above" else value >= self.close

    def describe(self) -> str:
        op = ">=" if self.direction == "above" else "<"
        return f"{self.label} {op} {self.open}% ({self.sustain}회 연속, 약 {self.sustain * POLL_INTERVAL_SECONDS}초)"


def _threshold(prefix: str, label: str, direction: str, open_: float, close: float, sustain: int) -> Threshold:
    return Threshold(
        label=label,
        direction=direction,
        open=float(os.getenv(f"{prefix}_OPEN", open_)),
        close=float(os.getenv(f"{prefix}_CLOSE", close)),
        sustain=int(os.getenv(f"{prefix}_SUSTAIN", sustain)),
    )


# 기본값은 개발 PC(16GB, 평소 여유 메모리 ~10%, 커밋 ~85-89%) 기준으로 잡은 임시값.
# 기준선 데이터를 모은 뒤 다시 조정한다.
THRESHOLDS = {
    "cpu_percent": _threshold("CPU", "CPU 사용률", "above", 90, 80, 10),
    "memory_available_percent": _threshold("MEM_AVAILABLE", "여유 메모리", "below", 5, 8, 4),
    "commit_percent": _threshold("COMMIT", "커밋(예약 메모리) 한도 대비", "above", 95, 90, 4),
    "disk_percent": _threshold("DISK", "디스크 사용률", "above", 90, 85, 1),
}

DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "incidents.db"

IS_WINDOWS = platform.system() == "Windows"
