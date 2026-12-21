"""Case-scoped evidence exposed to the investigation runner."""

from datetime import datetime, timedelta, timezone
from driftline.investigation.checks import validate_scope


COVERAGE_START = datetime(2026, 9, 1, tzinfo=timezone(timedelta(hours=8)))

TOOLS = {
    "get_customer_profile": ("Recorded business profile and observation start.", {}),
    "compare_historical_activity": ("Compare recent receipts with the preceding 30-day baseline and check coverage.", {}),
    "get_transaction_history": ("Count and total payments in the last 24 hours. Choose a direction.", {
        "direction": {"type": "string", "enum": ["all", "incoming", "outgoing"]},
    }),
    "analyse_fund_movements": ("Compare first-hour receipts with second-hour payouts at the cutoff.", {}),
    "get_counterparty_history": ("Prior payments to linked outgoing recipients. Omit account_id for a preview of up to three.", {
        "account_id": {"type": "integer", "description": "One linked outgoing recipient ID."},
    }),
}

TOOL_SCHEMA = [
    {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": fields, "additionalProperties": False},
    }}
    for name, (description, fields) in TOOLS.items()
]

# The legacy runner retains its original tool descriptions. The evaluation exposes
# the discovery-capable description to all conditions so their tools are comparable.
DISCOVERY_TOOL_SCHEMA = [
    {**item, "function": {**item["function"], "description": (
        "Use direction=outgoing to discover linked recipients, most recent first. "
        "Returns the count and total over the last 24 hours."
    )}} if item["function"]["name"] == "get_transaction_history" else item
    for item in TOOL_SCHEMA
]


class EvidenceError(ValueError):
    pass


class EvidenceUnavailable(RuntimeError):
    pass


def envelope(report, evidence_id, facts, details=None):
    return {
        "evidence_id": evidence_id, "case_id": report["case_id"], "as_of": report["as_of"],
        "facts": facts, "details": details or {},
    }


class CaseTools:
    def __init__(self, engine, report, cutoff, *, case_id, rules_version="v1"):
        validate_scope(report, case_id, cutoff)
        self.engine = engine
        self.report = report
        self.cutoff = cutoff
        self.case_id = case_id
        self.sql_queries = 0
        self.rules_version = rules_version

    def seed(self):
        return envelope(self.report, "PAYMENTS", self.report["payment_facts"])

    def recipient_ids(self):
        return [row["account_id"] for row in self.report["recipient_history"]["preview"]]

    def query(self, sql, **parameters):
        from sqlalchemy import text
        from sqlalchemy.exc import SQLAlchemyError

        self.sql_queries += 1
        try:
            with self.engine.begin() as conn:
                conn.execute(text("SET TRANSACTION READ ONLY"))
                conn.execute(text("SET LOCAL statement_timeout = '5s'"))
                return conn.execute(text(sql), {
                    "case_id": self.report["case_id"], "customer_id": self.report["customer"]["customer_id"],
                    "cutoff": self.cutoff, "coverage_start": COVERAGE_START, **parameters,
                }).scalar_one()
        except SQLAlchemyError as exc:
            raise EvidenceUnavailable("The local database could not return this evidence.") from exc

    def validate(self, name, arguments):
        if name not in TOOLS or not isinstance(arguments, dict):
            raise EvidenceError("This tool or argument format is not approved.")
        allowed = TOOLS[name][1]
        if arguments.keys() - allowed.keys():
            raise EvidenceError("Unexpected arguments. The application controls case scope and cutoff.")
        if name == "get_transaction_history" and arguments.get("direction", "all") not in ("all", "incoming", "outgoing"):
            raise EvidenceError("Choose all, incoming or outgoing.")
        if "account_id" in arguments:
            requested = arguments["account_id"]
            if type(requested) is not int or requested not in self.recipient_ids():
                raise EvidenceError("Choose a linked outgoing recipient listed for this case.")

    def run(self, name, arguments):
        self.validate(name, arguments)
        match name:
            case "get_customer_profile":
                fields = self.report["customer"]
                return envelope(self.report, "PROFILE", {
                    "business_category": fields["business_category"],
                    "recorded_description": fields["description"], "observed_from": fields["observed_from"],
                })
            case "compare_historical_activity" | "analyse_fund_movements":
                rule_id = "R1" if name == "compare_historical_activity" else "R3"
                return self.rule_evidence(rule_id)
            case "get_transaction_history":
                direction = arguments.get("direction", "all")
                result = self.transaction_history(direction)
                if direction == "outgoing":
                    # Only the recipients already linked to this case are eligible for details.
                    linked = set(self.recipient_ids())
                    ids = (row["receiver_account_id"] for row in result["details"]["preview"]
                           if row["receiver_account_id"] in linked)
                    result["details"]["linked_outgoing_recipient_ids"] = list(dict.fromkeys(ids))
                return result
            case "get_counterparty_history":
                return self.counterparty_history(arguments.get("account_id"))
        raise EvidenceError("This tool is not approved.")

    def rule_evidence(self, rule_id):
        row = self.query("""
            SELECT to_jsonb(r)
            FROM public.evaluate_driftline_rules(:customer_id, :cutoff, :coverage_start) AS r
            WHERE r.rule_id = :rule_id
        """, rule_id=rule_id)
        metrics = row["metrics"]
        if rule_id == "R1":
            average = metrics["baseline_average_daily_sgd"]
            return envelope(self.report, "HISTORY", {
                "incoming_sgd": metrics["incoming_sgd"],
                "baseline_average_daily_sgd": round(average, 2) if average is not None else None,
                "baseline_available": average is not None,
                "baseline_status": row["reason_code"] if average is None else "available",
            }, {
                "window_start_exclusive": metrics["baseline_start_exclusive"],
                "window_end_inclusive": metrics["baseline_end_inclusive"], "baseline_days": metrics["baseline_days"],
            })
        rule_status = row["status"]
        if self.rules_version == "v2":
            from driftline.rules.v2 import triggers

            category = self.report["customer"]["business_category"]
            rule_status = "triggered" if triggers("R3", metrics, category) else "clear"
        ratio = metrics["outgoing_incoming_ratio"]
        return envelope(self.report, "MOVEMENT", {
            "first_hour_incoming_sgd": metrics["first_hour_incoming_sgd"],
            "second_hour_outgoing_sgd": metrics["second_hour_outgoing_sgd"],
            "outgoing_share_percent": round(ratio * 100, 2) if ratio is not None else None,
            "rule_status": rule_status,
        }, {
            "window_start_exclusive": row["window_start"], "hour_boundary": metrics["hour_boundary"],
            "window_end_inclusive": row["window_end"],
        })

    def transaction_history(self, direction):
        row = self.query("""
            WITH subject AS (
                SELECT a.account_id, greatest(b.onboarded_at, :coverage_start) AS observed_from
                FROM public.cases AS c
                JOIN public.customers AS b USING (customer_id)
                JOIN public.accounts AS a USING (customer_id)
                WHERE c.case_id = :case_id AND a.account_kind = 'monitored'
            ),
            scoped AS (
                SELECT t.transaction_id, t.occurred_at, t.amount, t.receiver_account_id,
                       CASE WHEN t.receiver_account_id = s.account_id THEN 'incoming' ELSE 'outgoing' END AS direction
                FROM subject AS s JOIN public.transactions AS t
                  ON s.account_id IN (t.sender_account_id, t.receiver_account_id)
                WHERE t.occurred_at > :cutoff - interval '24 hours' AND t.occurred_at <= :cutoff
                  AND t.occurred_at >= s.observed_from
                  AND (:direction = 'all'
                       OR (:direction = 'incoming' AND t.receiver_account_id = s.account_id)
                       OR (:direction = 'outgoing' AND t.sender_account_id = s.account_id))
            ),
            recent AS (SELECT * FROM scoped ORDER BY occurred_at DESC, transaction_id DESC LIMIT 8)
            SELECT jsonb_build_object(
                'count', (SELECT count(*) FROM scoped),
                'total_sgd', (SELECT coalesce(sum(amount), 0) FROM scoped),
                'preview', coalesce((SELECT jsonb_agg(to_jsonb(recent) ORDER BY occurred_at DESC, transaction_id DESC)
                                      FROM recent), '[]'::jsonb)
            )
        """, direction=direction)
        return envelope(self.report, f"TX-{direction.upper()}", {
            "payment_direction": direction, "observed_payment_count": row["count"],
            "observed_payment_total_sgd": row["total_sgd"],
        }, {"limit": 8, "truncated": row["count"] > len(row["preview"]), "preview": row["preview"]})

    def counterparty_history(self, account_id):
        history = self.report["recipient_history"]
        rows = history["preview"]
        recipients = [row for row in rows if row["account_id"] == account_id] if account_id is not None else rows[:3]
        facts = {
            "linked_recipient_count": history["recipient_count"],
            "full_history_window_observed": history["full_window_observed"],
            "recipients_shown": len(recipients),
        }
        for index, row in enumerate(recipients, start=1):
            facts[f"recipient_{index}_account_id"] = row["account_id"]
            facts[f"recipient_{index}_prior_payments"] = row["observed_prior_payments"]
            facts[f"recipient_{index}_prior_total_sgd"] = row["observed_prior_total_sgd"]
        return envelope(self.report, "RECIPIENTS" if account_id is None else f"RECIPIENT-{account_id}", facts, {
            "start_exclusive": history["start_exclusive"], "end_inclusive": history["end_inclusive"],
            "truncated": account_id is None and history["recipient_count"] > len(recipients),
            "recipients": recipients,
        })
