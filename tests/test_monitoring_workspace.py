"""End-to-end regression coverage for transaction imports and audit history."""

from io import BytesIO
import json
from os import getenv
from time import sleep
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import create_engine, text

from driftline.web.server import api


@pytest.fixture
def client(tmp_path):
    url = getenv("DRIFTLINE_TEST_MONITOR_URL") or f"sqlite:///{tmp_path / 'monitor.sqlite3'}"
    engine = create_engine(url)
    schema = None
    if engine.dialect.name == "postgresql":
        schema = "test_monitor_" + uuid4().hex
        with engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA {schema}"))
        engine.dispose()
        test_engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    else:
        test_engine = engine
    try:
        with TestClient(api(test_engine)) as browser:
            yield browser
    finally:
        test_engine.dispose()
        if schema:
            with engine.begin() as conn:
                conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        engine.dispose()


def upload(client, file, filename="test.csv"):
    functions = {"file": (filename, file)}
    detected = client.post("/api/import/inspect", files=functions)
    assert detected.is_success, detected.text
    options = {"options": json.dumps(detected.json())}
    preview = client.post("/api/import/validate", files=functions, data=options)
    assert preview.is_success, preview.text
    options["fingerprint"] = preview.json()["fingerprint"]
    return preview.json(), client.post("/api/import/commit", files=functions, data=options)


def test_import_scans_export_and_keeps_alert_review_history(client):
    ledger = [b"Payment Reference,Processed At,From Account,To Account,Booked Amount,CCY,Segment"]
    for i in range(14):
        ledger.append(f"BURST-{i},2026-10-01T10:{i:02d}:00+08:00,merchant-A,customer-{i},90.00,SGD,Merchant".encode())
    payload = b"\n".join(ledger)
    preview, imported = upload(client, payload)
    assert preview["valid"] == 14 and not preview["issues"]
    assert imported.is_success, imported.text
    dataset = imported.json()["dataset"]["id"]
    original_run = imported.json()["run"]["id"]
    assert imported.json()["run"]["counts"]["R001"] == 1
    assert upload(client, payload)[1].json()["duplicate"]
    overview = client.get(f"/api/overview/{dataset}", params={"rule": "R001", "severity": "High"}).json()
    assert overview["transactions"] == 14 and overview["by_segment"] == {"Merchant": 1}
    row = client.get(f"/api/alerts/{dataset}").json()["rows"][0]
    path = f"/api/alert/{row['id']}"
    proof = client.get(path).json()
    assert proof["trigger"]["reference"] == "BURST-10"
    assert len(proof["records"]) == 11
    decision = {"status": "Explained", "reviewer": "Analyst", "notes": "Payment cluster reviewed."}
    assert client.post(f"{path}/decision", json=decision).json()["status"] == "Explained"
    rerun = client.post(f"/api/scan/{dataset}", json={"rules": ["R001"],
                                                   "settings": {"R001": {"minimum_amount": 100}}}).json()
    assert rerun["counts"]["R001"] == 0
    old = client.get(f"/api/alerts/{dataset}", params={"run": original_run, "status": "Explained"}).json()
    assert old["total"] == 1
    assert client.post(f"{path}/decision", json=decision).status_code == 400


def test_invalid_import_blocks_commit_and_statement_accepts_signed_amounts(client):
    invalid = b"transaction_id,timestamp,from_account,to_account,amount\nx,no-date,900,901,34\n"
    preview, result = upload(client, invalid)
    assert preview["errors"][0]["line"] == 2
    assert result.status_code == 400
    assert not client.get("/api/data").json()["datasets"]
    statement = b"account,timestamp,amount,ccy,status\n0090,2026-01-01T10:00,-25.32,SGD,posted\n0090,2026-01-01T10:05,50,SGD,pending\n"
    preview, result = upload(client, statement)
    assert result.is_success, result.text
    assert preview["skipped"] == 1
    assert preview["sample"][0]["sender"] == "0090"
    assert preview["sample"][0]["cents"] == 2532


def test_excel_sheet_mapping_uses_that_sheets_headers(client):
    workbook = Workbook()
    workbook.active.append(["placeholder"])
    workbook.active.append(["one"])
    sheet = workbook.create_sheet("Payments")
    sheet.append(["from_account", "to_account", "amount", "timestamp"])
    sheet.append(["100", "101", "123.50", "2026-02-01T12:10:00Z"])
    output = BytesIO()
    workbook.save(output)
    data = {"file": ("test.xlsx", output.getvalue())}
    result = client.post("/api/import/inspect?sheet=Payments", files=data).json()
    assert result["sheets"] == ["Sheet", "Payments"]
    assert result["mapping"]["occurred_at"] == "timestamp"


def test_demo_investigation_replay_and_review(client):
    dataset = client.post("/api/demo").json()["dataset"]["id"]
    overview = client.get(f"/api/overview/{dataset}").json()
    assert overview["transactions"] == 10_000 and overview["accounts"] == 1_000
    assert all(overview["by_rule"].get(rule, 0) > 0 for rule in ("R001", "R002", "R003"))
    result = client.post("/api/investigate", json={"rule": "R001", "dataset": dataset,
                                                  "objective": "Reduce false positives"}).json()
    for _ in range(100):
        job = client.get(f"/api/jobs/{result['job']}").json()
        if job["state"] != "running":
            break
        sleep(0.1)
    assert job["state"] == "done", job
    assert "held_out_verification" in job["trace"]
    path = f"/api/audit/{job['id']}"
    proposal = client.get(path).json()
    assert proposal["eligible"]
    assert proposal["report"]["replay"]["transactions"] == 10_000
    assert proposal["report"]["replay"]["candidate"]["alerts"] >= 0
    decision = {"approved": True, "reviewer": "Analyst", "notes": "Verification passed."}
    assert client.post(f"{path}/decision", json=decision).json()["status"] == "Approved"
    assert client.get(f"{path}/export").json()["reviewer"] == "Analyst"
    scan = client.post(f"/api/scan/{dataset}", json={}).json()
    assert scan["versions"]["R001"]["version"] == 2


def test_overview_attention_matches_oldest_first_queue_for_latest_scan(client):
    imported = client.post("/api/demo").json()
    dataset = imported["dataset"]["id"]
    original_run = imported["run"]["id"]
    overview_path, queue = f"/api/overview/{dataset}", f"/api/alerts/{dataset}"
    filters = {"severity": "High", "status": "Open", "sort": "oldest"}
    alerts = client.get(queue, params=filters).json()
    assert alerts["total"] > len(alerts["rows"]) > 1
    times = [row["at"] for row in alerts["rows"]]
    assert times == sorted(times)
    overview = client.get(overview_path, params={"severity": "Medium"}).json()
    assert overview["needs_attention"] == {"count": alerts["total"], "oldest_at": times[0]}

    first = alerts["rows"][0]["id"]
    decision = {"status": "Explained", "reviewer": "Analyst", "notes": "Reviewed alert."}
    assert client.post(f"/api/alert/{first}/decision", json=decision).is_success
    remaining = client.get(queue, params=filters).json()
    assert remaining["total"] == alerts["total"] - 1
    assert client.get(overview_path).json()["needs_attention"] == {
        "count": remaining["total"], "oldest_at": remaining["rows"][0]["at"],
    }

    new_scan = client.post(f"/api/scan/{dataset}", json={"rules": ["R003"]})
    assert new_scan.is_success
    assert client.get(queue, params=filters).json()["total"] == 0
    assert client.get(queue, params={**filters, "run": original_run}).json()["total"] == remaining["total"]
    assert client.get(overview_path, params={"run": original_run}).json()["needs_attention"] == {
        "count": 0, "oldest_at": None,
    }
