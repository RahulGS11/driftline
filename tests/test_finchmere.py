"""Keep the published demo reproducible with fresh rule versions and synthetic data."""

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine

from driftline.optimisation import store
from driftline.web import imports
from examples.replay import OPTIONS, STATEMENT, replay


def test_statement_and_independent_benchmark():
    engine = create_engine("sqlite://")
    try:
        scan, evidence, report = replay(engine)
        assert scan["transactions"] == 2352
        assert scan["dataset"]["skipped"] == 48
        assert scan["by_rule"] == {"R001": 2, "R002": 2, "R003": 2}
        assert scan["needs_attention"]["count"] == 4
        assert (evidence["rule"], evidence["account"]) == ("R002", "Finchmere Freight")
        assert evidence["trigger"]["cents"] == 1_250_000
        assert sorted(row["cents"] for row in evidence["records"]) == [317_500, 400_000, 470_000]
        assert max(row["at"] for row in evidence["records"]) - evidence["trigger"]["at"] == 18 * 60000

        assert report["baseline"]["config"] == [60, 65]
        assert report["candidate"]["config"] == [60, 75]
        assert report["validation_checks"]["passed"]
        assert report["candidate"]["cases"] == 360
        assert sum(step["tool"] == "backtest" for step in report["trace"]) == 24
        held = report["held_out"]
        current, proposed = held["baseline"], held["candidate"]
        assert proposed["cases"] == 360
        assert (current["alerts"], current["fp"], current["fn"]) == (166, 72, 2)
        assert (proposed["alerts"], proposed["fp"], proposed["fn"]) == (125, 47, 18)
        assert held["checks"]["criteria"] == {
            "recall_floor": False, "recall_loss": False,
            "precision_gain": True, "workload": True,
        }
        assert not report["eligible"]
        proposal = store.save(engine, "R002", 1, report)
        with pytest.raises(ValueError, match="held-out"):
            store.review(engine, proposal, approved=True, reviewer="Test", notes="Must be blocked")
        assert len(store.history(engine, "R002")) == 1
    finally:
        engine.dispose()


def test_timestamp_cannot_be_replaced_by_file_export_date():
    options = {**OPTIONS, "mapping": {}}
    mapped, candidates = imports.column_suggestions(STATEMENT.name, STATEMENT.read_bytes(), options)
    assert candidates["occurred_at"] == "Effective On (SGT)"
    assert mapped["amount"] == "Net Movement"

    class WrongDateClient:
        def chat(self, **kwargs):
            return SimpleNamespace(message=SimpleNamespace(content='{"occurred_at":"Export Date"}'))

    result = imports.suggest_with_model(WrongDateClient(), "test", "statement", candidates)
    assert "occurred_at" not in result
