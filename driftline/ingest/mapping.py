"""Read tabular payment exports and normalize an explicitly approved mapping."""

import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO, StringIO
import json
from pathlib import Path
import re
from zipfile import ZipFile

from driftline.ingest.payments import account_id, payment


DIRECT = ("payment_id", "sender_account_id", "receiver_account_id", "amount", "occurred_at")
DIRECTIONAL = ("payment_id", "account", "counterparty", "direction", "amount", "occurred_at")
OPTIONAL = ("currency", "status")
LABELS = {
    "payment_id": "Payment reference", "sender_account_id": "Sending account",
    "receiver_account_id": "Receiving account", "amount": "Amount", "occurred_at": "Payment time",
    "currency": "Currency", "status": "Posting status", "account": "Statement account",
    "counterparty": "Counterparty account", "direction": "Debit or credit",
}
ALIASES = {
    "payment_id": ("payment_id", "transaction_id", "transaction_ref", "reference", "event_id", "payment_reference"),
    "sender_account_id": ("sender_account_id", "payer_account", "debtor_account", "from_account", "source_account"),
    "receiver_account_id": ("receiver_account_id", "payee_account", "creditor_account", "to_account", "destination_account"),
    "amount": ("amount", "payment_amount", "transaction_amount", "gross_amount", "value"),
    "occurred_at": ("occurred_at", "timestamp", "transaction_datetime", "booking_datetime", "posted_at", "transaction_time"),
    "currency": ("currency", "ccy", "currency_code"),
    "status": ("status", "posting_status", "transaction_status", "payment_status"),
    "account": ("account", "account_id", "statement_account", "account_number"),
    "counterparty": ("counterparty", "counterparty_account", "counterparty_id", "counterparty_account_number"),
    "direction": ("direction", "debit_credit", "credit_debit_indicator", "dr_cr"),
}
COMPLETED = {"completed", "posted", "booked", "settled", "succeeded", "success"}
SKIPPED = {"pending", "declined", "failed", "reversed", "cancelled", "canceled", "voided"}
TIMEZONES = {"Singapore time (UTC+08:00)": timezone(timedelta(hours=8)), "UTC": timezone.utc}
DATE_FORMATS = {"Day/month/year": "%d/%m/%Y", "Month/day/year": "%m/%d/%Y"}
MAX_ROWS = 20000


def key(value):
    return re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")


def fields(layout):
    return (DIRECT if layout == "transfers" else DIRECTIONAL) + OPTIONAL


def headers_from(values):
    if any(not isinstance(name, str) or not name.strip() for name in values):
        raise ValueError("Every column must have a non-empty text heading.")
    headers = tuple(name.strip() for name in values)
    if len(headers) != len(set(headers)) or len(headers) > 120:
        raise ValueError("Use unique column headings and no more than 120 columns.")
    return headers


def scalar_text(value):
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat()
    if type(value) is bool or isinstance(value, (list, dict)):
        raise ValueError("Mapped cells must contain a scalar payment value.")
    return str(value).strip()


def table_rows(header, iterator):
    data = []
    for line, row in enumerate(iterator, 2):
        if all(item is None or item == "" for item in row):
            continue
        if len(row) != len(header):
            raise ValueError(f"Source row {line} has {len(row)} cells for {len(header)} columns.")
        if len(data) >= MAX_ROWS:
            raise ValueError(f"Use at most {MAX_ROWS:,} rows per import.")
        data.append((line, dict(zip(header, row))))
    return data


def workbook(payload):
    from openpyxl import load_workbook

    with ZipFile(BytesIO(payload)) as contents:
        if sum(entry.file_size for entry in contents.infolist()) > 32_000_000:
            raise ValueError("Use an Excel workbook with at most 32 MB of expanded worksheet data.")
    return load_workbook(BytesIO(payload), read_only=True, data_only=True, keep_links=False)


def sheet_names(payload):
    excel = workbook(payload)
    try:
        return excel.sheetnames
    finally:
        excel.close()


def unique_json_keys(pairs):
    record = {}
    for name, value in pairs:
        if name in record:
            raise ValueError(f"JSON contains a repeated key {name!r}.")
        record[name] = value
    return record


def read_export(filename, payload, sheet=None):
    extension = Path(filename).suffix.lower()
    if extension == ".xlsx":
        from openpyxl.styles.numbers import is_datetime

        excel = workbook(payload)
        try:
            worksheet = excel[sheet or excel.sheetnames[0]]
            if worksheet.max_column and worksheet.max_column > 120:
                raise ValueError("Use an Excel sheet with at most 120 columns.")
            rows = (
                tuple(cell.value.date().isoformat() if isinstance(cell.value, datetime)
                      and is_datetime(cell.number_format) == "date" else cell.value for cell in row)
                for row in worksheet.iter_rows(max_col=worksheet.max_column)
            )
            headers = headers_from(next(rows, ()))
            data = table_rows(headers, rows)
        finally:
            excel.close()
    elif extension == ".json":
        records = json.loads(payload.decode("utf-8-sig"), parse_float=Decimal, object_pairs_hook=unique_json_keys)
        if not isinstance(records, list) or any(not isinstance(row, dict) for row in records):
            raise ValueError("JSON imports require an array of transaction objects.")
        if len(records) > MAX_ROWS:
            raise ValueError(f"Use at most {MAX_ROWS:,} rows per import.")
        headers = headers_from(tuple(dict.fromkeys(name for row in records for name in row)))
        data = [(line, {name.strip(): val for name, val in record.items()}) for line, record in enumerate(records, 1)]
    elif extension in (".csv", ".tsv"):
        decoded = payload.decode("utf-8-sig")
        if extension == ".tsv":
            delimiter = "\t"
        else:
            try:
                delimiter = csv.Sniffer().sniff(decoded[:8192], delimiters=",;\t").delimiter
            except csv.Error:
                delimiter = ","
        rows = csv.reader(StringIO(decoded, newline=""), delimiter=delimiter, strict=True)
        headers = headers_from(next(rows, ()))
        data = table_rows(headers, rows)
    else:
        raise ValueError("Choose a CSV, TSV, XLSX or JSON file.")
    if not headers or not data:
        raise ValueError("The selected export has no payment rows.")
    return headers, data


def suggest_aliases(headers, layout):
    mapping = {}
    for field in fields(layout):
        matches = [heading for heading in headers if key(heading) in ALIASES[field]]
        if len(matches) == 1:
            mapping[field] = matches[0]
    return mapping


def clean_suggestions(suggestions, headers, layout):
    if not isinstance(suggestions, dict):
        raise ValueError("The model did not return a column map.")
    candidates = {field: name for field, name in suggestions.items()
                  if field in fields(layout) and isinstance(name, str) and name in headers}
    return {field: name for field, name in candidates.items() if list(candidates.values()).count(name) == 1}


def resolve_account(raw, aliases, registered):
    if isinstance(raw, (int, float)) and abs(raw) > 999999999999999:
        raise ValueError("Export long account references as text to preserve every digit.")
    value = scalar_text(raw)
    number = aliases[value] if value in aliases else account_id(value)
    if number not in registered:
        raise ValueError(f"Account {value!r} is outside the registered account catalog.")
    return str(number)


def normalized_time(raw, date_format, zone):
    value = scalar_text(raw)
    if date_format == "ISO 8601":
        if "T" not in value and " " not in value.strip():
            raise ValueError("A date alone cannot establish an hourly alert window. Include the time.")
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None and "T" not in value and ":" not in value:
            raise ValueError("Payment timestamps need an hour and minute.")
    else:
        pattern = DATE_FORMATS[date_format]
        try:
            parsed = datetime.strptime(value, pattern + " %H:%M:%S")
        except ValueError:
            parsed = datetime.strptime(value, pattern + " %H:%M")
    if parsed.utcoffset() is None:
        if zone not in TIMEZONES:
            raise ValueError("This timestamp needs a timezone or an explicit source timezone selection.")
        parsed = parsed.replace(tzinfo=TIMEZONES[zone])
    return parsed.isoformat()


def normalize(rows, mapping, layout, *, registered, aliases, timezone_name, date_format, default_currency, prefix,
              signed=False):
    required = DIRECT if layout == "transfers" else DIRECTIONAL
    if signed and layout == "statement":
        required = tuple(field for field in required if field != "direction")
    missing = [LABELS[field] for field in required if not mapping.get(field)]
    if missing:
        raise ValueError("Map these required fields first. " + ", ".join(missing))
    if len(set(mapping.values())) != len(mapping):
        raise ValueError("Assign each source column to only one payment field.")
    if not mapping.get("currency") and default_currency != "SGD":
        raise ValueError("Map a currency column or confirm the export is entirely in SGD.")
    accepted, rejected, skipped = {}, [], []
    for line, row in rows:
        def read(field):
            return row.get(mapping.get(field))
        try:
            if mapping.get("status"):
                state = key(scalar_text(read("status")))
                if state in SKIPPED:
                    skipped.append({"Source row": line, "Reason": f"Status {state} is outside completed payments."})
                    continue
                if state not in COMPLETED:
                    raise ValueError("Posting status is missing or unrecognized.")
            amount = scalar_text(read("amount"))
            if re.fullmatch(r"-?[0-9]{1,3}(,[0-9]{3})+(\.[0-9]{1,2})?", amount):
                amount = amount.replace(",", "")
            direction = None
            if layout == "transfers":
                sender, receiver = read("sender_account_id"), read("receiver_account_id")
            else:
                account, other = read("account"), read("counterparty")
                direction = ("debit" if amount.startswith("-") else "credit") if signed else key(scalar_text(read("direction")))
                if direction in {"credit", "cr", "incoming", "in", "crdt"}:
                    sender, receiver = other, account
                elif direction in {"debit", "dr", "outgoing", "out", "dbit"}:
                    sender, receiver = account, other
                else:
                    raise ValueError("Map a direction with explicit debit or credit values.")
                if direction in {"debit", "dr", "outgoing", "out", "dbit"} and amount.startswith("-"):
                    amount = amount[1:]
            raw_id = read("payment_id")
            if type(raw_id) in (int, float) and abs(raw_id) > 999999999999999:
                raise ValueError("Export long transaction references as text to preserve every digit.")
            payment_id = scalar_text(raw_id)
            if not payment_id:
                raise ValueError("Missing payment reference.")
            currency = scalar_text(read("currency")).upper() if mapping.get("currency") else default_currency
            item = payment({
                "payment_id": prefix + payment_id, "sender_account_id": resolve_account(sender, aliases, registered),
                "receiver_account_id": resolve_account(receiver, aliases, registered), "amount": amount,
                "currency": currency, "occurred_at": normalized_time(read("occurred_at"), date_format, timezone_name),
            })
            if item.payment_id in accepted and accepted[item.payment_id] != item:
                raise ValueError("This payment reference already appears with different values in the file.")
            accepted[item.payment_id] = item
        except (TypeError, ValueError, OverflowError) as exc:
            rejected.append({"Source row": line, "Reason": str(exc)})
    return sorted(accepted.values(), key=lambda item: item.occurred_at), rejected, skipped
