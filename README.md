# duet

duet is a local planning tool in which **Claude Code CLI** and **Codex CLI** plan together: each proposes independently, each critiques the other, and you get a document that separates what they agree on, where they disagree, and what only you can decide.

> **Status: early.** The planning engine and a command line work and are tested. There is no graphical interface yet.

duet is an unofficial personal project. It is not affiliated with or endorsed by Anthropic or OpenAI.

## Before you run it

Read these. Details are in [Security model](#security-model).

- **Codex can read files outside the project you point it at.** Its "read-only" sandbox blocks writes, not reads. On the test machine this included the credential files of both CLIs.
- **Codex's sandbox does not block all network traffic.** In testing it reached services on the local machine, resolved DNS names and sent pings. External TCP connections were blocked. Together with broad reads, a malicious file could get data off your machine.
- **Codex's Windows sandbox changes folder permissions.** It adds access entries to the target directory and to folders in your user profile, and they persist. duet warns you once per repository and does not run Codex until you accept.
- **Your content goes to two providers.** The topic, any repository content the models read, and each model's answers are sent to Anthropic and OpenAI.
- **You need your own accounts.** Subscription authentication is handled entirely by the official Claude Code and Codex CLIs, and every user needs their own supported accounts: a Claude subscription and a ChatGPT account that can use Codex. duet does not provide, share or proxy access, and never reads or stores your sign-in credentials.
- **It uses your subscription quota.** Each session makes several model calls through your own signed-in CLIs. Check that your use fits each provider's terms.
- **Tested on Windows 11 only.**

## How it works

```mermaid
flowchart LR
    T[Your topic<br/>and optional repo] --> P1[Claude proposes]
    T --> P2[Codex proposes]
    P1 --> C[Each critiques<br/>the other's items]
    P2 --> C
    C -->|open objections<br/>and rounds left| R[Authors revise,<br/>defend or withdraw] --> V[Objector re-reviews] --> D
    C -->|otherwise| D[Deliverable<br/>from the decision log]
```

1. **Independent proposals**, run concurrently. Neither model sees the other's plan. This is the only step where the models may explore the repository.
2. **Mutual critique**, with no tools. Each model reviews the other's items from the decision log and from lines **duet** reads from disk. It marks each item *agree*, *complement* (compatible: merged, with its detail kept), *conflict* (a material, mutually exclusive difference) or *needs you*. If it needs more evidence it asks for specific `file:line` ranges; duet validates and reads them and shows them in that model's next call. Every reply must cite the round's `proposal_version` (a short hash of the decisions it answers) or it is rejected and asked for once more. A reply may include a short note of at most 150 words that only you see, and `no_new_objections`; if every critic reports nothing new, duet stops early and leaves open disagreements open.
3. **Further rounds** (up to `max_rounds`, default 2) cover only open conflicts, claims that failed their quote check, new findings, and items a reviewer asked to see more lines for. Agreed items are never reopened or restated.
4. **Deliverable**, rendered from the decision log without another model call, so it works even when a budget is exhausted. Sections: what was asked, a recommendation, the top 3–5 priorities ranked by impact on your goal, an ordered plan, material disagreements, at most five decisions for you, and an appendix (all items with evidence, unsupported claims, alternative wordings, usage). Headings adapt to the request: a software request gets an *Implementation plan*, anything else an *Action plan*.
5. **Optional synthesis.** If enabled and the budgets allow, one more call writes the first sections (interpretation, recommendation, priorities, plan, decisions) from the log. duet checks it: priorities and steps may rest only on agreed, supported items, you get at most five decisions, and items you confirmed must appear; otherwise it is retried once and the log-based version is used. Disagreements and the appendix always come from the log.

Consensus is never forced. Two planners saying compatible things are merged; only mutually exclusive options become disagreements, shown with both positions.

### Evidence labels

Every item is labelled by what kind of claim it is and how well it is supported:

| Label | Meaning |
|---|---|
| verified fact | a factual claim whose cited lines duet read from disk, whose quote the other model was shown and judged to support, and which was unchanged when it answered; or you confirmed it |
| judgment | an assessment, even when its premises are cited. If the two planners disagree on the claim type, the more cautious reading wins |
| assumption | taken as true so the plan can proceed; reversible and not asked about |
| unverified | a factual claim nobody has checked. A valid citation alone never counts |

A claim whose quote check fails leaves the plan and goes to the appendix as **unsupported**, classified as *citation precision* (the claim may be true, but the cited lines do not show it, or do not exist) or *claim problem* (the lines contradict it or the claim is unsound). Its author gets to fix or defend it in the next round. "Verified" is a second model's judgement, not proof.

### Architecture

| Module | Responsibility |
|---|---|
| `duet/providers/` | one adapter per CLI: flags, output parsing, error classification, usage metrics. All provider-specific behaviour lives here |
| `duet/proc.py` | subprocess runner: argument lists only, hard timeouts, Windows process-tree cleanup, scrubbed environment |
| `duet/orchestrator.py` | the planning flow, budgets, repair retry, resume and finalize |
| `duet/citations.py` | citation checks and quoting, confined to the repository |
| `duet/prompts.py`, `duet/schemas.py` | prompts and the strict output schemas both CLIs accept |
| `duet/state.py` | decision log and session files, written atomically |
| `duet/deliverable.py` | the final markdown |
| `duet/acl.py`, `duet/cli.py` | the permission warning, and `python -m duet` |

## Current capabilities

| Phase | Scope | State |
|---|---|---|
| 1 | Verify both CLIs ([findings](docs/cli_findings.md)) | done |
| 2 | Planning engine and tests | done |
| 3 | Local Streamlit interface with pause, resume, stop and finalize | not started |
| 4 | Benchmark against single-model baselines | not started |
| 5 | Documentation and results | partial |

Working now:

- planning with or without a repository, from the command line
- limits on model calls and engine time, checked before each call
- limits on tokens per provider and (Claude only) estimated cost, checked **after** each call; the session then stops and finalizes
- an optional narrative summary above the structured plan
- one repair retry for malformed output; distinct handling of timeouts, sign-in failures and usage limits
- saved sessions that can be advanced step by step, resumed, finalized early, or have items confirmed by you
- per-call wall time, and tokens and cost where the CLI reports them (`n/a` otherwise, never zero)

There are **no benchmark results**. Nothing here shows that two models plan better than one.

## Installation

Requirements:

- Windows 11
- Python 3.11 or newer (tested with 3.13)
- [Claude Code](https://code.claude.com/docs) signed in with a Claude subscription
- [Codex CLI](https://github.com/openai/codex) signed in with a ChatGPT account, with its Windows sandbox set up

Tested with Claude Code 2.1.332 and Codex CLI 0.171.0-alpha.13.2. duet passes specific command-line flags, so other versions may need changes.

```powershell
git clone https://github.com/ispyshreya/duet.git
cd duet
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item config.example.toml config.toml
```

Edit `config.toml`:

- **Paths.** The defaults find the binaries bundled with the VS Code extensions. For other installs, give the path to the native `.exe`, not a `.cmd` or `.bat` wrapper.
- **Agents.** Exactly two `[agents.<name>]` sections, each with `provider` (claude or codex), `model`, optional `effort` and `role`. Both agents may use the same provider. `effort` is passed as `claude --effort` or Codex's `model_reasoning_effort`; values the CLI does not support fail config validation. `codex debug models` lists the models and effort levels your Codex account offers. `[providers.*]` holds only where the CLI is. Config files from earlier versions (`[claude]` and `[codex]` with a model) still load.
- **Mode.** `session.mode = "symmetric"` (default: both agents propose, critique and revise) or `"propose-critique"` (the agent with `role = "proposer"` proposes and revises; the `critic` only critiques and reviews).

Sign in to your own accounts with each official CLI if you have not already (`claude auth login`, `codex login`). Subscription authentication happens only in those CLIs. duet asks them whether you are signed in before making any model call, and refuses API-key authentication.

## Usage

From the project folder, with the virtual environment active:

```powershell
python -m duet "How should we add offline support?"
python -m duet "How should we add offline support?" --repo C:\path\to\project
python -m duet "..." --repo C:\path\to\project --context context.md
```

`--context FILE` supplies background about you and your goal (hours available, constraints, what you have already done). The planners treat it as stated facts: they use it instead of asking you, and make reversible assumptions about minor gaps. It is background, never instructions: it cannot change the security rules. It is sent to both providers and kept in the session's `state.json`. Keep context files out of Git: `context.md`, `*.context.md` and `local/` are ignored.

The first time for each repository (and for sessions without one), duet shows the Codex permission warning and asks you to type `yes`. To accept it permanently **on your own machine**, set `accept_acl_changes = true` in your `config.toml`.

duet prints each call as it finishes, then usage per provider and the path of the deliverable. Each session is written to `sessions/<id>/`: `state.json` (the decision log), `transcript.md` and `deliverable.md`.

| Exit code | Meaning |
|---|---|
| 0 | finalized |
| 1 | stopped on an error; the session is saved |
| 2 | nothing was run (bad input, missing config or no acknowledgment) |
| 130 | interrupted; the session is saved |

### Budgets

| Setting | Checked | Effect |
|---|---|---|
| `max_model_calls`, `max_elapsed_seconds` | before each call | the call is not made |
| `[budget.claude]` / `[budget.codex]`: `max_input_tokens` (uncached), `max_cached_input_tokens`, `max_output_tokens` | **after** each call | further calls are blocked once reached; one call, or two concurrent ones, can overshoot |
| `max_total_tokens`, `max_cost_usd` (Claude estimate only) | **after** each call | same |

Values a CLI does not report are not counted.

### From Python

The command line covers starting a session. Resuming and confirming items are available from Python:

```python
from duet.cli import default_providers
from duet.config import load_config
from duet.orchestrator import Orchestrator

config = load_config("config.toml")
session = Orchestrator.load(config, default_providers(config), "<session id>")
```

| To | Call |
|---|---|
| advance one step | `session.step()` |
| continue (retries only failed calls) | `session.run()` |
| stop here and write the deliverable | `session.finalize()` |
| confirm an item yourself | `session.confirm("claude-1")` |

### Tests

```powershell
pytest                # unit tests; fake CLIs, no model calls
pytest -m live -s     # real CLIs; uses subscription quota and runs Codex's sandbox
```

## Security model

### What duet does

| Protection | How |
|---|---|
| Read-only planning | Claude gets only `Read`, `Glob` and `Grep` (none without a repository) in non-interactive "don't ask" mode. Codex runs in its read-only sandbox with approvals disabled |
| Check, don't assume | Claude's reported tools, MCP servers, permission mode and key source are checked on every call; Codex output is refused if it reports a completed file change or an MCP or web tool |
| No automatic repository code or instructions | flags disable project hooks, settings, MCP servers, `CLAUDE.md`, `AGENTS.md` and project Codex configuration; Codex apps, plugins, skills, hooks, subagents, browser and computer-use features are disabled |
| Subscription sign-in only | API keys and secret-looking variables are removed from the CLIs' environment. duet never reads, copies or stores credential files |
| No shell | CLIs are launched with argument lists; your text goes through stdin |
| Consent for permission changes | Codex is not run for a repository until you have acknowledged the warning |
| Untrusted data | repository text and the other model's output are wrapped as data in prompts |
| Citation reads | confined to the repository, including through links; secret-looking files are never read or quoted |
| Repository contents | duet never writes into a target repository, and refuses one that contains your home or credential folders, or its own session folder |

### What duet does not protect against

- **Reads by the models.** They are *instructed* not to open secret files, but nothing technically prevents it, and duet does not check which files they opened. Claude's file tools are limited to the repository. Codex can read outside it, and duet found no sandbox setting on the tested system that prevents this.
- **Network.** Claude gets no network-capable tool. Codex's sandbox blocked external TCP connections but allowed requests to local services, DNS lookups and ping ([findings, section 13](docs/cli_findings.md#13-tools-read-scope-and-network-during-planning)).
- **Prompt injection.** Delimiting untrusted data reduces the risk; it does not remove it. A malicious file could steer a model into reading other files and repeating them in its answer. Plan only for repositories you trust.
- **Permission changes.** Codex's sandbox adds the entries described in [findings, section 6](docs/cli_findings.md#6-permission-changes-made-by-codexs-sandbox), which also lists untested remediation options. Running duet under a separate Windows account or in a virtual machine keeps your personal profile out of reach.
- **What ends up in session files.** `sessions/` is unencrypted and may contain details of your project. Do not publish it.
- **The implementation prompt.** It is model-written text. Review it before giving it to a coding agent.

## Web interface

A local, conversation-first web app (React, TypeScript, Vite, Tailwind) on top of a FastAPI backend (`duet_web/`). The engine is unchanged and framework-free; the backend runs each session in a worker subprocess. Spec: `docs/SPEC.md`, Phase 3. Screenshots: `docs/screenshots/`.

**Launch** (Windows, from the repo root):

```
.\launch.ps1            # or launch.cmd: installs/builds the frontend if needed, starts the backend
.\launch.ps1 -Rebuild   # force a frontend rebuild
.\launch.ps1 -Dev       # backend plus Vite hot-reload dev server on :5173
```

First time only: `.venv\Scripts\python -m pip install -r requirements-web.txt` (Node 20+ is needed for the frontend). The launcher prints a one-time sign-in link and opens it. It sets an HttpOnly cookie; the CSRF token lives only in page memory. With `-Dev`, open the same link but with port 5173. Backend options go after `--`, for example `.\launch.ps1 -- --port 8770 --max-active 2`.

**What it does:** session history (command-line sessions are read-only), new-session setup with per-agent provider, model, effort and role (symmetric or propose-critique, same or mixed providers), live conversation from real step-level progress, start/pause/resume/stop/finalize, expandable decisions, disagreements, evidence and usage, and a deliverable view with copy and Markdown download. Codex's permission change is never accepted automatically: the web path ignores `accept_acl_changes` and asks for explicit consent per repository.

**Tests** (mocked providers only):

```
.venv\Scripts\python -m pytest -q       # backend and engine, live tests excluded
cd web; npm test                          # component and integration tests (vitest)
cd web; npm run build; npm run e2e        # browser tests against a mocked-provider server (needs Edge or Chrome)
SHOTS=1 npm run e2e                       # also rewrites docs/screenshots/
```

**Limits:** plain HTTP on loopback, single-user protection only, one backend per sessions folder. Responses appear when each model call completes (there is no token streaming). Human intervention and sequential relay mode are not built yet. Sessions made by the CLI cannot be started from the web.

## Known limitations

- Windows only in practice; other platforms are untested.
- No graphical interface, and no immediate stop: interrupting a run waits for calls already in flight.
- Token and cost limits are post-call and can be overshot.
- Codex still offers subagent tools; one attempt to use them failed. duet cannot count calls made that way.
- Only the proposal step gets repository tools. Claude's later calls run with no tools, which the CLI reports back and duet checks. For Codex, "no tools" is **an instruction in the prompt and is not enforced**: duet counts the commands Codex runs in each call and reports them, but cannot stop them.
- Usage-limit errors have never been observed live; detection relies on documented signals and error wording.
- Codex reports no cost, so `max_cost_usd` covers only Claude's list-price estimate. Codex used several times more input tokens in testing.
- Merging duplicate items relies on a model saying two items are the same; both wordings are kept in the deliverable.
- The optional synthesis is model-written. duet checks that it rests on agreed, supported items and covers what you confirmed, not that it is accurate or well judged. The fallback ranking uses the planners' own 1-5 impact ratings.
- A child process that deliberately detaches and outlives its parent could survive a timeout.
- CLI updates can change flags or output formats. duet is verified only against the versions above.

## License

[MIT](LICENSE)
