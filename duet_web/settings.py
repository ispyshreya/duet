from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PORT = 8765
MAX_ACTIVE_LIMIT = 2


@dataclass
class Settings:
    config_path: Path
    port: int = DEFAULT_PORT
    host: str = "127.0.0.1"
    max_active_sessions: int = 1
    launch_token: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    cookie_ttl_s: int = 12 * 3600
    max_event_streams: int = 16
    worker_start_timeout_s: float = 15.0
    static_dir: Path = PROJECT_ROOT / "web" / "dist"  # the built frontend, served at /
    # Testing only: forwarded to the worker, which honours it only when DUET_WEB_TESTING=1.
    provider_factory: str | None = None
    worker_env: dict[str, str] = field(default_factory=dict)

    def __post_init__(self):
        if not 1 <= self.max_active_sessions <= MAX_ACTIVE_LIMIT:
            raise ValueError(f"max active sessions must be 1 to {MAX_ACTIVE_LIMIT}")

    @property
    def allowed_hosts(self) -> set[str]:
        return {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}

    @property
    def allowed_origins(self) -> set[str]:
        return {f"http://{h}" for h in self.allowed_hosts}
