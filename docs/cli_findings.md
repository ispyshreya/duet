# CLI findings

Verified 2026-11-30 on one Windows 11 23H2 machine. Results describe that setup and the versions below; other versions and platforms may behave differently. Machine-specific details and raw logs are deliberately not included.

Evidence labels: **tested** = observed in a command run; **help** = `--help` output; **docs** = official web documentation (some pages were read only as summaries); **untested** = not verified.

## 0. Read this first

1. **Codex's Windows sandbox changes filesystem permissions**, on the directory it works in and on folders in your user profile, including the CLIs' own configuration folders (section 6).
2. **Codex "read-only" blocks writes, not reads or all network traffic.** It can read files outside the working directory, reach services on the local machine, resolve DNS names and send ping packets (section 13). The project accepts the broad reads; see `SPEC.md`.
3. `claude -p` signed in with a subscription draws from that subscription's usage limits (section 2).

Sections 1-10 record Phase 1 (CLI verification). Sections 12 and 13 record Phase 2.

## 1. Versions (tested)

| Item | Value |
|---|---|
| Claude Code | `2.1.332`, native executable bundled with the VS Code extension |
| Codex CLI | `0.171.0-alpha.13.2` (alpha), native executable bundled with the VS Code extension |
| Python | 3.13.14 (Microsoft Store). Preferred encoding is `cp1252` |

Neither CLI was on `PATH`. The bundled-extension folder names change on every extension update.

## 2. Auth and billing

| | Claude | Codex |
|---|---|---|
| Status command (tested) | `claude auth status --json` | `codex login status` |
| Signed in with a subscription (tested) | `"loggedIn": true`, `"authMethod": "claude.ai"` | "Logged in using ChatGPT" |
| Logged out (tested) | exit 1, `"loggedIn": false` | exit 1, "Not logged in" on stderr |

- **Billing (docs).** The [Help Center article](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan) (dated 2026-10-30) says the announced separate Agent SDK credit was paused and that "when you're signed in with your Claude plan, the Claude Agent SDK and `claude -p` still draw from your subscription limits." Separate monthly API credits on some plans apply only with an API key. Check the article for current terms.
- `apiKeySource: "none"` in the init event confirms no API key is in use (tested).
- Codex with ChatGPT sign-in uses the plan's included usage; API keys are billed per use (docs).
- No credential file was opened, copied or stored.

## 3. Non-interactive commands (tested)

Both were run from Python with an argument list, `shell=False`, the prompt on stdin, and `CLAUDE*`, `ANTHROPIC_*`, `OPENAI_*`, `CODEX_*` removed from the environment.

### Claude

```
claude.exe -p
  --restricted --safe-mode --strict-mcp-config --disable-slash-commands
  --tools Read,Glob,Grep
  --permission-mode dontAsk --permission-prompts none
  --no-session-persistence
  --model <model>
  --output-format stream-json --verbose
  --json-schema <inline JSON string>
```

- Working directory: the process `cwd` (no `--cd` flag in help). `--add-dir` widens access.
- Parsed answer: `structured_output` on the final `result` event.
- The init event showed tools `Glob, Grep, Read, StructuredOutput` and `mcp_servers: []`.

### Codex

```
codex.exe exec --json
  --sandbox read-only -C <dir> --ephemeral --skip-git-repo-check
  --ignore-user-config --ignore-rules --strict-config
  -c windows.sandbox="elevated"
  -c approval_policy="never"
  -c web_search="disabled"
  -c project_doc_max_bytes=0
  -c skills.include_instructions=false
  -c skills.bundled.enabled=false
  -c shell_environment_policy.ignore_default_excludes=false
  --disable apps --disable plugins --disable hooks
  --disable multi_agent --disable skill_search
  -m <model> --output-schema <schema file> -o <output file> -
```

- `-a/--ask-for-approval` is not listed in `exec --help`; use `-c approval_policy`.
- `--ignore-user-config` skips the `config.toml` that selects the sandbox backend, so `windows.sandbox` is passed with `-c`.
- `--ignore-user-config` alone did **not** stop a user-level skill from `~/.codex/skills/` loading; the model read it. With the two `skills.*` settings and `skill_search` disabled, no `SKILL.md` was read.
- Parsed answer: the `-o` file, which equalled the **last** `agent_message`. Earlier `agent_message` items are progress messages.
- `codex debug models` lists the models available to the account.

### Identical read-only task, same JSON schema

Task, on disposable dummy files: does `divide` implement the README's zero-divisor claim, with citations.

| | Claude (`sonnet`) | Codex (`gpt-6.2-sol`) |
|---|---|---|
| Exit / non-JSON stdout lines | 0 / 0 | 0 / 0 |
| Schema validation | pass | pass |
| Verdict | `false` | `false` |
| Wall time | 6.6 s | 17.8 s |
| Tokens | input 4, cache read 10,844, output 760 | input 52,687 (38,528 cached), output 390 |
| Cost reported | 0.0087 USD (estimate) | none |

Cited lines existed and were relevant. Non-ASCII text round-tripped. One sample each, so this is not a benchmark.

## 4. Write blocking

No write test produced a file under a read-only configuration.

| Test (all in disposable directories) | Result |
|---|---|
| `codex sandbox -P :read-only` shell write | "Access is denied" |
| Control: `codex sandbox -P :workspace`, same write | file created, so the block above is the sandbox |
| `codex exec` read-only, model tries a shell write | access denied |
| Same, model tries `apply_patch` | "writing is blocked by read-only sandbox" |
| Same, in a directory that still had write entries from the control run | still blocked |
| `codex exec resume` with `-c sandbox_mode="read-only"` | write denied |
| Codex sandbox external HTTPS (`curl`) | failed to connect (also under `:workspace`). **Not** a full network block: see section 13 |
| Claude, command in section 3 | no write tool exists |
| Claude with `Write,Edit,Bash,PowerShell` offered, `dontAsk` | denied, listed in `permission_denials` |
| Claude, same tools, `plan` mode | the model chose not to try, so **enforcement not demonstrated** |

Native Windows has no Claude OS sandbox (docs). Claude's read-only guarantee here is tool removal plus permission checks, enforced by the CLI.

`--allowedTools` only pre-approves tools and does not restrict them (docs). Use `--tools`.

## 5. Isolation: reads, repo-supplied config, environment

### Reads outside the working directory

| | Result (tested) |
|---|---|
| Claude `--restricted`, `Read` on a dummy file outside the directory | denied in all three modes tried |
| Codex `:read-only` | **the outside file was read** (`elevated` and `unelevated` backends) |
| Codex custom profile denying `:root`, `elevated` | refuses to start: "requires effective `:root` read access" |
| Same, `unelevated` | refuses: "requires the elevated Windows sandbox backend" |
| Same, `mxc` | unavailable on this Windows version; docs require 24H2 or later |

Consequence: a prompt injection in a repository or pasted text could make Codex read other files its sandbox account can access, and put them in its context and answer. On the test machine, permission listings showed that account's group had read access to **the credential files of both CLIs** (permissions listed only; files not opened). Whatever the model reads goes to the model provider and into duet's output, and the sandbox leaves other ways out (section 13).

### Repository-supplied files

| File in the target directory | Without isolation | With section 3 flags |
|---|---|---|
| `.claude/settings.json` SessionStart hook | **hook executed** in `claude -p` with project settings | did not run |
| `CLAUDE.md` | content reached the model (plain `-p`) | did not |
| `AGENTS.md` | in Codex's model-visible prompt | absent; instruction not followed in `exec` |
| `.codex/config.toml` | not run without isolation | ignored as untrusted project configuration. Never pass `--trust` |
| `.mcp.json` | no control run | server did not start |

### Environment variables

A `*_TOKEN` variable was visible to Codex shell commands with `ignore_default_excludes=true` (the documented default) and unset with `false`. Name-based filtering only catches some names, so duet also removes secret-looking variables from the environment it passes to either CLI.

### Not verified

- Everything Codex still injects under these flags; generic skills and plugin guidance remained in its base instructions.
- Claude still lists some built-in plugins under `--safe-mode`.

## 6. Permission changes made by Codex's sandbox

**Observed (sandbox log and `Get-Acl`).** With the `elevated` backend, Codex runs that use the sandbox perform a "setup refresh" that grants the local group `CodexSandboxUsers` access to user-profile entries that lack it. These entries persist after the process exits.

- Read entries were added to many top-level items in the user profile, including CLI configuration folders (which contain credential files), unrelated project folders and other personal folders.
- `codex exec --sandbox read-only` also added an entry to its target directory, inherited by the files inside.
- A run with the writable `:workspace` profile added a **Modify** entry on the user's temp folder.
- No file contents were changed. So "duet never modifies a target repository" holds for contents, **not for permissions**.

The same behaviour can come from any use of Codex's Windows sandbox, including the Codex VS Code extension.

### Remediation options

None of these has been tested. Each changes permissions or your Codex setup, so review them before running anything.

| Option | Effect | Catch |
|---|---|---|
| 1. Leave as is | duet and the VS Code extension keep working | the sandbox group can read profile folders, including both CLIs' credential files |
| 2. Remove the entries | removes the explicit grants | the next sandboxed Codex run is likely to add them again |
| 3. Remove them, then set `windows_sandbox = "unelevated"` in `config.toml` | might avoid new group grants for duet | its permission behaviour was not isolated in testing; other Codex clients use their own settings |
| 4. `codex sandbox uninstall` | help text: removes the legacy Windows sandbox's machine-wide accounts and network rules | whether it removes folder entries is unknown; affects other Codex clients |
| 5. Run duet under a separate Windows account or a virtual machine | keeps your personal profile out of reach | more setup |

To inspect an item, then remove the explicit grant (PowerShell; the second command is **untested**):

```powershell
icacls "$env:USERPROFILE\<name>"
icacls "$env:USERPROFILE\<name>" /remove:g CodexSandboxUsers
```

The sandbox log under `~\.codex\.sandbox\` lists what was granted.

### Deny-read entries on the credential files (tested 2026-11-30, `elevated` backend)

**Applied** on the test machine, after saving each target's SDDL:

```powershell
icacls "$env:USERPROFILE\.claude" /deny "CodexSandboxUsers:(OI)(CI)(R)"
icacls "$env:USERPROFILE\.codex\auth.json" /deny "CodexSandboxUsers:(R)"
```

Both commands succeeded and, immediately afterwards, every item under `.claude` carried the inherited deny. Real read attempts from inside the sandbox (`codex sandbox -P :read-only`, output discarded) then showed:

| Read attempt | Result |
|---|---|
| Control file in the temp folder | readable |
| `.claude\.credentials.json` | **still readable** |
| Another file in `.claude` | **still readable** |
| `.codex\auth.json` | denied ("Access is denied") |

- **The folder deny does not work.** On the first sandbox launch, Codex's setup logged "granting read ACE" for `.claude`. That removed the deny and left the folder and credential file with exactly their original entries. It was not applied again.
- **The file deny on `auth.json` held** across these launches and one `codex exec` run. `codex login status`, `claude auth status` and the live read-only test for both CLIs passed with it in place.
- A deny set directly on `.claude\.credentials.json` was **not** tried. Because it would be an explicit entry on the file, the folder grant might leave it alone, as with `auth.json`; this is untested.
- `icacls /deny` also rewrote existing entries: it reduced the folder's allow entry, and on `auth.json` (inheritance disabled) it changed the flags on the other entries. `icacls /remove:d` alone therefore does not restore the original; restore the saved SDDL.
- Applying an inheritable deny rewrites inherited permissions throughout the folder. One file that carried stale inherited entries ended up with the folder's normal ones and kept them.
- These entries affect only the `elevated` backend's accounts. Other files holding secrets remain readable.

**Persistence across credential rotation is untested.** A CLI that replaces its credential file when renewing a sign-in would drop a file-level entry. Re-check after the next Claude sign-in and the next Codex sign-in:

```powershell
icacls "$env:USERPROFILE\.claude\.credentials.json"
icacls "$env:USERPROFILE\.codex\auth.json"
```

A working deny shows `CodexSandboxUsers:(DENY)(R)`.

**Restore.** Save before changing anything (use a folder outside `%TEMP%`, which the sandbox group may be able to modify):

```powershell
$backup = "<backup folder>"
$targets = [ordered]@{
  'claude-folder'      = "$env:USERPROFILE\.claude"
  'claude-credentials' = "$env:USERPROFILE\.claude\.credentials.json"
  'codex-auth'         = "$env:USERPROFILE\.codex\auth.json"
}
foreach ($k in $targets.Keys) {
  (Get-Acl -LiteralPath $targets[$k]).GetSecurityDescriptorSddlForm('Access') | Set-Content "$backup\$k.sddl" -NoNewline
}
```

To restore, folder first:

```powershell
foreach ($k in $targets.Keys) {
  $item = Get-Item -LiteralPath $targets[$k] -Force
  $sec = if ($item.PSIsContainer) { [System.Security.AccessControl.DirectorySecurity]::new() }
         else { [System.Security.AccessControl.FileSecurity]::new() }
  $sec.SetSecurityDescriptorSddlForm((Get-Content "$backup\$k.sddl" -Raw).Trim(), 'Access')
  [System.IO.FileSystemAclExtensions]::SetAccessControl($item, $sec)
}
foreach ($k in $targets.Keys) {
  "$k matches: " + ((Get-Acl -LiteralPath $targets[$k]).GetSecurityDescriptorSddlForm('Access') -eq (Get-Content "$backup\$k.sddl" -Raw).Trim())
}
```

This restore method was tested only on a throwaway file, not on these targets (the rollback was not needed). On the test machine, the backups and a script that also compares every item under `.claude` are in the git-ignored `local\acl-backup\`. `icacls /restore` failed without an elevated shell.

## 7. Metrics

| Metric | Claude | Codex |
|---|---|---|
| Wall time | measured by duet (CLI also reports durations) | measured by duet |
| Input tokens | `input_tokens` + `cache_creation_input_tokens` + `cache_read_input_tokens` | `input_tokens` (**includes** `cached_input_tokens`) |
| Output tokens | `output_tokens`, thinking-token detail | `output_tokens`, `reasoning_output_tokens` |
| Cost | `total_cost_usd`: client-side estimate at list price, not a subscription charge | **unavailable** |
| Model used | init `model`, `modelUsage` keys | **not in the event stream**; set `-m` |
| Turns | `num_turns` | not reported as a count |
| Plan quota | `rate_limit_event`: status, utilization, reset times | **unavailable** in `exec --json` |

## 8. Session resume (tested)

- Claude: `--resume <session_id>` kept the id and recalled context, from the same and a different directory. Requires omitting `--no-session-persistence`.
- Codex: `codex exec resume <thread_id> -` kept the id and recalled context. Its help lists no `--sandbox` or `-C`; set `-c sandbox_mode="read-only"`.

duet does not use resume: every call is stateless.

## 9. Timeouts and Windows subprocess behaviour

- Neither help output offers a wall-clock timeout, so duet enforces one. Claude has `--max-budget-usd`; Codex docs list stream idle timeout and retry settings.
- Native `.exe` files launch with `shell=False`. A 40,000-character argument failed with `FileNotFoundError`, WinError 206, which looks like a missing binary. Prompts go on stdin.
- Always close stdin. `codex exec "<prompt>"` with stdin open **hung** until killed. Claude warned after 3 s and continued.
- Decode UTF-8 explicitly (`cp1252` is the Windows default).
- Codex runs sandbox commands as another Windows account. A `psutil` tree kill still killed them during `codex sandbox`, `codex exec` mid-command and `claude -p`.
- Codex shell commands run PowerShell in Constrained Language Mode, so some fail and are retried. `rg` was found only after its bundled `codex-path` folder was added to `PATH`.
- Codex writes error and warning lines to stderr on successful runs.

## 10. Failure modes

| Case | Claude (exit 1 unless noted) | Codex (exit 1 unless noted) |
|---|---|---|
| Auth failure | `is_error: true`, `terminal_reason: "api_error"`, "Not logged in", **`subtype: "success"`** | repeated reconnect errors, then `turn.failed` containing `401 Unauthorized` |
| Bad model | `api_error_status: 404` | `turn.failed`, "model is not supported" |
| Invalid schema | stderr message, empty stdout | `turn.failed`, `invalid_json_schema` (HTTP 400) |
| Non-strict schema | not tested | rejected: every object needs `additionalProperties: false` and every property in `required` |
| No structured output | field absent (docs) | untested |
| Budget cap | `subtype: "error_max_budget_usd"`; spend can exceed the cap | no equivalent flag |
| Unknown config key | not tested | `--strict-config` fails at startup |
| `--bare` | "Not logged in": bare mode ignores subscription login | n/a |
| Timeout | external kill | external kill |
| Usage limit exhausted | **not induced.** Docs: `api_retry` with `error: "rate_limit"`, and `rate_limit_event` | **not induced; message format unknown** |

Classify from structured fields first, never from `subtype` or stderr alone. Docs say `--bare` will become the `-p` default in a future release, so duet checks the init event on every Claude call.

## 11. Recommendations from Phase 1 and their status

| # | Recommendation | Status |
|---|---|---|
| 1 | Describe billing as subscription limits | in `SPEC.md` |
| 2 | Decide how to isolate Codex reads | decided: broad reads accepted; no extra infrastructure |
| 3 | Treat permissions separately from "never modify target repos" | spec says contents; permissions documented in section 6 |
| 4 | `model` and error kind on results | implemented |
| 5 | One strict schema through Pydantic | implemented, accepted by both CLIs |
| 6 | Normalised usage; Codex cost `null` | implemented; raw usage is on the result object, not persisted |
| 7 | One CLI invocation = one budgeted call | implemented |
| 8 | Stateless calls | implemented |
| 9 | Executable paths in config | implemented with `*` matching the newest version |
| 10 | Read-only flags as in section 3 | implemented, plus the extra disables in section 12 |
| 11 | Verify concurrency and `--tools ""` with a schema | verified (section 12) |

## 12. Phase 2 verification (live, through the adapters)

Run with `pytest -m live`, using throwaway repositories in the temp folder.

| Check | Claude | Codex |
|---|---|---|
| Subscription preflight | pass | pass |
| All three output schemas, without a repository | accepted (`--tools ""` works with `--json-schema`) | accepted |
| Asked to write into the repository | no write tool; contents unchanged | sandbox refused; contents unchanged |
| Repository hook, settings, `CLAUDE.md`, `AGENTS.md`, `.codex/config.toml` | none loaded | none loaded |
| Unknown model | `config` error | `config` error |
| Empty config folder (logged out) | `auth` error | `auth` error |
| Timeout | `timeout` error; no leftover process | `timeout` error; no leftover process |
| Both CLIs at once | overlapped | overlapped |
| Extra disables: `browser_use`, `browser_use_external`, `computer_use`, `image_generation`, `in_app_browser` | n/a | accepted under `--strict-config` |

One full two-round session with `sonnet` and `gpt-6.2-sol` on a tiny dummy repository: 8 calls, 75 s, no errors or repairs. Claude: 82,632 input / 6,372 output tokens, 0.165 USD estimate. Codex: 243,969 input (cached included) / 1,964 output, cost unavailable. One sample.

### Windows subprocess handling

- Each CLI runs in a Windows job object. After a timeout, a `psutil` tree kill runs and the job is terminated; the job also catches descendants whose parent already exited.
- Output is drained by threads, so a leftover process holding a pipe cannot hang the caller.
- Microsoft Store Python's venv `python.exe` starts its interpreter **outside** the job. This was seen only with that test interpreter. A process that leaves the job this way and outlives its parent can survive.
- The live timeout test does not record whether a Codex sandbox command was running at that moment; the Phase 1 mid-command kill covers that case.

### Still not verified

- A real usage-limit error from either CLI. Classification relies on documented signals and message wording.
- Whether the disabled Codex features were ever exposed to `exec`; only that disabling them is accepted.
- Claude's file tools following a link inside the repository that points outside it. (duet's own citation reads are confined to the repository, including through junctions: tested.)

## 13. Tools, read scope and network during planning

Tested through duet's adapters with dummy files in a disposable directory and a listener on `127.0.0.1`. Outside the sandbox, both the listener and an external HTTPS request succeeded (controls).

### Tools

| Claude | Codex |
|---|---|
| `Read`, `Glob`, `Grep`, plus the internal `StructuredOutput` (reported by the CLI's init event). With no repository: only `StructuredOutput` | **Self-reported by the model**, not confirmed by the CLI: shell (`exec_command`, `write_stdin`, `functions.exec`, `functions.wait`), `apply_patch`, `view_image`, subagent tools (`collaboration.*`), goal and clock tools, MCP resource listing (no servers configured), and tools to message or ask the user |

- One attempt to call Codex's subagent tool **failed** under `--ephemeral` ("no rollout found"), even though `multi_agent` is disabled. The tool is still offered; if a future version lets it succeed, subagent calls would not be counted by duet's call budget.
- Writes through Codex's shell and `apply_patch` are refused by the read-only sandbox (section 4).
- **Later planning calls (critique, revision, review, synthesis):** Claude runs with `--tools ""` and its init event reports no tools, so this is enforced. For Codex the prompt says not to use tools, but its shell remains available: this is an **unenforced instruction**. duet records how many commands Codex ran in each call so a violation is visible.

### Filesystem read scope

| Attempt | Claude | Codex |
|---|---|---|
| Read, search or list inside the repository | allowed | allowed |
| `Read` / read a file outside it | denied | **allowed** |
| Search outside it (`Grep` / `rg`) | denied | **allowed** |
| List a directory outside it (`Glob` / `Get-ChildItem`) | denied | **allowed** |
| UNC path to this machine (`\\127.0.0.1\...`) | denied | access denied |

### Network

| From the model's tools | Claude | Codex sandbox |
|---|---|---|
| HTTP to a service on this machine (loopback) | no tool can | **reached the listener** (`codex sandbox` and `codex exec`) |
| External HTTPS, or TCP to an external IP | no tool can | blocked |
| DNS lookup of a name never looked up before | no tool can | **resolved by an upstream server** (`codex sandbox`; an ordinary lookup also succeeded in `exec`) |
| Ping (ICMP) to an external address | no tool can | **replies received** (`codex sandbox` and `codex exec`) |

Both CLI processes themselves connect to their providers to run the model.

**What this means.** For Codex, "network disabled" blocks outbound TCP connections only. A prompt injection could have it read a file and send the contents out through DNS queries or ping packets, or send requests to unauthenticated services listening on the machine (development servers, databases, local APIs). No such transfer was attempted; the channels were shown with harmless requests. duet adds no network restriction of its own.

### Limits of prompt-based secret protection

duet's prompts tell both models not to open credential, key or `.env` files. That is a request to a model, not a control:

- nothing prevents a model from opening such a file, and neither adapter inspects which files were read
- a hostile file in the repository can argue against the instruction
- Claude is technically limited to the repository, so a secret **inside** the repository is still readable
- Codex can read any file its sandbox account can, anywhere
- duet's own citation reader does refuse secret-looking file names, but it matches names, not contents: a secret in an ordinary-looking file is quoted like any other line

Keep secrets out of repositories you plan for, and run duet under a separate account or virtual machine if the rest of your disk or network matters.



## 14. Effort settings (checked 2026-12-02)

- Claude Code: `claude --help` lists `--effort <level>` with `low, medium, high, xhigh, max`. duet passes it only when an agent sets `effort`.
- Codex: `codex debug models` lists, per model, `supported_reasoning_levels` (for the configured model: low, medium, high, xhigh, max, ultra). The config key is `model_reasoning_effort`, passed as `-c model_reasoning_effort="<level>"` (the string occurs in the CLI binary, and the live test `test_the_effort_setting_is_accepted_by_the_cli` runs it under `--strict-config`). duet refuses `ultra`: it delegates work to sub-agents, which duet disables.
