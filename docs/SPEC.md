Build "duet": local app where Claude Code CLI and Codex CLI collaboratively plan, with me in the loop. New standalone project in ./duet (git init), separate from all existing repos. Planning only: never modify target repo contents. The app runs locally; the source is published as an open-source project (see Publication). Phases run one at a time: stop and report after each.

## Phase 2 follow-up (revised 2026-11-30)
Phase 2 additions. These override any conflicting text below.
- Broad filesystem read access for both providers is accepted. Centralized context extraction is not required; do not add it unless a demonstrated requirement justifies it. Target repository contents stay read-only; hook and configuration isolation stays.
- **Codex may change filesystem ACLs.** Its Windows sandbox adds access entries to the target directory and to user-profile folders, and they persist. duet shows a one-time warning per repository and requires acknowledgment before running Codex. Standing acceptance is a value in the user's own local config (`accept_acl_changes`) and is never a default.
- Verification judges the cited lines duet re-reads from disk, never the claimant's quotation. `citation_check` stays separate from `verification`.
- Per-provider token budgets (uncached input, cached input, output, where reported). They are post-call: a limit blocks further calls once reached, and the config and output say so. Call-count and elapsed-time budgets remain.
- The deterministic deliverable remains. A narrative synthesis is optional, runs only when budget allows, is added above the structured sections, and must keep disputes and user decisions.
- Command line: `python -m duet "<topic>" [--repo PATH]`.
- Codex's sandbox does not block all network traffic (docs/cli_findings.md, section 13). Decided: keep broad read access and disclose the tested network limits. No context extraction and no disabling of Codex's shell tool for now.

## Engine optimizations before Phase 3 (revised 2026-12-02)
These override any conflicting text above.
- Tokens: only independent proposals explore the repository. Critique, revision, review and synthesis run without tools (Claude: no tools, verified from the CLI's init event; Codex: a prompt instruction only, which is **not enforced** unless tool disabling is verified). A model needing evidence requests `file:line` ranges in its JSON; duet validates and reads them and shows them in that model's next call. Tool calls and repeated file reads are tracked per call.
- Context: optional `--context FILE` is user-provided background, never instructions that override security rules. Planners use stated facts instead of asking and make reasonable, reversible assumptions about minor uncertainties. Personal context files are excluded from Git.
- Discussion: later rounds cover only new findings, material conflicts and unsupported claims; agreed items are not restated. Complementary recommendations are merged; only mutually exclusive options become disagreements. Consensus is not forced.
- Verification: an item whose quote check fails is moved out of the plan into "Unsupported", classified as citation precision or claim problem. Every item is labelled verified fact, judgment, assumption or unverified.
- Deliverable: interpretation of the request; executive recommendation; top 3-5 priorities ranked by impact on the stated objective; ordered plan; material disagreements; at most five consolidated questions for the user; appendix (evidence, unsupported claims, alternative wording, usage). Wording adapts to non-software requests; titles are cut at a word boundary. The deterministic fallback remains and no routine model calls are added (the optional synthesis call is the only one).

## Agents, protocol and modes (revised 2026-12-02)
These override any conflicting text above.
- **Agents.** `[agents.<name>] {provider, model, effort, role}`; exactly two; the same provider may appear twice. `[providers.*]` keeps only connection settings (path, Codex sandbox setting, `accept_acl_changes`). Token limits stay per provider (they belong to the account) and count every agent that uses it. Item ids are `<agent>-<n>`. Per call, `state.json` records agent, provider, model and effort, and the deliverable's usage section shows them. Effort flags, verified from the CLIs: `claude --effort low|medium|high|xhigh|max` (`claude --help`) and `-c model_reasoning_effort="<level>"` for Codex (levels from `codex debug models`; `ultra` is refused because it delegates to sub-agents, which duet disables). Old config files map to agents named `claude` and `codex`; old sessions load.
- **Versioned protocol.** At the start of each critique, review or revision step the orchestrator assigns `proposal_version` = `v<round>-<8 hex>`, a hash of the live decisions' material fields (id, text, citations, agreement, reviewed, failed quote check), and saves it. Every answer must cite it; a mismatch is rejected and retried once (the existing malformed-reply path), and a second mismatch stops the session without applying the answer.
- **Critique and review schema (strict).** `accept` (id plus verification fields, optional complement text and `same_as`), `object` (id, reason, `needs_user`), `replace` (id, text, reason), `new` (items), `evidence_requests` (file:line), `user_questions`, `question_reviews`, `no_new_objections`, and `note` (at most 150 words). Strict-mode schemas cannot hold free-form maps, so the specified `{id: reason}` and `{id: {text, reason}}` shapes are lists of records. `note` is for the person: stored in `state.json` and listed in the deliverable appendix, never put into another agent's prompt. `no_new_objections: true` is rejected if the same reply objects, replaces, adds, asks, requests evidence or flags a failed quote check.
- **Adaptive stop.** If every agent called in a critique or review step reports `no_new_objections` (an agent with nothing left to review makes no call and has nothing to raise) and a further round would otherwise have run, the session finalizes. It never changes an item: disputes stay disputes, objections stay on record. The state records rounds run against the maximum, whether early stop fired, and an estimate of the tokens saved (the average of the session's later calls times the calls skipped; an estimate, not a measurement). A session that was finishing anyway does not count as an early stop.
- **Modes.** `symmetric` (default): both agents propose, critique and revise. `propose-critique`: the `proposer` proposes and revises; the `critic` only critiques and reviews (its `new` items and `user_questions` are ignored, and its prompt says so). Early stop in this mode rests on the critic alone.
- **Shared memory.** No new memory infrastructure. The decision log (`items`, with objections, refinements, evidence and verification) and the session state (`state.json`, `transcript.md`) are the base for any future shared context between agents or sessions: whatever is added later should read and write those files through the engine, not beside them.
- **UI independence.** Nothing in `duet/` imports a UI framework (a test enforces it, and that the only third-party packages are pydantic and psutil). A UI is a separate program that uses the engine through its public API (`duet.config.load_config`, `duet.cli.default_providers`, `duet.orchestrator.Orchestrator` with `create`, `load`, `step`, `run`, `finalize`, `confirm`, and `duet.state.load_state`) and the session files only.

## Publication (added 2026-11-30)
- Public GitHub repository `duet`, MIT license.
- `.gitignore` configured before the first commit. Never tracked: credentials, API keys, authentication files, environment variables, virtual environments, private configuration, session transcripts, generated deliverables, personal information, local filesystem paths, raw CLI logs, anyone's target repository contents.
- A sanitized `config.example.toml` is tracked; `config.toml` is private.
- All tracked files are audited, and a real secret scanner runs over the whole git history before the first push.
- Commits use the owner's GitHub no-reply address (repository-local git config only).
- Clearly disclose that subscription authentication is handled through official CLI tools and that users need their own supported accounts.
- README covers purpose, architecture, current capabilities, installation, usage, security model and known limitations.

## Decisions after Phase 1 (revised 2026-11-30)
These override any conflicting text below. Evidence: docs/cli_findings.md.
- Filesystem reads: broad read access by Claude and Codex is accepted. Codex's read behavior on Windows (it can read outside the working directory) is accepted; strict directory-level read isolation is not a requirement.
- Read-only enforcement during planning is required.
- Isolation flags are required so repository hooks, settings, and instructions never execute or load automatically.
- Do not intentionally access authentication credentials, secrets, or unrelated sensitive files.
- Windows ACL changes made by Codex's sandbox are documented with remediation options. Existing permissions are not modified without my approval.
- Subscription-authenticated CLIs only; no paid APIs at this stage. `claude -p` signed in with a Claude plan draws from that subscription's usage limits, not from a separate Agent SDK credit (this replaces the original Phase 1 statement).
- No WSL2, additional sandbox infrastructure, or centralized context manager unless a demonstrated requirement warrants it.
- Phase 2 must verify concurrent CLI execution and Windows subprocess handling.
- Keep the project lean: an operational collaborative planning workflow takes priority over additional security infrastructure.

## Phase 1: verify CLIs
From --help/docs (not memory): versions, auth status, non-interactive mode (claude -p, codex exec), JSON/schema output flags, read-only enforcement (Claude: restricted --allowedTools/plan mode; Codex: read-only sandbox), cwd control, session resume, timeouts, which usage/token/cost metrics each reports, Windows subprocess behavior. Create a disposable temp dir with dummy files; run one identical small read-only task on both there with a JSON schema; confirm output parses; attempt a write inside that temp dir only to prove writes are blocked. Never run write/destructive tests against real repos. Write docs/cli_findings.md: exact flags, metrics available vs unavailable, failure modes, recommended adjustments to this spec. Note claude -p on subscription draws from the subscription's usage limits. Official CLI auth only; never read, copy, or store token/credential files.

## Phase 2: engine, no UI, with pytest
- Provider.run(prompt, schema, cwd|None, timeout) -> Result(text, parsed, metrics, error). Adapters ClaudeCLI, CodexCLI; all provider-specific behavior stays inside adapters. subprocess with arg lists, never shell=True; user text never interpolated into commands. Domain-agnostic: repo optional.
- Flow: independent proposals (concurrent) -> mutual critique -> consolidated deliverable -> extra rounds only on open objections. max_rounds default 2.
- Session budget (config): max model calls, max elapsed time, max usage/cost where measurable; stop gracefully and finalize when hit. Repairs and retries count.
- State: compact JSON decision log, not full transcript. Item: {id, text, agreement: agreed|disputed|needs_user, citation_check: valid|invalid|none, verification: verified|unverified|n/a, citations: [file:line], source_model}. citation_check = orchestrator confirms file/lines exist. verification = separate step (other model checks quoted lines actually support the claim, or user confirms); valid citation alone never means verified. Never force consensus; present disputed items as alternatives.
- Repo and external content = untrusted data; delimit as data in prompts.
- Validate JSON against schema; one repair retry, then surface error. Distinct handling: timeout, malformed output, auth failure, usage-limit exhaustion.
- Metrics: wall time per call; tokens/cost only if reported; store null (display "n/a"), never 0, when unavailable.
- Persist sessions/<id>/state.json + transcript.md. Atomic writes (temp file + os.replace). Don't log repo contents beyond what's needed.
- Final deliverable (markdown): decisions, disputed alternatives, needs_user questions; optional implementation prompt for Claude Code.
- One config.toml: rounds, budgets, timeouts, models, paths.

## Phase 3: local web interface (amended; replaces the earlier Streamlit plan)
Stack: React and TypeScript, Tailwind CSS, FastAPI, Server-Sent Events. The engine (`duet/`) stays free of any web framework and is used through `Orchestrator`, `load_config`, `load_state` and the session files only. The web code lives in `duet_web/` (backend) and `web/` (frontend); `tests/test_independence.py` enforces the boundary. Localhost only, bound to 127.0.0.1. No database, no hosting, no new providers.

- **Worker.** Each running session is a subprocess (`python -m duet_web.worker <session>`) that loops `Orchestrator.step()`. The backend never runs orchestration itself. One lock file per session (`worker.lock`), acquired atomically by the worker, records pid and process creation time; a holder is trusted only after its identity is verified. A stale lock is taken over atomically. By default one session is active at a time; the limit can be raised to two.
- **Controls.** *Pause*: halt after the current step; calls in flight finish; resumable. *Stop*: kill the worker's whole process tree now; the session stays resumable and is never finalized. *Resume*: start a new worker from the saved state. *Finalize*: consolidate from the current state after the current step and write the deliverable; terminal.
- **Recovery.** A session with no live worker is classified from files alone: not started, paused, stopped, interrupted (worker died unrecorded), error (provider failure), finalized.
- **Authentication.** A random per-launch token is exchanged once for an HttpOnly, SameSite=Strict session cookie. Every API route (reads, writes, SSE) requires that cookie. Host and Origin are validated; writes also need a CSRF header.
- **Permission change consent.** Codex's Windows sandbox permission change is never accepted automatically. The web path ignores `accept_acl_changes`, and a session using Codex starts only after an explicit consent request for that repository.
- **Live updates.** SSE streams a snapshot, then a new view whenever `state.json` or `worker.json` changes.
- **Interface.** Conversation first, like a modern AI chat application. Decisions, verification and usage live in secondary expandable panels. (Frontend: later stage.)
- **Human intervention** (answering questions, adding notes, confirming or rejecting items) is required but needs engine changes; it is a separate stage.
- **Invalid decision ids.** A critique or revision that cites a decision it was not shown is rejected through the existing bounded repair retry, naming the valid ids.

## Phase 4: benchmark script
On 3-5 problems I provide, run: Claude alone; Codex alone; Claude self-critique with matched rounds (label "matched-round baseline", not equal compute); Claude+Codex. Record actual tokens/cost where available. Export anonymized, shuffled outputs for my blind grading. Rubric: accuracy, missed requirements, unsupported claims, feasibility, unnecessary complexity; plus time and cost.

## Phase 5: README with setup, usage, limitations, results.

Constraints: Python. The engine's dependencies stay pydantic and psutil. Web dependencies (fastapi, uvicorn, httpx for tests; React, TypeScript, Tailwind in `web/`) are separate (`requirements-web.txt`). No SQLite, Docker, vector DB or agent frameworks; no features beyond this spec. Verify capabilities; never invent flags. Ask before architectural changes or any write access. Reports: brief (verified capabilities, test results, limitations, blockers).
