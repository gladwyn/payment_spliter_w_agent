"""The messages agents pass to each other. Each agent must reply in one of these shapes."""

from typing import Literal

from pydantic import BaseModel

Owner = Literal["backend", "frontend", "tests"]


class Ticket(BaseModel):
    key: str
    title: str
    description: str


class Task(BaseModel):
    owner: Owner
    title: str


class Spec(BaseModel):
    """Product manager's output."""

    summary: str
    user_stories: list[str]
    acceptance_criteria: list[str]
    out_of_scope: list[str]
    tasks: list[Task]


class Endpoint(BaseModel):
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
    path: str
    request: str
    response: str
    errors: str


class Design(BaseModel):
    """Architect's output. The backend, frontend and QA agents all work from this contract."""

    overview: str
    data_model: str
    endpoints: list[Endpoint]
    notes: list[str]


class SourceFile(BaseModel):
    path: str
    content: str


class FileSet(BaseModel):
    """Output of the agents that write code."""

    summary: str
    files: list[SourceFile]


class Issue(BaseModel):
    owner: Owner
    problem: str
    suggested_fix: str


class Triage(BaseModel):
    """QA's reading of a failed test run: who has to fix what."""

    issues: list[Issue]


class Review(BaseModel):
    """Code reviewer's output."""

    approved: bool
    summary: str
    issues: list[Issue]
