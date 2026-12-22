"""Takes one ticket from the product manager to approved, tested code."""

import json
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import agents
from .agents import Agent
from .models import Model
from .schemas import Design, Issue, Owner, Review, Spec, Ticket
from .workspace import Workspace

BUILDERS: dict[Owner, Agent] = {
    "backend": agents.BACKEND,
    "frontend": agents.FRONTEND,
    "tests": agents.QA_WRITER,
}


class Pipeline:
    def __init__(
        self,
        model: Model,
        workspace: Workspace,
        log_path: Path,
        max_rounds: int = 4,
        report: Callable[[str, str], None] = lambda who, text: None,
    ):
        self.model = model
        self.workspace = workspace
        self.max_rounds = max_rounds
        self.report = report
        self.events: list[dict] = []
        self.log_path = log_path
        log_path.write_text("")

    def run(self, ticket: Ticket) -> bool:
        """Return True once the tests pass and the reviewer approves."""
        spec = self._ask(agents.PRODUCT_MANAGER, ticket=ticket)
        self._log("product_manager", f"{len(spec.acceptance_criteria)} acceptance criteria, {len(spec.tasks)} tasks")
        design = self._ask(agents.ARCHITECT, spec=spec)
        self._log("architect", f"{len(design.endpoints)} API endpoints")

        self._build(spec, design, {"backend": [], "frontend": [], "tests": []})

        for round_number in range(1, self.max_rounds + 1):
            issues = self._check(spec, design)
            if not issues:
                self._log("pipeline", f"Approved in round {round_number}")
                return True
            if round_number < self.max_rounds:
                self._build(spec, design, self._by_owner(issues))
        self._log("pipeline", f"Stopped after {self.max_rounds} rounds. A person needs to look at this.")
        return False

    def _check(self, spec: Spec, design: Design) -> list[Issue]:
        """Run the tests, then the review. Return what has to be fixed."""
        result = self.workspace.run_tests()
        last_line = result.output.splitlines()[-1] if result.output else ""
        self._log("test_run", ("Passed" if result.passed else "Failed") + f": {last_line}", output=result.output)
        source = self.workspace.read("backend", "frontend", "tests")
        if not result.passed:
            triage = self._ask(
                agents.QA_TRIAGE, spec=spec, design=design, source=source, test_output=result.output[-12000:]
            )
            issues = triage.issues or [
                Issue(owner="backend", problem=result.output[-4000:], suggested_fix="Make the tests pass.")
            ]
            self._log_issues("qa_triage", issues)
            return issues

        review: Review = self._ask(agents.REVIEWER, spec=spec, design=design, source=source)
        if review.approved and not review.issues:
            self._log("reviewer", f"Approved: {review.summary}")
            return []
        issues = review.issues or [Issue(owner="backend", problem=review.summary, suggested_fix="Address the review.")]
        self._log_issues("reviewer", issues)
        return issues

    def _build(self, spec: Spec, design: Design, work: dict[Owner, list[Issue]]) -> None:
        """Let the agents with work to do write code at the same time."""

        def build(owner: Owner):
            context = {"spec": spec, "design": design}
            if work[owner]:
                context |= {"your_current_files": self.workspace.read(owner), "fix_these_issues": work[owner]}
            return self._ask(BUILDERS[owner], **context)

        with ThreadPoolExecutor() as pool:
            replies = dict(zip(work, pool.map(build, work)))
        for owner, reply in replies.items():
            paths = self.workspace.write(owner, reply)
            self._log(BUILDERS[owner].role, f"{reply.summary} [{', '.join(paths)}]")

    def _ask(self, agent: Agent, **context):
        self.report(agent.role, "working...")
        started = time.monotonic()
        prompt = "\n\n".join(f"<{name}>\n{_render(value)}\n</{name}>" for name, value in context.items())
        reply, usage = self.model.ask(agent.role, agent.system, prompt, agent.output)
        self._log(
            agent.role, None, reply=reply.model_dump(), seconds=round(time.monotonic() - started, 1),
            input_tokens=usage.input_tokens, output_tokens=usage.output_tokens,
        )
        return reply

    @staticmethod
    def _by_owner(issues: list[Issue]) -> dict[Owner, list[Issue]]:
        work: dict[Owner, list[Issue]] = {}
        for issue in issues:
            work.setdefault(issue.owner, []).append(issue)
        return work

    def _log_issues(self, role: str, issues: list[Issue]) -> None:
        for issue in issues:
            self._log(role, f"Sent back to {issue.owner}: {issue.problem}")

    def _log(self, who: str, text: str | None, **details) -> None:
        event = {"time": time.time(), "who": who, "text": text, **details}
        self.events.append(event)
        with self.log_path.open("a") as log:
            log.write(json.dumps(event) + "\n")
        if text:
            self.report(who, text)


def _render(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return json.dumps([item.model_dump() for item in value], indent=2)
    return value.model_dump_json(indent=2)
