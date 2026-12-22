# Agent team

Six AI agents take a ticket and turn it into a small, tested web app. The first ticket asks for an
app that splits group expenses and shows who owes whom.

```mermaid
flowchart LR
    T[Ticket] --> PM[Product manager] --> A[Architect]
    A --> B[Backend] & F[Frontend] & Q[QA]
    B & F & Q --> R{Run the tests}
    R -- fail --> QT[QA finds the cause] --> FIX[Back to the agent at fault]
    R -- pass --> CR[Code reviewer]
    CR -- changes needed --> FIX
    FIX --> R
    CR -- approved --> APP[Working app]
```

## Try it without an API key

You need Python 3.13 and Docker.

```sh
python3 -m venv .venv && . .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m agentteam run tickets/SPLIT-1.json --script demo/fixtures
python -m agentteam serve SPLIT-1                # http://127.0.0.1:8000
```

**No AI runs in this mode.** `demo/fixtures` holds replies written by hand, with two mistakes put
there on purpose. Everything around the replies is real: the files are written, the tests are
executed, and the work goes back to the backend (cents lost when splitting 10.00 three ways) and
the frontend (a script injection hole) before it is approved.

## Run it with Claude

```sh
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
python -m agentteam run tickets/SPLIT-1.json
```

This uses the paid Claude API, model `claude-opus-5-6` (which requires 30-day data retention).
Change it with `--model` and `--effort`. A run makes at least 6 calls, and more for each fix. It
prints the tokens used at the end. If a safety check declines a request, the API retries it on
another Claude model.

To build something else, copy `tickets/SPLIT-1.json`, change its key and text, and run that file.

## How it works

| File | What it does |
|---|---|
| `agentteam/agents.py` | The six agents: a role, instructions and a reply format each |
| `agentteam/schemas.py` | The messages they pass to each other |
| `agentteam/pipeline.py` | The order of work, the parallel step and the fix loops |
| `agentteam/workspace.py` | Writes files, runs the tests, starts the app |
| `agentteam/models.py` | Gets replies from Claude, or from the script |

Choices worth knowing about:

- **Agents talk through typed messages, not chat.** The architect's API design is the contract that
  lets the backend, frontend and QA agents work at the same time.
- **Code decides what happens next, not an agent.** Test results come from the exit code. An agent
  can't declare its own work finished.
- **QA doesn't see the backend when it writes tests,** so it tests the design, not the code.
- **Generated code is not trusted.** Tests run in Docker with no network and read-only files, API
  keys are never passed to it, and each agent can write only to its own folder. `--no-sandbox`
  runs the code directly on your computer instead.
- **It stops.** After four rounds without approval, it asks for a person.

Every reply, test run and token count is saved in `runs/<ticket>/log.jsonl`.

## Limits

- Tickets are JSON files. There is no Jira connection yet.
- "Deploy" means starting the app on your computer. Nothing is put online.
- The served demo app forgets its data when it stops, and has one group and no login.
- Running a ticket again replaces the app built for it.

## Tests

```sh
python -m pytest
```
