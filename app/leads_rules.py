"""The lead rules from spec.md, section 5: closed lists, stages and definitions.

One place for both tools, so query_leads and add_lead never disagree.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

SERVICE_TYPES = (
    "תכנון ועיצוב מלא",
    "הלבשת הבית (Home Styling)",
    "חבילת שינויי דיירים",
    "יום קניות מרוכז",
    "פגישת ייעוץ ממוקדת",
)
PROPERTY_TYPES = (
    "דירת קבלן",
    "שיפוץ כולל",
    "בית פרטי / וילה",
    "חלל מסחרי / קליניקה",
    "ריענון חלל בודד",
)
SOURCES = ("אינסטגרם", "המלצה מלקוח עבר", "אתר הסטודיו", "פייסבוק")
STAGES = (
    "פנייה חדשה",
    "שיחת היכרות טלפונית",
    "פגישת ייעוץ בשטח (בתשלום)",
    "הצעת מחיר בהמתנה",
    "נסגר בהצלחה",
    "לא רלוונטי",
)

NEW_STAGE = "פנייה חדשה"
WON_STAGE = "נסגר בהצלחה"
IRRELEVANT_STAGE = "לא רלוונטי"
CLOSED_STAGES = (WON_STAGE, IRRELEVANT_STAGE)  # an active lead is in any other stage


def is_active(stage: str) -> bool:
    return stage not in CLOSED_STAGES


def close_rate_percent(stages: list[str]) -> int | None:
    """Won leads over all leads that are not irrelevant, rounded half up to a whole number.

    None when there is nothing to divide by.
    """
    relevant = [s for s in stages if s != IRRELEVANT_STAGE]
    if not relevant:
        return None
    won = sum(1 for s in relevant if s == WON_STAGE)
    return int((Decimal(won * 100) / Decimal(len(relevant))).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
