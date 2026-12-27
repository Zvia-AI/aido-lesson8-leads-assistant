"""The limits (spec.md, section 6; tests 14 and 15): message length, messages per hour
and the daily budget. Each is refused in Hebrew before the model is called, and a reply
that already started always finishes."""
import dataclasses
import re

import pytest

from app import agent as agent_module
from app import limits
from app.agent import FakeModelClient, ModelEvent
from app.config import ROOT
from app.costs import Usage
from app.db import Conversation, Message, Run, User
from app.limits import local_day_start_utc, messages_last_hour, minutes_until_free, spend_today_usd
from app.main import app
from tests.conftest import read_sse

HEBREW = re.compile(r"[֐-׿]")


def _user(db, name="tester"):
    return db.query(User).filter_by(name=name).one()


def _user_messages(db, user):
    return db.query(Message).filter_by(user_id=user.id, role="user").count()


@pytest.fixture
def full_hour(db, logged_in):
    """Thirty messages from this user in the last hour; removed afterwards."""
    user = _user(db)
    conv = Conversation(user_id=user.id, title="limits")
    db.add(conv)
    db.commit()
    for i in range(30 - messages_last_hour(db, user.id)):
        db.add(Message(conversation_id=conv.id, user_id=user.id, role="user", content=f"m{i}"))
    db.commit()
    yield user
    db.query(Message).filter_by(conversation_id=conv.id).delete()
    db.commit()


@pytest.fixture
def spent(db):
    """Record spending today; every row added is removed afterwards."""
    rows = []

    def add(usd):
        run = Run(model="fake", status="ok", cost_usd=usd)
        db.add(run)
        db.commit()
        rows.append(run.id)

    yield add
    db.query(Run).filter(Run.id.in_(rows)).delete()
    db.commit()


# ---------- 14. messages per hour ----------

def test_31st_message_in_the_hour_is_refused_in_hebrew_without_the_model(client, db, full_hour, fake):
    before = _user_messages(db, full_hour)
    r = client.post("/api/chat", json={"message": "עוד אחת"})
    assert r.status_code == 429
    detail = r.json()["detail"]
    assert detail.startswith("נשלחו 30 הודעות בשעה האחרונה, וזו המגבלה. אפשר לשלוח שוב בעוד ")
    assert detail.endswith(" דקות.")
    assert fake.calls == 0
    assert _user_messages(db, full_hour) == before  # a refused message is not saved


def test_the_30th_message_still_goes_through(client, db, logged_in, fake):
    user = _user(db)
    conv = Conversation(user_id=user.id, title="limits")
    db.add(conv)
    db.commit()
    for i in range(29 - messages_last_hour(db, user.id)):
        db.add(Message(conversation_id=conv.id, user_id=user.id, role="user", content=f"m{i}"))
    db.commit()
    try:
        r = client.post("/api/chat", json={"message": "השלושים"})
        assert r.status_code == 200 and fake.calls == 1
    finally:
        db.query(Message).filter_by(user_id=user.id).delete()
        db.commit()


def test_wait_time_counts_from_the_oldest_message_of_the_hour(db, full_hour):
    assert 1 <= minutes_until_free(db, full_hour.id) <= 60


# ---------- message length ----------

def test_message_over_1000_characters_is_refused_in_hebrew_without_the_model(client, db, logged_in, fake):
    user = _user(db)
    before = _user_messages(db, user)
    r = client.post("/api/chat", json={"message": "א" * 1001})
    assert r.status_code == 413
    assert r.json()["detail"] == "ההודעה ארוכה מדי: 1,001 תווים, והמגבלה היא 1,000. אפשר לקצר ולשלוח שוב."
    assert fake.calls == 0
    assert _user_messages(db, user) == before


def test_message_of_exactly_1000_characters_is_accepted(client, db, logged_in, fake):
    r = client.post("/api/chat", json={"message": "א" * 1000})
    assert r.status_code == 200 and fake.calls == 1
    db.query(Message).filter_by(user_id=_user(db).id).delete()
    db.commit()


def test_ui_has_the_same_1000_character_limit_and_checks_before_sending():
    index = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
    assert limits.MAX_MESSAGE_CHARS == 1000
    assert 'maxlength="1000"' in index
    assert "const MAX_CHARS = 1000;" in js
    submit = js.split('$("composer").addEventListener("submit"', 1)[1]
    assert submit.index("text.length > MAX_CHARS") < submit.index('fetch("/api/chat"')
    too_long = re.search(r"const TOO_LONG = .*;", js).group(0)
    assert "ההודעה ארוכה מדי" in too_long and "אפשר לקצר ולשלוח שוב" in too_long


# ---------- 15. the daily budget ----------

def test_message_after_the_daily_budget_is_refused_in_hebrew_without_the_model(client, db, logged_in, fake, spent):
    spent(1.00)
    assert spend_today_usd(db) >= 1.0
    r = client.post("/api/chat", json={"message": "שלום"})
    assert r.status_code == 402
    assert r.json()["detail"] == "התקציב היומי נוצל, אפשר להמשיך מחר."
    assert fake.calls == 0


def test_a_reply_that_started_always_finishes_and_only_the_next_message_is_refused(client, db, logged_in, spent,
                                                                                    monkeypatch):
    class PricedFake(FakeModelClient):
        name = "anthropic"

    monkeypatch.setattr(agent_module, "settings", dataclasses.replace(agent_module.settings, model="claude-sonnet-5-6"))
    spent(0.99 - spend_today_usd(db))
    reply = "תשובה שלמה, גם אחרי שהתקציב עבר את המגבלה."
    # 5,000 output tokens cost 0.05 USD: the turn crosses the cap while it runs.
    app.state.model_client = PricedFake([[ModelEvent(type="text", text=reply[:10]), ModelEvent(type="text", text=reply[10:]),
                                          ModelEvent(type="stop", stop_reason="end_turn", usage=Usage(0, 5000),
                                                     content=[{"type": "text", "text": reply}])]])
    events = read_sse(client.post("/api/chat", json={"message": "שאלה"}))
    assert events[-1]["type"] == "done" and events[-1]["status"] == "ok"
    assert "".join(e["text"] for e in events if e["type"] == "text") == reply
    conv_id = events[0]["conversation_id"]
    saved = db.query(Message).filter_by(conversation_id=conv_id, role="assistant").one()
    assert saved.content == reply
    run = db.query(Run).filter_by(conversation_id=conv_id).one()
    try:
        assert spend_today_usd(db) >= 1.0
        nxt = client.post("/api/chat", json={"message": "ועוד שאלה"})
        assert nxt.status_code == 402
        assert nxt.json()["detail"] == "התקציב היומי נוצל, אפשר להמשיך מחר."
        assert app.state.model_client.calls == 1
    finally:
        db.delete(run)
        db.commit()
        db.query(Message).filter_by(user_id=_user(db).id).delete()
        db.commit()


def test_every_limit_message_is_hebrew():
    for text in (limits.TOO_LONG_TEXT.format(length=1001, limit=1000), limits.RATE_LIMIT_TEXT.format(used=30, minutes=5),
                 limits.DAILY_CAP_TEXT):
        assert HEBREW.search(text) and not re.search(r"[A-Za-z]", text)


def test_day_start_is_midnight_in_business_timezone():
    start = local_day_start_utc()
    assert start.tzinfo is None
    # Asia/Jerusalem is UTC+2 or UTC+3, so local midnight is 21:00 or 22:00 UTC the day before.
    assert start.hour in (21, 22)
