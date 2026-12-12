"""A demo backend for looking at the interface and for the browser tests. Mocked providers only.

    python tests/demo_server.py [--port 8765] [--dir PATH] [--delay 3] [--token TOKEN]

It builds a throw-away sessions folder with a few seeded sessions (a finished one with a disagreement, a
command-line one, a fresh one that can be started) and serves the real backend with scripted fake providers.
Nothing here calls a provider."""
import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT), str(HERE)]

import uvicorn  # noqa: E402

from duet import acl  # noqa: E402
from duet.config import load_config  # noqa: E402
from duet.orchestrator import Orchestrator  # noqa: E402
from duet_web import files  # noqa: E402
from duet_web.app import create_app  # noqa: E402
from duet_web.models import SessionIn, effective_config  # noqa: E402
from duet_web.settings import Settings  # noqa: E402
from fakes import FakeProvider, critique, item_spec, proposal, response, review, revision  # noqa: E402
import web_factory  # noqa: E402

CODE = """Store the queue in a small SQLite file and replay it on reconnect:

```python
def flush(queue, send):
    for op in queue.pending():          # oldest first
        send(op)                        # idempotent: the server dedupes by op.id
        queue.mark_done(op.id)
```"""


def write_config(directory: Path) -> Path:
    text = (ROOT / "config.example.toml").read_text(encoding="utf-8")
    for name in ("claude", "codex"):
        text = re.sub(rf'(\[providers\.{name}\]\npath = )"[^"]*"',
                      lambda m: m.group(1) + json.dumps(sys.executable), text)
    path = directory / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def seed(config_path: Path) -> None:
    base = load_config(config_path)

    def make(topic, claude, codex, body=None, run=True, cli=False, context=None):
        request = SessionIn(topic=topic, context=context, **(body or {}))
        config = effective_config(base, request)
        orch = Orchestrator.create(config, web_factory.build(config), topic, None, context)
        files.write_json(orch.directory / files.CONFIG, config.model_dump(mode="json"))
        files.set_control(orch.directory, "run")
        if run:
            acl.acknowledge(config, None)
            Orchestrator.load(config, {"claude": claude, "codex": codex}, orch.state.id).run()
        if cli:
            (orch.directory / files.CONFIG).unlink()
        return orch.state.id

    claude = FakeProvider(
        "claude",
        proposal(item_spec(CODE, basis="judgment", impact=5, impact_reason="Writes made offline must survive a crash and reach the server exactly once."),
                 item_spec("Show the person a clear **sync state**: synced, waiting, or needs attention.", basis="judgment", impact=4,
                           impact_reason="People stop trusting an app that hides what it has not saved."),
                 questions=["Which workflow matters most when the connection drops?"]),
        critique(review("codex-1"), review("codex-2", "complement", addition="Also log the version number with each cached record."),
                 note="I agree with Codex on scope; the disagreement is only about where the queue lives.",
                 asks=["Can the server API change to accept an operation id?"]),
        revision(response("claude-1", "maintain", reason="A file-backed queue is the smallest thing that survives a crash. A cache cannot replay writes.")))
    codex = FakeProvider(
        "codex",
        proposal(item_spec("Cache **reads** first: pilot one high-value screen offline before touching writes.", basis="judgment", impact=4,
                           impact_reason="It delivers value quickly and limits conflict handling."),
                 item_spec("Define a conflict rule per data type *before* enabling offline writes.", basis="judgment", impact=5,
                           impact_reason="Silent last-writer-wins loses data."),
                 questions=["How long might someone be offline?"]),
        critique(review("claude-1", "conflict", "A custom queue is more than this team needs; a sync library covers it.",
                        "Adopt an existing sync library for the write path instead of building a queue."),
                 review("claude-2")),
        critique(review("claude-1", "conflict", "Still a larger build than a library, and it adds a migration burden.",
                        "Adopt an existing sync library for the write path instead of building a queue.")))
    make("How should we add offline support to the mobile app?", claude, codex,
         dict(max_rounds=2), context="The app is used by field technicians on patchy mobile networks. Most screens are read-only.")

    agree_a = FakeProvider("claude", proposal("Keep the cart in a local JSON file, written atomically.", "Load it at startup."),
                           critique(review("codex-1")))
    agree_b = FakeProvider("codex", proposal("Version the file so the format can change later."),
                           critique(review("claude-1"), review("claude-2")))
    make("Plan how to save the shopping cart between runs. Keep it small.", agree_a, agree_b, dict(max_rounds=1), cli=True)
    make("Compare two ways to deploy the billing service.", None, None, run=False)
    (base.session.dir / acl.ACK_FILE).unlink(missing_ok=True)  # seeding must not pre-consent for the person


def probe(config, name):
    return {"configured": True, "ok": True, "kind": None, "message": "signed in"}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--dir", default=None)
    parser.add_argument("--delay", default="3", help="seconds each fake call takes, so running states are visible")
    parser.add_argument("--token", default="demo-token")
    parser.add_argument("--max-active", type=int, default=1)
    args = parser.parse_args()
    directory = Path(args.dir) if args.dir else Path(tempfile.mkdtemp(prefix="duet-demo-"))
    directory.mkdir(parents=True, exist_ok=True)
    config_path = write_config(directory)
    seed(config_path)
    settings = Settings(config_path=config_path, port=args.port, launch_token=args.token, max_active_sessions=args.max_active,
                        provider_factory="web_factory:build",
                        worker_env={"DUET_WEB_TESTING": "1", "PYTHONPATH": str(HERE), "DUET_FAKE_DELAY": args.delay})
    print(f"demo backend (mocked providers) on http://127.0.0.1:{args.port}", flush=True)
    print(f"sign in: http://127.0.0.1:{args.port}/auth/login?token={args.token}", flush=True)
    os.environ["DUET_WEB_TESTING"] = "1"
    uvicorn.run(create_app(settings, provider_factory=web_factory.build, probe=probe), host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
