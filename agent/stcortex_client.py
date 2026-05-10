"""Hermes-native STcortex client adapter.

This module intentionally keeps the integration thin and fail-open: prompt
assembly, tool execution, and final response delivery must never block on the
SpacetimeDB substrate.  Reads use the local SpacetimeDB HTTP SQL endpoint for
speed; writes go through reducers via the ``spacetime`` CLI so reducer-side
invariants (fresh consumer, Option<T> encoding, pathway formation) remain the
authority.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_SECRET_RE = re.compile(
    r"(?i)(api[_-]?key|authorization|bearer\s+[a-z0-9._~+/=-]{12,}|password|secret|token)"
)
_NS_RE = re.compile(r"^[a-z0-9_-]{1,64}$")


def redact_text(text: Any, max_chars: int | None = None) -> str:
    s = str(text or "")
    s = re.sub(r"(?i)(api[_-]?key|authorization|password|secret|token)(\s*[:=]\s*)\S+", r"\1\2[REDACTED]", s)
    s = re.sub(r"(?i)bearer\s+[a-z0-9._~+/=-]{12,}", "Bearer [REDACTED]", s)
    if max_chars is not None and len(s) > max_chars:
        s = s[: max(0, max_chars - 1)] + "…"
    return s


def contains_secret_risk(text: Any) -> bool:
    return bool(_SECRET_RE.search(str(text or "")))


def safe_namespace(value: str, fallback: str = "hermes-agent") -> str:
    value = str(value or "").strip().lower().replace("/", "-")
    value = re.sub(r"[^a-z0-9_-]+", "-", value).strip("-")
    return value if _NS_RE.match(value) else fallback


@dataclass(slots=True)
class STcortexConfig:
    enabled: bool = False
    namespace: str = "hermes-agent"
    consumer_name: str = "hermes-agent-native-mcp"
    host: str = "http://127.0.0.1:3000"
    database: str = "stcortex"
    spacetime_bin: str = field(default_factory=lambda: str(Path.home() / ".local/bin/spacetime"))
    timeout_ms: int = 2000
    bootstrap_enabled: bool = True
    budget_chars: int = 6000
    max_memories: int = 16
    meaningful_access: bool = True
    recall_enabled: bool = True
    recall_limit: int = 8
    observation_enabled: bool = True
    observation_min_tool_calls: int = 5
    max_content_chars: int = 4096
    live_cache_path: str | None = None
    live_cache_max_age_seconds: int = 120
    snapshot_enabled: bool = True
    snapshot_path: str = field(default_factory=lambda: str(Path.home() / "claude-code-workspace/stcortex/data/snapshots/latest.json"))
    redact_secrets: bool = True

    @classmethod
    def from_config(cls, config: dict[str, Any] | None) -> "STcortexConfig":
        root = (config or {}).get("stcortex", {})
        if not isinstance(root, dict):
            root = {}
        bootstrap = root.get("bootstrap", {}) if isinstance(root.get("bootstrap"), dict) else {}
        recall = root.get("recall", {}) if isinstance(root.get("recall"), dict) else {}
        observation = root.get("observation", {}) if isinstance(root.get("observation"), dict) else {}
        live_cache = root.get("live_cache", {}) if isinstance(root.get("live_cache"), dict) else {}
        fallback = root.get("fallback", {}) if isinstance(root.get("fallback"), dict) else {}
        privacy = root.get("privacy", {}) if isinstance(root.get("privacy"), dict) else {}
        mcp_env = (((config or {}).get("mcp_servers") or {}).get("stcortex") or {}).get("env") or {}
        return cls(
            enabled=bool(root.get("enabled", False)),
            namespace=safe_namespace(root.get("namespace", "hermes-agent")),
            consumer_name=str(root.get("consumer_name", "hermes-agent-native-mcp")),
            host=str(root.get("host") or mcp_env.get("STCORTEX_HOST") or "http://127.0.0.1:3000"),
            database=str(root.get("database") or mcp_env.get("STCORTEX_DB") or "stcortex"),
            spacetime_bin=str(root.get("spacetime_bin") or mcp_env.get("SPACETIME_BIN") or Path.home() / ".local/bin/spacetime"),
            timeout_ms=int(root.get("timeout_ms") or mcp_env.get("STCORTEX_TIMEOUT_MS") or 2000),
            bootstrap_enabled=bool(bootstrap.get("enabled", True)),
            budget_chars=int(bootstrap.get("budget_chars", 6000)),
            max_memories=int(bootstrap.get("max_memories", 16)),
            meaningful_access=bool(bootstrap.get("meaningful_access", True)),
            recall_enabled=bool(recall.get("automatic", True)),
            recall_limit=int(recall.get("limit", 8)),
            observation_enabled=bool(observation.get("enabled", True)),
            observation_min_tool_calls=int(observation.get("min_tool_calls", 5)),
            max_content_chars=int(observation.get("max_content_chars", 4096)),
            live_cache_path=live_cache.get("path"),
            live_cache_max_age_seconds=int(live_cache.get("max_age_seconds", 120)),
            snapshot_enabled=bool(fallback.get("snapshot_enabled", True)),
            snapshot_path=str(fallback.get("snapshot_path") or mcp_env.get("STCORTEX_SNAPSHOT") or Path.home() / "claude-code-workspace/stcortex/data/snapshots/latest.json"),
            redact_secrets=bool(privacy.get("redact_secrets", True)),
        )


class STcortexClient:
    def __init__(self, cfg: STcortexConfig):
        self.cfg = cfg

    def is_available(self) -> bool:
        if not self.cfg.enabled:
            return False
        try:
            return self._sql("SELECT name FROM consumer", timeout_ms=min(self.cfg.timeout_ms, 1200)).get("ok", False)
        except Exception:
            return False

    def register_consumer(self) -> dict[str, Any]:
        if not self.cfg.enabled:
            return {"ok": False, "disabled": True}
        return self._call_reducer("register_consumer", [self.cfg.consumer_name, self.cfg.namespace, "mcp"])

    def context_pack(self, *, anchors: list[str] | None = None, query: str = "", meaningful_access: bool | None = None) -> dict[str, Any]:
        if not self.cfg.enabled or not self.cfg.bootstrap_enabled:
            return {"ok": False, "disabled": True}
        live = self._read_live_cache()
        if live:
            return live
        data = self._fetch_namespace_data(self.cfg.namespace)
        if not data.get("memQ", {}).get("ok"):
            snap = self.offline_snapshot_summary()
            return {"ok": False, "fallback_used": True, "snapshot": snap, "error": data.get("memQ", {}).get("error")}
        anchors = anchors or []
        memories = data["memQ"].get("rows", []) or []
        pathways = data.get("pathQ", {}).get("rows", []) or []
        ranked = self._select_memories(memories, pathways, anchors, query)[: self.cfg.max_memories]
        selected = self._fit_budget(ranked, self.cfg.budget_chars)
        accessed = []
        if self.cfg.meaningful_access if meaningful_access is None else meaningful_access:
            self.register_consumer()
            for m in selected:
                mid = m.get("id")
                if mid is not None:
                    accessed.append({"id": mid, "reducer": self._call_reducer("access_memory", [str(mid), self.cfg.consumer_name])})
        return {
            "ok": True,
            "schema": "https://stcortex.local/schemas/context-pack.schema.json",
            "namespace": self.cfg.namespace,
            "consumer_name": self.cfg.consumer_name,
            "anchors": anchors,
            "query": query,
            "meaningful_access": bool(accessed),
            "accessed": accessed,
            "memories": selected,
            "pathways": sorted(pathways, key=lambda p: float(p.get("weight") or 0), reverse=True)[:24],
            "consumer_health": data.get("consumerQ", {}).get("rows", []),
            "fallback_used": False,
        }

    def recall(self, *, anchors: list[str] | None = None, query: str = "", limit: int | None = None, meaningful_access: bool = False) -> dict[str, Any]:
        old_max = self.cfg.max_memories
        try:
            self.cfg.max_memories = limit or self.cfg.recall_limit
            return self.context_pack(anchors=anchors or [], query=query, meaningful_access=meaningful_access)
        finally:
            self.cfg.max_memories = old_max

    def write_observation(self, *, modality: str, content: str, anchors: list[str] | None = None, session_id: str = "hermes-session") -> dict[str, Any]:
        if not self.cfg.enabled or not self.cfg.observation_enabled:
            return {"ok": False, "disabled": True}
        content = redact_text(content, self.cfg.max_content_chars)
        if contains_secret_risk(content):
            return {"ok": False, "blocked": True, "error": "secret-like content rejected"}
        modality = modality if modality in {"episodic", "semantic", "procedural", "meta"} else "semantic"
        registration = self.register_consumer()
        write = self._call_reducer("write_memory", [self.cfg.namespace, modality, content, "1.0", "null", session_id or "hermes-session", "null", "[]"])
        pathway_results = []
        obs_anchor = f"observation:{session_id or 'hermes-session'}"
        for anchor in anchors or []:
            pathway_results.append(self._call_reducer("write_pathway", [str(anchor)[:256], obs_anchor, self.cfg.namespace, "0.55", session_id or "hermes-session", "null"]))
        return {"ok": bool(write.get("ok")), "registration": registration, "write": write, "anchors": anchors or [], "pathway_results": pathway_results}

    def record_tool_invocation(self, *, session_id: str, tool_name: str, args: Any, success: bool, duration_ms: int | None = None) -> dict[str, Any]:
        if not self.cfg.enabled:
            return {"ok": False, "disabled": True}
        raw = json.dumps(args or {}, sort_keys=True, ensure_ascii=False, default=str)
        args_hash = hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:16]
        summary = redact_text(raw, 160)
        if contains_secret_risk(raw):
            summary = "[redacted secret-like args]"
        return self._call_reducer(
            "record_tool_invocation",
            [session_id or "hermes-session", tool_name[:128], args_hash, json.dumps({"some": summary}), "true" if success else "false", json.dumps({"some": int(duration_ms)}) if duration_ms is not None else "null"],
        )

    def health_gradient(self) -> dict[str, Any]:
        data = self._fetch_namespace_data(self.cfg.namespace)
        if not data.get("memQ", {}).get("ok"):
            return {"ok": False, "error": data.get("memQ", {}).get("error")}
        memories = data["memQ"].get("rows", []) or []
        consumers = data.get("consumerQ", {}).get("rows", []) or []
        pathways = data.get("pathQ", {}).get("rows", []) or []
        zero = sum(1 for m in memories if int(m.get("access_count") or 0) == 0)
        total_reads = sum(int(m.get("access_count") or 0) for m in memories)
        active = sum(1 for c in consumers if not c.get("stale"))
        ratio = zero / len(memories) if memories else 0
        return {"ok": True, "namespace": self.cfg.namespace, "counts": {"memories": len(memories), "pathways": len(pathways), "consumers": len(consumers), "active_consumers": active}, "metabolism": {"total_memory_reads": total_reads, "zero_access_memories": zero, "write_only_risk_ratio": ratio}, "consumers": consumers, "strongest_pathways": sorted(pathways, key=lambda p: float(p.get("weight") or 0), reverse=True)[:10], "risks": [r for r in [("no fresh consumer registered for namespace" if active == 0 else ""), ("high write-only risk: most memories have never been accessed" if ratio > 0.8 and len(memories) > 5 else "")] if r]}

    def offline_snapshot_summary(self) -> dict[str, Any]:
        path = Path(self.cfg.snapshot_path)
        if not self.cfg.snapshot_enabled or not path.exists():
            return {"ok": False, "missing": str(path)}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            memories = data.get("memory") or data.get("memories") or []
            if isinstance(memories, dict):
                memories = list(memories.values())
            ns_memories = [m for m in memories if isinstance(m, dict) and m.get("namespace") == self.cfg.namespace]
            return {"ok": True, "path": str(path), "namespace": self.cfg.namespace, "memory_count": len(ns_memories), "sample": ns_memories[-5:]}
        except Exception as exc:
            return {"ok": False, "error": str(exc), "path": str(path)}

    def _sql(self, query: str, timeout_ms: int | None = None) -> dict[str, Any]:
        url = f"{self.cfg.host.rstrip('/')}/v1/database/{self.cfg.database}/sql"
        req = urllib.request.Request(url, data=query.encode(), headers={"Content-Type": "text/plain"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=(timeout_ms or self.cfg.timeout_ms) / 1000) as resp:
                parsed = json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            return {"ok": False, "error": f"HTTP {exc.code}: {exc.read().decode(errors='replace')}"}
        except Exception as exc:
            return {"ok": False, "error": str(exc), "unreachable": True}
        if not parsed:
            return {"ok": True, "schema": [], "rows": []}
        elem = parsed[0]
        schema = [(e.get("name") or {}).get("some") or "_" for e in elem.get("schema", {}).get("elements", [])]
        rows = []
        for row in elem.get("rows", []):
            out = {}
            for idx, key in enumerate(schema):
                value = row[idx] if idx < len(row) else None
                if isinstance(value, list) and len(value) == 1 and isinstance(value[0], int) and abs(value[0]) > 10**12:
                    value = value[0]
                out[key] = value
            rows.append(out)
        return {"ok": True, "schema": schema, "rows": rows}

    def _call_reducer(self, reducer: str, args: list[str]) -> dict[str, Any]:
        try:
            r = subprocess.run([self.cfg.spacetime_bin, "call", "--server", "local", self.cfg.database, reducer, *map(str, args)], text=True, capture_output=True, timeout=(self.cfg.timeout_ms / 1000) + 2)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        if r.returncode != 0:
            return {"ok": False, "error": (r.stderr or r.stdout or f"exit {r.returncode}").strip()}
        return {"ok": True, "stdout": r.stdout.strip()}

    @staticmethod
    def _q(s: str) -> str:
        return str(s).replace("'", "''")

    def _fetch_namespace_data(self, namespace: str) -> dict[str, Any]:
        ns = self._q(namespace)
        return {
            "memQ": self._sql(f"SELECT id, namespace, modality, intensity, access_count, last_accessed, crystallized, content FROM memory WHERE namespace = '{ns}'"),
            "pathQ": self._sql(f"SELECT id, pre_id, post_id, namespace, weight, reinforce_count FROM pathway WHERE namespace = '{ns}'"),
            "consumerQ": self._sql(f"SELECT name, namespace, transport, stale, read_count_total, last_read_at FROM consumer WHERE namespace = '{ns}'"),
        }

    def _read_live_cache(self) -> dict[str, Any] | None:
        if not self.cfg.live_cache_path:
            return None
        p = Path(self.cfg.live_cache_path)
        try:
            if not p.exists() or time.time() - p.stat().st_mtime > self.cfg.live_cache_max_age_seconds:
                return None
            data = json.loads(p.read_text(encoding="utf-8"))
            if data.get("namespace") == self.cfg.namespace or self.cfg.namespace in data.get("namespaces", []):
                data.setdefault("ok", True)
                data.setdefault("source", "live-cache")
                return data
        except Exception:
            return None
        return None

    @staticmethod
    def _words(text: str) -> list[str]:
        return [w for w in re.split(r"[^a-z0-9_:-]+", str(text or "").lower()) if len(w) >= 2]

    def _select_memories(self, memories: list[dict[str, Any]], pathways: list[dict[str, Any]], anchors: list[str], query: str) -> list[dict[str, Any]]:
        anchor_set = {a.lower() for a in anchors if a}
        boosts: dict[str, float] = {}
        for p in pathways:
            pre, post, w = str(p.get("pre_id", "")).lower(), str(p.get("post_id", "")).lower(), float(p.get("weight") or 0)
            if pre in anchor_set:
                boosts[post] = boosts.get(post, 0) + w
            if post in anchor_set:
                boosts[pre] = boosts.get(pre, 0) + w * 0.8
        qwords = self._words(query)
        ranked = []
        for m in memories:
            content_l = str(m.get("content") or "").lower()
            score = float(m.get("intensity") or 0) + min(int(m.get("access_count") or 0), 10) * 0.08
            if m.get("crystallized"):
                score += 0.45
            for a in anchor_set:
                if a in content_l:
                    score += 0.75
                score += boosts.get(a, 0)
            if qwords:
                score += sum(1 for w in qwords if w in content_l) / max(1, len(qwords))
            if score > 0 or not (anchors or query):
                mm = dict(m)
                mm["_score"] = round(score, 4)
                ranked.append(mm)
        return sorted(ranked, key=lambda x: (float(x.get("_score") or 0), int(x.get("id") or 0)), reverse=True)

    @staticmethod
    def _fit_budget(memories: list[dict[str, Any]], budget_chars: int) -> list[dict[str, Any]]:
        selected: list[dict[str, Any]] = []
        used = 0
        for m in memories:
            room = budget_chars - used
            if room <= 0:
                break
            mm = dict(m)
            mm["content"] = redact_text(mm.get("content", ""), max(160, min(len(str(mm.get("content", ""))), room - 240)))
            used += len(json.dumps(mm, ensure_ascii=False)) + 1
            if used <= budget_chars or not selected:
                selected.append(mm)
        return selected
