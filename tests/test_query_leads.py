"""query_leads: exact answers from the 20 starting leads (spec.md, section 7, tests 2 to 6)."""
import json

import pytest
from sqlalchemy.orm import Session

from app.db import init_db, make_engine
from app.tools import query_leads, registry


@pytest.fixture
def db(tmp_path):
    """A fresh database with only the 20 starting leads."""
    engine = make_engine(f"sqlite:///{tmp_path / 'query.db'}")
    init_db(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def q(db, **tool_input):
    return query_leads.run(tool_input, db)


def test_active_leads_are_15(db):
    assert q(db, metric="count", status="active")["value"] == 15


def test_total_value_of_active_leads_is_339100(db):
    r = q(db, metric="sum_value", status="active")
    assert r["value"] == 339_100
    assert r["currency"] == "ILS"


def test_close_rate_is_17_percent(db):
    # 3 won out of 18 that are not irrelevant = 16.67%, rounded to 17.
    assert q(db, metric="close_rate")["value"] == 17


def test_three_leads_wait_for_a_quote(db):
    r = q(db, metric="list", stage="הצעת מחיר בהמתנה")
    assert r["count"] == 3
    assert sorted(lead["name"] for lead in r["leads"]) == sorted(["גיל שפירא", "נטע רוזן", "אסף ברק"])


def test_nine_leads_came_in_november_2026(db):
    r = q(db, metric="count", inquiry_date_from="2026-11-01", inquiry_date_to="2026-11-30")
    assert r["value"] == 9
    assert r["period"] == {"inquiry_date": "2026-11-01 עד 2026-11-30"}


def test_consultation_date_filter(db):
    # Consultations held in November 2026: leads 09, 10, 11, 12 and 15.
    r = q(db, metric="count", consultation_date_from="2026-11-01", consultation_date_to="2026-11-30")
    assert r["value"] == 5
    assert "consultation_date" in r["period"]


def test_group_by_stage_keeps_the_spec_order(db):
    r = q(db, metric="count", group_by="stage")
    assert [(g["key"], g["value"]) for g in r["groups"]] == [
        ("פנייה חדשה", 4), ("שיחת היכרות טלפונית", 4), ("פגישת ייעוץ בשטח (בתשלום)", 4),
        ("הצעת מחיר בהמתנה", 3), ("נסגר בהצלחה", 3), ("לא רלוונטי", 2)]
    assert r["value"] == 20


def test_group_by_inquiry_month(db):
    r = q(db, metric="count", group_by="inquiry_month")
    assert {g["key"]: g["value"] for g in r["groups"]}["2026-11"] == 9


def test_filters_combine(db):
    r = q(db, metric="sum_value", source="אינסטגרם", status="active")
    assert r["value"] == 3200 + 18500 + 54000 + 650


def test_no_period_says_all_dates(db):
    assert q(db, metric="count")["period"] == {"all": "כל התאריכים"}


@pytest.mark.parametrize("tool_input, words", [
    ({"metric": "average"}, "מדד לא מוכר"),
    ({}, "מדד לא מוכר"),
    ({"metric": "count", "city": "תל אביב"}, "שדה לא מוכר"),
    ({"metric": "count", "stage": "סגור"}, "ערך לא מוכר"),
    ({"metric": "count", "source": "טיקטוק"}, "ערך לא מוכר"),
    ({"metric": "count", "status": "open"}, "סטטוס לא מוכר"),
    ({"metric": "count", "group_by": "city"}, "חלוקה לא מוכרת"),
    ({"metric": "list", "group_by": "stage"}, "אי אפשר לחלק רשימה"),
    ({"metric": "count", "inquiry_date_from": "01/11/2026"}, "YYYY-MM-DD"),
    ({"metric": "count", "inquiry_date_from": "2026-02-30"}, "לא קיים"),
    ({"metric": "count", "inquiry_date_from": "2026-12-01", "inquiry_date_to": "2026-11-01"}, "הפוך"),
    ({"metric": "list", "limit": 0}, "limit"),
])
def test_unknown_metric_field_or_value_is_a_clear_error(db, tool_input, words):
    r = q(db, **tool_input)
    assert set(r) == {"error"}
    assert words in r["error"]


def test_unknown_value_error_lists_the_allowed_values(db):
    assert "המלצה מלקוח עבר" in q(db, metric="count", source="טיקטוק")["error"]


def test_runs_through_the_registry_as_json(db):
    assert "query_leads" in registry.TOOL_NAMES
    r = json.loads(registry.execute("query_leads", {"metric": "count", "status": "active"}, db))
    assert r["value"] == 15
    assert "error" in json.loads(registry.execute("drop_leads", {}, db))
