"""Persist sandbox rule versions and immutable investigation evidence."""

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import Boolean, Column, Integer, JSON, MetaData, String, Table, Text, select, text

from driftline.optimisation.backtest import RULES
from driftline.optimisation.policy import POLICY, better


metadata = MetaData()
versions = Table(
    "lab_rule_versions", metadata,
    Column("rule_id", String(4), primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("lookback", Integer, nullable=False),
    Column("threshold", Integer, nullable=False),
    Column("proposal_id", String(32)),
    Column("created_at", String(40), nullable=False),
)
proposals = Table(
    "lab_proposals", metadata,
    Column("id", String(32), primary_key=True),
    Column("rule_id", String(4), nullable=False),
    Column("baseline_version", Integer, nullable=False),
    Column("created_at", String(40), nullable=False),
    Column("eligible", Boolean, nullable=False),
    Column("report", JSON, nullable=False),
    Column("status", String(20), nullable=False),
    Column("reviewer", String(80)),
    Column("decided_at", String(40)),
    Column("decision_notes", Text),
)


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def initialise(engine):
    with engine.begin() as conn:
        if conn.dialect.name == "postgresql":
            conn.execute(text("SELECT pg_advisory_xact_lock(846311)"))
        metadata.create_all(conn)
        for rule_id, rule in RULES.items():
            conn.execute(text("""INSERT INTO lab_rule_versions
                (rule_id, version, lookback, threshold, created_at)
                VALUES (:rule_id, 1, :lookback, :threshold, :created_at)
                ON CONFLICT (rule_id, version) DO NOTHING
            """), dict(rule_id=rule_id, lookback=rule.baseline[0], threshold=rule.baseline[1],
                       created_at=timestamp()))


def history(engine, rule_id):
    with engine.connect() as conn:
        return conn.execute(select(versions).where(versions.c.rule_id == rule_id)
                            .order_by(versions.c.version.desc())).mappings().all()


def investigations(engine, rule_id=None):
    query = select(proposals).order_by(proposals.c.created_at.desc())
    if rule_id is not None:
        query = query.where(proposals.c.rule_id == rule_id)
    with engine.connect() as conn:
        return conn.execute(query).mappings().all()


def save(engine, rule_id, baseline_version, report):
    proposal_id = uuid4().hex
    with engine.begin() as conn:
        conn.execute(proposals.insert().values(
            id=proposal_id, rule_id=rule_id, baseline_version=baseline_version, report=report,
            created_at=timestamp(), eligible=report["eligible"], status="Pending",
        ))
    return proposal_id


def approval_block(report):
    if report.get("policy") != POLICY:
        return "policy_changed"
    candidate = report.get("candidate")
    held = report.get("held_out")
    if (not candidate or not held or held["candidate"]["config"] != candidate["config"]
            or held["baseline"]["config"] != report["baseline"]["config"]
            or not better(candidate, report["baseline"])
            or not better(held["candidate"], held["baseline"])):
        return "verification_failed"
    return None


def review(engine, proposal_id, *, approved, reviewer, notes):
    reviewer, notes = reviewer.strip(), notes.strip()
    if not (1 <= len(reviewer) <= 80 and 1 <= len(notes) <= 1000):
        raise ValueError("Enter a reviewer name and decision notes.")
    now = timestamp()
    with engine.begin() as conn:
        # Claim the pending decision atomically. The version's primary key and
        # conflict check also prevent two reviewers from promoting sibling proposals.
        claim = (proposals.update().where(proposals.c.id == proposal_id, proposals.c.status == "Pending")
                 .values(status="Approved" if approved else "Rejected", reviewer=reviewer,
                         decided_at=now, decision_notes=notes).returning(*proposals.c))
        proposal = conn.execute(claim).mappings().one_or_none()
        if proposal is None:
            raise ValueError("This investigation already has a recorded decision.")
        if not approved:
            return
        report = proposal["report"]
        block = approval_block(report)
        if block == "policy_changed":
            raise ValueError("The approval policy changed. Run a fresh investigation to apply the current guardrails.")
        if block or not proposal["eligible"]:
            raise ValueError("Approval requires a candidate that passes validation and held-out verification.")
        active = conn.execute(select(versions).where(versions.c.rule_id == proposal["rule_id"])
                              .order_by(versions.c.version.desc()).limit(1)).mappings().one()
        if (active["version"] != proposal["baseline_version"]
                or [active["lookback"], active["threshold"]] != report["baseline"]["config"]):
            raise ValueError("The baseline changed. Run a fresh investigation against the current version.")
        lookback, threshold = RULES[proposal["rule_id"]].validate(*report["candidate"]["config"])
        inserted = conn.execute(text("""INSERT INTO lab_rule_versions
            (rule_id, version, lookback, threshold, proposal_id, created_at)
            VALUES (:rule_id, :version, :lookback, :threshold, :proposal_id, :created_at)
            ON CONFLICT (rule_id, version) DO NOTHING
        """), dict(rule_id=proposal["rule_id"], version=proposal["baseline_version"] + 1,
                   lookback=lookback, threshold=threshold, proposal_id=proposal_id, created_at=now))
        if inserted.rowcount != 1:
            raise ValueError("The baseline changed. Run a fresh investigation against the current version.")
