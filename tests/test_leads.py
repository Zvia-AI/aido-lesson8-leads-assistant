"""Ticket #3: the leads table and the 20 starting leads from data/leads.csv."""
from datetime import date

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import Lead, init_db, make_engine

CLOSED_STAGES = ("נסגר בהצלחה", "לא רלוונטי")


@pytest.fixture
def engine(tmp_path):
    """A separate, empty database for each test."""
    eng = make_engine(f"sqlite:///{tmp_path / 'leads.db'}")
    yield eng
    eng.dispose()


def _count(db, *where):
    return db.scalar(select(func.count()).select_from(Lead).where(*where))


def test_first_start_loads_20_leads_15_active(engine):
    assert init_db(engine)["leads_seeded"] == 20
    with Session(engine) as db:
        assert _count(db) == 20
        assert _count(db, Lead.stage.not_in(CLOSED_STAGES)) == 15


def test_second_start_does_not_duplicate(engine):
    init_db(engine)
    assert init_db(engine)["leads_seeded"] == 0
    with Session(engine) as db:
        assert _count(db) == 20


def test_phone_is_unique(engine):
    init_db(engine)
    with Session(engine) as db:
        existing = db.scalars(select(Lead).limit(1)).one()
        db.add(Lead(client_name="ליד כפול", phone=existing.phone, service_type=existing.service_type,
                    property_type=existing.property_type, stage="פנייה חדשה", created_on=date(2026, 12, 27)))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
        assert _count(db) == 20


def test_fields_load_with_their_types(engine):
    init_db(engine)
    with Session(engine) as db:
        noa = db.scalars(select(Lead).where(Lead.phone == "050-000-0001")).one()
        assert noa.client_name == "נועה כהן"
        assert noa.estimated_value == 68000
        assert noa.created_on == date(2026, 11, 14)
        assert noa.consultation_date is None
        assert _count(db, Lead.consultation_date.is_not(None)) == 11
