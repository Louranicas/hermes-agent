"""Prompt formatting for STcortex context packs."""
from __future__ import annotations

from typing import Any

from agent.stcortex_client import redact_text


def format_stcortex_prompt_block(pack: dict[str, Any], *, budget_chars: int = 6000) -> str:
    if not pack or pack.get("disabled"):
        return ""
    if not pack.get("ok"):
        snap = pack.get("snapshot") or {}
        if snap.get("ok"):
            return (
                "══════════════════════════════════════════════\n"
                "STCORTEX CONTEXT PACK (snapshot fallback)\n"
                f"Namespace: {snap.get('namespace', 'unknown')}\n"
                f"Snapshot: {snap.get('path', '')}\n"
                f"Memories available in snapshot: {snap.get('memory_count', 0)}\n"
                "Policy: live SpacetimeDB unavailable; read-only fallback, no writes.\n"
                "══════════════════════════════════════════════"
            )
        return ""

    lines = [
        "══════════════════════════════════════════════",
        "STCORTEX CONTEXT PACK (live metabolic memory)",
        f"Namespace: {pack.get('namespace', 'unknown')}",
        f"Consumer: {pack.get('consumer_name', 'unknown')}",
        "Policy: selected memories were meaningfully accessed only when injected; do not treat previews as consumed.",
        "",
        "Memories:",
    ]
    memories = pack.get("memories") or []
    if not memories:
        lines.append("- none selected")
    for m in memories:
        lines.append(
            f"- [id={m.get('id')}] modality={m.get('modality')} "
            f"access={m.get('access_count', 0)} crystallized={m.get('crystallized')} "
            f"score={m.get('_score', '')}"
        )
        lines.append(f"  {redact_text(m.get('content', ''), 700)}")
    pathways = pack.get("pathways") or []
    lines.extend(["", "Strong pathways:"])
    if not pathways:
        lines.append("- none selected")
    for p in pathways[:12]:
        lines.append(f"- {p.get('pre_id')} -> {p.get('post_id')} weight={p.get('weight')} reinforce={p.get('reinforce_count', 0)}")
    health = pack.get("consumer_health") or []
    lines.extend(["", "Health:", f"- active_consumers={sum(1 for c in health if not c.get('stale')) if isinstance(health, list) else 'unknown'}"])
    if pack.get("fallback_used"):
        lines.append("- fallback_used=true")
    lines.append("══════════════════════════════════════════════")
    block = "\n".join(lines)
    if len(block) > budget_chars:
        block = block[: max(0, budget_chars - 2)] + "…"
    return block


def format_preflight_recall_block(pack: dict[str, Any], *, budget_chars: int = 3000) -> str:
    block = format_stcortex_prompt_block(pack, budget_chars=budget_chars)
    if not block:
        return ""
    return "[STcortex preflight recall — task-specific metabolic memory]\n" + block
