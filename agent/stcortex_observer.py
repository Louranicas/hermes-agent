"""Policy gate for automatic STcortex observation candidates."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from agent.stcortex_client import contains_secret_risk, redact_text

_STALE_RE = re.compile(r"(?i)\b(PR #?\d+|issue #?\d+|commit [0-9a-f]{7,40}|phase \d+ done|submitted PR|fixed bug|session \d+ complete)\b")
_DURABLE_HINT_RE = re.compile(r"(?i)\b(remember|durable|stable|quirk|workflow|procedure|always|never|configuration|config|architecture|skill|stcortex|spacetimedb|hermes)\b")


@dataclass(slots=True)
class ObservationCandidate:
    modality: str
    content: str
    anchors: list[str]
    durability_reason: str
    rejection_reasons: list[str]
    contains_secret_risk: bool

    @property
    def approved(self) -> bool:
        return not self.rejection_reasons and bool(self.content.strip())


def classify_observation(*, user_message: str, final_response: str, tool_count: int, min_tool_calls: int = 5, max_content_chars: int = 4096) -> ObservationCandidate:
    combined = f"User: {user_message}\nAssistant: {final_response}"
    rejection: list[str] = []
    secret = contains_secret_risk(combined)
    if secret:
        rejection.append("secret-like content")
    if _STALE_RE.search(combined):
        rejection.append("stale artifact/task-progress pattern")
    explicit = bool(re.search(r"(?i)\b(remember this|save this|use this later|don't forget)\b", user_message or ""))
    durable_hint = bool(_DURABLE_HINT_RE.search(combined))
    if not explicit and tool_count < min_tool_calls and not durable_hint:
        rejection.append("insufficient durability signal")
    modality = "procedural" if re.search(r"(?i)\b(command|workflow|procedure|run|cli|tool|skill|quirk)\b", combined) else "semantic"
    anchors = []
    for word in ("hermes", "stcortex", "spacetimedb", "habitat", "zellij", "synthex", "orac", "skill"):
        if word in combined.lower():
            anchors.append(word)
    content = redact_text(combined, max_content_chars)
    reason = "explicit user memory request" if explicit else ("complex tool-assisted durable work" if tool_count >= min_tool_calls else "durable keyword signal")
    return ObservationCandidate(modality=modality, content=content, anchors=anchors[:8], durability_reason=reason, rejection_reasons=rejection, contains_secret_risk=secret)
