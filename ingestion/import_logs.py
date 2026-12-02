import argparse
import hashlib
import json
import os
import sys
from contextlib import nullcontext
from pathlib import Path

from cef import parse_cef

PARSERS = {"cef": parse_cef}
INSERT = """
INSERT INTO public.log_events (
    source, parser, record_hash, occurred_at, host, event_type, external_id,
    severity, message, username, outcome, source_ip, details, raw_line
) VALUES (
    %(source)s, %(parser)s, %(record_hash)s, %(occurred_at)s, %(host)s,
    %(event_type)s, %(external_id)s, %(severity)s, %(message)s, %(username)s,
    %(outcome)s, %(source_ip)s, %(details)s, %(raw_line)s
)
ON CONFLICT (source, parser, record_hash) DO NOTHING
"""
BATCH_SIZE = 500


def write_batch(connection, batch):
    with connection.cursor() as cursor:
        cursor.executemany(INSERT, batch)
        inserted = cursor.rowcount
    connection.commit()
    batch.clear()
    return inserted


def import_stream(stream, args, connection=None, json_adapter=None):
    parsed = rejected = inserted = 0
    batch = []
    for number, line in enumerate(stream, 1):
        raw = line.rstrip("\r\n")
        if not raw.strip():
            continue

        try:
            if "\x00" in raw or any(0xDC80 <= ord(char) <= 0xDCFF for char in raw):
                raise ValueError("record contains NUL or invalid UTF-8")
            event = PARSERS[args.parser](raw)
        except ValueError as error:
            rejected += 1
            print(f"{args.file}:{number}: {error}", file=sys.stderr)
            continue

        parsed += 1
        event.update(
            source=args.source,
            parser=args.parser,
            record_hash=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
            raw_line=raw,
        )
        if connection is None:
            print(json.dumps(event, default=str, ensure_ascii=False))
        else:
            event["details"] = json_adapter(event["details"])
            batch.append(event)
            if len(batch) == BATCH_SIZE:
                inserted += write_batch(connection, batch)

    if batch:
        inserted += write_batch(connection, batch)

    summary = f"parsed={parsed} rejected={rejected}"
    if connection is not None:
        summary += f" inserted={inserted} duplicates={parsed - inserted}"
    print(summary, file=sys.stderr)
    return 1 if rejected else 0


def main():
    parser = argparse.ArgumentParser(description="Import system logs into PostgreSQL.")
    parser.add_argument("--source", required=True, help="Stable name for this log source")
    parser.add_argument("--parser", required=True, choices=sorted(PARSERS))
    parser.add_argument("--dry-run", action="store_true", help="Print JSON without a database")
    parser.add_argument("file", help="UTF-8 log file, or - for standard input")
    args = parser.parse_args()
    if not args.source.strip():
        parser.error("--source must contain a name")
    if not args.dry_run and not os.environ.get("LOG_DATABASE_URL"):
        parser.error("set LOG_DATABASE_URL or use --dry-run")

    try:
        source = (
            nullcontext(sys.stdin)
            if args.file == "-"
            else Path(args.file).open(encoding="utf-8", errors="surrogateescape")
        )
        with source as stream:
            if args.dry_run:
                return import_stream(stream, args)

            try:
                import psycopg
                from psycopg.types.json import Jsonb
            except ImportError:
                parser.error("install ingestion/requirements.txt")

            try:
                with psycopg.connect(os.environ["LOG_DATABASE_URL"]) as connection:
                    return import_stream(stream, args, connection, Jsonb)
            except psycopg.Error as error:
                print(f"PostgreSQL import failed ({type(error).__name__}, SQLSTATE {error.sqlstate or 'unavailable'}).",
                      file=sys.stderr)
                return 2
    except OSError as error:
        print(error, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
