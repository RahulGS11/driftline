.PHONY: eval agent-eval test
eval:
	python -m evaluation.archive_metrics
	python -m evaluation.rule_eval
	python -m evaluation.stress
	python -m evaluation.agent_eval --scripted

agent-eval:
	python -m evaluation.agent_eval

test:
	python -m pytest -q
