"""Scoped payout evidence shared by live investigations and the paired study."""

from datetime import datetime, timedelta, timezone

from driftline.investigation.follow_up import CADENCE_TOOL, SHARE_TOOL
from driftline.investigation.tools import CaseTools, DISCOVERY_TOOL_SCHEMA, EvidenceError, envelope

SGT = timezone(timedelta(hours=8))
SPECIAL_TOOLS = {
    CADENCE_TOOL: "Check the intervals between the recipient’s last three observed prior payments.",
    SHARE_TOOL: "Measure this recipient’s share of all outgoing payments in the 24-hour window.",
}
PAYOUT_TOOL_SCHEMA = [
    {**item, "function": {**item["function"], "description": (
        "Use direction=outgoing to discover case-linked recipients ranked by total "
        "outgoing value in the 24-hour window. The first returned ID has the largest value."
    )}} if item["function"]["name"] == "get_transaction_history" else item
    for item in DISCOVERY_TOOL_SCHEMA
] + [
    {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {
            "type": "object", "properties": {"account_id": {"type": "integer"}},
            "required": ["account_id"], "additionalProperties": False,
        },
    }}
    for name, description in SPECIAL_TOOLS.items()
]


def cadence_facts(account, timestamps):
    days = sorted(datetime.fromisoformat(value).astimezone(SGT).date() for value in timestamps)
    intervals = [(right - left).days for left, right in zip(days, days[1:])]
    return {
        "account_id": account, "prior_intervals_days": intervals,
        "weekly_cadence_observed": len(intervals) == 2 and all(6 <= interval <= 8 for interval in intervals),
    }


class PayoutTools(CaseTools):
    def __init__(self, engine, report, cutoff, *, case_id, coverage=None, rules_version="v1"):
        super().__init__(engine, report, cutoff, case_id=case_id, rules_version=rules_version)
        self.coverage = coverage
        self._breakdown = None

    def query(self, sql, **parameters):
        if self.coverage is not None:
            parameters["coverage_start"] = self.coverage
        return super().query(sql, **parameters)

    def run(self, name, arguments):
        if name in SPECIAL_TOOLS:
            if not isinstance(arguments, dict) or set(arguments) != {"account_id"}:
                raise EvidenceError("Supply exactly one linked recipient ID.")
            account = arguments["account_id"]
            if type(account) is not int or account not in self.recipient_ids():
                raise EvidenceError("Choose a linked outgoing recipient listed for this case.")
            if name == CADENCE_TOOL:
                timestamps = self.prior_dates(account)
                return envelope(self.report, f"CADENCE-{account}", cadence_facts(account, timestamps))
            amounts = self.outgoing_breakdown()
            subject = next((row["amount"] for row in amounts if row["account_id"] == account), 0)
            total = sum(row["amount"] for row in amounts)
            return envelope(self.report, f"PAYOUT-SHARE-{account}", {
                "account_id": account, "recipient_outgoing_sgd": subject, "total_outgoing_sgd": total,
                "outgoing_share_percent": round(subject * 100 / total, 2) if total else None,
            })

        result = super().run(name, arguments)
        if name == "get_transaction_history" and arguments.get("direction") == "outgoing":
            linked = set(self.recipient_ids())
            ranked = sorted(self.outgoing_breakdown(), key=lambda row: (-row["amount"], row["account_id"]))
            result["details"]["linked_outgoing_recipient_ids"] = [
                row["account_id"] for row in ranked if row["account_id"] in linked
            ]
        return result

    def outgoing_breakdown(self):
        if self._breakdown is None:
            self._breakdown = self.query("""
                SELECT coalesce(jsonb_agg(to_jsonb(totals)), '[]'::jsonb)
                FROM (
                    SELECT t.receiver_account_id AS account_id, sum(t.amount) AS amount
                    FROM public.cases AS c
                    JOIN public.customers AS customer USING (customer_id)
                    JOIN public.accounts AS a USING (customer_id)
                    JOIN public.transactions AS t ON t.sender_account_id = a.account_id
                    WHERE c.case_id = :case_id AND a.account_kind = 'monitored'
                      AND t.occurred_at > :cutoff - interval '24 hours' AND t.occurred_at <= :cutoff
                      AND t.occurred_at >= greatest(customer.onboarded_at, :coverage_start)
                    GROUP BY t.receiver_account_id
                ) AS totals
            """)
        return self._breakdown

    def prior_dates(self, account):
        return self.query("""
            SELECT coalesce(jsonb_agg(recent.occurred_at ORDER BY recent.occurred_at), '[]'::jsonb)
            FROM (
                SELECT t.occurred_at
                FROM public.cases AS c
                JOIN public.customers AS customer USING (customer_id)
                JOIN public.accounts AS a USING (customer_id)
                JOIN public.transactions AS t ON t.sender_account_id = a.account_id
                WHERE c.case_id = :case_id AND a.account_kind = 'monitored'
                  AND t.receiver_account_id = :account
                  AND t.occurred_at > CAST(:history_start AS timestamptz)
                  AND t.occurred_at <= CAST(:history_end AS timestamptz)
                  AND t.occurred_at >= greatest(customer.onboarded_at, :coverage_start)
                ORDER BY t.occurred_at DESC, t.transaction_id DESC LIMIT 3
            ) AS recent
        """, account=account, history_start=self.report["recipient_history"]["start_exclusive"],
            history_end=self.report["recipient_history"]["end_inclusive"])
