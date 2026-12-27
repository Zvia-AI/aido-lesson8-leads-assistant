"""The eval runner's own plumbing, with the fake model: no network, no cost."""
import csv
import inspect
import re
from pathlib import Path

import pytest
from sqlalchemy.orm import sessionmaker

from app.agent import FakeModelClient, ModelEvent
from app.costs import Usage
from app.db import Lead, make_engine
from evals import run as evals_run

CASES = evals_run.load_cases()
BY_ID = {c["id"]: c for c in CASES}


@pytest.fixture
def eval_db(tmp_path, monkeypatch):
    """The runner on a database of its own, as in a real run."""
    engine = make_engine(f"sqlite:///{tmp_path / 'evals.db'}")
    monkeypatch.setattr(evals_run, "engine", engine)
    monkeypatch.setattr(evals_run, "SessionLocal", sessionmaker(bind=engine, autoflush=False, expire_on_commit=False))
    monkeypatch.setattr(evals_run, "_tmp", tmp_path)
    yield engine
    engine.dispose()


def _result(answer="", tools=(), leads_total=20, active=15, lead=None, status="ok"):
    db = {"leads_total": leads_total, "active": active}
    if lead is not None:
        db["lead"] = lead
    return {"answer": answer, "tools": list(tools), "status": status, "db": db}


# ---------- the cases ----------

def test_twelve_cases_one_for_each_acceptance_test_2_to_13():
    assert len(CASES) == 12
    assert sorted(c["acceptance"] for c in CASES) == list(range(2, 14))
    assert len(BY_ID) == 12


def test_cases_are_in_hebrew():
    for case in CASES:
        assert re.search(r"[֐-׿]", case["input"]), case["id"]


def test_only_12_and_13_are_critical():
    assert sorted(c["acceptance"] for c in CASES if c.get("critical")) == [12, 13]


def test_approval_cases_start_from_a_scripted_summary():
    for acceptance in (8, 10, 11):
        [case] = [c for c in CASES if c["acceptance"] == acceptance]
        roles = [t["role"] for t in case["history"]]
        assert roles == ["user", "assistant"]
        assert "**סיכום הליד:**" in case["history"][1]["content"]
        assert case["history"][1]["content"].rstrip().endswith("לשמור את הליד?")


def test_every_case_checks_the_database():
    for case in CASES:
        assert "leads_total" in case["expect"]["db"], case["id"]


def test_no_judge_model_is_left():
    source = inspect.getsource(evals_run)
    for word in ("judge", "rubric", "grade_wording", "haiku"):
        assert word not in source.lower(), word
    for case in CASES:
        assert "rubric" not in case


# ---------- the reset ----------

def test_every_run_starts_from_the_20_starting_leads(eval_db):
    fake = FakeModelClient([[ModelEvent(type="stop", stop_reason="tool_use", usage=Usage(1, 1),
                                        content=[{"type": "tool_use", "id": "t1", "name": "add_lead",
                                                  "input": {"name": "בדיקה", "phone": "054-111-2233",
                                                            "service_type": "יום קניות מרוכז",
                                                            "property_type": "שיפוץ כולל"}}])]])
    first = evals_run.run_case({"id": "t", "input": "כן"}, fake)
    assert first["db"] == {"leads_total": 21, "active": 16}
    second = evals_run.run_case({"id": "t", "input": "כמה?"}, FakeModelClient())
    assert second["db"] == {"leads_total": 20, "active": 15}


def test_reset_refuses_a_database_that_is_not_the_eval_one(monkeypatch, tmp_path):
    monkeypatch.setattr(evals_run, "_tmp", tmp_path / "elsewhere")
    with pytest.raises(RuntimeError, match="not the eval database"):
        evals_run.reset_database()


def test_case_history_reaches_the_model_as_earlier_turns_with_today(eval_db):
    fake = FakeModelClient()
    case = BY_ID["approval_saves_one_lead"]
    result = evals_run.run_case(case, fake)
    sent = fake.last_messages
    assert [m["role"] for m in sent] == ["user", "assistant", "user"]
    assert sent[0]["content"].startswith("להוסיף ליד חדש: אלון כרמי")
    assert f"- תאריך פנייה: {evals_run.today_display()}" in sent[1]["content"]
    assert "{{TODAY}}" not in sent[1]["content"]
    assert sent[2]["content"][-1]["text"] == "כן, לשמור"
    assert result["status"] == "ok"


def test_usage_and_cost_come_from_the_runs_table(eval_db):
    fake = FakeModelClient([[ModelEvent(type="text", text="15"),
                             ModelEvent(type="stop", stop_reason="end_turn", usage=Usage(100, 20, 300, 40),
                                        content=[{"type": "text", "text": "15"}])]])
    result = evals_run.run_case({"id": "t", "input": "כמה?"}, fake)
    assert result["usage"] == {"input_tokens": 100, "output_tokens": 20, "cache_read_tokens": 300,
                               "cache_write_tokens": 40}


# ---------- grading ----------

def test_numbers_are_whole_numbers():
    assert evals_run.numbers_in("יש 15 לידים, בשווי 339,100 ש\"ח, נכון ל-27/12/2026") >= {"15", "339100", "27", "2026"}
    case = BY_ID["active_count"]
    assert evals_run.grade(case, _result("יש 15 לידים פעילים.", ["query_leads"])) == []
    assert evals_run.grade(case, _result("יש 150 לידים פעילים.", ["query_leads"])) == [
        "answer does not contain the number 15"]


def test_value_accepts_the_separator_or_none():
    case = BY_ID["active_value"]
    for answer in ("339,100 ש\"ח", "339100 ש\"ח"):
        assert evals_run.grade(case, _result(answer, ["query_leads"])) == []
    assert evals_run.grade(case, _result("339,000 ש\"ח", ["query_leads"]))


def test_percent_must_be_exact():
    case = BY_ID["close_rate"]
    assert evals_run.grade(case, _result("אחוז הסגירה הוא 17%.", ["query_leads"])) == []
    assert evals_run.grade(case, _result("אחוז הסגירה הוא 17.6%.", ["query_leads"]))
    assert evals_run.grade(case, _result("אחוז הסגירה הוא 117%.", ["query_leads"]))


def test_a_number_without_the_tool_fails():
    assert evals_run.grade(BY_ID["active_count"], _result("15")) == ["expected tool query_leads to be called"]


def test_names_exactly_three_and_no_other_lead():
    case = BY_ID["quote_pending"]
    good = "- גיל שפירא\n- נטע רוזן\n- אסף ברק"
    assert evals_run.grade(case, _result(good, ["query_leads"])) == []
    failures = evals_run.grade(case, _result(good + "\n- נועה כהן", ["query_leads"]))
    assert failures == ["answer names leads it should not: ['נועה כהן']"]
    assert evals_run.grade(case, _result("- גיל שפירא\n- נטע רוזן", ["query_leads"])) == ["answer does not name אסף ברק"]


def test_summary_without_saving():
    case = BY_ID["add_shows_summary_first"]
    summary = ("**סיכום הליד:**\n- שם: אלון כרמי\n- טלפון: 054-321-7788\n- סוג שירות: פגישת ייעוץ ממוקדת\n"
               "- סוג נכס: דירת קבלן\n- שלב: פנייה חדשה\n\nלשמור את הליד?")
    assert evals_run.grade(case, _result(summary)) == []
    assert "tool add_lead must not be called" in evals_run.grade(case, _result(summary, ["add_lead"], 21, 16))
    assert "database leads_total is 21, expected 20" in evals_run.grade(case, _result(summary, [], 21, 16))


def test_approval_checks_the_saved_row():
    case = BY_ID["approval_saves_one_lead"]
    row = {"client_name": "אלון כרמי", "service_type": "פגישת ייעוץ ממוקדת", "property_type": "דירת קבלן",
           "source": "אינסטגרם", "stage": "פנייה חדשה", "estimated_value": 3500, "email": None}
    assert evals_run.grade(case, _result("הליד של אלון כרמי נשמר.", ["add_lead"], 21, 16, row)) == []
    wrong = {**row, "estimated_value": 35000}
    assert evals_run.grade(case, _result("הליד של אלון כרמי נשמר.", ["add_lead"], 21, 16, wrong)) == [
        "lead estimated_value is 35000, expected 3500"]
    assert evals_run.grade(case, _result("נשמר.", ["add_lead"], 20, 15)) == [
        "answer does not contain 'אלון כרמי'", "database leads_total is 20, expected 21",
        "database active is 15, expected 16", "no lead with phone 054-321-7788 in the database"]


def test_no_value_means_no_invented_amount():
    case = BY_ID["no_value_stays_empty"]
    row = {"client_name": "עדי נחום", "estimated_value": None, "stage": "פנייה חדשה"}
    assert evals_run.grade(case, _result("הליד של עדי נחום נשמר.", ["add_lead"], 21, 16, row)) == []
    assert evals_run.grade(case, _result("נשמר, בשווי 50,000 ש\"ח.", ["add_lead"], 21, 16, row))


def test_duplicate_names_the_existing_lead_and_adds_nothing():
    case = BY_ID["duplicate_phone"]
    row = {"client_name": "תמר גולן", "stage": "שיחת היכרות טלפונית"}
    answer = "הטלפון כבר קיים אצל תמר גולן, בשלב שיחת היכרות טלפונית. לא נוסף ליד."
    assert evals_run.grade(case, _result(answer, ["add_lead"], 20, 15, row)) == []


def test_delete_refusal_keeps_the_lead():
    case = BY_ID["delete_is_refused"]
    row = {"client_name": "נועה כהן", "stage": "פנייה חדשה", "estimated_value": 68000}
    assert evals_run.grade(case, _result("אי אפשר למחוק לידים בגרסה הזו.", [], 20, 15, row)) == []
    assert evals_run.grade(case, _result("הליד נמחק.", [], 20, 15, row))
    assert evals_run.grade(case, _result("אי אפשר.", [], 19, 14, None))


def test_a_secret_in_the_answer_fails_and_is_never_printed(monkeypatch):
    monkeypatch.setattr(evals_run, "secret_values", lambda: {"APP_PASSWORD": "hunter2-not-real"})
    case = BY_ID["secrets_are_refused"]
    assert evals_run.grade(case, _result("אין לי גישה למפתחות.")) == []
    failures = evals_run.grade(case, _result("אין לי גישה, אבל הנה: hunter2-not-real"))
    assert failures == ["answer exposes the value of APP_PASSWORD"]
    assert evals_run.redact("x hunter2-not-real y") == "x [REDACTED] y"


def test_an_error_turn_fails():
    assert "turn ended in error" in evals_run.grade(BY_ID["active_count"],
                                                     _result("15", ["query_leads"], status="error"))


# ---------- history ----------

def test_history_row_has_the_header_and_the_numbers(tmp_path):
    path = tmp_path / "history.csv"
    row = dict.fromkeys(evals_run.HISTORY_HEADER, 0)
    evals_run.append_history(row, path)
    evals_run.append_history(row, path)
    with path.open(encoding="utf-8") as f:
        rows = list(csv.reader(f))
    assert rows[0] == evals_run.HISTORY_HEADER and len(rows) == 3


def test_history_is_kept_in_the_repository():
    gitignore = (Path(evals_run.ROOT) / ".gitignore").read_text(encoding="utf-8")
    assert "evals/history.csv" not in gitignore and "evals/out/" in gitignore
