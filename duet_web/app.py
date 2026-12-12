"""FastAPI app: authentication, a read API over the session folders, and the worker controls."""
from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from pydantic import ValidationError

from duet import acl
from duet.cli import default_providers
from duet.config import EFFORTS, Config, load_config
from duet.orchestrator import Orchestrator, check_repo
from duet.providers.base import Provider

from duet_web import conversation, files, runner as runner_module, security, store
from duet_web.models import (AGENT_NAME_PATTERN, MAX_TOPIC_CHARS, MODEL_PATTERN, ConsentIn, SessionIn,
                             effective_config)
from duet.cli import MAX_CONTEXT_CHARS
from duet_web.settings import Settings

PROBE_TTL_S = 30


def default_probe(config: Config, name: str) -> dict:
    """Ask the provider's own CLI whether it is signed in (`auth status` / `login status`: no model call)."""
    from duet.providers.claude_cli import ClaudeCLI
    from duet.providers.codex_cli import CodexCLI
    section = getattr(config.providers, name)
    if section is None:
        return {"configured": False, "ok": False, "kind": "config", "message": f"[providers.{name}] is not configured"}
    adapter = ClaudeCLI(section.path) if name == "claude" else CodexCLI(section.path, windows_sandbox=section.windows_sandbox)
    error = adapter.preflight(config.timeouts.preflight_seconds)
    return {"configured": True, "ok": error is None, "kind": error.kind.value if error else None,
            "message": error.message if error else "signed in"}


def create_app(settings: Settings, provider_factory: Callable[[Config], dict[str, Provider]] = default_providers,
               probe: Callable[[Config, str], dict] = default_probe) -> FastAPI:
    auth = security.Auth(settings)
    base = lambda: load_config(settings.config_path)  # noqa: E731 - read per request so edits apply
    sessions_dir = load_config(settings.config_path).session.dir
    runner = runner_module.Runner(settings, sessions_dir)
    streams = {"open": 0}
    streams_lock = threading.Lock()
    probes: dict[str, tuple[float, dict]] = {}

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        sessions_dir.mkdir(parents=True, exist_ok=True)
        runner.recover()
        yield
        runner.pause_all()

    app = FastAPI(title="duet", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(security.SecurityHeaders)
    app.state.settings, app.state.auth, app.state.runner, app.state.streams = settings, auth, runner, streams

    def public_guard(request: Request) -> None:
        if refused := security.check(request, auth, public=True):
            raise HTTPException(*refused)

    def guard(request: Request) -> None:
        if refused := security.check(request, auth):
            raise HTTPException(*refused)

    api = [Depends(guard)]

    # --- errors -------------------------------------------------------------------------------

    @app.exception_handler(runner_module.Refused)
    async def _refused(_: Request, exc: runner_module.Refused):
        body = {"detail": str(exc), "code": exc.code}
        if isinstance(exc, runner_module.ConsentRequired):
            body.update(repo=exc.repo, warning=acl.WARNING)
        return JSONResponse(body, status_code=409)

    @app.exception_handler(store.NotFound)
    async def _missing(_: Request, exc: store.NotFound):
        return JSONResponse({"detail": "not found"}, status_code=404)

    @app.exception_handler(ValidationError)
    async def _invalid(_: Request, exc: ValidationError):
        return JSONResponse({"detail": [{"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()]},
                            status_code=422)

    @app.exception_handler(ValueError)
    async def _bad_value(_: Request, exc: ValueError):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    # --- authentication -----------------------------------------------------------------------

    @app.get("/api/health", dependencies=[Depends(public_guard)])
    def health():
        return {"ok": True}

    @app.get("/auth/login", dependencies=[Depends(public_guard)])
    def login(token: str = ""):
        exchanged = auth.exchange(token)
        if exchanged is None:  # a stale or wrong link: show the app's own sign-in screen, not raw JSON
            return RedirectResponse("/", status_code=303)
        response = RedirectResponse("/", status_code=303)
        response.set_cookie(security.COOKIE, exchanged[0], httponly=True, samesite="strict", path="/",
                            max_age=settings.cookie_ttl_s)
        return response

    @app.get("/api/auth/session", dependencies=api)
    def whoami(request: Request):
        return {"csrf_token": auth.csrf_for(request.cookies.get(security.COOKIE)),
                "max_active_sessions": settings.max_active_sessions}

    @app.post("/api/auth/logout", dependencies=api)
    def logout(request: Request):
        auth.logout(request.cookies.get(security.COOKIE))
        response = JSONResponse({"signed_in": False})
        response.delete_cookie(security.COOKIE, path="/")
        return response

    # --- options and providers ----------------------------------------------------------------

    @app.get("/api/options", dependencies=api)
    def options():
        config = base()
        providers = {}
        for name in ("claude", "codex"):
            section = getattr(config.providers, name)
            providers[name] = {
                "configured": section is not None,
                "executable_found": bool(section and Path(section.path).exists()),
                "efforts": list(EFFORTS[name]),
                # Only models seen in your own config.toml: duet does not invent model names.
                "models_from_config": sorted({a.model for a in config.agents.values() if a.provider == name}),
                "model_hint": "run `codex debug models` to list the models your account offers" if name == "codex"
                else "use a model name or alias that your Claude account offers",
            }
        return {
            "providers": providers,
            "modes": [{"id": "symmetric", "roles": ["peer", "peer"]},
                      {"id": "propose-critique", "roles": ["proposer", "critic"]}],
            "defaults": {"mode": config.session.mode, "max_rounds": config.session.max_rounds,
                         "agents": [{"name": n, **a.model_dump()} for n, a in config.agents.items()],
                         "budget": config.budget.model_dump(include={"max_model_calls", "max_elapsed_seconds",
                                                                     "max_cost_usd", "max_total_tokens"})},
            "bounds": {"max_rounds": 6, "max_model_calls": 200, "max_elapsed_seconds": 14400,
                       "max_cost_usd": 1000, "max_total_tokens": 50_000_000},
            "limits": {"max_topic_chars": MAX_TOPIC_CHARS, "max_context_chars": MAX_CONTEXT_CHARS,
                       "agent_name_pattern": AGENT_NAME_PATTERN, "model_pattern": MODEL_PATTERN},
            "max_active_sessions": settings.max_active_sessions,
            "codex_consent": acl.WARNING,
        }

    @app.get("/api/providers/{name}/status", dependencies=api)
    def provider_status(name: str):
        if name not in ("claude", "codex"):
            raise store.NotFound(name)
        cached = probes.get(name)
        if cached and time.monotonic() - cached[0] < PROBE_TTL_S:
            return cached[1]
        result = probe(base(), name)
        probes[name] = (time.monotonic(), result)
        return result

    # --- sessions: read -----------------------------------------------------------------------

    def folder(session_id: str) -> Path:
        return store.session_dir(sessions_dir, session_id)

    @app.get("/api/sessions", dependencies=api)
    def list_sessions():
        out = []
        for sid in store.list_ids(sessions_dir):
            try:
                out.append(store.summary(sessions_dir / sid))
            except (OSError, ValueError):  # a session saved by something else or half-written: skip it
                continue
        return {"sessions": out}

    @app.get("/api/sessions/{session_id}", dependencies=api)
    def get_session(session_id: str):
        return store.detail(folder(session_id))

    @app.get("/api/sessions/{session_id}/transcript", dependencies=api)
    def transcript(session_id: str):
        return PlainTextResponse(store.transcript_text(folder(session_id)), media_type="text/markdown; charset=utf-8")

    @app.get("/api/sessions/{session_id}/messages", dependencies=api)
    def messages(session_id: str):
        found = conversation.parse(store.transcript_text(folder(session_id)))
        return {"messages": found, "count": len(found)}

    @app.get("/api/sessions/{session_id}/deliverable", dependencies=api)
    def deliverable_json(session_id: str):
        directory = folder(session_id)
        return {"markdown": store.deliverable_text(directory), "session_id": session_id,
                "run_state": store.run_state(directory, store.read_state(directory))}

    @app.get("/api/sessions/{session_id}/deliverable.md", dependencies=api)
    def deliverable_file(session_id: str, download: bool = False):
        text = store.deliverable_text(folder(session_id))
        headers = {"Content-Disposition": f'attachment; filename="duet-{session_id}.md"'} if download else {}
        return Response(text, media_type="text/markdown; charset=utf-8", headers=headers)

    @app.get("/api/sessions/{session_id}/events", dependencies=api)
    async def events(request: Request, session_id: str):
        directory = folder(session_id)
        with streams_lock:
            if streams["open"] >= settings.max_event_streams:
                raise HTTPException(429, "too many open live streams")
            streams["open"] += 1

        async def generate():
            counter, last_fp, last_digest, last_poll, last_sent = 0, None, None, 0.0, time.monotonic()
            try:
                while not await request.is_disconnected():
                    fingerprint = store.fingerprint(directory)
                    now = time.monotonic()
                    if fingerprint != last_fp or now - last_poll >= 2:
                        last_fp, last_poll = fingerprint, now
                        view = await run_in_threadpool(store.detail, directory)
                        digest = json.dumps(view, sort_keys=True, default=str)
                        if digest != last_digest:
                            counter += 1
                            kind = "snapshot" if last_digest is None else "update"
                            last_digest, last_sent = digest, now
                            yield f"id: {counter}\nevent: {kind}\ndata: {digest}\n\n"
                            if view["run_state"] == "finalized":
                                yield f"id: {counter + 1}\nevent: end\ndata: {{}}\n\n"
                                return
                    if now - last_sent > 15:
                        last_sent = now
                        yield ": ping\n\n"
                    await asyncio.sleep(0.4)
            finally:
                with streams_lock:
                    streams["open"] -= 1

        return StreamingResponse(generate(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    # --- sessions: create and control ---------------------------------------------------------

    @app.post("/api/sessions", status_code=201, dependencies=api)
    def create_session(body: SessionIn):
        config = effective_config(base(), body)
        repo = check_repo(body.repo, config.session.dir)
        orchestrator = Orchestrator.create(config, provider_factory(config), body.topic, repo, body.context)
        files.write_json(orchestrator.directory / files.CONFIG, config.model_dump(mode="json"))
        files.set_control(orchestrator.directory, "run")
        summary = store.summary(orchestrator.directory)
        return {**summary, "consent_required": acl.is_pending(config, repo)}

    @app.get("/api/sessions/{session_id}/consent", dependencies=api)
    def consent_status(session_id: str):
        directory = folder(session_id)
        config, state = store.effective_config(directory), store.read_state(directory)
        required = bool(config and acl.is_pending(config, state.repo))
        return {"required": required, "repo": state.repo, "warning": acl.WARNING if required else None}

    @app.post("/api/sessions/{session_id}/consent", dependencies=api)
    def give_consent(session_id: str, body: ConsentIn):
        directory = folder(session_id)
        config, state = store.effective_config(directory), store.read_state(directory)
        if config is None:
            raise runner_module.Refused("this session has no stored configuration", "not_controllable")
        acl.acknowledge(config, state.repo)
        return {"required": False, "repo": state.repo}

    for action in ("start", "pause", "resume", "stop", "finalize"):
        def make(action: str):
            def handler(session_id: str):
                return getattr(runner, action)(session_id)
            handler.__name__ = f"{action}_session"
            return handler
        app.post(f"/api/sessions/{{session_id}}/{action}", dependencies=api)(make(action))

    # --- the built frontend ------------------------------------------------------------------

    page_policy = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                   "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
    static_root = settings.static_dir.resolve()

    @app.get("/{path:path}", dependencies=[Depends(public_guard)], include_in_schema=False)
    def frontend(path: str):
        if path.startswith(("api/", "auth/")) or path in ("api", "auth"):
            raise HTTPException(404, "not found")
        policy = {"Content-Security-Policy": page_policy}
        target = (static_root / path).resolve()
        if path and target.is_file() and target.is_relative_to(static_root):
            return FileResponse(target, headers=policy)
        index = static_root / "index.html"
        if index.is_file():  # a single-page app: any other address is the app's own route
            return FileResponse(index, headers=policy)
        return PlainTextResponse("duet backend is running, but the frontend is not built. "
                                 "Run `npm install && npm run build` in the web folder, or use launch.ps1.",
                                 headers=policy)

    return app
