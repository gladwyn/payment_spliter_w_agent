"""Command line: python -m agentteam run tickets/<ticket>.json"""

import argparse
import sys
import threading
from pathlib import Path

import anthropic

from .models import DEFAULT_MODEL, ClaudeModel, ModelError, ScriptedModel
from .pipeline import Pipeline
from .schemas import Ticket
from .workspace import Workspace, WorkspaceError

_print_lock = threading.Lock()


def show(who: str, text: str) -> None:
    with _print_lock:
        print(f"{who.replace('_', ' '):>16} | {text}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(prog="agentteam", description="Build a small app from a ticket.")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="take a ticket through the whole team")
    run.add_argument("ticket", type=Path)
    run.add_argument("--script", type=Path, help="replay hand-written replies from this folder; no AI, no API key")
    run.add_argument("--model", default=DEFAULT_MODEL)
    run.add_argument("--effort", default="medium", choices=["low", "medium", "high", "xhigh", "max"])
    run.add_argument("--max-rounds", type=int, default=4, help="test and review rounds before giving up")
    serve = commands.add_parser("serve", help="start an app the team has built")
    serve.add_argument("ticket_key")
    serve.add_argument("--port", type=int, default=8000)
    for command in (run, serve):
        command.add_argument("--out", type=Path, default=Path("runs"))
        command.add_argument(
            "--no-sandbox", action="store_true",
            help="run generated code directly on this computer instead of in Docker",
        )
    args = parser.parse_args()
    sandbox = "none" if args.no_sandbox else "docker"
    try:
        return run_ticket(args, sandbox) if args.command == "run" else serve_app(args, sandbox)
    except (ModelError, WorkspaceError, RuntimeError, OSError, anthropic.AnthropicError) as error:
        print(f"\nStopped: {error}", file=sys.stderr)
        return 1


def run_ticket(args: argparse.Namespace, sandbox: str) -> int:
    ticket = Ticket.model_validate_json(args.ticket.read_text())
    if not ticket.key.replace("-", "").isalnum():
        raise RuntimeError(f"Ticket key {ticket.key!r} may only hold letters, digits and dashes.")
    folder = args.out / ticket.key
    model = ScriptedModel(args.script) if args.script else ClaudeModel(args.model, args.effort)
    workspace = Workspace(folder / "app", sandbox)
    workspace.reset()
    print(f"{ticket.key}: {ticket.title}\nModel: {model.name}\n")
    pipeline = Pipeline(model, workspace, folder / "log.jsonl", args.max_rounds, show)
    approved = pipeline.run(ticket)
    tokens = [sum(e.get(k, 0) for e in pipeline.events) for k in ("input_tokens", "output_tokens")]
    print(f"\nTokens: {tokens[0]} in, {tokens[1]} out. Full log: {folder / 'log.jsonl'}")
    if approved:
        print(f"Start the app: python -m agentteam serve {ticket.key}" + (" --no-sandbox" if args.no_sandbox else ""))
    return 0 if approved else 1


def serve_app(args: argparse.Namespace, sandbox: str) -> int:
    folder = args.out / args.ticket_key / "app"
    if not (folder / "app.py").exists():
        raise RuntimeError(f"No app has been built in {folder}.")
    process = Workspace(folder, sandbox).serve(args.port)
    print(f"Running at http://127.0.0.1:{args.port} (Ctrl+C to stop)", flush=True)
    try:
        return process.wait()
    except KeyboardInterrupt:
        process.terminate()
        process.wait()
        return 0


if __name__ == "__main__":
    sys.exit(main())
