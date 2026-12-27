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
                   "MODEL='claude-sonnet-5-6'\n"
                   "TIMEZONE=Asia/Jerusalem#not-a-comment\n", encoding="utf-8")
    config._load_dotenv(env)
    assert os.environ["APP_PASSWORD"] == "pa ss#word"
    assert os.environ["MODEL"] == "claude-sonnet-5-6"
    assert os.environ["TIMEZONE"] == "Asia/Jerusalem#not-a-comment"


def test_defaults_are_the_priced_model_and_a_one_dollar_cap(monkeypatch):
    _clean_env(monkeypatch, ["MODEL", "DAILY_CAP_USD", "MODEL_PROVIDER"])
    s = config.load_settings()
    assert s.model == "claude-sonnet-5-6"
    assert s.daily_cap_usd == 1.00
    assert s.model_provider == "anthropic"


def test_price_table_holds_only_the_model_we_use():
    assert config.PRICES_PER_MTOK == {
        "claude-sonnet-5-6": {"input": 2.00, "output": 10.00, "cache_read": 0.10, "cache_write": 2.50}}


@pytest.mark.parametrize("model", ["claude-opus-5-5", "claude-sonnet-5-5", "claude-sonnet-5-6-20270101", "sonnet"])
def test_model_without_an_exact_price_stops_the_server(monkeypatch, model):
    monkeypatch.setenv("MODEL_PROVIDER", "anthropic")
    monkeypatch.setenv("MODEL", model)
    with pytest.raises(RuntimeError, match="no exact price"):
        config.load_settings()


def test_fake_model_needs_no_price(monkeypatch):
    monkeypatch.setenv("MODEL_PROVIDER", "fake")
    monkeypatch.setenv("MODEL", "anything")
    assert config.load_settings().model == "anything"
