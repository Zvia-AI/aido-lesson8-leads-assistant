"""The limits from spec.md, section 6: message length, messages per user per hour,
and money per day for the whole system. All are checked before the model is called;
a reply that already started always finishes, and only the next message is refused.
(The per-minute limit towards Anthropic is handled by the SDK's retries.)
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import settings
from .db import Message, Run, utcnow

MAX_MESSAGE_CHARS = 1000
TOO_LONG_TEXT = "ההודעה ארוכה מדי: {length:,} תווים, והמגבלה היא {limit:,}. אפשר לקצר ולשלוח שוב."
RATE_LIMIT_TEXT = "נשלחו {used} הודעות בשעה האחרונה, וזו המגבלה. אפשר לשלוח שוב בעוד {minutes} דקות."
DAILY_CAP_TEXT = "התקציב היומי נוצל, אפשר להמשיך מחר."


def local_day_start_utc(now_utc: datetime | None = None) -> datetime:
    """Midnight today in the business timezone, expressed in naive UTC (how we store)."""
    tz = ZoneInfo(settings.timezone)
    now_utc = now_utc or utcnow()
    local_now = now_utc.replace(tzinfo=timezone.utc).astimezone(tz)
    local_midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    return local_midnight.astimezone(timezone.utc).replace(tzinfo=None)


def messages_last_hour(db: Session, user_id: int) -> int:
    since = utcnow() - timedelta(hours=1)
    return int(db.scalar(select(func.count()).select_from(Message)
                         .where(Message.user_id == user_id, Message.role == "user", Message.created_at >= since)) or 0)


def spend_today_usd(db: Session) -> float:
    return float(db.scalar(select(func.coalesce(func.sum(Run.cost_usd), 0.0)).where(Run.created_at >= local_day_start_utc())) or 0.0)


def check_length(text: str) -> None:
    length = len(text.strip())
    if length > MAX_MESSAGE_CHARS:
        raise HTTPException(413, TOO_LONG_TEXT.format(length=length, limit=MAX_MESSAGE_CHARS))


def minutes_until_free(db: Session, user_id: int) -> int:
    """Minutes until the oldest message of the last hour leaves the window, at least 1."""
    now = utcnow()
    oldest = db.scalar(select(func.min(Message.created_at))
                       .where(Message.user_id == user_id, Message.role == "user", Message.created_at >= now - timedelta(hours=1)))
    if oldest is None:
        return 1
    seconds = (oldest + timedelta(hours=1) - now).total_seconds()
    return max(1, -int(-seconds // 60))


def check_rate_limit(db: Session, user_id: int) -> None:
    used = messages_last_hour(db, user_id)
    if used >= settings.rate_limit_per_hour:
        raise HTTPException(429, RATE_LIMIT_TEXT.format(used=used, minutes=minutes_until_free(db, user_id)))


def check_daily_cap(db: Session) -> None:
    if spend_today_usd(db) >= settings.daily_cap_usd:
        raise HTTPException(402, DAILY_CAP_TEXT)
