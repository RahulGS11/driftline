"""Persistent transaction datasets, SQL scans, and analyst alert decisions."""

from collections import Counter
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import (
    BigInteger, Column, ForeignKey, Index, Integer, JSON, MetaData, String,
    Table, Text, func, or_, select, text,
)

from driftline.optimisation import store
from driftline.optimisation.backtest import RULES


schema = MetaData()
datasets = Table(
    "monitor_datasets", schema,
    Column("id", String(32), primary_key=True), Column("name", String(160), nullable=False),
    Column("digest", String(64), nullable=False, unique=True), Column("source", String(24), nullable=False),
    Column("created_at", String(40), nullable=False), Column("rows", Integer, nullable=False),
    Column("skipped", Integer, nullable=False), Column("first_at", BigInteger, nullable=False),
    Column("last_at", BigInteger, nullable=False),
)
transactions = Table(
    "monitor_transactions", schema,
    Column("dataset_id", ForeignKey(datasets.c.id), primary_key=True),
    Column("reference", String(120), primary_key=True), Column("at", BigInteger, nullable=False),
    Column("sender", String(120)), Column("receiver", String(120)),
    Column("currency", String(3), nullable=False), Column("cents", BigInteger, nullable=False),
    Column("subject", String(120), nullable=False), Column("segment", String(120), nullable=False),
)
Index("monitor_transactions_time", transactions.c.dataset_id, transactions.c.at)
entries = Table(
    "monitor_entries", schema,
    Column("dataset_id", ForeignKey(datasets.c.id), primary_key=True),
    Column("reference", String(120), primary_key=True), Column("direction", String(3), primary_key=True),
    Column("account", String(120), nullable=False), Column("at", BigInteger, nullable=False),
    Column("currency", String(3), nullable=False), Column("cents", BigInteger, nullable=False),
)
Index("monitor_entries_account_time", entries.c.dataset_id, entries.c.account, entries.c.currency, entries.c.at)
runs = Table(
    "monitor_runs", schema,
    Column("id", String(32), primary_key=True), Column("dataset_id", ForeignKey(datasets.c.id), nullable=False),
    Column("created_at", String(40), nullable=False), Column("settings", JSON, nullable=False),
    Column("versions", JSON, nullable=False), Column("counts", JSON, nullable=False),
)
Index("monitor_runs_dataset_time", runs.c.dataset_id, runs.c.created_at)
alerts = Table(
    "monitor_alerts", schema,
    Column("id", String(32), primary_key=True), Column("run_id", ForeignKey(runs.c.id), nullable=False),
    Column("rule", String(4), nullable=False), Column("severity", String(8), nullable=False),
    Column("account", String(120), nullable=False), Column("segment", String(120), nullable=False),
    Column("currency", String(3), nullable=False), Column("at", BigInteger, nullable=False),
    Column("reference", String(120), nullable=False), Column("evidence", JSON, nullable=False),
)
Index("monitor_alerts_run_time", alerts.c.run_id, alerts.c.at)
reviews = Table(
    "monitor_reviews", schema,
    Column("alert_id", ForeignKey(alerts.c.id), primary_key=True), Column("status", String(20), nullable=False),
    Column("reviewer", String(80), nullable=False), Column("notes", Text, nullable=False),
    Column("decided_at", String(40), nullable=False),
)
DISPOSITIONS = ("Explained", "Escalate", "Needs information")
DEFAULTS = {
    "R001": {"minimum_amount": 0, "severity": "High"},
    "R002": {"minimum_incoming": 1000, "minimum_payouts": 2, "severity": "High"},
    "R003": {"minimum_history": 5, "severity": "Medium"},
}
STARTER = {
    "R001": ("Velocity", "The rolling transaction count is strictly greater than the threshold."),
    "R002": ("Funds flow", "The sum of later outgoing payments reaches the configured share of a receipt."),
    "R003": ("Behaviour", "An outgoing amount reaches the configured multiple of the previous outgoing mean."),
}

# Numeric RANGE windows work on PostgreSQL and SQLite. Open endpoints use one millisecond.
R001 = """
    WITH features AS (
        SELECT *, COUNT(*) OVER (
            PARTITION BY account, currency ORDER BY at RANGE BETWEEN :span PRECEDING AND CURRENT ROW
        ) AS observed
        FROM monitor_entries WHERE dataset_id = :dataset AND cents >= :minimum
    )
    SELECT account, currency, at, reference, observed, 0 AS related_total
    FROM features WHERE observed > :threshold
"""
R002 = """
    WITH features AS (
        SELECT *,
            SUM(CASE WHEN direction = 'out' THEN cents ELSE 0 END) OVER future AS related_total,
            SUM(CASE WHEN direction = 'out' THEN 1 ELSE 0 END) OVER future AS observed
        FROM monitor_entries WHERE dataset_id = :dataset
        WINDOW future AS (
            PARTITION BY account, currency ORDER BY at RANGE BETWEEN 1 FOLLOWING AND :span FOLLOWING
        )
    )
    SELECT account, currency, at, reference, observed, related_total, cents
    FROM features WHERE direction = 'in' AND cents >= :minimum AND observed >= :payouts
        AND related_total * 100 >= cents * :threshold
"""
R003 = """
    WITH features AS (
        SELECT *, COUNT(*) OVER previous AS observed, SUM(cents) OVER previous AS related_total
        FROM monitor_entries WHERE dataset_id = :dataset AND direction = 'out'
        WINDOW previous AS (
            PARTITION BY account, currency ORDER BY at RANGE BETWEEN :span PRECEDING AND 1 PRECEDING
        )
    )
    SELECT account, currency, at, reference, observed, related_total, cents
    FROM features WHERE observed >= :history AND cents * observed * 100 >= related_total * :threshold
"""
QUERIES = {"R001": R001, "R002": R002, "R003": R003}


def initialise(engine):
    store.initialise(engine)
    with engine.begin() as conn:
        if conn.dialect.name == "postgresql":
            conn.execute(text("SELECT pg_advisory_xact_lock(846312)"))
        schema.create_all(conn)


def config_settings(supplied=None):
    supplied = supplied or {}
    if not isinstance(supplied, dict) or not supplied.keys() <= DEFAULTS.keys():
        raise ValueError("Unknown monitoring rule settings.")
    output = {}
    for rule, defaults in DEFAULTS.items():
        extra = supplied.get(rule, {})
        if not isinstance(extra, dict) or not extra.keys() <= defaults.keys():
            raise ValueError(f"Unknown settings for {rule}.")
        current = {**defaults, **extra}
        for key, value in current.items():
            if key == "severity":
                if value not in ("High", "Medium", "Low"):
                    raise ValueError(f"Choose a severity for {rule}.")
                continue
            maximum = 200 if key in ("minimum_payouts", "minimum_history") else 1_000_000
            minimum = 2 if key == "minimum_payouts" else 1 if key == "minimum_history" else 0
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError(f"{rule} {key.replace('_', ' ')} must be between {minimum} and {maximum}.")
        output[rule] = current
    return output


def get_dataset(conn, dataset):
    result = conn.execute(select(datasets).where(datasets.c.id == dataset)).mappings().one_or_none()
    if result is None:
        raise ValueError("Choose a dataset that has been imported.")
    return dict(result)


def current_versions(conn):
    rows = conn.execute(select(store.versions).order_by(store.versions.c.version.desc())).mappings()
    versions = {}
    for row in rows:
        versions.setdefault(row["rule_id"], {"version": row["version"], "lookback": row["lookback"],
                                             "threshold": row["threshold"]})
    return versions


def account_segments(conn, dataset):
    result = {}
    order = select(transactions.c.subject, transactions.c.segment).where(
        transactions.c.dataset_id == dataset, transactions.c.segment != "Unclassified",
    ).order_by(transactions.c.at, transactions.c.reference)
    for account, segment in conn.execute(order):
        result[account] = segment
    return result


def detect(conn, dataset, rule, config, settings, segments):
    lookback, threshold = RULES[rule].validate(config["lookback"], config["threshold"])
    span = lookback * (86_400_000 if rule == "R003" else 60_000)
    minimum = settings.get("minimum_amount", settings.get("minimum_incoming", 0)) * 100
    rows = conn.execute(text(QUERIES[rule]), {
        "dataset": dataset, "span": span - 1 if rule == "R001" else span,
        "minimum": minimum, "threshold": threshold, "payouts": settings.get("minimum_payouts"),
        "history": settings.get("minimum_history"),
    }).mappings()
    # One alert per rule, currency and thirty-minute account window. Keep the
    # first trigger and its evidence so the result is stable across reruns.
    selected = {}
    for row in rows:
        group = (row["account"], row["currency"], row["at"] // 1_800_000)
        previous = selected.get(group)
        if previous and (previous["at"], previous["reference"]) <= (row["at"], row["reference"]):
            continue
        at = row["at"]
        lower, upper = (at + 1, at + span) if rule == "R002" else (
            at - span + (rule == "R001"), at if rule == "R001" else at - 1)
        evidence = dict(observed=int(row["observed"]), lower=lower, upper=upper,
                        latest_observation=upper if rule == "R002" else at,
                        related_total=int(row["related_total"]), minimum=minimum,
                        lookback=lookback, threshold=threshold, version=config["version"])
        if rule != "R001":
            evidence["anchor_amount"] = int(row["cents"])
        selected[group] = dict(rule=rule, severity=settings["severity"], account=row["account"],
                               segment=segments.get(row["account"], "Unclassified"),
                               currency=row["currency"], at=at, reference=row["reference"], evidence=evidence)
    return list(selected.values())


def scan(conn, dataset, settings=None, enabled=None):
    get_dataset(conn, dataset)
    settings = config_settings(settings)
    if enabled is None:
        enabled = list(RULES)
    if not enabled or not set(enabled) <= RULES.keys() or len(enabled) != len(set(enabled)):
        raise ValueError("Choose at least one known rule.")
    versions = {key: value for key, value in current_versions(conn).items() if key in enabled}
    segments = account_segments(conn, dataset)
    run_id = uuid4().hex
    hits = {key: detect(conn, dataset, key, version, settings[key], segments)
            for key, version in versions.items()}
    snapshot = dict(id=run_id, dataset_id=dataset, created_at=store.timestamp(),
                    versions=versions, settings=settings, counts={key: len(rows) for key, rows in hits.items()})
    conn.execute(runs.insert().values(**snapshot))
    output = [dict(row, id=uuid4().hex, run_id=run_id) for rule_hits in hits.values() for row in rule_hits]
    if output:
        conn.execute(alerts.insert(), output)
    return snapshot


def import_dataset(engine, name, records, summary, source="Upload"):
    if summary["issues"] or not records:
        raise ValueError("Resolve file validation errors and include at least one posted transaction before importing.")
    dataset_id = uuid4().hex
    data = dict(id=dataset_id, name=name[:160], digest=summary["fingerprint"], source=source,
                created_at=store.timestamp(), rows=len(records), skipped=summary["skipped"],
                first_at=min(row["at"] for row in records), last_at=max(row["at"] for row in records))
    with engine.begin() as conn:
        insert = conn.execute(text("""INSERT INTO monitor_datasets
            (id, name, digest, source, created_at, rows, skipped, first_at, last_at)
            VALUES (:id, :name, :digest, :source, :created_at, :rows, :skipped, :first_at, :last_at)
            ON CONFLICT (digest) DO NOTHING
        """), data)
        if insert.rowcount != 1:
            existing = conn.execute(select(datasets).where(datasets.c.digest == data["digest"])).mappings().one()
            return dict(dataset=dict(existing), duplicate=True)
        conn.execute(transactions.insert(), [dict(row, dataset_id=dataset_id) for row in records])
        legs = [dict(dataset_id=dataset_id, account=account, direction=direction,
                     **{key: row[key] for key in ("reference", "at", "currency", "cents")})
                for row in records if row["sender"] != row["receiver"]
                for direction, account in (("out", row["sender"]), ("in", row["receiver"])) if account]
        if legs:
            conn.execute(entries.insert(), legs)
        snapshot = scan(conn, dataset_id)
        return dict(dataset=data, run=snapshot, duplicate=False)


def dataset_list(engine):
    with engine.connect() as conn:
        return [dict(row) for row in conn.execute(select(datasets).order_by(datasets.c.created_at.desc())).mappings()]


def run_list(conn, dataset):
    return [dict(row) for row in conn.execute(select(runs).where(runs.c.dataset_id == dataset)
                                            .order_by(runs.c.created_at.desc())).mappings()]


def get_run(conn, dataset, run):
    query = select(runs).where(runs.c.dataset_id == dataset)
    if run:
        query = query.where(runs.c.id == run)
    return conn.execute(query.order_by(runs.c.created_at.desc()).limit(1)).mappings().one_or_none()


def alert_query(run, rule=None, severity=None, status=None, start=None, end=None, search=None):
    query = select(*alerts.c, reviews.c.status, reviews.c.reviewer, reviews.c.notes, reviews.c.decided_at)
    query = query.select_from(alerts.outerjoin(reviews)).where(alerts.c.run_id == run)
    for column, value in ((alerts.c.rule, rule), (alerts.c.severity, severity)):
        if value:
            query = query.where(column == value)
    if status:
        query = query.where(reviews.c.status.is_(None) if status == "Open" else reviews.c.status == status)
    if start is not None:
        query = query.where(alerts.c.at >= start)
    if end is not None:
        query = query.where(alerts.c.at < end)
    if search:
        query = query.where(or_(alerts.c.account.icontains(search, autoescape=True),
                               alerts.c.reference.icontains(search, autoescape=True)))
    return query


def alert_detail(engine, alert_id):
    with engine.connect() as conn:
        row = conn.execute(select(alerts, runs.c.dataset_id, reviews.c.status, reviews.c.reviewer,
                                  reviews.c.notes, reviews.c.decided_at).select_from(
            alerts.join(runs).outerjoin(reviews, alerts.c.id == reviews.c.alert_id)
        ).where(alerts.c.id == alert_id)).mappings().one_or_none()
        if row is None:
            raise ValueError("Alert was not found.")
        alert = dict(row)
        evidence = alert["evidence"]
        ledger = select(entries).where(
            entries.c.dataset_id == row["dataset_id"], entries.c.account == row["account"],
            entries.c.currency == row["currency"], entries.c.at.between(evidence["lower"], evidence["upper"]),
        )
        if row["rule"] == "R001":
            ledger = ledger.where(entries.c.cents >= evidence["minimum"])
        else:
            ledger = ledger.where(entries.c.direction == "out")
        alert["records"] = [dict(tx) for tx in conn.execute(
            ledger.order_by(entries.c.at.desc(), entries.c.reference).limit(100)).mappings()]
        alert["trigger"] = dict(conn.execute(select(transactions).where(
            transactions.c.dataset_id == row["dataset_id"],
            transactions.c.reference == row["reference"])).mappings().one())
        return alert


def review_alert(engine, alert_id, status, reviewer, notes):
    reviewer, notes = reviewer.strip(), notes.strip()
    if status not in DISPOSITIONS or not 1 <= len(reviewer) <= 80 or not 1 <= len(notes) <= 1000:
        raise ValueError("Choose a disposition and enter a reviewer name and notes.")
    with engine.begin() as conn:
        if conn.execute(select(alerts.c.id).where(alerts.c.id == alert_id)).scalar_one_or_none() is None:
            raise ValueError("Alert was not found.")
        saved = conn.execute(text("""INSERT INTO monitor_reviews (alert_id, status, reviewer, notes, decided_at)
            VALUES (:id, :status, :reviewer, :notes, :stamp) ON CONFLICT (alert_id) DO NOTHING
        """), dict(id=alert_id, status=status, reviewer=reviewer, notes=notes, stamp=store.timestamp()))
        if saved.rowcount != 1:
            raise ValueError("A disposition is already recorded for this alert.")


def imported_context(engine, dataset, rule, baseline, candidate=None):
    with engine.connect() as conn:
        data = get_dataset(conn, dataset)
        segments = account_segments(conn, dataset)
        latest = get_run(conn, dataset, None)
        settings = (latest["settings"] if latest else DEFAULTS)[rule]
        labels = Counter()
        if latest:
            for result in conn.execute(alert_query(latest["id"], rule)).mappings():
                labels[result["status"] or "Open"] += 1

        def recheck(values):
            config = dict(lookback=values[0], threshold=values[1], version=0)
            hits = detect(conn, dataset, rule, config, settings, segments)
            return dict(alerts=len(hits), segments=dict(Counter(hit["segment"] for hit in hits)))

        result = dict(dataset_id=dataset, dataset_name=data["name"], transactions=data["rows"],
                      dispositions=dict(labels), baseline=recheck(baseline), settings=settings)
        if candidate is not None:
            result["candidate"] = recheck(candidate)
        return result


def day(at):
    return datetime.fromtimestamp(at / 1000, timezone.utc).date().isoformat()


def overview(engine, dataset, rule=None, severity=None, start=None, end=None, run_id=None):
    if start is not None and end is not None and start >= end:
        raise ValueError("The before date must be later than the start date.")
    with engine.connect() as conn:
        history = run_list(conn, dataset)
        latest = get_run(conn, dataset, run_id)
        current = latest if not run_id else get_run(conn, dataset, None)
        attention = {"count": 0, "oldest_at": None}
        if current:
            high_open = alert_query(current["id"], severity="High", status="Open").subquery()
            count, oldest_at = conn.execute(select(func.count(), func.min(high_open.c.at))).one()
            attention = {"count": count, "oldest_at": oldest_at}
        result = dict(dataset=get_dataset(conn, dataset), runs=history, active_run=dict(latest) if latest else None)
        filters = [transactions.c.dataset_id == dataset]
        if start is not None:
            filters.append(transactions.c.at >= start)
        if end is not None:
            filters.append(transactions.c.at < end)
        tx = conn.execute(select(transactions.c.at, transactions.c.sender, transactions.c.receiver)
                          .where(*filters)).all()
        hits = list(conn.execute(alert_query(latest["id"], rule, severity, start=start, end=end)).mappings()) if latest else []
    timeline = Counter(day(row.at) for row in tx)
    alert_days = Counter(day(row["at"]) for row in hits)
    days = sorted(timeline.keys() | alert_days.keys())
    return dict(**result, needs_attention=attention, transactions=len(tx), alerts=len(hits),
                open_alerts=sum(row["status"] is None for row in hits),
                accounts=len({key for row in tx for key in (row.sender, row.receiver) if key}),
                daily=[dict(date=key, transactions=timeline[key], alerts=alert_days[key]) for key in days],
                by_rule=dict(Counter(row["rule"] for row in hits)),
                by_segment=dict(Counter(row["segment"] for row in hits)),
                recent=[dict(row) for row in sorted(hits, key=lambda row: -row["at"])[:6]])
