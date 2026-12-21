"""Regression checks for the R001 benchmark and promotion gate."""

import json
import os
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine

from driftline.optimisation import store
from driftline.optimisation.backtest import RULES
from driftline.optimisation.investigate import run_investigation
from driftline.optimisation.policy import assess


@pytest.fixture
def engine(tmp_path):
    url = os.getenv("DRIFTLINE_TEST_OPTIMISATION_URL") or f"sqlite:///{tmp_path / 'lab.db'}"
    engine = create_engine(url)
    store.initialise(engine)
    try:
        yield engine
    finally:
        if engine.dialect.name == "postgresql":
            store.metadata.drop_all(engine)
        engine.dispose()


def test_frozen_candidate_cannot_be_approved(engine):
    report = run_investigation(engine, "R003", RULES["R003"].baseline, "Reduce repeat reviews")
    assert report["validation_checks"]["passed"]
    assert report["held_out"]["candidate"]["recall"] > 0.90
    assert not report["held_out"]["checks"]["criteria"]["recall_loss"]
    proposal = store.save(engine, "R003", 1, report)
    with pytest.raises(ValueError, match="held-out"):
        store.review(engine, proposal, approved=True, reviewer="Analyst", notes="Approve")
    assert store.investigations(engine, "R003")[0]["status"] == "Pending"
    store.review(engine, proposal, approved=False, reviewer="Analyst", notes="Recall loss exceeds the allowed change")
    assert store.investigations(engine, "R003")[0]["status"] == "Rejected"
    assert len(store.history(engine, "R003")) == 1


def test_approval_versions_rule_and_rejects_stale_proposal(engine):
    report = run_investigation(engine, "R001", RULES["R001"].baseline, "Review velocity thresholds")
    assert report["eligible"]
    assert report["baseline"]["alerts"] == 173
    assert report["held_out"]["baseline"]["alerts"] == 177
    assert report["held_out"]["candidate"]["alerts"] == 162
    assert report["segments"]["Merchant"]["recall"] is None
    assert sum(segment["alerts"] for segment in report["segments"].values()) == 173
    chosen = store.save(engine, "R001", 1, report)
    stale = store.save(engine, "R001", 1, report)
    store.review(engine, chosen, approved=True, reviewer="Analyst", notes="Held-out gates passed")
    current, original = store.history(engine, "R001")
    assert (current["version"], original["version"]) == (2, 1)
    assert (original["lookback"], original["threshold"]) == RULES["R001"].baseline
    assert [current["lookback"], current["threshold"]] == report["candidate"]["config"]
    assert current["proposal_id"] == chosen
    with pytest.raises(ValueError, match="baseline changed"):
        store.review(engine, stale, approved=True, reviewer="Analyst", notes="Stale approval")
    assert next(row for row in store.investigations(engine) if row["id"] == stale)["status"] == "Pending"


def test_model_requests_additional_evidence_before_choosing_backtests(engine, monkeypatch):
    from httpx import MockTransport, Response
    from ollama import Client

    from driftline.optimisation import investigate
    datasets_opened = []
    generate = investigate.generate

    def instrumented_generate(rule, split):
        datasets_opened.append(split)
        return generate(rule, split)

    monkeypatch.setattr(investigate, "generate", instrumented_generate)
    requests = []

    def reply(request):
        body = json.loads(request.content)
        requests.append(body)
        assert "held_out" not in str(body)
        assert datasets_opened == ["Validation"]
        context = json.loads(body["messages"][-1]["content"])
        if len(requests) == 1:
            assert body["format"]["required"] == ["lookup"]
            payload = {"lookup": "false_positives"}
        elif len(requests) == 2:
            assert body["format"]["required"] == ["next"]
            assert context["evidence"]["false_positives"]
            assert "false_positives" not in context["options"]
            payload = {"next": "segments"}
        else:
            assert len(requests) == 3
            assert body["format"]["required"] == ["option_ids"]
            assert context["evidence"]["segments"]
            valid = next(int(key) for key, value in context["option_ids_to_parameter_pairs"].items()
                         if value == [10, 10])
            payload = {"option_ids": [1, valid]}
        return Response(200, json={"message": {"role": "assistant", "content": json.dumps(payload)},
                                   "done": True})

    client = Client(host="http://127.0.0.1:11434", trust_env=False, transport=MockTransport(reply))
    report = run_investigation(engine, "R001", RULES["R001"].baseline,
                               "Find false-positive examples", client=client, model="test-client")
    assert len(requests) == 3
    assert datasets_opened == ["Validation", "Held out"]
    assert report["method"] == "Local Ollama · test-client · driftline selected from validation results"
    assert [item["tool"] for item in report["trace"]] == [
        "baseline", "model_evidence_choice", "false_positives", "model_follow_up_choice", "segments",
        "model_backtest_choices", "backtest", "backtest", "select_validation_candidate",
    ]
    assert report["held_out"]["candidate"]["config"] == [10, 10]
    assert report["eligible"]


def test_malformed_model_result_has_explicit_fallback(engine):
    class RecordedClient:
        def chat(self, **kwargs):
            return SimpleNamespace(message=SimpleNamespace(content="No JSON here"))

    report = run_investigation(engine, "R001", RULES["R001"].baseline,
                               "Find false-positive examples", client=RecordedClient(), model="test-client")
    assert report["method"] == "Deterministic fallback after Ollama"
    failure = next(step["error"] for step in report["trace"] if step["tool"] == "fallback")
    assert failure == "Choose one evidence lookup: Ollama returned invalid JSON."
    assert report["candidate"]["config"] == [10, 10]
    assert report["eligible"]


def test_approval_checks_precision_and_exact_recall_loss():
    baseline = {"tp": 100, "fp": 100, "fn": 0, "alerts": 200}
    candidate = {"tp": 95, "fp": 85, "fn": 5, "alerts": 180}
    assert assess(candidate, baseline)["passed"]
    weak_precision = {**candidate, "fp": 92, "alerts": 187}
    assert not assess(weak_precision, baseline)["criteria"]["precision_gain"]
    weak_recall = {**candidate, "tp": 94, "fn": 6, "alerts": 179}
    checks = assess(weak_recall, baseline)
    assert checks["criteria"]["recall_floor"] and not checks["criteria"]["recall_loss"]


def test_saved_flag_cannot_bypass_independent_verification(engine):
    report = run_investigation(engine, "R003", RULES["R003"].baseline, "Reduce false positives")
    proposal = store.save(engine, "R003", 1, {**report, "eligible": True})
    with pytest.raises(ValueError, match="verification"):
        store.review(engine, proposal, approved=True, reviewer="Analyst", notes="Try approval")
    assert len(store.history(engine, "R003")) == 1


def test_old_pending_policy_requires_fresh_investigation(engine):
    report = run_investigation(engine, "R001", RULES["R001"].baseline, "Reduce false positives")
    del report["policy"]
    proposal = store.save(engine, "R001", 1, report)
    with pytest.raises(ValueError, match="policy changed"):
        store.review(engine, proposal, approved=True, reviewer="Analyst", notes="Try approval")
    assert store.investigations(engine, "R001")[0]["status"] == "Pending"
