"""모니터링 루프(동기 코드)에서 텔레그램으로 메시지를 보낸다. 버튼 응답은 telegram_bot 프로세스가 처리한다."""
import asyncio

from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup

from src.config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
from src.bot.messages import Keyboard


def to_markup(keyboard: Keyboard) -> InlineKeyboardMarkup | None:
    if not keyboard:
        return None
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton(text, callback_data=data) for text, data in row] for row in keyboard]
    )


async def _send(text: str, keyboard: Keyboard) -> None:
    async with Bot(TELEGRAM_BOT_TOKEN) as bot:
        await bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=text, reply_markup=to_markup(keyboard))


def send(text: str, keyboard: Keyboard | None = None) -> bool:
    """보냈으면 True. 설정이 없거나 실패하면 False (알림 실패가 모니터링을 멈추면 안 됨)."""
    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID):
        print("[notify] TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID 미설정, 알림 건너뜀")
        return False
    try:
        asyncio.run(_send(text, keyboard or []))
        return True
    except Exception as e:
        print(f"[notify] 텔레그램 전송 실패: {type(e).__name__}: {e}")
        return False
