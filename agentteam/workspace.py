"""The folder the agents build in, and the only code that touches it."""

import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .schemas import FileSet, Owner

# Each agent may only write to its own part of the app.
OWNED_PATHS: dict[Owner, tuple[str, ...]] = {
    "backend": ("app.py", "backend/"),
    "frontend": ("static/",),
    "tests": ("tests/",),
}
SANDBOX_IMAGE = "python:3.13-slim"


class WorkspaceError(RuntimeError):
    """An agent tried to write somewhere it may not."""


@dataclass
class RunResult:
    passed: bool
    output: str


class Workspace:
    def __init__(self, root: Path, sandbox: str = "docker"):
        self.root = root.resolve()
        self.sandbox = sandbox
        self.root.mkdir(parents=True, exist_ok=True)

    def write(self, owner: Owner, files: FileSet) -> list[str]:
        """Check every path first, so a bad reply changes nothing."""
        targets = []
        for file in files.files:
            path = PurePosixPath(file.path)
            allowed = any(
                file.path == rule or (rule.endswith("/") and file.path.startswith(rule))
                for rule in OWNED_PATHS[owner]
            )
            target = (self.root / path).resolve()
            if not allowed or ".." in path.parts or not target.is_relative_to(self.root):
                raise WorkspaceError(f"{owner} may not write {file.path!r}")
            targets.append((target, file.content))
        for target, content in targets:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
        return [file.path for file in files.files]

    def read(self, *owners: Owner) -> str:
        """The current source, formatted for a prompt."""
        parts = []
        for path in sorted(self.root.rglob("*")):
            name = path.relative_to(self.root).as_posix()
            if not path.is_file() or "__pycache__" in name:
                continue
            if any(name == r or (r.endswith("/") and name.startswith(r)) for o in owners for r in OWNED_PATHS[o]):
                parts.append(f'<file path="{name}">\n{path.read_text()}\n</file>')
        return "\n".join(parts) or "(no files yet)"

    def run_tests(self, timeout: int = 90) -> RunResult:
        """Run the QA agent's tests. The exit code decides, never an agent's opinion."""
        test_args = ["-m", "unittest", "discover", "-s", "tests", "-t", ".", "-v"]
        name = f"agentteam-{os.getpid()}-{time.monotonic_ns()}"
        if self.sandbox == "docker":
            command = [
                "docker", "run", "--rm", "--name", name, "--network", "none",
                "--memory", "512m", "--cpus", "1", "--pids-limit", "128",
                "--read-only", "--tmpfs", "/tmp", "-e", "PYTHONDONTWRITEBYTECODE=1",
                "-v", f"{self.root}:/app:ro", "-w", "/app", SANDBOX_IMAGE, "python", *test_args,
            ]
        else:
            command = [sys.executable, *test_args]
        try:
            done = subprocess.run(
                command, cwd=self.root, env=self._env(), timeout=timeout,
                capture_output=True, text=True,
            )
        except subprocess.TimeoutExpired:
            if self.sandbox == "docker":
                subprocess.run(["docker", "kill", name], capture_output=True)
            return RunResult(False, f"The tests did not finish within {timeout} seconds.")
        output = (done.stdout + done.stderr).strip()
        if self.sandbox == "docker" and done.returncode in (125, 126, 127):
            raise RuntimeError(f"Docker could not run the tests:\n{output}")
        ran = re.search(r"^Ran (\d+) tests?", output, re.MULTILINE)
        if done.returncode == 0 and not (ran and int(ran[1]) > 0):
            return RunResult(False, output + "\nNo tests were run.")
        return RunResult(done.returncode == 0, output)

    def serve(self, port: int) -> subprocess.Popen:
        """Start the finished app and return once its health check answers."""
        if self.sandbox == "docker":
            command = [
                "docker", "run", "--rm", "--init", "-p", f"127.0.0.1:{port}:{port}",
                "--memory", "512m", "--pids-limit", "128",
                "-v", f"{self.root}:/app:ro", "-w", "/app", SANDBOX_IMAGE,
                "python", "app.py", "--host", "0.0.0.0", "--port", str(port), "--db", "/tmp/app.db",
            ]
        else:
            command = [sys.executable, "app.py", "--host", "127.0.0.1", "--port", str(port), "--db", "app.db"]
        process = subprocess.Popen(command, cwd=self.root, env=self._env())
        # The app is local, so a system proxy must not be used.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for _ in range(60):
            if process.poll() is not None:
                raise RuntimeError("The app stopped while starting. Is the port already in use?")
            try:
                with opener.open(f"http://127.0.0.1:{port}/health", timeout=1) as reply:
                    if reply.status == 200:
                        return process
            except OSError:
                time.sleep(0.25)
        process.terminate()
        process.wait()
        raise RuntimeError("The app started but its health check never answered.")

    def reset(self) -> None:
        shutil.rmtree(self.root)
        self.root.mkdir(parents=True)

    @staticmethod
    def _env() -> dict[str, str]:
        """Generated code must not see API keys or other secrets."""
        keep = ("PATH", "HOME", "SYSTEMROOT", "TEMP", "TMP", "DOCKER_HOST", "USERPROFILE")
        return {k: os.environ[k] for k in keep if k in os.environ} | {"PYTHONDONTWRITEBYTECODE": "1"}
