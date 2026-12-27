"""Tool definitions the model sees, and the dispatcher that runs them.

The agent has only the tools listed here (spec.md, section 6): nothing that
deletes, edits or runs a free query.
"""
from __future__ import annotations

import json
from typing import Any, Callable

from sqlalchemy.orm import Session

from . import add_lead, query_leads

_HANDLERS: dict[str, tuple[dict[str, Any], Callable[[dict[str, Any], Session], dict[str, Any]]]] = {
    query_leads.TOOL["name"]: (query_leads.TOOL, query_leads.run),
    add_lead.TOOL["name"]: (add_lead.TOOL, add_lead.run),
}

TOOLS: list[dict[str, Any]] = [tool for tool, _ in _HANDLERS.values()]
TOOL_NAMES = set(_HANDLERS)
MAX_RESULT_CHARS = 12000


def execute(name: str, tool_input: dict[str, Any], db: Session, *, user_id: int | None = None) -> str:
    """Run one tool and return its result as a JSON string for the model."""
    try:
        if name not in _HANDLERS:
            result = {"error": f"unknown tool '{name}'"}
        else:
            result = _HANDLERS[name][1](tool_input if isinstance(tool_input, dict) else {}, db)
    except Exception as exc:  # the loop must survive a bad input; the model sees the error
        db.rollback()
        result = {"error": f"{type(exc).__name__}: {exc}"}
    return _fit(result)


def _dump(result: Any) -> str:
    return json.dumps(result, ensure_ascii=False, default=str)


def _fit(result: dict[str, Any]) -> str:
    """The result as JSON of at most MAX_RESULT_CHARS, and always valid JSON.

    A long result is shortened by dropping items from the end of its lists (leads, groups),
    with a note that says how many are shown, so the model never reads a cut-off string.
    The totals (count, value) are computed before shortening and stay exact.
    """
    text = _dump(result)
    if len(text) <= MAX_RESULT_CHARS:
        return text
    result = dict(result)
    lists = [k for k, v in result.items() if isinstance(v, list)]
    totals = {k: len(result[k]) for k in lists}
    for key in sorted(lists, key=lambda k: len(_dump(result[k])), reverse=True):
        items = list(result[key])
        lo, hi = 0, len(items)  # binary search: the most items that still fit
        while lo < hi:
            mid = (lo + hi + 1) // 2
            trial = {**result, key: items[:mid], "truncated": _note(result, totals, key, mid)}
            if len(_dump(trial)) <= MAX_RESULT_CHARS:
                lo = mid
            else:
                hi = mid - 1
        result[key] = items[:lo]
        result["truncated"] = _note(result, totals, key, lo)
        text = _dump(result)
        if len(text) <= MAX_RESULT_CHARS:
            return text
    return _dump({"error": "התוצאה ארוכה מדי. אפשר לצמצם את השאלה עם מסננים, או לבקש ספירה במקום רשימה."})


def _note(result: dict[str, Any], totals: dict[str, int], key: str, shown: int) -> str:
    total = result.get("count") if key == "leads" and isinstance(result.get("count"), int) else totals[key]
    return f"התוצאה קוצרה: מוצגים {shown} מתוך {total} ברשימה {key}. המספרים האחרים בתוצאה מלאים."
