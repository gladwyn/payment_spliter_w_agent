"""Where agent replies come from: the Claude API, or a script for offline demos."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, TypeVar

import anthropic
from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)

DEFAULT_MODEL = "claude-opus-5-6"


class ModelError(RuntimeError):
    """The model gave no usable answer."""


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0


class Model(Protocol):
    name: str

    def ask(self, role: str, system: str, prompt: str, schema: type[T]) -> tuple[T, Usage]: ...


class ClaudeModel:
    """Asks Claude, and constrains the reply to the schema the next agent expects."""

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "medium", attempts: int = 2):
        self.name = model
        self.effort = effort
        self.attempts = attempts
        self.client = anthropic.Anthropic()

    def ask(self, role: str, system: str, prompt: str, schema: type[T]) -> tuple[T, Usage]:
        usage = Usage()
        problem = ""
        for _ in range(self.attempts):
            try:
                with self.client.beta.messages.stream(
                    model=self.name,
                    max_tokens=64000,
                    thinking={"type": "adaptive"},
                    output_config={"effort": self.effort},
                    output_format=schema,
                    system=system,
                    messages=[{"role": "user", "content": prompt}],
                    # If a safety classifier declines, the API retries on a suitable model.
                    betas=["server-side-fallback-2026-07-01"],
                    fallbacks="default",
                ) as stream:
                    reply = stream.get_final_message()
            except ValidationError as error:
                problem = f"reply did not match {schema.__name__}: {error}"
                continue
            usage.input_tokens += reply.usage.input_tokens
            usage.output_tokens += reply.usage.output_tokens
            if reply.stop_reason == "end_turn" and reply.parsed_output is not None:
                return reply.parsed_output, usage
            problem = f"stopped with {reply.stop_reason}"
            if reply.stop_reason != "schema_enforcement_failed":
                break
        raise ModelError(f"{role}: {problem}")


class ScriptedModel:
    """Replays hand-written replies so the pipeline can be shown and tested without an API key.

    No AI runs in this mode. The files are written, the tests are executed and the
    fix loops are taken for real, but the agents' answers come from a fixture folder:
    <folder>/<role>-<n>.json for the role's nth call. A "files_from" entry points to a
    folder of source files, so the fixtures hold real code instead of escaped strings.
    """

    name = "scripted (no AI)"

    def __init__(self, folder: Path):
        self.folder = folder
        self.calls: dict[str, int] = {}

    def ask(self, role: str, system: str, prompt: str, schema: type[T]) -> tuple[T, Usage]:
        self.calls[role] = self.calls.get(role, 0) + 1
        path = self.folder / f"{role}-{self.calls[role]}.json"
        if not path.exists():
            raise ModelError(f"{role}: the script has no reply number {self.calls[role]}")
        data = json.loads(path.read_text())
        if source := data.pop("files_from", None):
            root = self.folder / source
            data["files"] = [
                {"path": p.relative_to(root).as_posix(), "content": p.read_text()}
                for p in sorted(root.rglob("*"))
                if p.is_file() and "__pycache__" not in p.parts
            ]
        return schema.model_validate(data), Usage()
