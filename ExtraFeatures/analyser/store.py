"""Read Endy exports and keep local, reviewable event groups."""

import csv
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server" / "ingestion"))
import cef
import KSCeventsparser
import mikrotik

DATASETS = {
    "Agent events": "agent_events",
    "Kaspersky": "ksc_events",
    "MikroTik": "mikrotik_events",
    "2FA": "2FA",
}
PARSERS = {"ksc_events": KSCeventsparser, "mikrotik_events": mikrotik, "2FA": cef}
LABELS = ("Unreviewed", "Safe", "Unsafe")
PAGE_SIZE = 200


def open_database(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    database = sqlite3.connect(path)
    database.row_factory = sqlite3.Row
    database.executescript("""
        PRAGMA foreign_keys = ON;
        PRAGMA journal_mode = WAL;
        CREATE TABLE IF NOT EXISTS event_groups (
            signature TEXT PRIMARY KEY,
            dataset TEXT NOT NULL,
            kind TEXT NOT NULL,
            description TEXT NOT NULL,
            sample TEXT NOT NULL,
            verdict TEXT NOT NULL DEFAULT 'Unreviewed',
            reviewed_at TEXT
        );
        CREATE TABLE IF NOT EXISTS observations (
            identity TEXT PRIMARY KEY,
            signature TEXT NOT NULL REFERENCES event_groups(signature),
            occurred_at TEXT
        );
        CREATE INDEX IF NOT EXISTS observations_group ON observations(signature, occurred_at);
    """)
    return database


def json_text(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, default=str)


def digest(value):
    return hashlib.sha256(json_text(value).encode("ascii")).hexdigest()


def agent_event(line):
    event = json.loads(line)
    if not isinstance(event, dict):
        raise ValueError("Expected an agent event object")
    event = event.get("event", event)
    if not isinstance(event, dict) or not event.get("EVENT_TYPE"):
        raise ValueError("Expected an agent EVENT_TYPE")
    return {
        "event_id": event.get("EVENT_ID"),
        "occurred_at": event.get("TIMESTAMP_UTC"),
        "host": event.get("MONITORED_HOST") or event.get("SOURCE_DOMAIN_NAME"),
        "event_type": event.get("EVENT_TYPE"),
        "protocol": event.get("PROTOCOL"),
        "source_ip": event.get("SOURCE_IP"),
        "destination_ip": event.get("RECIEVER_IP"),
        "destination_port": event.get("PORT_USED"),
        "process_name": event.get("PROCESS_NAME"),
        "executable": event.get("SOFTWARE_THAT_USED"),
        "details": event,
    }


def text(value):
    return str(value).strip() if value is not None else ""


def timestamp(value):
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        return None
    return moment.astimezone(timezone.utc).isoformat(timespec="microseconds")


def classify(dataset, row):
    details = row.get("details") or {}
    if isinstance(details, str):
        try:
            details = json.loads(details)
        except ValueError:
            details = {}
    if not isinstance(details, dict):
        details = {}
    extensions = details.get("extensions")
    extensions = extensions if isinstance(extensions, dict) else {}
    body = details.get("body")
    body = body if isinstance(body, dict) else {}
    context = details.get("CONTEXT_JSON")
    if isinstance(context, str):
        try:
            context = json.loads(context)
        except ValueError:
            context = {}
    context = context if isinstance(context, dict) else {}

    def pick(*keys):
        for key in keys:
            for fields in (row, body, details, extensions, context):
                value = text(fields.get(key))
                if value:
                    return value
        return ""

    host = pick("endpoint_name", "host", "MONITORED_HOST", "SOURCE_DOMAIN_NAME", "source_ip", "src")
    event_type = pick("event_type", "event_code", "event_name", "Тип события")
    process = pick("executable", "process_name", "Путь к приложению", "path", "name")
    destination = pick("destination_ip", "destination_host", "dst", "dhost", "RECIEVER_IP")
    port = pick("destination_port", "dpt", "PORT_USED")
    protocol = pick("protocol", "proto", "PROTOCOL").casefold()
    outcome = pick("outcome", "Результат", "Описание результата")
    message = pick("message")
    kind = "Event"
    if dataset == "ksc_events":
        kind = "Kaspersky"
        fields = [host, event_type, process, pick("application", "Приложение"),
                  pick("Компонент"), pick("Запрашиваемый веб-адрес"),
                  pick("Объект", "Название объекта"), pick("Подозрительный"),
                  pick("Пользователь"), outcome, message]
    elif dataset == "2FA":
        kind = "Authentication"
        fields = [host, pick("source_ip", "src"), pick("username", "duser"), event_type, outcome, message]
    elif host and destination and protocol and port:
        kind = "Connection"
        fields = [host, destination, protocol, port, process, event_type, outcome]
    elif process and host and not destination:
        kind = "Process"
        fields = [host, event_type, process, outcome]
    else:
        fields = [host, event_type, destination, port, protocol, process, outcome, message]

    return kind, fields


def import_file(database, path, dataset):
    added = duplicates = rejected = 0

    def store(row, raw=None):
        nonlocal added, duplicates, rejected
        kind, fields = classify(dataset, row)
        if not any(fields):
            rejected += 1
            return
        when = timestamp(row.get("occurred_at"))
        signature = digest([dataset, kind, fields])
        # Agent UUIDs survive re-export. Table IDs identify rows within one Endy database.
        if dataset == "agent_events" and row.get("event_id"):
            identifier = ["agent", row.get("host"), text(row["event_id"]).lower()]
        elif row.get("id"):
            identifier = ["table", row["id"], when, signature]
        else:
            identifier = ["content", raw if raw is not None else row]
        identity = digest([dataset, identifier])
        database.execute("""
            INSERT OR IGNORE INTO event_groups(signature, dataset, kind, description, sample)
            VALUES (?, ?, ?, ?, ?)
        """, (signature, dataset, kind, "  ·  ".join(filter(None, fields)), json_text(row)))
        inserted = database.execute("""
            INSERT OR IGNORE INTO observations(identity, signature, occurred_at) VALUES (?, ?, ?)
        """, (identity, signature, when)).rowcount
        added += inserted
        duplicates += 1 - inserted

    with database:
        opener = gzip.open if path.suffix.lower() == ".gz" else open
        suffix = path.with_suffix("").suffix.lower() if opener is gzip.open else path.suffix.lower()
        with opener(path, "rt", encoding="utf-8-sig", errors="strict", newline="") as stream:
            if suffix == ".csv":
                first_line = stream.readline()
                stream.seek(0)
                delimiter = ";" if first_line.count(";") > first_line.count(",") else ","
                rows = csv.DictReader(stream, delimiter=delimiter, strict=True)
                if not rows.fieldnames or not {"event_type", "event_code", "event_name"}.intersection(rows.fieldnames):
                    raise ValueError("Expected an Endy table export with event column headers")
                for row in rows:
                    if None in row or any(value is None for value in row.values()):
                        rejected += 1
                    else:
                        store(row)
            elif suffix in (".log", ".jsonl"):
                module = PARSERS.get(dataset)
                for line in stream:
                    line = line.rstrip("\r\n")
                    if not line.strip():
                        continue
                    pieces = mikrotik.split_records(line) if module is mikrotik else (line,)
                    for raw in pieces:
                        try:
                            row = module.parse(raw) if module else agent_event(raw)
                        except (ValueError, RecursionError):
                            rejected += 1
                        else:
                            store(row, raw)
            else:
                raise ValueError("Choose an Endy CSV, LOG, JSONL, or gzip archive")
    return added, duplicates, rejected


def groups(database, verdict="", query="", page=0):
    return database.execute("""
        SELECT g.*, count(o.identity) AS occurrences, min(o.occurred_at) AS first_seen,
               max(o.occurred_at) AS last_seen
        FROM event_groups g JOIN observations o USING(signature)
        WHERE (? = '' OR g.verdict = ?) AND instr(lower(g.description || ' ' || g.dataset), lower(?)) > 0
        GROUP BY g.signature
        ORDER BY last_seen DESC, g.signature
        LIMIT ? OFFSET ?
    """, (verdict, verdict, query.strip(), PAGE_SIZE + 1, page * PAGE_SIZE)).fetchall()


def mark(database, signature, verdict):
    if verdict not in LABELS:
        raise ValueError("Unknown verdict")
    with database:
        database.execute("UPDATE event_groups SET verdict=?, reviewed_at=? WHERE signature=?",
                         (verdict, datetime.now(timezone.utc).isoformat(), signature))
