import pytest

from src.bot import notify


@pytest.fixture(autouse=True)
def sent_messages(monkeypatch):
    """모든 테스트에서 텔레그램 실제 전송을 막고, 보내려던 메시지를 기록한다.

    .env에 실제 토큰이 있어도 테스트가 메시지를 보내지 않게 한다.
    """
    sent = []

    def fake_send(text, keyboard=None):
        sent.append({"text": text, "keyboard": keyboard or []})
        return True

    monkeypatch.setattr(notify, "send", fake_send)
    return sent
