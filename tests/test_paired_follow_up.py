"""Exercise the payout-specific branches, grounding, fallback, and review packet."""

from unittest import TestCase

from driftline.investigation.follow_up import CADENCE_TOOL, PROMPT, SHARE_TOOL, TASK
from driftline.investigation.payout_tools import PAYOUT_TOOL_SCHEMA
from driftline.investigation.runner import investigate
from driftline.investigation.scripted import ScriptedClient, tool_call
from driftline.investigation.tools import TOOLS
from evaluation.paired_follow_up import SyntheticPayoutTools, blinded_rows, held_out, paired_demo, run_fixture, score


class PairedTests(TestCase):
    def test_same_alert_branches_to_different_calls_and_actions(self):
        routine, first_observed = paired_demo()
        self.assertEqual(SyntheticPayoutTools(routine).seed(), {
            **SyntheticPayoutTools(first_observed).seed(), "case_id": routine.case_id,
        })
        for fixture, action, wanted, unused in (
            (routine, "reconcile_schedule", CADENCE_TOOL, SHARE_TOOL),
            (first_observed, "request_payout_documentation", SHARE_TOOL, CADENCE_TOOL),
        ):
            result = run_fixture(fixture, scripted=True)
            self.assertEqual(result["report"]["follow_up"]["action"], action)
            names = [step["tool_name"] for step in result["trace"]]
            self.assertIn(wanted, names)
            self.assertNotIn(unused, names)
            self.assertTrue(score(fixture, result)["correct"])
            self.assertEqual(score(fixture, result)["unnecessary_calls"], 0)
            self.assertEqual(result["trace"][2]["arguments"], {"account_id": fixture.primary_id})

    def test_low_history_coverage_requires_more_history(self):
        fixture = next(case for case in held_out() if case.variant == "incomplete_history" and not case.prior_offsets)
        result = run_fixture(fixture, scripted=True)
        self.assertEqual(result["report"]["follow_up"]["action"], "obtain_history")
        self.assertEqual(len(result["trace"]), 3)

    def invoke(self, fixture, calls, client_type=ScriptedClient):
        client = client_type(calls)
        return investigate("adaptive_agent", TASK, SyntheticPayoutTools(fixture), PAYOUT_TOOL_SCHEMA, TOOLS,
                           prompt_version=PROMPT, client_factory=lambda _: client)

    def test_wrong_recipient_and_same_turn_lookups_are_rejected(self):
        fixture = paired_demo()[0]
        result = self.invoke(fixture, [
            [tool_call("get_transaction_history", {"direction": "outgoing"}),
             tool_call("get_counterparty_history", {"account_id": fixture.primary_id})],
            [tool_call("get_counterparty_history", {"account_id": fixture.other_id})],
        ])
        self.assertEqual([step["status"] for step in result["trace"]], ["completed", "completed", "rejected", "rejected"])
        self.assertEqual(result["report"]["follow_up"]["source"], "fallback")
        self.assertEqual(result["report"]["follow_up"]["references"], [])

    def test_validated_evidence_renders_report_without_another_model_call(self):
        class ToolOnlyClient(ScriptedClient):
            def chat(self, *, messages, **options):
                if "format" in options:
                    raise AssertionError("Payout rendering must not call the model again.")
                return super().chat(messages=messages, **options)

        for fixture, branch, action in (
            (paired_demo()[0], CADENCE_TOOL, "reconcile_schedule"),
            (paired_demo()[1], SHARE_TOOL, "request_payout_documentation"),
        ):
            result = self.invoke(fixture, [
                [tool_call("get_transaction_history", {"direction": "outgoing"})],
                [tool_call("get_counterparty_history", {"account_id": fixture.primary_id})],
                [tool_call(branch, {"account_id": fixture.primary_id})],
            ], ToolOnlyClient)
            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["report"]["follow_up"]["action"], action)
            self.assertTrue(score(fixture, result)["correct"])
            self.assertEqual([call["phase"] for call in result["report"]["model_calls"]],
                             ["tool_selection"] * 3)

    def test_missing_branch_evidence_still_requires_manual_review(self):
        fixture = paired_demo()[0]
        result = self.invoke(fixture, [
            [tool_call("get_transaction_history", {"direction": "outgoing"})],
            [tool_call("get_counterparty_history", {"account_id": fixture.primary_id})],
        ])
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["report"]["follow_up"]["action"], "manual_review")

    def test_fixed_workflow_is_grounded_and_review_omits_workflow(self):
        fixture = paired_demo()[0]
        fixed = run_fixture(fixture, fixed=True)
        self.assertEqual(len(fixed["trace"]), 5)
        self.assertTrue(score(fixture, fixed)["correct"])
        packet, key = blinded_rows([{"workflow": "fixed", "case_id": fixture.case_id, "run": fixed}])
        self.assertNotIn("source", packet[0])
        self.assertNotIn("workflow", packet[0])
        self.assertEqual(key[packet[0]["review_id"]], "fixed")

    def test_rules_routed_control_matches_the_grounded_branch_without_extra_calls(self):
        for fixture in held_out():
            result = run_fixture(fixture, routed=True)
            self.assertTrue(score(fixture, result)["correct"])
            self.assertEqual(score(fixture, result)["unnecessary_calls"], 0)


    def test_preloads_movement_when_model_repeats_the_observed_failing_sequence(self):
        for fixture, action in zip(paired_demo(), ("reconcile_schedule", "request_payout_documentation")):
            account = {"account_id": fixture.primary_id}
            result = self.invoke(fixture, [
                [tool_call("compare_historical_activity", {})],
                [tool_call("get_transaction_history", {"direction": "outgoing"})],
                [tool_call("get_counterparty_history", account)],
                [tool_call(CADENCE_TOOL, account)],
                [tool_call(SHARE_TOOL, account)],
            ])
            self.assertEqual(result["trace"][0]["evidence"]["evidence_id"], "MOVEMENT")
            self.assertTrue(result["trace"][0]["preloaded"])
            self.assertEqual(result["trace"][1]["status"], "rejected")
            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["report"]["follow_up"]["action"], action)
            self.assertEqual(result["report"]["planning"]["stop_reason"], "evidence_ready")
