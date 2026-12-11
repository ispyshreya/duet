# Roadmap

Nothing in this file is built or authorized. It records direction and the questions that decide it. The engine
in this repository stays a local, planning-only tool until the person who owns the project says otherwise.

## Approved direction (not authorized to build)

- An open-source, downloadable **desktop roundtable**: a local app in which AI participants discuss a question with the user in the loop.
- **Independently configurable participants**: each has its own provider, model, effort and role (the engine already has this per agent).
- **Same-provider and cross-provider** participants.
- **Relay and roundtable modes.** Relay: one participant hands work to the next. Roundtable: participants see and answer each other. (Today's `symmetric` and `propose-critique` modes are the engine's first two.)
- **Shared context** between participants and sessions, built on the decision log and session state (see `docs/SPEC.md`, "Shared memory").
- **Automatic stopping** when participants have nothing new to add (early stop exists; its limits are documented).
- **User-owned provider connections**: each user signs in with their own accounts or keys.
- **No hosting**: nothing runs on a server operated by this project, and no credentials or conversations pass through one.
- **No third-AI moderator**: the participants and the user are the only voices.

## Open questions

- **Desktop framework feasibility.** Which framework can ship a small, signed, offline-capable download on Windows, macOS and Linux, and keep the engine a separate process with no UI imports? Not decided; the Streamlit UI planned as Phase 3 may be only a prototype.
- **Public authentication compliance.** Whether and how a distributed app may use consumer-subscription sign-in through the providers' official CLIs, under each provider's current terms. This must be checked with the providers' published terms before any release, not assumed.
- **Collaboration effectiveness.** Does a second agent improve the plan enough to justify its cost? Benchmark single agent against `symmetric` against `propose-critique` on the same tasks, comparing plan quality, unsupported claims caught, tokens, calls and time. Until then the engine's value is unproven, not assumed.

## Distribution note

The CLI sandbox permission changes and the reachable network channels documented in `docs/cli_findings.md` (section 6, "Permission changes made by Codex's sandbox", and section 13, "Tools, read scope and network during planning") are acceptable for a technical user who reads them and opts in on their own machine. They are **unsuitable as an unexplained default for non-technical users** of a downloadable app. A desktop release needs either a different isolation approach or a plain-language consent step that says what changes and how to undo it.

At the desktop stage, investigate **API-key adapters** alongside subscription CLI access where the providers officially support it. An API-key adapter would need keys stored in the operating system's keyring (never in a config file or the repository) and explicit file-access controls that the app, not the model, enforces. Neither route is mandatory: a release may ship one, both or neither, depending on the answers above.
