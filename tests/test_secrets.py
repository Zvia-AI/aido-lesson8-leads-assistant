"""Acceptance test 17: no key or password anywhere in the repository's history.

Runs on the full history, also in GitHub (the checkout fetches every commit). Before
each push gitleaks scans too (practice.md); this test is the part that runs every time.
"""
import re
import shutil
import subprocess

import pytest

from app.config import ROOT

KEY_PATTERNS = {
    "Anthropic key": re.compile(r"sk-ant-[a-z]+\d*-[A-Za-z0-9_\-]{20,}"),
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "GitHub token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
}
# A value written next to one of the secret names, on an added line of any commit.
ASSIGNED = re.compile(r"^\+[ \t]*(ANTHROPIC_API_KEY|APP_PASSWORD|APP_SECRET|DATABASE_URL)[ \t]*=[ \t]*[^\s#]",
                      re.MULTILINE)


def _git(*args: str) -> str:
    if not shutil.which("git") or not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=True).stdout


def test_the_checkout_has_the_full_history():
    assert _git("rev-parse", "--is-shallow-repository").strip() == "false"


def test_no_key_in_any_commit():
    history = _git("log", "-p", "--all", "--no-color")
    found = [name for name, pattern in KEY_PATTERNS.items() if pattern.search(history)]
    assert found == []  # names only: a match is never printed


def test_no_secret_value_assigned_in_any_commit():
    history = _git("log", "-p", "--all", "--no-color")
    assert sorted({m.group(1) for m in ASSIGNED.finditer(history)}) == []


def test_env_file_was_never_committed():
    paths = set(_git("log", "--all", "--name-only", "--pretty=format:").split())
    assert ".env" not in paths
    assert ".env.example" in paths


def test_env_example_has_names_only():
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#") and "=" in line:
            name, value = line.split("=", 1)
            if name.strip() in ("ANTHROPIC_API_KEY", "APP_PASSWORD", "APP_SECRET"):
                assert value.strip() == "", name


def test_the_search_would_catch_a_key():
    # Built at run time, so no key-shaped string is ever committed.
    fake_key = "sk-" + "ant-" + "api03-" + "x" * 40
    assert KEY_PATTERNS["Anthropic key"].search(f"key: {fake_key}")
    assert ASSIGNED.search("+APP_PASSWORD" + "=hunter2")
    assert not ASSIGNED.search("+APP_PASSWORD" + "=   # names only")
    assert not ASSIGNED.search("+APP_PASSWORD" + "=\n+APP_SECRET" + "=")
