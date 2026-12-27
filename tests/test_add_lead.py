"""add_lead: every rule from spec.md, section 5, enforced by the tool (spec.md, section 7, tests 8, 10, 11)."""
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import Lead, init_db, make_engine
from app.tools import add_lead, query_leads, registry

VALID = {"name": "רותם לוין", "phone": "052-123-4567", "service_type": "תכנון ועיצוב מלא",
         "property_type": "דירת קבלן", "email": "rotem@example.com", "source": "אינסטגרם",
         "estimated_value": 45000}


@pytest.fixture
def db(tmp_path):
    """A fresh database with only the 20 starting leads."""
    engine = make_engine(f"sqlite:///{tmp_path / 'add.db'}")
    init_db(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def count(db):
    return db.scalar(select(func.count()).select_from(Lead))


def add(db, **changes):
    tool_input = {**VALID, **changes}
    return add_lead.run({k: v for k, v in tool_input.items() if v is not ...}, db)


def test_valid_lead_adds_one_new_row_and_active_goes_to_16(db):
    r = add(db)
    assert r["added"] is True
    assert count(db) == 21
    lead = db.scalars(select(Lead).where(Lead.phone == "052-123-4567")).one()
    assert lead.stage == "פנייה חדשה"
    assert lead.created_on == datetime.now(ZoneInfo("Asia/Jerusalem")).date()
    assert lead.consultation_date is None
    assert lead.estimated_value == 45000
    assert query_leads.run({"metric": "count", "status": "active"}, db)["value"] == 16


@pytest.mark.parametrize("raw, expected", [
    ("+972 52-123 4567", "052-123-4567"),
    ("+972-052-123-4567", "052-123-4567"),
    ("972521234567", "052-123-4567"),
    ("00972521234567", "052-123-4567"),
    ("052 123 4567", "052-123-4567"),
    ("0521234567", "052-123-4567"),
    ("(052) 123-4567", "052-123-4567"),
    ("077-123-4567", "077-123-4567"),
    ("03-123-4567", "03-123-4567"),
    ("+972 3 123 4567", "03-123-4567"),
])
def test_phone_is_normalized(raw, expected):
    assert add_lead.normalize_phone(raw) == expected


def test_phone_with_972_is_saved_normalized(db):
    assert add(db, phone="972521234567")["lead"]["phone"] == "052-123-4567"


@pytest.mark.parametrize("raw", ["12345", "052-123-456", "052-123-45678", "+1 212 555 0100", "06-123-4567",
                                 "052-ABC-4567", "", "   "])
def test_invalid_phone_adds_nothing(db, raw):
    r = add(db, phone=raw)
    assert "error" in r
    assert count(db) == 20


@pytest.mark.parametrize("phone", ["050-000-0001", "+972-50-000-0001", "972500000001", "050 000 0001"])
def test_existing_phone_names_the_lead_and_stage_and_adds_nothing(db, phone):
    r = add(db, phone=phone)
    assert r["duplicate"] == {"name": "נועה כהן", "stage": "פנייה חדשה", "phone": "050-000-0001"}
    assert "נועה כהן" in r["error"] and "פנייה חדשה" in r["error"]
    assert count(db) == 20


def test_duplicate_in_a_late_stage_is_still_a_duplicate(db):
    r = add(db, phone="050-000-0016")
    assert r["duplicate"]["stage"] == "נסגר בהצלחה"
    assert count(db) == 20


@pytest.mark.parametrize("field", ["name", "phone", "service_type", "property_type"])
def test_missing_required_field_adds_nothing(db, field):
    r = add(db, **{field: ...})
    assert field in r["error"]
    assert count(db) == 20


@pytest.mark.parametrize("changes, words", [
    ({"service_type": "עיצוב מטבח"}, "ערך לא מוכר"),
    ({"property_type": "משרד"}, "ערך לא מוכר"),
    ({"source": "טיקטוק"}, "ערך לא מוכר"),
    ({"name": "א" * 81}, "80"),
    ({"email": "not-an-email"}, "מייל"),
    ({"estimated_value": -5}, "חיובי"),
    ({"estimated_value": 0}, "חיובי"),
    ({"estimated_value": "הרבה"}, "חיובי"),
    ({"stage": "נסגר בהצלחה"}, "אוטומטית"),
    ({"created_on": "2026-01-01"}, "אוטומטית"),
    ({"city": "חיפה"}, "שדה לא מוכר"),
])
def test_broken_rule_adds_nothing(db, changes, words):
    r = add(db, **changes)
    assert words in r["error"]
    assert count(db) == 20


def test_missing_value_stays_empty(db):
    r = add(db, estimated_value=..., email=..., source=...)
    assert r["added"] is True
    lead = db.scalars(select(Lead).where(Lead.phone == "052-123-4567")).one()
    assert lead.estimated_value is None
    assert lead.email is None and lead.source is None


def test_name_up_to_80_characters_is_fine(db):
    assert add(db, name="א" * 80)["added"] is True


def test_runs_through_the_registry_as_json(db):
    assert registry.TOOL_NAMES == {"query_leads", "add_lead"}
    r = json.loads(registry.execute("add_lead", dict(VALID), db))
    assert r["added"] is True
    again = json.loads(registry.execute("add_lead", dict(VALID), db))
    assert again["duplicate"]["name"] == "רותם לוין"
    assert count(db) == 21
