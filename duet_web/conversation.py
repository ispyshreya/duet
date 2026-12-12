"""The conversation as a list of messages, read from transcript.md.

The engine appends one entry per model call (a "## round N · step · agent" heading, a stats line, then the
agent's structured answer as a JSON block) and short system entries ("## finalized: ...", "## stopped ...").
Prompts are never in the transcript. This module only reads that format; the engine owns writing it.
"""
from __future__ import annotations

import json
import re

_HEADING = re.compile(r"^round (\d+) · (.+?) · (\S+?)( \(repair\))?$")
_STATS = re.compile(r"^(?P<wall>[\d.]+)s · tokens in (?P<in>\S+) / out (?P<out>\S+) · cost (?P<cost>\S+) · "
                    r"tool calls (?P<tools>\S+) · model (?P<model>.+)$")
_ERROR = re.compile(r"^error \((?P<kind>[^)]+)\): (?P<message>.*)$")
_JSON = re.compile(r"```json\n(?P<body>.*?)\n```", re.S)


def _number(text: str) -> float | None:
    try:
        return float(text.lstrip("$"))
    except ValueError:
        return None


def parse(transcript: str) -> list[dict]:
    messages = []
    for entry in re.split(r"(?m)^## ", transcript):
        entry = entry.strip()
        if not entry:
            continue
        heading, _, rest = entry.partition("\n")
        match = _HEADING.match(heading.strip())
        index = len(messages)
        if not match:
            messages.append({"index": index, "kind": "system", "text": heading.strip()})
            continue
        round_, step, agent, repair = match.groups()
        lines = rest.strip().splitlines()
        stats = _STATS.match(lines[0]) if lines else None
        error = None
        content = None
        body = "\n".join(lines[1:]) if stats else rest
        if found := _ERROR.match(body.strip()):
            error = {"kind": found["kind"], "message": found["message"]}
        elif block := _JSON.search(body):
            try:
                content = json.loads(block["body"])
            except ValueError:
                content = None
        messages.append({
            "index": index, "kind": "agent", "round": int(round_), "step": step, "agent": agent,
            "repair": bool(repair), "error": error, "content": content,
            "wall_s": _number(stats["wall"]) if stats else None,
            "model": stats["model"] if stats else None,
        })
    return messages
