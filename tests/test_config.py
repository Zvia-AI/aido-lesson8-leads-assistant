"""Configuration (app/config.py): names-only .env.example, no default password, the .env loader."""
import os
import re

import pytest

from app import config

EXAMPLE = config.ROOT / ".env.example"
LINES = re.findall(r"^([A-Z_]+)=(.*)$", EXAMPLE.read_text(encoding="utf-8"), re.M)


def _clean_env(monkeypatch, names):
    # setenv first so monkeypatch records the original state and restores it after the test,
    # including removing variables the loader adds.
    for name in names:
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)


def test_env_example_has_names_only():
    names = [n for n, _ in LINES]
    assert {"APP_PASSWORD", "APP_SECRET", "ANTHROPIC_API_KEY", "DATABASE_URL"} <= set(names)
    assert [n for n, v in LINES if v.strip()] == []


@pytest.mark.parametrize("missing", ["APP_PASSWORD", "APP_SECRET"])
def test_server_does_not_start_without_password_or_secret(monkeypatch, missing):
    monkeypatch.setenv("APP_PASSWORD", "test-pass")
    monkeypatch.setenv("APP_SECRET", "only-for-tests-not-secret")
    monkeypatch.delenv(missing)
    with pytest.raises(RuntimeError, match=missing):
        config.load_settings()


def test_copied_env_example_does_not_start(monkeypatch):
    _clean_env(monkeypatch, [n for n, _ in LINES])
    config._load_dotenv(EXAMPLE)
    with pytest.raises(RuntimeError, match="APP_PASSWORD, APP_SECRET"):
        config.load_settings()


def test_quoted_value_keeps_its_hash(tmp_path, monkeypatch):
    _clean_env(monkeypatch, ["APP_PASSWORD", "TIMEZONE", "MODEL"])
    env = tmp_path / ".env"
    env.write_text('APP_PASSWORD="pa ss#word"   # team password\n'
                   "MODEL='claude-opus-5-5'\n"
                   "TIMEZONE=Asia/Jerusalem#not-a-comment\n", encoding="utf-8")
    config._load_dotenv(env)
    assert os.environ["APP_PASSWORD"] == "pa ss#word"
    assert os.environ["MODEL"] == "claude-opus-5-5"
    assert os.environ["TIMEZONE"] == "Asia/Jerusalem#not-a-comment"
