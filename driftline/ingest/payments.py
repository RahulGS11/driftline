"""Validate the prototype's normalized CSV and account catalog."""

import csv
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from itertools import groupby
import json
import re


HEADERS = ("payment_id", "sender_account_id", "receiver_account_id", "amount", "currency", "occurred_at")


@dataclass(frozen=True)
class Payment:
    payment_id: str
    sender_account_id: int
    receiver_account_id: int
    amount: Decimal
    currency: str
    occurred_at: datetime


def timestamp(value):
    dt = datetime.fromisoformat(value)
    if dt.utcoffset() is None:
        raise ValueError("Use an ISO 8601 timestamp with a timezone, such as 2026-11-06T09:00:00+08:00.")
    return dt.astimezone(timezone.utc)


def account_id(value):
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,18}", value):
        raise ValueError("Account IDs must be positive integers.")
    number = int(value)
    if number > 9223372036854775807:
        raise ValueError("Account ID exceeds the database range.")
    return number


def payment(row):
    key, sender, receiver, amount, currency, at = (row[name].strip() for name in HEADERS)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}", key):
        raise ValueError("Use a stable payment ID of 1–128 letters, digits or ._:/-.")
    sender_id, receiver_id = account_id(sender), account_id(receiver)
    if sender_id == receiver_id:
        raise ValueError("Sender and receiver must be different accounts.")
    if not re.fullmatch(r"[0-9]{1,16}(?:\.[0-9]{1,2})?", amount) or Decimal(amount) <= 0:
        raise ValueError("Use a positive amount with up to 16 digits and two decimal places.")
    if currency != "SGD":
        raise ValueError("This feed supports completed SGD transfers.")
    return Payment(key, sender_id, receiver_id, Decimal(amount), currency, timestamp(at))


def read_payments(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return read_payment_csv(handle)


def read_payment_csv(handle):
    previous = None
    rows = {}
    reader = csv.DictReader(handle, strict=True)
    if reader.fieldnames != list(HEADERS):
        raise ValueError("CSV header must be " + ",".join(HEADERS))
    for row in reader:
        try:
            if None in row or any(raw is None for raw in row.values()):
                raise ValueError("Unexpected number of fields.")
            item = payment(row)
            if previous and item.occurred_at < previous:
                raise ValueError("Order the replay by occurred_at.")
            if item.payment_id in rows and rows[item.payment_id] != item:
                raise ValueError(f"Conflicting data for payment ID {item.payment_id}.")
            rows[item.payment_id] = item
            previous = item.occurred_at
        except (ValueError, OverflowError) as exc:
            raise ValueError(f"CSV line {reader.line_num}. {exc}") from exc
    if not rows:
        raise ValueError("The CSV has no payments.")
    return list(rows.values())


def payment_groups(rows):
    for at, group in groupby(rows, key=lambda item: item.occurred_at):
        yield at, list(group)


def read_catalog(path):
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    coverage = timestamp(raw["coverage_start"])
    accounts = {}
    for entry in raw["accounts"]:
        key = account_id(entry["account_id"])
        name = entry["display_name"].strip()
        if key in accounts or not name:
            raise ValueError("Each account requires a unique ID and a display name.")
        customer = entry.get("customer")
        if customer is not None:
            customer = {key: customer[key].strip() for key in ("name", "business_category", "description", "onboarded_at")}
            if not customer["name"] or not customer["business_category"]:
                raise ValueError("Each monitored customer requires a name and category.")
            customer["onboarded_at"] = timestamp(customer["onboarded_at"])
        accounts[key] = {"account_id": key, "display_name": name, "customer": customer}
    if not any(row["customer"] for row in accounts.values()):
        raise ValueError("The catalog requires at least one monitored account.")
    return coverage, accounts
