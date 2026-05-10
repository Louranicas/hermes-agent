#!/usr/bin/env python3
"""Refresh Hermes' STcortex live context cache.

This is intentionally a tiny watchdog-friendly process: it can be run once from
cron/systemd, or loop with --watch.  It uses Hermes' Python adapter so cache
format exactly matches the prompt formatter's expectations.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.stcortex_client import STcortexClient, STcortexConfig  # noqa: E402
from hermes_cli.config import load_config  # noqa: E402


def refresh_once() -> dict:
    cfg = STcortexConfig.from_config(load_config())
    out_path = Path(cfg.live_cache_path or (Path.home() / "claude-code-workspace/stcortex/data/live/hermes-agent-cache.json"))
    # Force a fresh SpacetimeDB read while building the cache; otherwise a
    # frequent watchdog could keep re-copying its own still-fresh cache file.
    cfg.live_cache_path = None
    client = STcortexClient(cfg)
    pack = client.context_pack(anchors=["hermes-agent", "stcortex", "claude-code"], query="live cache refresh", meaningful_access=False)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(pack)
    payload["generated_at_unix"] = time.time()
    payload["source"] = "hermes-stcortex-live-cache"
    payload["namespaces"] = [cfg.namespace]
    tmp = out_path.with_suffix(out_path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(out_path)
    return {"ok": True, "path": str(out_path), "namespace": cfg.namespace, "memories": len(payload.get("memories") or [])}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--watch", action="store_true", help="refresh forever")
    ap.add_argument("--interval", type=float, default=30.0, help="watch interval seconds")
    args = ap.parse_args()
    while True:
        try:
            result = refresh_once()
            print(json.dumps(result, ensure_ascii=False), flush=True)
        except Exception as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), flush=True)
            if not args.watch:
                return 1
        if not args.watch:
            return 0
        time.sleep(max(1.0, args.interval))


if __name__ == "__main__":
    raise SystemExit(main())
