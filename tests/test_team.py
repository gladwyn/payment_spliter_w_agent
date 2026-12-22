from pathlib import Path

import pytest

from agentteam.models import ClaudeModel, ModelError, ScriptedModel
from agentteam.pipeline import Pipeline
from agentteam.schemas import FileSet, Review, SourceFile, Ticket
from agentteam.workspace import Workspace, WorkspaceError

ROOT = Path(__file__).parent.parent
TICKET = Ticket.model_validate_json((ROOT / "tickets/SPLIT-1.json").read_text())


def files(*paths):
    return FileSet(summary="", files=[SourceFile(path=path, content="x") for path in paths])


def pipeline(tmp_path, **options):
    workspace = Workspace(tmp_path / "app", sandbox="none")
    return Pipeline(ScriptedModel(ROOT / "demo/fixtures"), workspace, tmp_path / "log.jsonl", **options)


def test_demo_ticket_goes_through_both_fix_loops(tmp_path):
    team = pipeline(tmp_path)
    assert team.run(TICKET)
    results = [event["text"].split(":")[0] for event in team.events if event["who"] == "test_run"]
    assert results == ["Failed", "Passed", "Passed"]
    assert team.model.calls["backend"] == team.model.calls["frontend"] == 2
    assert team.model.calls["qa"] == 1
    assert len((tmp_path / "log.jsonl").read_text().splitlines()) == len(team.events)


def test_gives_up_after_the_round_limit(tmp_path):
    team = pipeline(tmp_path, max_rounds=2)
    assert not team.run(TICKET)
    assert "A person needs to look" in team.events[-1]["text"]


@pytest.mark.parametrize("path", ["app.py", "static/../app.py", "../x", "/etc/x", "static/../../x"])
def test_agents_cannot_write_outside_their_area(tmp_path, path):
    workspace = Workspace(tmp_path / "app", sandbox="none")
    with pytest.raises(WorkspaceError):
        workspace.write("frontend", files("static/ok.js", path))
    assert list((tmp_path / "app").rglob("*")) == []


def test_generated_code_cannot_read_the_api_key(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret")
    workspace = Workspace(tmp_path / "app", sandbox="none")
    code = (
        "import os, unittest\n"
        "class T(unittest.TestCase):\n"
        "    def test_key(self): self.assertNotIn('ANTHROPIC_API_KEY', os.environ)\n"
    )
    workspace.write("tests", FileSet(summary="", files=[
        SourceFile(path="tests/__init__.py", content=""), SourceFile(path="tests/test_key.py", content=code),
    ]))
    assert workspace.run_tests().passed


def test_a_run_without_tests_does_not_pass(tmp_path):
    workspace = Workspace(tmp_path / "app", sandbox="none")
    workspace.write("tests", files("tests/__init__.py"))
    (tmp_path / "app/tests/__init__.py").write_text("")
    assert not workspace.run_tests().passed


class FakeStream:
    def __init__(self, reply):
        self.reply = reply

    def __enter__(self):
        return self

    def __exit__(self, *error):
        return False

    def get_final_message(self):
        return self.reply


def claude_with(monkeypatch, *replies):
    """A ClaudeModel whose API replies are fixed. Returns it with the list of requests sent."""
    from types import SimpleNamespace

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    model, requests, queue = ClaudeModel(), [], list(replies)

    def stream(**request):
        requests.append(request)
        stop_reason, output = queue.pop(0)
        usage = SimpleNamespace(input_tokens=10, output_tokens=5)
        return FakeStream(SimpleNamespace(stop_reason=stop_reason, parsed_output=output, usage=usage))

    monkeypatch.setattr(model.client.beta.messages, "stream", stream)
    return model, requests


def test_claude_retries_when_the_schema_was_not_met(monkeypatch):
    review = Review(approved=True, summary="ok", issues=[])
    model, requests = claude_with(monkeypatch, ("schema_enforcement_failed", None), ("end_turn", review))
    answer, usage = model.ask("reviewer", "system", "prompt", Review)
    assert answer == review
    assert (usage.input_tokens, usage.output_tokens) == (20, 10)
    assert len(requests) == 2


def test_claude_does_not_retry_a_refusal(monkeypatch):
    model, requests = claude_with(monkeypatch, ("refusal", None))
    with pytest.raises(ModelError, match="refusal"):
        model.ask("reviewer", "system", "prompt", Review)
    assert len(requests) == 1


