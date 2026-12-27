"""Model failures (spec.md, section 6; test 16): a clear Hebrew message, no partial reply,
and a lead saved whole or not at all. Also: a long tool result stays valid JSON."""
import json
import re

import anthropic
import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import agent as agent_module
from app.agent import ModelEvent
from app.config import ROOT
from app.costs import Usage
from app.db import Lead, Message, Run, init_db, make_engine
from app.main import app
from app.tools import registry
from tests.conftest import read_sse

NEW_LEAD = {"name": "מאיה לוי", "phone": "052-987-6543", "service_type": "פגישת ייעוץ ממוקדת",
            "property_type": "דירת קבלן", "estimated_value": 4200}


@pytest.fixture(autouse=True)
def _restore_model(client):
    original = app.state.model_client
    yield
    app.state.model_client = original


class FailingModel:
    """Plays scripted turns, then fails the way the real client can: mid-stream, after some text."""

    name = "fake"

    def __init__(self, turns, exc, text_before_failure=("חצי תשו", "בה שלא תישמר")):
        self.turns, self.exc, self.before = list(turns), exc, text_before_failure
        self.calls = 0

    def stream(self, *, system, messages, tools):
        self.calls += 1
        if self.turns:
            yield from self.turns.pop(0)
            return
        for piece in self.before:
            yield ModelEvent(type="text", text=piece)
        raise self.exc


def _request():
    return httpx.Request("POST", "https://api.anthropic.com/v1/messages")


def _status_error(cls, status):
    return cls("x", response=httpx.Response(status, request=_request()), body=None)


def _turn(client, model, message="שאלה"):
    app.state.model_client = model
    events = read_sse(client.post("/api/chat", json={"message": message}))
    return events, events[0]["conversation_id"]


def _leads(db):
    return db.scalar(select(func.count()).select_from(Lead))


def test_model_failing_mid_reply_shows_hebrew_and_saves_no_partial_reply(client, db, logged_in, monkeypatch):
    events, conv_id = _turn(client, FailingModel([], _status_error(anthropic.InternalServerError, 500)))
    texts = [e["text"] for e in events if e["type"] == "text"]
    assert texts == ["חצי תשו", "בה שלא תישמר"]  # it did start
    [error] = [e for e in events if e["type"] == "error"]
    assert error["message"] == f"{agent_module.MODEL_DOWN_TEXT} {agent_module.NOT_SAVED_TEXT}"
    assert events[-1]["type"] == "error"  # no "done" after a failure
    roles = [m.role for m in db.query(Message).filter_by(conversation_id=conv_id)]
    assert roles == ["user"]
    run = db.query(Run).filter_by(conversation_id=conv_id).one()
    assert run.status == "error" and run.error.startswith("InternalServerError")


@pytest.mark.parametrize("exc, text", [
    (_status_error(anthropic.RateLimitError, 429), agent_module.MODEL_BUSY_TEXT),
    (_status_error(anthropic.InternalServerError, 529), agent_module.MODEL_DOWN_TEXT),
    (_status_error(anthropic.APIStatusError, 503), agent_module.MODEL_DOWN_TEXT),
    (anthropic.APIConnectionError(request=_request()), agent_module.NO_CONNECTION_TEXT),
    (anthropic.APITimeoutError(request=_request()), agent_module.NO_CONNECTION_TEXT),
    (_status_error(anthropic.AuthenticationError, 401), agent_module.BAD_KEY_TEXT),
    (_status_error(anthropic.BadRequestError, 400), agent_module.REJECTED_TEXT),
    (RuntimeError("model stream ended without a final message"), agent_module.UNKNOWN_ERROR_TEXT),
])
def test_each_kind_of_failure_has_its_own_clear_message(exc, text):
    assert agent_module._friendly(exc) == text


def test_every_failure_message_is_hebrew_and_hides_the_raw_error():
    names = ("MODEL_BUSY_TEXT", "MODEL_DOWN_TEXT", "NO_CONNECTION_TEXT", "BAD_KEY_TEXT", "REJECTED_TEXT",
             "UNKNOWN_ERROR_TEXT", "NOT_SAVED_TEXT")
    for name in names:
        text = getattr(agent_module, name)
        assert re.search(r"[֐-׿]", text) and not re.search(r"[A-Za-z]", text), name
    secret = anthropic.BadRequestError("sk-ant-secret-looking detail", response=httpx.Response(400, request=_request()),
                                       body=None)
    assert "sk-ant" not in agent_module._error_message(secret, [])


def test_stream_that_ends_without_a_final_message_is_a_failure(client, db, logged_in, monkeypatch):
    class NoStop:
        name = "fake"

        def stream(self, **_):
            yield ModelEvent(type="text", text="נקטע")

    events, conv_id = _turn(client, NoStop())
    assert events[-1] == {"type": "error", "message": f"{agent_module.UNKNOWN_ERROR_TEXT} {agent_module.NOT_SAVED_TEXT}"}
    assert [m.role for m in db.query(Message).filter_by(conversation_id=conv_id)] == ["user"]


def test_lead_saved_before_the_failure_stays_whole_once_and_the_message_says_so(client, db, logged_in, monkeypatch):
    before = _leads(db)
    save = [ModelEvent(type="stop", stop_reason="tool_use", usage=Usage(10, 5),
                       content=[{"type": "tool_use", "id": "t1", "name": "add_lead", "input": NEW_LEAD}])]
    try:
        events, conv_id = _turn(client, FailingModel([save], anthropic.APIConnectionError(request=_request())),
                                message="כן, לשמור")
        assert _leads(db) == before + 1
        lead = db.scalar(select(Lead).where(Lead.phone == NEW_LEAD["phone"]))
        assert (lead.client_name, lead.service_type, lead.property_type, lead.estimated_value, lead.stage) == (
            "מאיה לוי", "פגישת ייעוץ ממוקדת", "דירת קבלן", 4200, "פנייה חדשה")
        [error] = [e for e in events if e["type"] == "error"]
        assert error["message"] == " ".join([agent_module.NO_CONNECTION_TEXT, agent_module.NOT_SAVED_TEXT,
                                             agent_module.LEAD_SAVED_TEXT.format(name="מאיה לוי")])
        assert [m.role for m in db.query(Message).filter_by(conversation_id=conv_id)] == ["user"]
        # Trying again cannot add it twice: the phone is already there.
        again = json.loads(registry.execute("add_lead", NEW_LEAD, db))
        assert "duplicate" in again and _leads(db) == before + 1
    finally:
        db.query(Lead).filter(Lead.phone == NEW_LEAD["phone"]).delete()
        db.commit()


def test_a_failure_while_saving_leaves_no_half_lead(tmp_path, monkeypatch):
    engine = make_engine(f"sqlite:///{tmp_path / 'half.db'}")
    init_db(engine)
    with Session(engine) as db:
        before = _leads(db)

        def broken_commit():
            db.flush()  # the row reaches the database...
            raise RuntimeError("disk went away")  # ...and the commit never happens

        monkeypatch.setattr(db, "commit", broken_commit)
        result = json.loads(registry.execute("add_lead", NEW_LEAD, db))
        assert result["error"].startswith("RuntimeError")
        monkeypatch.undo()
        assert _leads(db) == before
        assert db.scalar(select(Lead).where(Lead.phone == NEW_LEAD["phone"])) is None
    engine.dispose()


# ---------- long tool results ----------

def _lead(i):
    return {"name": f"ליד {i}", "phone": f"050-000-{i:04d}", "stage": "פנייה חדשה", "service_type": "יום קניות מרוכז",
            "property_type": "שיפוץ כולל", "source": None, "estimated_value": 1000 + i,
            "inquiry_date": "2026-11-01", "consultation_date": None, "email": f"lead{i}@example.com"}


def test_long_list_is_shortened_into_valid_json_with_exact_totals():
    big = {"metric": "list", "filters": {"status": "all"}, "period": {"all": "כל התקופה"},
           "count": 400, "leads": [_lead(i) for i in range(400)]}
    text = registry._fit(big)
    assert len(text) <= registry.MAX_RESULT_CHARS
    result = json.loads(text)  # valid JSON, not a cut-off string
    shown = len(result["leads"])
    assert 0 < shown < 400
    assert result["count"] == 400
    assert result["leads"] == big["leads"][:shown]  # whole leads, in order
    assert result["truncated"] == f"התוצאה קוצרה: מוצגים {shown} מתוך 400 ברשימה leads. המספרים האחרים בתוצאה מלאים."
    # As many as fit: one more would not.
    one_more = {**result, "leads": big["leads"][:shown + 1]}
    assert len(json.dumps(one_more, ensure_ascii=False)) > registry.MAX_RESULT_CHARS


def test_long_groups_are_shortened_too():
    groups = [{"key": f"קבוצה {i}" * 5, "value": i} for i in range(2000)]
    result = json.loads(registry._fit({"metric": "count", "value": 2000, "groups": groups}))
    assert result["value"] == 2000 and 0 < len(result["groups"]) < 2000
    assert "מתוך 2000 ברשימה groups" in result["truncated"]


def test_a_result_with_nothing_to_drop_becomes_a_clear_error():
    result = json.loads(registry._fit({"note": "א" * (registry.MAX_RESULT_CHARS + 10)}))
    assert result == {"error": "התוצאה ארוכה מדי. אפשר לצמצם את השאלה עם מסננים, או לבקש ספירה במקום רשימה."}


def test_a_short_result_is_left_as_it_is():
    small = {"metric": "count", "value": 15}
    assert registry._fit(small) == json.dumps(small, ensure_ascii=False)


def test_ui_replaces_a_partial_reply_with_the_error():
    js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
    assert "const showError = (message) => { full = `**שגיאה:** ${message}`;" in js
