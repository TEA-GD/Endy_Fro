"""Backfill, normalize, and forward PostgreSQL events collected by Endy."""

import argparse
import hashlib
import json
import logging
import math
import os
import signal
from threading import Event
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb


TABLES = {"2fa": "2FA", "ksc": "ksc_events", "mikrotik": "mikrotik_events", "agent": "agent_events"}
LOCK_ID = 773553102967051079
SOURCE_DDL = """
CREATE SCHEMA IF NOT EXISTS endy_analysis;
CREATE TABLE IF NOT EXISTS endy_analysis.registered (dataset text PRIMARY KEY);
CREATE TABLE IF NOT EXISTS endy_analysis.pending (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dataset text NOT NULL,
    event jsonb NOT NULL
);
CREATE OR REPLACE FUNCTION endy_analysis.enqueue() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    INSERT INTO endy_analysis.pending (dataset, event)
    VALUES (TG_ARGV[0], to_jsonb(NEW));
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION endy_analysis.enqueue() FROM PUBLIC;
"""
DESTINATION_DDL = """
CREATE TABLE IF NOT EXISTS public.endy_analyzed_events (
    event_id text PRIMARY KEY,
    occurred_at timestamptz NOT NULL,
    dataset text NOT NULL,
    source text NOT NULL,
    event_type text NOT NULL,
    severity text,
    outcome text,
    event jsonb NOT NULL,
    forwarded_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS endy_analyzed_events_time_idx
    ON public.endy_analyzed_events (occurred_at DESC);
"""
INSERT_EVENT = """
INSERT INTO public.endy_analyzed_events
    (event_id, occurred_at, dataset, source, event_type, severity, outcome, event)
VALUES (%(event_id)s, %(occurred_at)s, %(dataset)s, %(source)s, %(event_type)s,
        %(severity)s, %(outcome)s, %(event)s)
ON CONFLICT (event_id) DO NOTHING
"""


def setup_source(source_url, datasets):
    with psycopg.connect(source_url, connect_timeout=10) as source:
        source.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        source.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_ID + 1,))
        source.execute(SOURCE_DDL)
        for dataset in datasets:
            exists = source.execute(
                "SELECT 1 FROM endy_analysis.registered WHERE dataset = %s", (dataset,)
            ).fetchone()
            if exists:
                continue
            table = sql.Identifier("public", TABLES[dataset])
            source.execute(sql.SQL("LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE").format(table))
            source.execute(sql.SQL("""
                CREATE TRIGGER endy_analysis_enqueue AFTER INSERT ON {}
                FOR EACH ROW EXECUTE FUNCTION endy_analysis.enqueue({})
                """).format(table, sql.Literal(dataset)))
            source.execute(sql.SQL("""
                INSERT INTO endy_analysis.pending (dataset, event)
                SELECT %s, to_jsonb(event) FROM {} AS event ORDER BY id
                """).format(table), (dataset,))
            source.execute("INSERT INTO endy_analysis.registered VALUES (%s)", (dataset,))


def normalize(namespace, dataset, row):
    identity = json.dumps(
        [namespace, dataset, row["source"], row.get("parser"), row["record_hash"]],
        ensure_ascii=False, separators=(",", ":"),
    )
    event_type = row.get("event_type") or row["event_code"]
    severity = (row.get("severity") or "").strip().casefold() or None
    outcome = (row.get("outcome") or "").strip().casefold()
    if outcome in {"success", "succeeded", "successful"}:
        outcome = "success"
    elif outcome in {"failure", "failed", "denied", "rejected"}:
        outcome = "failure"
    else:
        outcome = "unknown"

    if dataset == "ksc":
        severity = ("emergency", "alert", "critical", "error", "warning",
                    "notice", "informational", "debug")[row["syslog_priority"] % 8]
    elif severity in "0 1 2 3 4 5 6 7 8 9 10".split():
        severity = ("low", "low", "low", "low", "medium", "medium", "medium",
                    "high", "high", "critical", "critical")[int(severity)]

    return {
        "schema_version": 1,
        "event_id": hashlib.sha256(identity.encode("utf-8")).hexdigest(),
        "namespace": namespace,
        "dataset": dataset,
        "source": row["source"],
        "occurred_at": row["occurred_at"],
        "event_type": event_type,
        "event_name": row.get("event_name"),
        "severity": severity,
        "outcome": outcome,
        "host": row.get("host"),
        "username": row.get("username"),
        "source_ip": row.get("source_ip"),
        "endpoint_name": row.get("endpoint_name"),
        "endpoint_ip": row.get("endpoint_ip"),
        "message": row.get("message"),
        "original": row,
    }


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def forward_http(url, token, event, opener):
    headers = {"Content-Type": "application/json", "Idempotency-Key": event["event_id"]}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(url, json.dumps(event, allow_nan=False).encode("utf-8"),
                      headers=headers, method="POST")
    with opener.open(request, timeout=10) as response:
        if not 200 <= response.status < 300:
            raise RuntimeError(f"Receiver returned HTTP {response.status}")


def run(source_url, destination_url, http_url, token, namespace, batch_size, interval, once):
    stop = Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: stop.set())

    opener = build_opener(NoRedirect())
    while not stop.is_set():
        try:
            with psycopg.connect(source_url, autocommit=True, connect_timeout=10) as source:
                if not source.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_ID,)).fetchone()[0]:
                    logging.info("Another analyzer holds the source lock")
                    if once:
                        return 1
                else:
                    while not stop.is_set():
                        with source.transaction():
                            pending = source.execute("""
                                SELECT id, dataset, event FROM endy_analysis.pending
                                ORDER BY id LIMIT %s
                                """, (batch_size,)).fetchall()
                            if pending:
                                events = [normalize(namespace, dataset, row) for _, dataset, row in pending]
                                if destination_url:
                                    with psycopg.connect(destination_url, connect_timeout=10) as dest:
                                        with dest.cursor() as cursor:
                                            cursor.executemany(INSERT_EVENT, [
                                                {**event, "event": Jsonb(event)} for event in events
                                            ])
                                else:
                                    for event in events:
                                        forward_http(http_url, token, event, opener)
                                source.execute("DELETE FROM endy_analysis.pending WHERE id = ANY(%s)",
                                               ([row[0] for row in pending],))
                        if pending:
                            logging.info("Forwarded %d events", len(pending))
                        elif once:
                            return 0
                        else:
                            stop.wait(interval)
        except (psycopg.Error, URLError, OSError, RuntimeError) as error:
            # Leave the batch queued and keep credentials and log payloads out of diagnostics.
            detail = getattr(error, "sqlstate", None) or getattr(error, "code", None)
            logging.error("Forwarding failed (%s%s)", type(error).__name__,
                          f" {detail}" if detail else "")
            if once:
                return 1
        stop.wait(interval)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("setup-source", help="Register source tables and queue their history")
    setup.add_argument("--dataset", choices=TABLES, action="append", required=True)
    commands.add_parser("setup-destination", help="Create the destination PostgreSQL table")
    worker = commands.add_parser("run", help="Forward the queue")
    worker.add_argument("--batch-size", type=int, default=100)
    worker.add_argument("--interval", type=float, default=2.0)
    worker.add_argument("--once", action="store_true", help="Drain available events and exit")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    source_url = os.getenv("LOG_DATABASE_URL")
    destination_url = os.getenv("ANALYZER_DATABASE_URL")
    http_url = os.getenv("ANALYZER_HTTP_URL")
    namespace = (os.getenv("ANALYZER_SOURCE_ID") or "").strip()

    if args.command in {"setup-source", "run"} and not source_url:
        parser.error("Set LOG_DATABASE_URL")
    if args.command == "setup-source":
        setup_source(source_url, args.dataset)
        return 0
    if args.command == "setup-destination":
        if not destination_url:
            parser.error("Set ANALYZER_DATABASE_URL")
        with psycopg.connect(destination_url, connect_timeout=10) as destination:
            destination.execute(DESTINATION_DDL)
        return 0

    if bool(destination_url) == bool(http_url):
        parser.error("Set exactly one of ANALYZER_DATABASE_URL or ANALYZER_HTTP_URL")
    if http_url:
        parsed = urlsplit(http_url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None:
            parser.error("ANALYZER_HTTP_URL must be an HTTPS URL without credentials")
    if not namespace:
        parser.error("Set ANALYZER_SOURCE_ID to a stable identifier for this collector database")
    if args.batch_size < 1 or not math.isfinite(args.interval) or args.interval <= 0:
        parser.error("Batch size and interval must be positive")
    return run(source_url, destination_url, http_url, os.getenv("ANALYZER_HTTP_TOKEN"),
               namespace, args.batch_size, args.interval, args.once)


if __name__ == "__main__":
    raise SystemExit(main())
