"""Ticket #1: nothing of the bakery template is left (sales, suppliers, invoices, images, digest)."""
import re

from app.config import ROOT

FORBIDDEN = re.compile(r"\b(bakery|invoices?|suppliers?|sales|digest|images?|croissant|challah)\b", re.I)
CHECKED = ["app", "static", "evals"]
GONE = ["app/digest.py", "app/tools/sales.py", "app/tools/invoices.py", "data/bakery_sales.csv",
        "data/suppliers.csv", ".railway", "runbook.md", "docs/deploy-railway.md", "scripts"]


def test_no_bakery_words_left_in_the_code():
    hits = []
    for folder in CHECKED:
        for path in (ROOT / folder).rglob("*"):
            if path.is_file() and path.suffix in {".py", ".md", ".js", ".html", ".css", ".yaml"}:
                for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                    if FORBIDDEN.search(line):
                        hits.append(f"{path.relative_to(ROOT)}:{n}: {line.strip()[:80]}")
    assert hits == []


def test_bakery_files_are_gone():
    assert [p for p in GONE if (ROOT / p).exists()] == []
