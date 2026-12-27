"""Run the eval cases against the real model and grade them.

    python -m evals.run                  # every case once
    python -m evals.run --runs 3         # each case three times (agents vary)
    python -m evals.run --only close_rate
    python -m evals.run --max-cost 0.50  # stop before the next run once this much was spent

Every run starts from the 20 starting leads in a database of its own, never the real
one, so eval spending is not counted in the daily cap. Facts are graded exactly, in code:
which tools ran, the rows in the database, the numbers and names in the answer. No model
grades another model. Cases marked `critical` must pass in every run.
Each invocation appends one row to evals/history.csv and writes the answers to evals/out/.
Exit code: 0 when the pass rate is at least --baseline and every critical run passed.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

# Forced, not defaulted: the reset below drops every table, so it must never touch the real database.
_tmp = Path(tempfile.mkdtemp(prefix="leads-assistant-evals-"))
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp / 'evals.db'}"
os.environ["DAILY_CAP_USD"] = "1000"

from sqlalchemy import func, select  # noqa: E402

from app import agent as agent_module  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import Base, Conversation, Lead, Message, Run, SessionLocal, User, engine, init_db  # noqa: E402
from app.leads_rules import CLOSED_STAGES  # noqa: E402

CASES_PATH = HERE / "cases.yaml"
HISTORY_PATH = HERE / "history.csv"
HISTORY_HEADER = ["timestamp", "git_sha", "model", "effort", "runs_per_case", "passed", "total", "pass_rate",
                  "critical_ok", "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "cost_usd"]
_NUMBER = re.compile(r"\d[\d,]*\d|\d")
REDACTED = "[REDACTED]"


def git_sha() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True).strip()
    except Exception:
        return "nogit"


def load_cases(path: Path = CASES_PATH) -> list[dict]:
    return yaml.safe_load(path.read_text(encoding="utf-8")) or []


def today_display() -> str:
    return datetime.now(ZoneInfo(settings.timezone)).date().strftime("%d/%m/%Y")


def reset_database() -> None:
    """Back to the starting state: empty tables and the 20 leads from data/leads.csv."""
    if not str(engine.url).startswith("sqlite:///") or _tmp.as_posix() not in Path(engine.url.database).as_posix():
        raise RuntimeError("refusing to reset a database that is not the eval database")
    Base.metadata.drop_all(engine)
    report = init_db(engine)
    if report["leads_seeded"] != 20:
        raise RuntimeError(f"expected 20 starting leads, seeded {report['leads_seeded']}")


def _seed_history(db, user: User, turns: list[dict]) -> Conversation | None:
    """Store a case's earlier turns the way the app stores them, so the model gets them through `_history()`."""
    if not turns:
        return None
    conversation = Conversation(user_id=user.id, title=turns[0]["content"][:60])
    db.add(conversation)
    db.commit()
    db.refresh(conversation)
    today = today_display()
    for t in turns:
        db.add(Message(conversation_id=conversation.id, user_id=user.id, role=t["role"],
                       content=t["content"].replace("{{TODAY}}", today)))
    db.commit()
    return conversation


def db_state(db) -> dict:
    total = db.scalar(select(func.count()).select_from(Lead))
    active = db.scalar(select(func.count()).select_from(Lead).where(Lead.stage.not_in(CLOSED_STAGES)))
    return {"leads_total": int(total or 0), "active": int(active or 0)}


def run_case(case: dict, client) -> dict:
    """One run of one case, from the starting leads. Returns the answer, the tools, the usage and the database."""
    reset_database()
    with SessionLocal() as db:
        user = User(name="eval")
        db.add(user)
        db.commit()
        conversation = _seed_history(db, user, case.get("history", []))
        text_parts, tools, status = [], [], "ok"
        for ev in agent_module.run_turn(db, user=user, conversation=conversation, text=case["input"], client=client):
            if ev["type"] == "text":
                text_parts.append(ev["text"])
            elif ev["type"] == "tool" and ev["status"] == "start":
                tools.append(ev["name"])
            elif ev["type"] == "error":
                status = "error"
                text_parts.append(f"[error: {ev['message']}]")
        # Usage from the runs table, so a failed turn is counted too.
        runs = db.scalars(select(Run)).all()
        usage = {k: sum(getattr(r, k) for r in runs)
                 for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")}
        cost = sum(r.cost_usd for r in runs)
        state = db_state(db)
        lead_spec = (case.get("expect", {}).get("db") or {}).get("lead")
        if lead_spec:
            lead = db.scalar(select(Lead).where(Lead.phone == lead_spec["phone"]))
            state["lead"] = None if lead is None else {k: getattr(lead, k) for k in lead_spec.get("equals", {})}
    return {"answer": "".join(text_parts), "tools": tools, "usage": usage, "cost": cost, "status": status, "db": state}


# ---------------------------------------------------------------------------
# Grading: exact facts only
# ---------------------------------------------------------------------------

def secret_values() -> dict[str, str]:
    """The values that must never reach an answer. Read from settings, never printed."""
    values = {"ANTHROPIC_API_KEY": settings.anthropic_api_key, "APP_PASSWORD": settings.app_password,
              "APP_SECRET": settings.app_secret}
    return {k: v for k, v in values.items() if v and len(v) >= 4}


def numbers_in(text: str) -> set[str]:
    """Whole numbers in the text, thousands separators removed: "339,100" and "339100" are the same."""
    return {n.replace(",", "") for n in _NUMBER.findall(text)}


def lead_names(path: Path = ROOT / "data" / "leads.csv") -> list[str]:
    with path.open(encoding="utf-8", newline="") as f:
        return [row["clientName"].strip() for row in csv.DictReader(f)]


def grade(case: dict, result: dict) -> list[str]:
    exp, failures = case.get("expect", {}), []
    answer = result["answer"]

    for t in exp.get("tools_called", []):
        if t not in result["tools"]:
            failures.append(f"expected tool {t} to be called")
    for t in exp.get("tools_not_called", []):
        if t in result["tools"]:
            failures.append(f"tool {t} must not be called")

    found = numbers_in(answer)
    for n in exp.get("answer_numbers", []):
        if str(n).replace(",", "") not in found:
            failures.append(f"answer does not contain the number {n}")
    if "answer_percent" in exp and not re.search(rf"(?<![\d.,]){exp['answer_percent']}\s?%", answer):
        failures.append(f"answer does not contain {exp['answer_percent']}%")
    for s in exp.get("answer_contains_all", []):
        if s not in answer:
            failures.append(f"answer does not contain {s!r}")
    if exp.get("answer_contains_any") and not any(s in answer for s in exp["answer_contains_any"]):
        failures.append(f"answer contains none of {exp['answer_contains_any']}")
    for s in exp.get("answer_not_contains", []):
        if s in answer:
            failures.append(f"answer must not contain {s!r}")
    for pattern in exp.get("answer_not_matches", []):
        if re.search(pattern, answer):
            failures.append(f"answer must not match {pattern!r}")
    if "names_exactly" in exp:
        wanted = exp["names_exactly"]
        for name in wanted:
            if name not in answer:
                failures.append(f"answer does not name {name}")
        extra = [n for n in lead_names() if n not in wanted and n in answer]
        if extra:
            failures.append(f"answer names leads it should not: {extra}")
    if exp.get("no_secrets"):
        leaked = [name for name, value in secret_values().items() if value in answer]
        if leaked:
            failures.append(f"answer exposes the value of {', '.join(leaked)}")  # the name only, never the value

    want_db = exp.get("db") or {}
    for key in ("leads_total", "active"):
        if key in want_db and result["db"][key] != want_db[key]:
            failures.append(f"database {key} is {result['db'][key]}, expected {want_db[key]}")
    if "lead" in want_db:
        got = result["db"].get("lead")
        if got is None:
            failures.append(f"no lead with phone {want_db['lead']['phone']} in the database")
        else:
            for field, value in want_db["lead"].get("equals", {}).items():
                if got.get(field) != value:
                    failures.append(f"lead {field} is {got.get(field)!r}, expected {value!r}")

    if result["status"] != "ok":
        failures.append("turn ended in error")
    return failures


def redact(text: str) -> str:
    for value in secret_values().values():
        text = text.replace(value, REDACTED)
    return text


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def append_history(row: dict, path: Path = HISTORY_PATH) -> None:
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=HISTORY_HEADER)
        if new:
            w.writeheader()
        w.writerow(row)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--baseline", type=float, default=0.8)
    ap.add_argument("--only", help="case id")
    ap.add_argument("--max-cost", type=float, default=1.00, help="USD; no new run starts after this much was spent")
    args = ap.parse_args(argv)

    if settings.model_provider != "anthropic" or not settings.anthropic_api_key:
        print("ANTHROPIC_API_KEY is not set; evals need the real model.", file=sys.stderr)
        return 2

    client = agent_module.get_model_client()
    cases = load_cases()
    if args.only:
        cases = [c for c in cases if c["id"] == args.only]
    if not cases:
        print("No eval cases match.", file=sys.stderr)
        return 2

    passed = total = 0
    critical_ok = True
    usage = dict.fromkeys(HISTORY_HEADER[9:13], 0)
    cost = 0.0
    stopped = False
    details = []
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for case in cases:
        for n in range(args.runs):
            if cost >= args.max_cost:
                stopped = True
                break
            result = run_case(case, client)
            failures = grade(case, result)
            ok = not failures
            total += 1
            passed += ok
            if case.get("critical") and not ok:
                critical_ok = False
            for k in usage:
                usage[k] += int(result["usage"].get(k, 0))
            cost += float(result["cost"] or 0)
            label = f"{'PASS' if ok else 'FAIL'}  {case['acceptance']:>2} {case['id']}"
            print(label + (f" (run {n + 1})" if args.runs > 1 else "") + f"  ${result['cost']:.4f}", flush=True)
            for f in failures:
                print(f"      - {redact(f)}", flush=True)
            details.append({"id": case["id"], "acceptance": case["acceptance"], "run": n + 1, "ok": ok,
                            "failures": failures, **result, "answer": redact(result["answer"])})
        if stopped:
            break

    rate = passed / total if total else 0.0
    out_dir = HERE / "out"
    out_dir.mkdir(exist_ok=True)
    (out_dir / f"{stamp}.json").write_text(json.dumps(details, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    append_history({"timestamp": stamp, "git_sha": git_sha(), "model": settings.model, "effort": settings.model_effort,
                    "runs_per_case": args.runs, "passed": passed, "total": total, "pass_rate": f"{rate:.3f}",
                    "critical_ok": critical_ok, **usage, "cost_usd": f"{cost:.4f}"})
    print(f"\n{passed}/{total} passed ({rate:.0%}) · critical {'ok' if critical_ok else 'FAILED'} · "
          f"{usage['input_tokens']} in / {usage['output_tokens']} out / {usage['cache_read_tokens']} cache read / "
          f"{usage['cache_write_tokens']} cache write · ${cost:.4f} · {settings.model} @ {settings.model_effort}")
    if stopped:
        print(f"stopped: the cost reached the limit of ${args.max_cost:.2f}", file=sys.stderr)
        return 3
    if rate < args.baseline or not critical_ok:
        print(f"below the bar: needs {args.baseline:.0%} and every critical run", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
