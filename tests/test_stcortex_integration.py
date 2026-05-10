import json
from pathlib import Path
from unittest.mock import patch

from agent.stcortex_client import STcortexClient, STcortexConfig, contains_secret_risk, redact_text
from agent.stcortex_observer import classify_observation
from agent.stcortex_prompt import format_stcortex_prompt_block
from agent.stcortex_triggers import derive_bootstrap_anchors, should_preflight_recall


def test_stcortex_config_disabled_by_default():
    cfg = STcortexConfig.from_config({})
    assert cfg.enabled is False
    assert cfg.namespace == "hermes-agent"
    assert cfg.database == "stcortex"


def test_stcortex_config_reads_nested_values_and_sanitizes_namespace():
    cfg = STcortexConfig.from_config({
        "stcortex": {
            "enabled": True,
            "namespace": "Bad/Name!",
            "bootstrap": {"budget_chars": 1234, "max_memories": 3},
            "observation": {"min_tool_calls": 9},
        }
    })
    assert cfg.enabled is True
    assert cfg.namespace == "bad-name"
    assert cfg.budget_chars == 1234
    assert cfg.max_memories == 3
    assert cfg.observation_min_tool_calls == 9


def test_redaction_blocks_secret_like_content():
    text = redact_text("token=abc123456789 secret: nope")
    assert "[REDACTED]" in text
    assert contains_secret_risk("Authorization: Bearer abcdefghijklmnopqrstuvwxyz")


def test_trigger_conservative_recall():
    do_recall, anchors = should_preflight_recall("remember the STcortex SpacetimeDB workflow", cwd="/home/louranicas/claude-code-workspace/stcortex")
    assert do_recall
    assert "stcortex" in anchors
    assert "claude-code" in anchors


def test_derive_bootstrap_anchors_workspace():
    anchors = derive_bootstrap_anchors(model="openai/gpt", provider="openrouter", cwd="/home/louranicas/claude-code-workspace/stcortex")
    assert "hermes-agent" in anchors
    assert "claude-code" in anchors
    assert "stcortex" in anchors


def test_prompt_formatter_includes_memories_and_pathways():
    block = format_stcortex_prompt_block({
        "ok": True,
        "namespace": "hermes-agent",
        "consumer_name": "c",
        "memories": [{"id": 1, "modality": "semantic", "access_count": 2, "crystallized": False, "_score": 1.2, "content": "durable thing"}],
        "pathways": [{"pre_id": "a", "post_id": "b", "weight": 0.9, "reinforce_count": 1}],
        "consumer_health": [{"stale": False}],
    })
    assert "STCORTEX CONTEXT PACK" in block
    assert "durable thing" in block
    assert "a -> b" in block


def test_observer_rejects_stale_artifacts_and_secrets():
    stale = classify_observation(user_message="done", final_response="Submitted PR #123 commit abcdef1", tool_count=8)
    assert not stale.approved
    secret = classify_observation(user_message="remember this", final_response="api_key=abc123456789", tool_count=8)
    assert not secret.approved


def test_observer_accepts_complex_durable_work():
    candidate = classify_observation(user_message="integrate stcortex", final_response="STcortex configuration workflow uses reducers and snapshot fallback", tool_count=6)
    assert candidate.approved
    assert candidate.modality in {"semantic", "procedural"}
    assert "stcortex" in candidate.anchors


def test_context_pack_falls_back_to_snapshot(tmp_path: Path):
    snap = tmp_path / "latest.json"
    snap.write_text(json.dumps({"memory": [{"namespace": "hermes-agent", "content": "offline"}]}))
    cfg = STcortexConfig(enabled=True, snapshot_path=str(snap), timeout_ms=1)
    client = STcortexClient(cfg)
    with patch.object(client, "_fetch_namespace_data", return_value={"memQ": {"ok": False, "error": "down"}}):
        pack = client.context_pack(query="x")
    assert pack["fallback_used"] is True
    assert pack["snapshot"]["memory_count"] == 1


def test_tool_telemetry_redacts_args_and_uses_option_encoding():
    cfg = STcortexConfig(enabled=True)
    client = STcortexClient(cfg)
    calls = []
    with patch.object(client, "_call_reducer", side_effect=lambda reducer, args: calls.append((reducer, args)) or {"ok": True}):
        out = client.record_tool_invocation(session_id="s", tool_name="terminal", args={"token": "secretvalue123456"}, success=True, duration_ms=5)
    assert out["ok"] is True
    reducer, args = calls[0]
    assert reducer == "record_tool_invocation"
    assert args[3].startswith('{"some"')
    assert "secretvalue" not in args[3]
    assert args[5].startswith('{"some"')
