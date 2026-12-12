"""Launch the backend: python -m duet_web [--config config.toml] [--port 8765] [--max-active 1]"""
from __future__ import annotations

import argparse
import threading
import webbrowser
from pathlib import Path

import uvicorn

from duet_web.app import create_app
from duet_web.settings import DEFAULT_PORT, MAX_ACTIVE_LIMIT, PROJECT_ROOT, Settings


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m duet_web", description="duet local web backend (127.0.0.1 only)")
    parser.add_argument("--config", default=str(PROJECT_ROOT / "config.toml"))
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--max-active", type=int, default=1, choices=range(1, MAX_ACTIVE_LIMIT + 1),
                        help="sessions that may run at once (default 1)")
    parser.add_argument("--no-browser", action="store_true", help="do not open the sign-in link automatically")
    args = parser.parse_args()
    config = Path(args.config)
    if not config.is_file():
        raise SystemExit(f"No config file at {config}. Copy config.example.toml to config.toml and edit it.")
    settings = Settings(config_path=config.resolve(), port=args.port, max_active_sessions=args.max_active)
    print(f"duet backend on http://127.0.0.1:{settings.port}", flush=True)
    print(f"Sign in once with: http://127.0.0.1:{settings.port}/auth/login?token={settings.launch_token}", flush=True)
    print("The link works once. Keep this window open; Ctrl+C pauses running sessions after their current step.", flush=True)
    if not args.no_browser:  # the link is single use, so opening it here is the same as clicking it
        threading.Timer(1.5, webbrowser.open, [f"http://127.0.0.1:{settings.port}/auth/login?token={settings.launch_token}"]).start()
    uvicorn.run(create_app(settings), host="127.0.0.1", port=settings.port, log_level="warning")


if __name__ == "__main__":
    main()
