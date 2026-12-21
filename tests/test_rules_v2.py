"""Synthetic tests for the published v2 rules and suppression boundary."""

import unittest

from driftline.rules.v2 import materially_worse, triggers
from evaluation.rule_eval import evidence, generate, predict_episodes, tune
from driftline.rules.v2 import THRESHOLDS
from datetime import datetime


class V2Tests(unittest.TestCase):
    def test_materiality_anchors_to_last_emitted_alert(self):
        first = {"incoming_sgd": 100, "distinct_payers": 8}
        self.assertTrue(materially_worse("R2", first, None))
        self.assertFalse(materially_worse("R2", {"incoming_sgd": 124, "distinct_payers": 9}, first))
        self.assertTrue(materially_worse("R2", {"incoming_sgd": 125, "distinct_payers": 8}, first))
        self.assertTrue(materially_worse("R2", {"incoming_sgd": 100, "distinct_payers": 10}, first))

    def test_context_raises_the_receipt_floor_and_does_not_use_missing_history(self):
        row = {"incoming_sgd": 21000, "baseline_total_sgd": 30000}
        self.assertTrue(triggers("R1", row, "marketplace"))
        self.assertFalse(triggers("R1", row, "wholesale"))
        self.assertFalse(triggers("R1", {**row, "baseline_total_sgd": None}, "marketplace"))
        self.assertFalse(triggers("R2", {"incoming_sgd": 10000, "distinct_payers": 8}, "marketplace"))

    def test_frozen_thresholds_match_the_development_sweep(self):
        customers, episodes, ledgers = generate()
        development = []
        for episode in episodes:
            if episode["split"] != "development":
                continue
            customer = customers[episode["customer_id"]]
            at = datetime.fromisoformat(episode["assessment_at"])
            development.append((episode, customer.segment.key, evidence(customer, ledgers, at)))
        self.assertEqual(tune(development)[0], THRESHOLDS)
