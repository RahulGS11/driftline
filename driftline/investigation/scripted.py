"""Deterministic client for the offline demo and test recordings."""

import json
from types import SimpleNamespace


def tool_call(name, arguments):
    return SimpleNamespace(function=SimpleNamespace(name=name, arguments=arguments))


def answer(calls=(), content="ready"):
    return SimpleNamespace(
        message=SimpleNamespace(role="assistant", content=content, tool_calls=list(calls)),
        prompt_eval_count=0, eval_count=0, done_reason="stop",
    )


class ScriptedClient:
    """Replay a sequence of planning turns and select validator-provided fact IDs."""

    def __init__(self, turns):
        self.turns = iter(turns)
        self.requests = []

    def chat(self, *, messages, **options):
        self.requests.append(list(messages))
        if "format" not in options:
            return answer(next(self.turns, ()))
        prompt = messages[1]["content"].split("Required rows (choose an ID from each): ", 1)[1]
        groups, _ = json.JSONDecoder().raw_decode(prompt)
        report = {
            "observations": list(dict.fromkeys(ids[0] for ids in groups.values())),
            "possible_explanations": [], "missing_information": ["invoice_or_payment_purpose"],
            "suggested_checks": ["invoices"],
        }
        return answer(content=json.dumps(report))


def demo_client(question):
    tools = {
        "baseline": ("compare_historical_activity", {}),
        "movement": ("analyse_fund_movements", {}),
        "recipients": ("get_counterparty_history", {}),
    }
    return ScriptedClient([[tool_call(*tools[question])]])
