"""버튼 응답과 명령을 처리하는 텔레그램 봇. 모니터링 루프와 별도 프로세스로 실행한다.

    python -m src.bot.telegram_bot
"""
import asyncio
from datetime import datetime, timezone

from telegram import Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes

from src.config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
from src.bot.messages import apply_callback, build_keyboard, compute_stats, format_stats
from src.bot.notify import new_event_loop, to_markup
from src.storage.db import get_all_incidents, init_db


def is_authorized(update: Update) -> bool:
    """설정된 채팅에서 온 요청만 DB를 바꿀 수 있다."""
    return bool(TELEGRAM_CHAT_ID) and str(update.effective_chat.id) == str(TELEGRAM_CHAT_ID)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id
    if is_authorized(update):
        await update.message.reply_text("진단 에이전트 봇 연결됨. /stats 로 진단 정확도를 볼 수 있습니다.")
    else:
        await update.message.reply_text(
            f"이 채팅의 ID는 {chat_id} 입니다.\n.env의 TELEGRAM_CHAT_ID에 넣고 봇을 다시 실행하세요."
        )


async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_authorized(update):
        return
    await update.message.reply_text(format_stats(compute_stats(get_all_incidents())))


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not is_authorized(update):
        await query.answer("권한이 없습니다.")
        return
    try:
        reply, incident = apply_callback(query.data, datetime.now(timezone.utc).isoformat())
    except ValueError:
        await query.answer("알 수 없는 버튼입니다.")
        return
    await query.answer(reply)
    if incident is not None:
        await query.edit_message_reply_markup(to_markup(build_keyboard(incident)))


def build_app() -> Application:
    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("stats", stats))
    app.add_handler(CallbackQueryHandler(on_button))
    return app


def run_polling() -> None:
    if not TELEGRAM_BOT_TOKEN:
        raise SystemExit(".env에 TELEGRAM_BOT_TOKEN을 먼저 설정하세요 (BotFather에서 발급).")
    init_db()
    # run_polling은 현재 루프가 없으면 직접 만드는데, 그 과정이 이 PC에서 가끔 실패해 재시도 버전을 미리 넣어 둔다
    asyncio.set_event_loop(new_event_loop())
    build_app().run_polling()


if __name__ == "__main__":
    run_polling()
