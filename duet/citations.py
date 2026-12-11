"""citation_check: confirm cited files and lines exist inside the repo, and quote them.

This says nothing about whether the lines support a claim; that is the separate verification step.
Cited paths come from model output, so nothing outside the repo and no secret-looking file is read.
"""
from __future__ import annotations

import os
import re
from collections.abc import Sequence
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path
from typing import Literal

_CITATION = re.compile(r"^(?P<path>.+?):(?P<start>\d+)(?:-(?P<end>\d+))?$")
_SECRET_DIRS = {".ssh", ".aws", ".azure", ".gnupg", ".claude", ".codex", ".git"}
_SECRET_FILES = (".env", ".env.*", "*.env", "*.pem", "*.key", "*.pfx", "*.p12", "id_rsa*", "id_ed25519*",
                 "credentials", "credentials.json", "credentials.y*ml", ".credentials*", "secrets.json",
                 "secrets.y*ml", "secrets.toml", "auth.json", ".netrc", ".npmrc", ".pypirc", ".claude.json")
_MAX_FILE_BYTES = 2_000_000
_MAX_LINE_CHARS = 400


@dataclass
class CitationCheck:
    status: Literal["valid", "invalid", "none"]
    quotes: str = ""
    complete: bool = False  # every cited line was quoted in full


def is_secret_path(relative: Path) -> bool:
    parts = [p.lower() for p in relative.parts]
    return any(p in _SECRET_DIRS for p in parts) or any(fnmatch(parts[-1], pat) for pat in _SECRET_FILES)


def _resolve(raw: str, root: Path) -> Path | None:
    if raw.startswith(("\\\\", "//")):  # UNC: touching it would reach the network
        return None
    # Check lexically before touching the filesystem, then again after following links.
    lexical = Path(os.path.abspath(root / raw))
    if not lexical.is_relative_to(root) or lexical == root:
        return None
    if any(":" in part for part in lexical.relative_to(root).parts):  # NTFS alternate data stream
        return None
    resolved = lexical.resolve()
    if not resolved.is_relative_to(root) or is_secret_path(resolved.relative_to(root)):
        return None
    return resolved


def _quote(citation: str, root: Path, max_lines: int) -> tuple[str, bool] | None:
    match = _CITATION.match(citation.strip())
    if not match:
        return None
    start = int(match["start"])
    end = int(match["end"] or start)
    try:
        path = _resolve(match["path"], root)
        if path is None or not path.is_file() or path.stat().st_size > _MAX_FILE_BYTES:
            return None
        data = path.read_bytes()
    except (OSError, ValueError):
        return None
    if b"\0" in data:
        return None
    lines = data.decode("utf-8", "replace").removesuffix("\n").split("\n")
    if not 1 <= start <= end <= len(lines):
        return None
    shown = lines[start - 1:min(end, start - 1 + max_lines)]
    complete = len(shown) == end - start + 1 and all(len(line) <= _MAX_LINE_CHARS for line in shown)
    body = "\n".join(f"{number}| {line.rstrip(chr(13))[:_MAX_LINE_CHARS]}"
                     for number, line in enumerate(shown, start))
    note = "" if complete else "\n(truncated)"
    return f"[{citation}]\n{body}{note}", complete


def check_citations(citations: Sequence[str], repo: Path | str | None, max_lines: int = 40) -> CitationCheck:
    if not citations:
        return CitationCheck("none")
    if repo is None:
        return CitationCheck("invalid")
    root = Path(repo).resolve()
    found = [_quote(c, root, max_lines) for c in citations]
    good = [f for f in found if f is not None]
    all_good = len(good) == len(found)
    return CitationCheck("valid" if all_good else "invalid", "\n".join(q for q, _ in good),
                         complete=all_good and all(c for _, c in good))
