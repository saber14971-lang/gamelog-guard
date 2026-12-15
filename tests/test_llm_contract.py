from __future__ import annotations

from gamelog_guard.generator import generate_dataset
from gamelog_guard.llm import build_contract_prompt, infer_candidate_contract


def test_contract_candidate_requires_human_review() -> None:
    samples = generate_dataset(count=20, anomaly_rate=0, seed=3).events

    candidate = infer_candidate_contract(samples, event_name="game_behavior_log")
    prompt = build_contract_prompt(samples, candidate, sample_limit=3)

    assert candidate["review_required"] is True
    assert candidate["samples_analyzed"] == 20
    assert candidate["fields"]["event_id"]["required"] is True
    assert "人工审核" in prompt
    assert "game_behavior_log" in prompt
