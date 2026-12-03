"""모니터링 루프(동기 코드)에서 텔레그램으로 메시지를 보낸다. 버튼 응답은 telegram_bot 프로세스가 처리한다."""
import asyncio
import time

from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup

from src.config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
from src.bot.messages import Keyboard


def to_markup(keyboard: Keyboard) -> InlineKeyboardMarkup | None:
    if not keyboard:
        return None
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton(text, callback_data=data) for text, data in row] for row in keyboard]
    )


def new_event_loop(attempts: int = 10) -> asyncio.AbstractEventLoop:
    """이벤트 루프를 만들되, 실패하면 잠깐 쉬고 다시 시도한다.

    이 개발 PC에서는 루프 내부용 로컬 소켓 생성(socket.socketpair)이 약 30% 확률로
    WinError 10014로 실패한다 (보안 프로그램의 네트워크 필터 영향으로 추정, 미확인).
    """
    for attempt in range(attempts):
        try:
            return asyncio.new_event_loop()
        except OSError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.1)


async def _send(text: str, keyboard: Keyboard) -> None:
    async with Bot(TELEGRAM_BOT_TOKEN) as bot:
        await bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=text, reply_markup=to_markup(keyboard))


def send(text: str, keyboard: Keyboard | None = None) -> bool:
    """보냈으면 True. 설정이 없거나 실패하면 False (알림 실패가 모니터링을 멈추면 안 됨)."""
    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID):
        print("[notify] TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID 미설정, 알림 건너뜀")
        return False
    try:
        loop = new_event_loop()
        try:
            loop.run_until_complete(_send(text, keyboard or []))
        finally:
            loop.close()
        return True
    except Exception as e:
        print(f"[notify] 텔레그램 전송 실패: {type(e).__name__}: {e}")
        return False
