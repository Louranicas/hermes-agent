# Hermes native STcortex integration

Status: local Habitat profile enabled; upstream default disabled.

STcortex is the SpacetimeDB metabolic memory substrate at `http://127.0.0.1:3000`, database `stcortex`.
Hermes now has a fail-open native Python adapter in `agent/stcortex_client.py` plus prompt, trigger, observation, telemetry, schema, and live-cache helpers.

## Data path

1. Session bootstrap:
   - `AIAgent._build_system_prompt()` creates one cached STcortex context pack.
   - The cache-preserving system prompt only changes at session startup.
   - Selected memories are read through `access_memory` so consumption telemetry is meaningful.

2. Per-turn preflight recall:
   - `should_preflight_recall()` conservatively triggers on Habitat/STcortex/memory/previous-work cues.
   - Recall is injected into the current user message only; it is not persisted into transcript storage.

3. Tool telemetry:
   - Sequential and concurrent tool paths call `record_tool_invocation` after execution.
   - Tool args are hashed and summarized with secret redaction.
   - Rust `Option<T>` reducer args are encoded as `{"some": value}` or `null`.

4. Durable observation capture:
   - End-of-turn observations are classified by `agent/stcortex_observer.py`.
   - Stale task artifacts, PR numbers, commit SHAs, issue numbers, and secrets are rejected.
   - Approved observations write via reducers and reinforce anchor pathways.

5. Fallback:
   - If live SpacetimeDB SQL is unavailable, Hermes reads `~/claude-code-workspace/stcortex/data/snapshots/latest.json` read-only.
   - Writes are skipped rather than silently falling back to POVM.

## Local config

`~/.hermes/config.yaml` now contains:

```yaml
stcortex:
  enabled: true
  namespace: hermes-agent
  consumer_name: hermes-agent-native
  host: http://127.0.0.1:3000
  database: stcortex
  timeout_ms: 2000
  bootstrap:
    enabled: true
    budget_chars: 6000
    max_memories: 16
    meaningful_access: true
  recall:
    automatic: true
    trigger_mode: conservative
    limit: 8
  observation:
    enabled: true
    min_tool_calls: 5
    require_durable: true
  live_cache:
    enabled: true
    path: ~/claude-code-workspace/stcortex/data/live/hermes-agent-cache.json
```

## Commands

Register and check health:

```bash
cd ~/.hermes/hermes-agent
python3 - <<'PY'
from hermes_cli.config import load_config
from agent.stcortex_client import STcortexClient, STcortexConfig
client = STcortexClient(STcortexConfig.from_config(load_config()))
print(client.register_consumer())
print(client.health_gradient())
PY
```

Refresh the live cache once:

```bash
cd ~/.hermes/hermes-agent
python3 scripts/stcortex_live_cache.py
```

Run focused tests:

```bash
cd ~/.hermes/hermes-agent
python3 -m pytest tests/test_stcortex_integration.py -q -o addopts=''
```

## Safety invariants

- STcortex defaults are disabled in `hermes_cli/config.py` for upstream-safe behavior.
- Local Habitat config explicitly enables the integration.
- No secret-like content is written; token/password/API-key patterns are redacted or rejected.
- No stale task-progress artifacts are written as durable memory.
- Live failures never block normal Hermes operation.
