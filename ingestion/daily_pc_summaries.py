"""Rebuild three daily PostgreSQL PC summaries and publish their CSV exports."""

import argparse
import csv
from datetime import date, datetime, time, timedelta, timezone
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import psycopg
from psycopg import sql

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "browser"))
from device_events import event_sources


SCHEMA = "endy_daily"
SUMMARIES = {
    "ksc_event_types": ("ksc_events", ("event_type", "event_name"), "event_type IS NOT NULL OR event_name IS NOT NULL"),
    "observed_software": ("agent_events", ("lower(program)",), "program IS NOT NULL"),
    "program_connections": ("agent_events", ("lower(program)", "destination", "port"), "program IS NOT NULL AND destination IS NOT NULL"),
}
DIMENSIONS = {
    "ksc_event_types": ("event_type", "event_name"),
    "observed_software": ("program",),
    "program_connections": ("program", "destination_ip", "destination_port"),
}
CATALOG = """
SELECT n.nspname, c.relname, c.oid
FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relname = %s AND c.relkind IN ('r', 'p')
"""
COLUMNS = """
SELECT attname, atttypid = 'timestamptz'::regtype
FROM pg_catalog.pg_attribute
WHERE attrelid = %s AND attnum > 0 AND NOT attisdropped
"""


def rebuild(connection, day, directory):
    start = datetime.combine(day, time.min, timezone.utc)
    end = start + timedelta(days=1)
    params = {"day": day, "start": start, "end": end}
    # This session lock covers both the database transaction and file publication.
    connection.execute("SELECT pg_advisory_lock(158712413, 426)")
    with TemporaryDirectory(prefix=".daily-summary-", dir=directory) as staging:
        files = []
        with connection.transaction():
            connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            connection.execute("SET LOCAL search_path = pg_catalog")
            connection.execute("SET LOCAL TIME ZONE 'UTC'")
            connection.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(SCHEMA)))
            sources = {}
            for name in ("ksc_events", "agent_events"):
                tables = connection.execute(CATALOG, (name,)).fetchall()
                sources[name] = event_sources(connection, tables, COLUMNS, ("occurred_at",))
                if tables and not sources[name]:
                    raise ValueError(f"{name} does not have a supported occurred_at column")

            for name, (source_name, expressions, condition) in SUMMARIES.items():
                table = sql.Identifier(SCHEMA, name)
                dimensions = DIMENSIONS[name]
                fields = sql.SQL(", ").join(map(sql.Identifier, dimensions))
                definitions = sql.SQL(", ").join(
                    sql.SQL("{} text").format(sql.Identifier(field)) for field in dimensions
                )
                connection.execute(sql.SQL("""
                    CREATE TABLE IF NOT EXISTS {} (
                        day date NOT NULL, pc text NOT NULL, {},
                        first_seen timestamptz NOT NULL, event_count bigint NOT NULL,
                        last_seen timestamptz NOT NULL
                    )
                """).format(table, definitions))
                connection.execute(sql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} (pc, day)").format(
                    sql.Identifier(f"{name}_pc_day_idx"), table,
                ))
                connection.execute(sql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} (day)").format(
                    sql.Identifier(f"{name}_day_idx"), table,
                ))
                connection.execute(sql.SQL("DELETE FROM {} WHERE day = %(day)s").format(table), params)
                if sources[source_name]:
                    keys = sql.SQL(", ").join(map(sql.SQL, expressions))
                    connection.execute(sql.SQL("""
                        INSERT INTO {} (day, pc, {}, first_seen, event_count, last_seen)
                        SELECT %(day)s, split_part(computer, '.', 1), {},
                               min(occurred_at), count(*), max(occurred_at)
                        FROM ({}) AS events
                        WHERE occurred_at >= %(start)s AND occurred_at < %(end)s
                          AND split_part(computer, '.', 1) <> '' AND ({})
                        GROUP BY split_part(computer, '.', 1), {}
                    """).format(table, fields, keys, sources[source_name][0], sql.SQL(condition), keys), params)

                filename = f"{name}-{day.isoformat()}.csv"
                path = Path(staging) / filename
                query = sql.SQL("""
                    SELECT day, pc, {}, first_seen, event_count, last_seen FROM {}
                    WHERE day = %(day)s ORDER BY pc, {}
                """).format(fields, table, fields)
                with path.open("w", encoding="utf-8-sig", newline="") as output:
                    writer = csv.writer(output)
                    writer.writerow(("day", "pc", *dimensions, "first_seen", "event_count", "last_seen"))
                    with connection.cursor(name=f"export_{name}") as cursor:
                        cursor.execute(query, params)
                        for row in cursor:
                            writer.writerow([
                                "'" + value if isinstance(value, str) and
                                (value.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠"))
                                 or value.startswith(("\t", "\r", "\n"))) else value
                                for value in row
                            ])
                files.append((path, directory / filename))
        for temporary, output in files:
            temporary.replace(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat,
                        default=datetime.now(timezone.utc).date() - timedelta(days=1))
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    database = os.environ.get("LOG_DATABASE_URL")
    if not database:
        parser.error("Set LOG_DATABASE_URL to the summary writer connection.")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    with psycopg.connect(database, autocommit=True) as connection:
        rebuild(connection, args.date, args.output_dir)


if __name__ == "__main__":
    main()
