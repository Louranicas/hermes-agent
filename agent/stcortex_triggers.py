"""Conservative trigger logic for automatic STcortex preflight recall."""
from __future__ import annotations

import os
import re
from pathlib import Path

TRIGGER_TERMS = {
    "remember", "last time", "previous", "we did", "habitat", "stcortex",
    "zellij", "watcher", "save-session", "synthor", "orac", "synthex",
    "spacetimedb", "memory", "assimilate", "integrate",
}


def should_preflight_recall(user_text: str, cwd: str | None = None, tool_names: set[str] | None = None) -> tuple[bool, list[str]]:
    text = str(user_text or "")
    lower = text.lower()
    anchors: list[str] = []
    for term in sorted(TRIGGER_TERMS):
        if term in lower:
            anchors.append(term)
    if cwd:
        base = Path(cwd).name.lower()
        if base and base not in {".", "home", "tmp"} and (base in lower or base in {"claude-code-workspace", "stcortex", "synthex-v2"}):
            anchors.append(base)
        if "/claude-code-workspace" in str(cwd):
            anchors.append("claude-code")
    if tool_names and any(str(t).startswith("stcortex") or "stcortex" in str(t) for t in tool_names):
        anchors.append("stcortex")
    path_hits = re.findall(r"/home/[\w.-]+/claude-code-workspace/[\w./-]+", text)
    anchors.extend(Path(p).name.lower() for p in path_hits if Path(p).name)
    deduped = []
    for a in anchors:
        a = a.strip().lower()
        if a and a not in deduped:
            deduped.append(a)
    return bool(deduped), deduped[:12]


def derive_bootstrap_anchors(*, model: str = "", provider: str = "", platform: str = "", cwd: str | None = None, tool_names: set[str] | None = None) -> list[str]:
    anchors = ["hermes-agent"]
    for value in (model, provider, platform):
        if value:
            anchors.append(str(value).split("/")[-1].lower())
    cwd = cwd or os.getenv("TERMINAL_CWD") or os.getcwd()
    if cwd:
        p = Path(cwd)
        anchors.append(p.name.lower())
        if "/claude-code-workspace" in str(p):
            anchors.append("claude-code")
        if "stcortex" in str(p):
            anchors.append("stcortex")
    if tool_names and any("stcortex" in str(t) for t in tool_names):
        anchors.append("stcortex")
    out = []
    for a in anchors:
        a = re.sub(r"[^a-z0-9_:-]+", "-", str(a).lower()).strip("-")
        if a and a not in out:
            out.append(a)
    return out[:12]
