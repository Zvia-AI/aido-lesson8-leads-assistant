"""Ticket #2: GitHub runs pytest with the model mocked, and no secrets live in the workflow."""
import yaml

from app.config import ROOT

WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"


def _workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def test_pytest_runs_on_every_pull_request_and_on_main():
    triggers = _workflow()[True]  # YAML 1.1 reads the key "on" as True
    assert "pull_request" in triggers
    assert triggers["push"]["branches"] == ["main"]


def test_the_check_is_named_pytest_and_mocks_the_model():
    # Branch protection requires a check with this exact name.
    job = _workflow()["jobs"]["pytest"]
    assert job["name"] == "pytest"
    steps = [s for s in job["steps"] if s.get("run") == "pytest -q"]
    assert len(steps) == 1
    assert steps[0]["env"]["MODEL_PROVIDER"] == "fake"


def test_workflow_holds_no_secrets():
    text = WORKFLOW.read_text(encoding="utf-8")
    for word in ("secrets.", "ANTHROPIC_API_KEY", "APP_PASSWORD", "APP_SECRET"):
        assert word not in text
