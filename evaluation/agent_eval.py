"""Run the paired agent benchmark and save every case, raw trace, and metric."""

import argparse
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
from random import Random

from driftline.investigation.runner import DISCOVERY_PROMPT, HOST, MODEL, PROMPT_VERSION, investigate
from driftline.investigation.scripted import ScriptedClient, tool_call
from driftline.investigation.tools import TOOLS, DISCOVERY_TOOL_SCHEMA
from evaluation.agent_metrics import score, summarize
from evaluation.scenarios import SEED, FixtureTools, OUTGOING, recipient, scenarios

CONDITIONS = {
    "sql_template": ("sql_template", PROMPT_VERSION, True),
    "fixed_summary": ("fixed_summary", PROMPT_VERSION, True),
    "adaptive_day7": ("adaptive_agent", PROMPT_VERSION, True),
    "adaptive_day8": ("adaptive_agent", DISCOVERY_PROMPT, True),
    "adaptive_day8_no_reminder": ("adaptive_agent", DISCOVERY_PROMPT, False),
}
RESULTS = Path(__file__).resolve().parent / "results"


def fixed_calls(case):
    # Both fixed conditions pay for the same broad evidence bundle.
    return [(name, {}) for name in TOOLS] + [OUTGOING, *(
        recipient(row["account_id"]) for row in case.snapshot["recipient_history"]["preview"]
    )]


def fixture_client(case, condition):
    plan = [[tool_call(*call)] for call in case.required]
    if condition == "adaptive_day8" and case.kind == "multi_step":
        plan.insert(1, [])  # Stop after movement once; the reminder permits the remaining calls.
    if condition == "adaptive_day8_no_reminder" and case.kind == "multi_step":
        plan = plan[:1] + [[]]
    return ScriptedClient(plan)


def run(cases, *, model, ollama=None, cold=False, seed=SEED):
    all_rows = []
    for case in cases:
        conditions = list(CONDITIONS)
        Random(seed + case.case_id).shuffle(conditions)
        for condition in conditions:
            mode, prompt, reminder = CONDITIONS[condition]
            if mode == "sql_template":
                load, factory = "no_model", lambda _: None
            elif ollama is None:
                client = fixture_client(case, condition)
                load, factory = "scripted", lambda _: client
            else:
                api, factory = ollama
                if cold:
                    api.generate(model=model, prompt="", keep_alive=0)
                loaded = {item.model for item in api.ps().models}
                load = "warm" if model in loaded else "cold"
            result = investigate(mode, case.question, FixtureTools(case), DISCOVERY_TOOL_SCHEMA, TOOLS,
                                 client_factory=factory, prompt_version=prompt, reminder=reminder,
                                 model=model, fixed_calls=fixed_calls(case))
            all_rows.append({
                "case_id": case.case_id, "kind": case.kind, "variant": case.variant, "condition": condition,
                "metrics": score(case, result, ids_withheld=prompt == DISCOVERY_PROMPT, load=load),
                "run": result,
            })
    return all_rows


def write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    pending.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--scripted", action="store_true", help="Test the pipeline and scoring, without measuring a model")
    parser.add_argument("--cold", action="store_true", help="Unload the model before each model run")
    parser.add_argument("--output", type=Path, default=RESULTS)
    args = parser.parse_args()
    cases = list(scenarios(args.seed))
    manifest = [asdict(case) for case in cases]
    manifest_digest = sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    ollama, digest = None, None
    if not args.scripted:
        try:
            from ollama import Client

            api = Client(host=HOST, timeout=30, trust_env=False)
            digests = {item.model: item.digest for item in api.list().models}
        except (ImportError, OSError) as exc:
            parser.error(f"Ollama client or service unavailable ({type(exc).__name__}). Start local Ollama to measure a model.")
        if args.model not in digests:
            parser.error(f"Model {args.model} is missing at {HOST}. Pull it or supply --model.")
        digest = digests[args.model]
        ollama = api, lambda timeout: Client(host=HOST, timeout=timeout, trust_env=False)
    env = "scripted" if args.scripted else "ollama_cold" if args.cold else "ollama"
    write_json(args.output / f"agent_{env}_manifest.json", manifest)
    rows = run(cases, model=args.model, ollama=ollama, cold=args.cold, seed=args.seed)
    summary = {kind: {condition: summarize([row["metrics"] for row in rows
                                           if row["kind"] == kind and row["condition"] == condition])
                      for condition in CONDITIONS}
               for kind in sorted({case.kind for case in cases})}
    configuration = {
        "client": env, "synthetic": True, "model": args.model if ollama else None, "model_digest": digest,
        "seed": args.seed, "manifest_sha256": manifest_digest, "conditions": CONDITIONS,
    }
    write_json(args.output / f"agent_{env}_runs.json", {"configuration": configuration, "runs": rows})
    write_json(args.output / f"agent_{env}_summary.json", {"configuration": configuration, "by_question": summary})
    print(f"Saved {len(rows)} {env} runs across {len(cases)} synthetic cases to {args.output}")


if __name__ == "__main__":
    main()
