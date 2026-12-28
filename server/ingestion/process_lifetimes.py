"""Maintain one PostgreSQL lifetime row per process observed by Endy agents."""

import argparse
from datetime import datetime
import json
import os

import psycopg

EVENTS = ("PROCESS_CONTEXT", "PROCESS_START", "PROCESS_EXIT", "CONTEXT_COMPLETE")
BATCH_SIZE = 2000

SETUP = """
CREATE TABLE IF NOT EXISTS public."Processlifetimes" (
    host text NOT NULL,
    process_id integer NOT NULL,
    started_at timestamptz NOT NULL,
    process_name text,
    executable text,
    started_by text,
    running_as text,
    first_seen_at timestamptz NOT NULL,
    last_seen_at timestamptz NOT NULL,
    ended_at timestamptz,
    first_missing_at timestamptz,
    duration interval GENERATED ALWAYS AS (ended_at - started_at) STORED,
    PRIMARY KEY (host, process_id, started_at)
);
CREATE INDEX IF NOT EXISTS processlifetimes_open_idx
    ON public."Processlifetimes" (host, last_seen_at) WHERE ended_at IS NULL AND first_missing_at IS NULL;
CREATE TABLE IF NOT EXISTS public.process_lifetime_pending (
    agent_event_id bigint PRIMARY KEY
);
CREATE OR REPLACE FUNCTION public.enqueue_process_lifetime() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $body$
BEGIN
    INSERT INTO public.process_lifetime_pending VALUES (NEW.id) ON CONFLICT DO NOTHING;
    RETURN NEW;
END;
$body$;
REVOKE ALL ON FUNCTION public.enqueue_process_lifetime() FROM PUBLIC;
DROP TRIGGER IF EXISTS enqueue_process_lifetime ON public.agent_events;
CREATE TRIGGER enqueue_process_lifetime AFTER INSERT ON public.agent_events
    FOR EACH ROW WHEN (NEW.event_type IN ('PROCESS_CONTEXT', 'PROCESS_START', 'PROCESS_EXIT', 'CONTEXT_COMPLETE'))
    EXECUTE FUNCTION public.enqueue_process_lifetime();
"""

UPSERT = """
INSERT INTO public."Processlifetimes" AS lifetime
    (host, process_id, started_at, process_name, executable, started_by, running_as,
     first_seen_at, last_seen_at, ended_at)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (host, process_id, started_at) DO UPDATE SET
    process_name = coalesce(lifetime.process_name, excluded.process_name),
    executable = coalesce(lifetime.executable, excluded.executable),
    started_by = coalesce(lifetime.started_by, excluded.started_by),
    running_as = coalesce(lifetime.running_as, excluded.running_as),
    first_seen_at = least(lifetime.first_seen_at, excluded.first_seen_at),
    last_seen_at = greatest(lifetime.last_seen_at, excluded.last_seen_at),
    ended_at = coalesce(lifetime.ended_at, excluded.ended_at),
    first_missing_at = CASE
        WHEN excluded.last_seen_at >= lifetime.first_missing_at OR excluded.ended_at IS NOT NULL THEN NULL
        ELSE lifetime.first_missing_at
    END
"""


def context(details):
    try:
        value = json.loads(details.get("CONTEXT_JSON", "{}"))
    except (ValueError, TypeError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def start_time(value, observed):
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.utcoffset() is not None and stamp <= observed:
            return stamp
    except (AttributeError, ValueError, OverflowError):
        pass
    return None


def record(connection, host, event_type, observed, pid, name, path, details):
    data = context(details)
    if event_type == "PROCESS_CONTEXT" and data.get("entry_type") != "process":
        return
    started = start_time(data.get("started_utc") or details.get("PROCESS_STARTED_UTC"), observed)
    if started is None and event_type == "PROCESS_START":
        started = observed
    if started is None or not pid:
        return
    connection.execute(UPSERT, (
        host, pid, started, name, path,
        details.get("STARTED_BY") or data.get("started_by") or None,
        details.get("RUNNING_AS") or data.get("running_as") or data.get("owner") or None,
        observed, observed, observed if event_type == "PROCESS_EXIT" else None,
    ))


def reconcile_snapshot(connection, host, observed, details):
    manifest = context(details)
    snapshot = details.get("SNAPSHOT_ID")
    count = manifest.get("processes")
    if manifest.get("status") != "ok" or not snapshot or type(count) is not int or not 0 <= count <= 4096:
        return
    records = connection.execute("""
        SELECT process_id, details
        FROM public.agent_events
        WHERE host = %s AND occurred_at = %s AND event_type = 'PROCESS_CONTEXT'
          AND details->>'SNAPSHOT_ID' = %s
    """, (host, observed, snapshot)).fetchall()
    if len(records) != count:
        return
    pids = []
    for pid, details in records:
        entry = context(details).get("entry_type")
        if entry == "process":
            if not pid:  # A complete inventory with an unknown PID is unsafe for absence detection.
                return
            pids.append(pid)
        elif entry != "service":
            return
    # Absence from a complete inventory bounds the exit time. It does not timestamp the exit.
    connection.execute("""
        UPDATE public."Processlifetimes" SET first_missing_at = least(first_missing_at, %s)
        WHERE host = %s AND started_at < %s AND last_seen_at < %s
          AND ended_at IS NULL AND (first_missing_at IS NULL OR first_missing_at > %s)
          AND NOT (process_id = ANY(%s::integer[]))
    """, (observed, host, observed, observed, observed, pids))


def drain(connection):
    processed = 0
    while True:
        with connection.transaction():
            if not connection.execute("SELECT pg_try_advisory_xact_lock(158712413, 427)").fetchone()[0]:
                return processed
            rows = connection.execute("""
                SELECT q.agent_event_id, e.host, e.event_type, e.occurred_at,
                       e.process_id, e.process_name, e.executable, e.details
                FROM public.process_lifetime_pending q
                LEFT JOIN public.agent_events e ON e.id = q.agent_event_id
                ORDER BY q.agent_event_id LIMIT %s
            """, (BATCH_SIZE,)).fetchall()
            for _, host, event_type, observed, pid, name, path, details in rows:
                if host is None:
                    continue
                if event_type == "CONTEXT_COMPLETE":
                    reconcile_snapshot(connection, host, observed, details)
                else:
                    record(connection, host, event_type, observed, pid, name, path, details)
            if rows:
                connection.execute("DELETE FROM public.process_lifetime_pending WHERE agent_event_id = ANY(%s)",
                                   ([row[0] for row in rows],))
            processed += len(rows)
        if len(rows) < BATCH_SIZE:
            return processed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--setup", action="store_true", help="Create tables and install the agent event trigger.")
    parser.add_argument("--backfill-hours", type=int, default=0, help="Queue already imported events from this many hours.")
    args = parser.parse_args()
    if args.backfill_hours < 0:
        parser.error("--backfill-hours must be nonnegative")
    database = os.environ.get("LOG_DATABASE_URL")
    if not database:
        parser.error("Set LOG_DATABASE_URL to the process lifetime writer connection.")
    with psycopg.connect(database, autocommit=True) as connection:
        if args.setup or args.backfill_hours:
            with connection.transaction():
                if args.setup:
                    connection.execute(SETUP)
                if args.backfill_hours:
                    connection.execute("""
                        INSERT INTO public.process_lifetime_pending
                        SELECT id FROM public.agent_events
                        WHERE occurred_at >= now() - make_interval(hours => %s) AND event_type = ANY(%s)
                        ON CONFLICT DO NOTHING
                    """, (args.backfill_hours, list(EVENTS)))
        print(f"Processed {drain(connection)} queued agent events")


if __name__ == "__main__":
    main()
