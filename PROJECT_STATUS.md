# Project status

Last updated: 2026-12-12. Specification: [docs/SPEC.md](docs/SPEC.md). Direction: [docs/ROADMAP.md](docs/ROADMAP.md).

Read this first when picking the project back up.

## Where things stand
| Phase | State |
|---|---|
| 1. Verify both CLIs | Done ([findings](docs/cli_findings.md)). |
| 2. Engine (symmetric and propose-critique) | Done. |
| 3. Local web interface | **Backend and frontend built and pushed; not yet signed off.** Replaces the earlier Streamlit plan. |
| Human intervention, sequential relay | Approved requirements, not built. Need engine changes. |

## Done in the latest session (2026-12-11)
- **Web backend** (`duet_web/`): FastAPI on 127.0.0.1, one worker subprocess per session, atomic per-session
  lock with verified holder identity, recovery from files alone, pause / stop / resume / finalize, SSE live updates,
  one-time token exchanged for an HttpOnly cookie plus CSRF header, explicit per-repository consent for Codex's
  Windows permission change.
- **Web frontend** (`web/`): React, TypeScript, Vite, Tailwind. Session history, new-session setup per agent,
  live conversation, details panels (decisions, disagreements, usage), deliverable view with copy and download.
  Screenshots in `docs/screenshots/`.
- **Launchers:** `launch.ps1` / `launch.cmd` (`-Rebuild`, `-Dev`).
- **Engine change:** a critique or revision that cites a decision id it was not shown is now rejected through the
  bounded repair retry, which names the valid ids (`duet/orchestrator.py`, tests in `tests/test_orchestrator.py`).
- **Boundary test:** `tests/test_independence.py` keeps `duet/` free of web imports.
- Docs: README "Web interface" section; SPEC Phase 3 rewritten for the web stack; ROADMAP updated.
- `.gitattributes` added so line endings stay normalized (the working copy had been converted to CRLF).

## Test status
- Python (`.venv\Scripts\python -m pytest -q`): 376 passed, 2 skipped on Linux; 4 failures there looked
  platform-specific (a Windows backslash path, and timing tests that pass or fail between runs). The push script
  runs the suite on Windows and pushes only if it passes.
- Frontend (`cd web; npm test`, `npm run e2e`): **not re-run in this handoff.** Run them before signing off.

## Next steps
1. Run the frontend tests and the e2e browser tests; fix anything they show.
2. Try a real session end to end in the web app with both CLIs (live, uses subscription quota).
3. Decide whether Phase 3 is accepted. ROADMAP and SPEC still call the frontend "a later stage"; update them
   once it is accepted.
4. Then choose the next stage: human intervention (answer questions, add notes, confirm or reject items) or
   sequential relay mode. Both need engine changes.

## Working remotely
Start Claude Code Remote Control from the repo root (`claude remote-control --name "Duet"`) and connect from the
Claude app or claude.ai/code. The session runs on this computer, so it has to stay on and awake. Remote Control gives
you the Claude Code conversation, not the web app's UI.
