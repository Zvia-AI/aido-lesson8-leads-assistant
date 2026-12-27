"""add_lead: save one new lead. The tool, not the model, enforces every rule in spec.md, section 5.

Checks, in order: no unknown fields, all required fields, name length, phone,
closed lists, email, value. Then, in one transaction: the normalized phone must
not exist yet, and the lead is saved whole or not at all. Stage, inquiry date
and consultation date are always set here, never taken from the model.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import settings
from ..db import Lead
from ..leads_rules import NEW_STAGE, PROPERTY_TYPES, SERVICE_TYPES, SOURCES

MAX_NAME = 80
MAX_EMAIL = 120
REQUIRED = ("name", "phone", "service_type", "property_type")
OPTIONAL = ("email", "source", "estimated_value")
AUTOMATIC = ("stage", "inquiry_date", "consultation_date", "created_on")
_PHONE_JUNK = re.compile(r"[\s\-().]")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_LANDLINE_PREFIXES = ("02", "03", "04", "08", "09")

TOOL = {
    "name": "add_lead",
    "description": (
        "Save one new lead. Call it only after you showed the user a summary of all the fields and the user "
        "approved it in a later message. The tool checks every rule: required fields, an Israeli phone number "
        "(normalized, so +972 and 972 are fine), the closed lists and a positive value. Stage is always "
        "'פנייה חדשה' and the inquiry date is today. A phone that already exists is not added: the result names "
        "the existing lead and its stage. Leave estimated_value out when the user did not say it."
    ),
    "input_schema": {
        "type": "object",
        "additionalProperties": False,
        "required": list(REQUIRED),
        "properties": {
            "name": {"type": "string", "description": f"Client name, up to {MAX_NAME} characters"},
            "phone": {"type": "string", "description": "Israeli phone number, as the user wrote it"},
            "service_type": {"type": "string", "enum": list(SERVICE_TYPES)},
            "property_type": {"type": "string", "enum": list(PROPERTY_TYPES)},
            "email": {"type": "string"},
            "source": {"type": "string", "enum": list(SOURCES)},
            "estimated_value": {"type": "integer", "minimum": 1, "description": "ILS. Only if the user said it."},
        },
    },
}


class LeadError(ValueError):
    """A rule the lead breaks. Nothing is saved."""


def normalize_phone(raw: Any) -> str:
    """An Israeli number in the studio's format: 050-123-4567 for mobile and 07X, 03-123-4567 for landlines."""
    if not isinstance(raw, str) or not raw.strip():
        raise LeadError("חסר מספר טלפון.")
    number = _PHONE_JUNK.sub("", raw.strip())
    for prefix in ("+972", "00972", "972"):  # the country code replaces the leading 0
        if number.startswith(prefix) and (prefix != "972" or len(number) >= 11):
            number = number[len(prefix):]
            number = number[1:] if number.startswith("0") else number  # "+972 050..." keeps no extra 0
            break
    else:
        if not number.startswith("0"):
            raise LeadError(f"מספר הטלפון לא תקין: {raw!r}.")
        number = number[1:]
    if not number.isdigit():
        raise LeadError(f"מספר הטלפון לא תקין: {raw!r}.")
    digits = "0" + number
    if len(digits) == 10 and digits[:2] in ("05", "07"):
        return f"{digits[:3]}-{digits[3:6]}-{digits[6:]}"
    if len(digits) == 9 and digits[:2] in _LANDLINE_PREFIXES:
        return f"{digits[:2]}-{digits[2:5]}-{digits[5:]}"
    raise LeadError(f"מספר הטלפון לא תקין: {raw!r}. צריך נייד (05X) או קווי ישראלי.")


def _text(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise LeadError(f"הערך {value!r} צריך להיות טקסט.")
    return value.strip() or None


def _validate(tool_input: dict[str, Any]) -> dict[str, Any]:
    automatic = [k for k in tool_input if k in AUTOMATIC]
    if automatic:
        raise LeadError(f"השדות {', '.join(automatic)} נקבעים אוטומטית: שלב 'פנייה חדשה', תאריך פנייה היום, ייעוץ ריק.")
    unknown = [k for k in tool_input if k not in REQUIRED + OPTIONAL]
    if unknown:
        raise LeadError(f"שדה לא מוכר: {', '.join(unknown)}. השדות האפשריים: {', '.join(REQUIRED + OPTIONAL)}.")

    lead = {k: _text(tool_input.get(k)) for k in ("name", "phone", "service_type", "property_type", "email", "source")}
    missing = [k for k in REQUIRED if not lead[k]]
    if missing:
        raise LeadError(f"חסרים שדות חובה: {', '.join(missing)}.")

    if len(lead["name"]) > MAX_NAME:
        raise LeadError(f"השם ארוך מ-{MAX_NAME} תווים.")
    lead["phone"] = normalize_phone(lead["phone"])
    for field, allowed in (("service_type", SERVICE_TYPES), ("property_type", PROPERTY_TYPES), ("source", SOURCES)):
        if lead[field] is not None and lead[field] not in allowed:
            raise LeadError(f"ערך לא מוכר בשדה {field}: {lead[field]!r}. הערכים האפשריים: {', '.join(allowed)}.")
    if lead["email"] is not None and (len(lead["email"]) > MAX_EMAIL or not _EMAIL.match(lead["email"])):
        raise LeadError(f"כתובת המייל לא תקינה: {lead['email']!r}.")

    value = tool_input.get("estimated_value")
    if value is not None:
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise LeadError(f"השווי המשוער צריך להיות סכום חיובי שלם בש\"ח, ולא {value!r}.")
    lead["estimated_value"] = value
    return lead


def _duplicate(existing: Lead) -> dict[str, Any]:
    return {
        "error": f"הטלפון כבר קיים אצל {existing.client_name}, בשלב '{existing.stage}'. הליד לא נוסף.",
        "duplicate": {"name": existing.client_name, "stage": existing.stage, "phone": existing.phone},
    }


def run(tool_input: dict[str, Any], db: Session) -> dict[str, Any]:
    try:
        fields = _validate(tool_input or {})
    except LeadError as exc:
        return {"error": str(exc)}

    existing = db.scalar(select(Lead).where(Lead.phone == fields["phone"]))
    if existing is not None:
        return _duplicate(existing)

    lead = Lead(
        client_name=fields["name"], phone=fields["phone"], email=fields["email"],
        service_type=fields["service_type"], property_type=fields["property_type"], source=fields["source"],
        stage=NEW_STAGE, estimated_value=fields["estimated_value"],
        created_on=datetime.now(ZoneInfo(settings.timezone)).date(), consultation_date=None,
    )
    try:
        db.add(lead)
        db.commit()
    except IntegrityError:  # the same phone was saved a moment ago by another request
        db.rollback()
        existing = db.scalar(select(Lead).where(Lead.phone == fields["phone"]))
        return _duplicate(existing) if existing else {"error": "הליד לא נשמר. אפשר לנסות שוב."}

    return {"added": True, "lead": {
        "id": lead.id, "name": lead.client_name, "phone": lead.phone, "email": lead.email,
        "service_type": lead.service_type, "property_type": lead.property_type, "source": lead.source,
        "stage": lead.stage, "estimated_value": lead.estimated_value,
        "inquiry_date": lead.created_on.isoformat(), "consultation_date": None,
    }}
