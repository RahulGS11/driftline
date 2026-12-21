"""SQL feature extraction and deterministic evaluation for three sandbox rules."""

from dataclasses import dataclass

from sqlalchemy import text

from driftline.optimisation.fixtures import DAY, WINDOW, Dataset


@dataclass(frozen=True)
class Rule:
    name: str
    description: str
    labels: tuple[str, str]
    axes: tuple[tuple[int, ...], tuple[int, ...]]
    baseline: tuple[int, int]

    def validate(self, lookback, threshold):
        if (type(lookback) is not int or type(threshold) is not int
                or lookback not in self.axes[0] or threshold not in self.axes[1]):
            raise ValueError("Parameters are outside the rule's approved grid.")
        return lookback, threshold

    def format(self, config):
        return " · ".join(f"{label} {value}" for label, value in zip(self.labels, config))


RULES = {
    "R001": Rule("Transaction velocity",
                 "Count account transactions in a rolling window. The count must exceed the threshold.",
                 ("Minutes", "Count"), ((10, 15, 20), (10, 12, 14, 16, 18)), (15, 10)),
    "R002": Rule("Rapid movement of funds",
                 "After an incoming payment of at least SGD 1,000, check for at least two outgoing payments "
                 "whose total meets the configured share of that receipt.",
                 ("Minutes", "Outgoing share (%)"), ((30, 45, 60, 75), (65, 70, 75, 80, 85, 90)), (60, 65)),
    "R003": Rule("Behavioural deviation",
                 "Compare an outgoing payment with the mean of at least five earlier outgoing payments.",
                 ("Lookback days", "Threshold (% of mean)"), ((14, 21, 30), (250, 300, 350, 400, 450)), (30, 300)),
}

QUERIES = {
    "R001": """
        WITH checks AS (
            SELECT anchor.account_id, anchor.event_second / :window AS window_id,
                   anchor.event_second, COUNT(*) AS value, 1 AS divisor
            FROM (SELECT DISTINCT account_id, event_second FROM lab_ledger) AS anchor
            JOIN lab_ledger AS recent ON recent.account_id = anchor.account_id
              AND recent.event_second > anchor.event_second - :span
              AND recent.event_second <= anchor.event_second
            GROUP BY anchor.account_id, anchor.event_second
        )
        SELECT account_id, window_id, MAX(value) AS value, divisor
        FROM checks GROUP BY account_id, window_id, divisor
    """,
    "R002": """
        SELECT a.account_id, a.window_id, SUM(outgoing.amount_cents) * 100 AS value,
               receipt.amount_cents AS divisor
        FROM lab_anchors AS a
        JOIN lab_ledger AS receipt ON receipt.account_id = a.account_id
          AND receipt.event_second = a.event_second AND receipt.direction = 'in'
          AND receipt.amount_cents >= 100000
        JOIN lab_ledger AS outgoing ON outgoing.account_id = a.account_id
          AND outgoing.direction = 'out' AND outgoing.event_second > a.event_second
          AND outgoing.event_second <= a.event_second + :span
        GROUP BY a.account_id, a.window_id, receipt.amount_cents
        HAVING COUNT(*) >= 2
    """,
    "R003": """
        SELECT a.account_id, a.window_id, current_payment.amount_cents * COUNT(*) * 100 AS value,
               SUM(history.amount_cents) AS divisor
        FROM lab_anchors AS a
        JOIN lab_ledger AS current_payment ON current_payment.account_id = a.account_id
          AND current_payment.event_second = a.event_second AND current_payment.direction = 'out'
        JOIN lab_ledger AS history ON history.account_id = a.account_id
          AND history.direction = 'out' AND history.event_second < a.event_second
          AND history.event_second >= a.event_second - :span
        GROUP BY a.account_id, a.window_id, current_payment.amount_cents
        HAVING COUNT(*) >= 5
    """,
}



METRICS = """
    WITH counts AS (
        SELECT threshold, segment, COUNT(*) AS cases,
               SUM(CASE WHEN hit = 1 AND positive = 1 THEN 1 ELSE 0 END) AS tp,
               SUM(CASE WHEN hit = 1 AND positive = 0 THEN 1 ELSE 0 END) AS fp,
               SUM(CASE WHEN hit = 0 AND positive = 1 THEN 1 ELSE 0 END) AS fn,
               SUM(CASE WHEN hit = 0 AND positive = 0 THEN 1 ELSE 0 END) AS tn
        FROM lab_scored GROUP BY threshold, segment
    ), totals AS (
        SELECT threshold, segment, cases, tp, fp, fn, tn FROM counts
        UNION ALL
        SELECT threshold, NULL, SUM(cases), SUM(tp), SUM(fp), SUM(fn), SUM(tn)
        FROM counts GROUP BY threshold
    )
    SELECT *, tp + fp AS alerts, 1.0 * tp / NULLIF(tp + fp, 0) AS precision,
           1.0 * tp / NULLIF(tp + fn, 0) AS recall,
           1.0 * fp / NULLIF(fp + tn, 0) AS false_positive_rate
    FROM totals ORDER BY threshold, segment
"""

EXAMPLES = """
    SELECT threshold, positive, account_id, window_id, segment, observed FROM (
        SELECT *, ROW_NUMBER() OVER (
            PARTITION BY threshold, positive ORDER BY window_id, account_id
        ) AS example_number
        FROM lab_scored WHERE hit <> positive
    ) AS ranked
    WHERE example_number <= 5 ORDER BY threshold, positive, example_number
"""

RATE_KEYS = ("precision", "recall", "false_positive_rate")


class Backtest:
    def __init__(self, engine, rule_id: str, dataset: Dataset):
        self.engine = engine
        self.rule_id = rule_id
        self.dataset = dataset
        self.evaluations = {}

    def _evaluate(self, lookback):
        rule = RULES[self.rule_id]
        multiplier = DAY if self.rule_id == "R003" else 60
        operator = ">" if self.rule_id == "R001" else ">="
        with self.engine.begin() as conn:
            postgres = conn.dialect.name == "postgresql"
            temporary = " ON COMMIT DROP" if postgres else ""
            tables = []

            def create(name, definition):
                conn.execute(text(f"CREATE TEMP TABLE {name} ({definition}){temporary}"))
                tables.append(name)

            try:
                create("lab_ledger", "account_id INTEGER, event_second INTEGER, amount_cents BIGINT, direction TEXT")
                create("lab_anchors", "account_id INTEGER, window_id INTEGER, event_second INTEGER")
                create("lab_cases", "account_id INTEGER, window_id INTEGER, segment TEXT, positive INTEGER")
                create("lab_thresholds", "threshold INTEGER")
                conn.execute(text("""INSERT INTO lab_ledger VALUES
                    (:account_id, :event_second, :amount_cents, :direction)"""), self.dataset.ledger)
                conn.execute(text("""INSERT INTO lab_anchors VALUES
                    (:account_id, :window_id, :event_second)"""), self.dataset.anchors)
                conn.execute(text("""INSERT INTO lab_cases VALUES
                    (:account_id, :window_id, :segment, :positive)"""), [
                    dict(account_id=c.account_id, window_id=c.window_id, segment=c.segment, positive=int(c.positive))
                    for c in self.dataset.cases
                ])
                conn.execute(text("INSERT INTO lab_thresholds VALUES (:threshold)"),
                             [{"threshold": value} for value in rule.axes[1]])
                conn.execute(text("CREATE INDEX lab_ledger_time ON lab_ledger (account_id, event_second)"))
                # Detect from transaction features before joining any episode labels.
                conn.execute(text(f"""CREATE TEMP TABLE lab_detections{temporary} AS
                    WITH features AS ({QUERIES[self.rule_id]})
                    SELECT f.account_id, f.window_id, t.threshold, 1.0 * f.value / NULLIF(f.divisor, 0) AS observed,
                           CASE WHEN f.value {operator} t.threshold * f.divisor THEN 1 ELSE 0 END AS hit
                    FROM features f CROSS JOIN lab_thresholds t
                """), {"window": WINDOW, "span": lookback * multiplier})
                tables.append("lab_detections")
                # Join episode labels for scoring only, never for detection.
                conn.execute(text(f"""CREATE TEMP TABLE lab_scored{temporary} AS
                    SELECT c.*, t.threshold, COALESCE(d.hit, 0) AS hit, d.observed
                    FROM lab_cases c CROSS JOIN lab_thresholds t
                    LEFT JOIN lab_detections d ON d.account_id = c.account_id
                    AND d.window_id = c.window_id AND d.threshold = t.threshold
                """))
                tables.append("lab_scored")
                metrics = conn.execute(text(METRICS)).mappings().all()
                examples = conn.execute(text(EXAMPLES)).mappings().all()
            finally:
                if not postgres:
                    for name in reversed(tables):
                        conn.execute(text(f"DROP TABLE {name}"))
        scores = {threshold: Scored({}, {}, {False: [], True: []}) for threshold in rule.axes[1]}
        for row in metrics:
            output = {key: value for key, value in row.items() if key not in ("threshold", "segment")}
            for key, value in output.items():
                if value is not None:
                    output[key] = float(value) if key in RATE_KEYS else int(value)
            output["config"] = [lookback, row["threshold"]]
            score = scores[row["threshold"]]
            if row["segment"] is None:
                score.overall = output
            else:
                score.by_segment[row["segment"]] = output
        for row in examples:
            scores[row["threshold"]].mismatches[bool(row["positive"])].append({
                "account": row["account_id"], "window": row["window_id"], "segment": row["segment"],
                "observed": round(float(row["observed"]), 2) if row["observed"] is not None else None,
            })
        return scores

    def score(self, config):
        lookback, threshold = RULES[self.rule_id].validate(*config)
        if lookback not in self.evaluations:
            self.evaluations[lookback] = self._evaluate(lookback)
        return self.evaluations[lookback][threshold]


@dataclass
class Scored:
    overall: dict
    by_segment: dict
    mismatches: dict

    def metrics(self, segment=None):
        return self.overall if segment is None else self.by_segment[segment]

    def segments(self):
        return self.by_segment

    def examples(self, missed=False):
        return self.mismatches[missed]
