"""Bounded tool selection on validation data, followed by independent verification."""

from itertools import product
import json

from httpx import HTTPError

from driftline.optimisation.backtest import Backtest, RULES
from driftline.optimisation.fixtures import generate
from driftline.optimisation.policy import POLICY, assess, better


MAX_CANDIDATES = 3
EVIDENCE = {
    "segments": "Compare performance by customer segment.",
    "false_positives": "Inspect examples of legitimate activity that triggered alerts.",
    "missed_cases": "Inspect examples of seeded anomalies that were missed.",
}


class Trace(list):
    def __init__(self, listener):
        super().__init__()
        self.listener = listener

    def append(self, event):
        super().append(event)
        if self.listener is not None:
            self.listener(event)


class Investigation:
    def __init__(self, engine, rule_id, baseline, on_trace=None):
        self.rule = RULES[rule_id]
        self.scorer = Backtest(engine, rule_id, generate(rule_id, "Validation"))
        self.baseline = self.scorer.score(baseline)
        self.results = {}
        self.trace = Trace(on_trace)

    def call(self, name, args):
        if name in {"backtest", "nominate"}:
            if set(args) != {"lookback", "threshold"}:
                raise ValueError("Expected a lookback and a threshold.")
            config = self.rule.validate(args["lookback"], args["threshold"])
        elif args:
            raise ValueError("This tool takes no parameters.")

        if name == "baseline":
            result = self.baseline.metrics()
        elif name == "segments":
            result = self.baseline.segments()
        elif name == "false_positives":
            result = self.baseline.examples()
        elif name == "missed_cases":
            result = self.baseline.examples(missed=True)
        elif name == "backtest":
            result = self.scorer.score(config).metrics()
            self.results[config] = result
        elif name == "nominate":
            if config not in self.results or not better(self.results[config], self.baseline.metrics()):
                raise ValueError("Nominate an evaluated configuration that meets the validation criteria.")
            result = self.results[config]
        else:
            raise ValueError("Tool is outside the approved investigation set.")

        event = dict(tool=name, arguments=args, result=result)
        if name == "backtest":
            event["checks"] = assess(result, self.baseline.metrics())
        self.trace.append(event)
        return result

    def eligible(self):
        baseline = self.baseline.metrics()
        return [config for config, result in self.results.items() if better(result, baseline)]

    def finish(self, tool):
        eligible = self.eligible()
        if not eligible:
            return None
        lookback, threshold = min(eligible, key=lambda key: (
            self.results[key]["alerts"], -self.results[key]["tp"], key,
        ))
        args = dict(lookback=lookback, threshold=threshold)
        if tool == "nominate":
            return self.call(tool, args)
        result = self.results[(lookback, threshold)]
        self.trace.append(dict(tool=tool, arguments=args, result=result))
        return result

    def sweep(self):
        for name in ("baseline", "segments", "false_positives", "missed_cases"):
            self.call(name, {})
        for lookback, threshold in product(*self.rule.axes):
            if (lookback, threshold) not in self.results:
                self.call("backtest", dict(lookback=lookback, threshold=threshold))
        return self.finish("nominate")


def model_choice(client, model, stage, objective, context, field, property_schema):
    response = client.chat(
        model=model,
        messages=[
            {"role": "system", "content": (
                "You are the selection agent in driftline's synthetic rule lab. "
                "Choose only from the supplied options and return the requested JSON object."
            )},
            {"role": "user", "content": json.dumps({
                "stage": stage, "objective": objective, **context,
            })},
        ],
        format={
            "type": "object", "properties": {field: property_schema},
            "required": [field], "additionalProperties": False,
        },
        think=False,
        options={"temperature": 0, "num_predict": 128, "num_ctx": 4096},
    )
    try:
        payload = json.loads(response.message.content)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{stage}: Ollama returned invalid JSON.") from exc
    if not isinstance(payload, dict) or set(payload) != {field}:
        raise ValueError(f"{stage}: Ollama did not return the required {field!r} field.")
    return payload[field]


def choose_with_model(client, model, investigation, objective, monitoring_context=None):
    baseline = investigation.call("baseline", {})
    rule = investigation.rule
    context = {
        "rule": rule.name, "description": rule.description,
        "parameters": rule.labels, "baseline": baseline,
    }
    if monitoring_context is not None:
        context["uploaded_ledger_aggregate"] = monitoring_context
    lookup = model_choice(
        client, model, "Choose one evidence lookup", objective,
        {**context, "options": EVIDENCE},
        "lookup", {"type": "string", "enum": list(EVIDENCE)},
    )
    if not isinstance(lookup, str) or lookup not in EVIDENCE:
        raise ValueError("Evidence lookup: Ollama chose a lookup outside the allowlist.")
    investigation.trace.append(dict(tool="model_evidence_choice", result={"lookup": lookup}))
    evidence = {lookup: investigation.call(lookup, {})}
    available = {name: description for name, description in EVIDENCE.items() if name != lookup}
    follow_up = model_choice(
        client, model, "Request one more evidence lookup or proceed", objective,
        {**context, "evidence": evidence,
         "options": {**available, "proceed": "Choose candidate configurations using the evidence collected."}},
        "next", {"type": "string", "enum": ["proceed", *available]},
    )
    if not isinstance(follow_up, str) or follow_up not in ("proceed", *available):
        raise ValueError("Additional evidence: Ollama chose an unavailable action.")
    investigation.trace.append(dict(tool="model_follow_up_choice", result={"next": follow_up}))
    if follow_up != "proceed":
        evidence[follow_up] = investigation.call(follow_up, {})

    current_lookback, current_threshold = baseline["config"]
    lookbacks, thresholds = rule.axes
    # Offer local adjustments first, including the next stricter threshold.
    configs = sorted(
        (config for config in product(lookbacks, thresholds) if config != (current_lookback, current_threshold)),
        key=lambda config: (
            config[0] != current_lookback,
            abs(lookbacks.index(config[0]) - lookbacks.index(current_lookback))
            + abs(thresholds.index(config[1]) - thresholds.index(current_threshold)),
            config[1] < current_threshold,
            config,
        ),
    )
    options = dict(enumerate(configs, start=1))
    choices = model_choice(
        client, model, "Choose up to three parameter pairs for validation backtests", objective,
        {**context, "evidence": evidence,
         "criteria": {**POLICY, "workload": "Fewer alert windows than the baseline."},
         "option_ids_to_parameter_pairs": options},
        "option_ids", {"type": "array", "minItems": 1, "maxItems": MAX_CANDIDATES, "uniqueItems": True,
                       "items": {"type": "integer", "enum": list(options)}},
    )
    if (not isinstance(choices, list) or not 1 <= len(choices) <= MAX_CANDIDATES
            or any(type(choice) is not int or choice not in options for choice in choices)
            or len(set(choices)) != len(choices)):
        raise ValueError("Candidate selection: Ollama did not choose 1 to 3 distinct allowed option IDs.")
    investigation.trace.append(dict(tool="model_backtest_choices", result={"option_ids": choices,
                                    "configs": [list(options[choice]) for choice in choices]}))
    for choice in choices:
        lookback, threshold = options[choice]
        investigation.call("backtest", dict(lookback=lookback, threshold=threshold))
    selected = investigation.finish("select_validation_candidate")
    if selected is None:
        raise ValueError("None of Ollama's chosen configurations met the validation guardrails.")
    return selected


def run_investigation(engine, rule_id, baseline, objective, *, client=None, model=None,
                      monitoring_context=None, on_trace=None):
    if not objective.strip() or len(objective) > 500:
        raise ValueError("Enter an investigation objective of 1 to 500 characters.")
    validation = Investigation(engine, rule_id, baseline, on_trace)
    method = "Deterministic grid search"
    if client is None:
        selected = validation.sweep()
    else:
        from ollama import ResponseError

        try:
            selected = choose_with_model(client, model, validation, objective, monitoring_context)
            method = f"Local Ollama · {model} · driftline selected from validation results"
        except (ValueError, HTTPError, ResponseError, ConnectionError, TimeoutError) as exc:
            validation.trace.append(dict(tool="fallback", error=str(exc)))
            selected = validation.sweep()
            method = "Deterministic fallback after Ollama"
    report = {
        "objective": objective.strip(), "method": method,
        "baseline": validation.baseline.metrics(), "candidate": selected,
        "segments": validation.baseline.segments(), "trace": validation.trace,
        "held_out": None, "eligible": False, "policy": POLICY,
        "validation_checks": assess(selected, validation.baseline.metrics()) if selected else None,
    }
    if selected is not None:
        # Freeze the configuration before creating or querying the held-out cohort.
        frozen = tuple(selected["config"])
        held = Backtest(engine, rule_id, generate(rule_id, "Held out"))
        current, candidate = held.score(baseline), held.score(frozen)
        report["held_out"] = dict(baseline=current.metrics(), candidate=candidate.metrics(),
                                  baseline_segments=current.segments(), candidate_segments=candidate.segments(),
                                  missed_examples=candidate.examples(missed=True),
                                  checks=assess(candidate.metrics(), current.metrics()))
        report["eligible"] = report["validation_checks"]["passed"] and report["held_out"]["checks"]["passed"]
    return report
