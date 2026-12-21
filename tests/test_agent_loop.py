"""Use a scripted client and the real scope and fact validators."""

from unittest import TestCase
from unittest.mock import patch

from driftline.investigation.runner import DISCOVERY_PROMPT, investigate
from driftline.investigation.scripted import ScriptedClient, answer, tool_call
from driftline.investigation.tools import TOOLS, TOOL_SCHEMA
from evaluation.agent_eval import fixed_calls
from evaluation.agent_metrics import score, wilson
from evaluation.scenarios import FLOW, OUTGOING, FixtureTools, recipient, scenarios


class AgentTests(TestCase):
    def setUp(self):
        self.case = next(case for case in scenarios() if case.kind == "multi_step")
        self.chosen = recipient(self.case.target)

    def drive(self, *turns, reminder=False, client_type=ScriptedClient):
        client = client_type(turns)
        result = investigate("adaptive_agent", self.case.question, FixtureTools(self.case), TOOL_SCHEMA,
                             TOOLS, prompt_version=DISCOVERY_PROMPT, reminder=reminder,
                             client_factory=lambda _: client)
        return result, client

    def test_discovery_requires_prior_turn_and_prompt_hides_ids(self):
        correct = [[tool_call(*call)] for call in (FLOW, OUTGOING, self.chosen)]
        result, client = self.drive(*correct)
        self.assertEqual(result["status"], "completed")
        self.assertNotIn(str(self.case.target), str(client.requests[0]))
        self.assertEqual([step["planning_turn"] for step in result["trace"]], [1, 2, 3])
        metrics = score(self.case, result, ids_withheld=True, load="scripted")
        self.assertTrue(metrics["discovered"] and metrics["ordered"])
        same_turn, _ = self.drive([tool_call(*FLOW)], [tool_call(*OUTGOING), tool_call(*self.chosen)])
        self.assertEqual(same_turn["trace"][-1]["status"], "rejected")

    def test_reminder_can_resume_without_revealing_ids(self):
        first = [tool_call(*FLOW)]
        follow = [[tool_call(*call)] for call in (OUTGOING, self.chosen)]
        with_hint, client = self.drive(first, [], *follow, reminder=True)
        without_hint, _ = self.drive(first, [], *follow)
        self.assertEqual(with_hint["status"], "completed")
        self.assertEqual(without_hint["status"], "incomplete")
        hint = with_hint["report"]["planning"]["reminders"][0]["hint"]
        self.assertNotIn(str(self.case.target), hint)
        self.assertTrue(any(item.get("content") == hint for item in client.requests[2] if isinstance(item, dict)))
        self.assertEqual(without_hint["report"]["planning"]["stop_reason"], "model_stopped_with_gaps")

    def test_repeat_and_out_of_scope_calls_count_toward_rejection_cap(self):
        result, _ = self.drive([tool_call(*FLOW)], [tool_call(*FLOW)],
                               [tool_call("get_customer_profile", {"case_id": 987})],
                               [tool_call(*OUTGOING)])
        self.assertEqual([step["status"] for step in result["trace"]], ["completed", "rejected", "rejected"])
        self.assertEqual(result["report"]["planning"]["stop_reason"], "rejection_cap")

    def test_caps_stop_planning_even_with_more_scripted_calls(self):
        result, _ = self.drive([tool_call(*FLOW)], [tool_call(*OUTGOING)],
                               [tool_call(*self.chosen), tool_call("get_customer_profile", {}),
                                tool_call("compare_historical_activity", {}), tool_call("get_transaction_history", {})])
        self.assertEqual(len(result["trace"]), 5)
        self.assertEqual(result["report"]["planning"]["stop_reason"], "tool_cap")
        with patch("driftline.investigation.runner.MAX_PLANNING_TURNS", 1):
            result, _ = self.drive([tool_call(*FLOW)], [tool_call(*OUTGOING)])
        self.assertEqual(result["report"]["planning"]["stop_reason"], "planning_turn_cap")
        self.assertEqual(len(result["trace"]), 1)

    def test_validator_retries_instead_of_accepting_fabricated_ids(self):
        class FirstInvalid(ScriptedClient):
            invalid = True

            def chat(self, *, messages, **options):
                if "format" in options and self.invalid:
                    self.invalid = False
                    return answer(content='{"observations":["fictional"],"possible_explanations":[],"missing_information":[],"suggested_checks":[]}')
                return super().chat(messages=messages, **options)

        result, _ = self.drive(*[[tool_call(*call)] for call in self.case.required], client_type=FirstInvalid)
        self.assertEqual(result["status"], "completed")
        self.assertFalse(result["report"]["report_checks"][0]["evidence_valid"])
        self.assertTrue(result["report"]["report_checks"][1]["evidence_valid"])

    def test_fixed_pipeline_same_coverage_validator_and_wilson(self):
        result = investigate("sql_template", self.case.question, FixtureTools(self.case), TOOL_SCHEMA,
                             TOOLS, fixed_calls=fixed_calls(self.case))
        metrics = score(self.case, result, ids_withheld=False, load="no_model")
        self.assertEqual(metrics["covered"], metrics["reference_facts"])
        self.assertGreater(metrics["calls"], metrics["required"])
        self.assertIsNone(wilson(0, 0)["wilson_95"])
        self.assertEqual(wilson(0, 10)["wilson_95"][0], 0)

    def test_manifest_balances_questions_and_prespecifies_paths(self):
        cases = list(scenarios())
        self.assertEqual(cases, list(scenarios()))
        self.assertEqual({kind: sum(case.kind == kind for case in cases)
                          for kind in ("baseline", "movement", "recipients", "multi_step")},
                         {"baseline": 15, "movement": 15, "recipients": 15, "multi_step": 15})
        self.assertTrue(all(case.facts and case.required for case in cases))
