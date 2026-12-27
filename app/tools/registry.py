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
    text = json.dumps(result, ensure_ascii=False, default=str)
    if len(text) > MAX_RESULT_CHARS:
        text = text[:MAX_RESULT_CHARS] + '... (truncated)"}'
    return text
