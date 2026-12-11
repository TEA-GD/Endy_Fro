"""Host and collection monitoring for the Endy portal."""

from functools import lru_cache
import os
from pathlib import Path
import shutil
import socket
import subprocess
from time import monotonic

import psycopg
from psycopg import sql


ENDY_UNITS = ("endy-collector.service", "endy-analyzer.service")
MONITORED_UNITS = (
    *ENDY_UNITS, "endy-parser-worker.service", "endy-log-browser.service",
    "rsyslog.service", "postgresql.service", "endy-agent-receiver.service",
)
DATASETS = ("2FA", "ksc_events", "mikrotik_events", "agent_events")
DEFAULT_LOG_FOLDERS = ("/var/log/kaspersky", "/var/log/Microti", "/var/log/mf2", "/var/log/endy-agent")


def host_status():
    memory = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, _, value = line.partition(":")
            if key in {"MemTotal", "MemAvailable"}:
                memory[key] = int(value.split()[0])
        uptime = int(float(Path("/proc/uptime").read_text().split()[0]))
    except (OSError, ValueError, IndexError):
        uptime = None

    total = memory.get("MemTotal")
    available = memory.get("MemAvailable")
    try:
        disk = shutil.disk_usage(os.getenv("BROWSER_MONITOR_PATH", "/"))
    except OSError:
        disk = None
    return {
        "hostname": socket.gethostname(),
        "load": " / ".join(f"{load:.2f}" for load in os.getloadavg()),
        "memory": round(100 * (total - available) / total) if total and available is not None else None,
        "disk": round(100 * disk.used / disk.total) if disk and disk.total else None,
        "uptime": f"{uptime // 86400}d {(uptime % 86400) // 3600}h" if uptime is not None else None,
    }


def folder_sizes():
    configured = os.getenv("BROWSER_LOG_FOLDERS")
    paths = DEFAULT_LOG_FOLDERS if configured is None else configured.split(os.pathsep)
    paths = tuple(dict.fromkeys(path for path in paths if Path(path).is_absolute()))
    return measure_folders(paths, int(monotonic() // 60))


@lru_cache(maxsize=4)
def measure_folders(paths, minute):
    # Share a short budget across the scans, even with a custom list of paths.
    deadline = monotonic() + 2
    folders = []
    for path in paths:
        size = None
        remaining = deadline - monotonic()
        if remaining > 0:
            try:
                if Path(path).is_dir():
                    result = subprocess.run(
                        ["/usr/bin/du", "--summarize", "--block-size=1", "--one-file-system",
                         "--dereference-args", "--null", "--", path],
                        capture_output=True, timeout=remaining, check=False,
                    )
                    if result.returncode == 0:
                        size = int(result.stdout.split(b"\t", 1)[0])
            except (OSError, ValueError, subprocess.TimeoutExpired):
                pass
        folders.append((path, size))
    return tuple(folders)


def format_bytes(size):
    if size is None:
        return "Unavailable"
    value = size
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{value} B"
        value /= 1024


def service_status():
    try:
        result = subprocess.run(
            ["/usr/bin/systemctl", "show", "--property=Id,LoadState,ActiveState,SubState",
             "--", *MONITORED_UNITS],
            capture_output=True, text=True, timeout=3, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    units = {}
    for block in result.stdout.strip().split("\n\n"):
        data = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        if data.get("Id") in MONITORED_UNITS:
            units[data["Id"]] = data
    return units


def database_status(url):
    with psycopg.connect(url, connect_timeout=3) as connection:
        connection.execute("SET TRANSACTION READ ONLY")
        connection.execute("SET LOCAL statement_timeout = '3s'")
        name, size, connections = connection.execute("""
            SELECT current_database(), pg_size_pretty(pg_database_size(current_database())),
                   (SELECT count(*) FROM pg_stat_activity WHERE datname = current_database())
        """).fetchone()
        table_sizes = connection.execute("""
            SELECT schemaname, relname, pg_size_pretty(bytes)
            FROM (
                SELECT schemaname, relname, pg_total_relation_size(relid) AS bytes
                FROM pg_stat_user_tables
                WHERE has_schema_privilege(schemaname, 'USAGE')
                  AND has_table_privilege(relid, 'SELECT')
            ) AS sizes
            ORDER BY bytes DESC, schemaname, relname
            LIMIT 10
        """).fetchall()
        events = []
        datasets = []
        for table in DATASETS:
            identifier = sql.Identifier("public", table)
            relation = identifier.as_string(connection)
            readable = connection.execute("""
                SELECT has_table_privilege(to_regclass(%s), 'SELECT')
            """, (relation,)).fetchone()[0]
            if not readable:
                continue
            # These columns are shared by the collector modules and id is indexed.
            rows = connection.execute(
                sql.SQL("SELECT occurred_at, source, host, message FROM {} ORDER BY id DESC LIMIT 10")
                .format(identifier)
            ).fetchall()
            datasets.append((table, rows[0][0] if rows else None))
            events.extend((table, *row) for row in rows)
        events.sort(key=lambda event: event[1], reverse=True)

        backlog = None
        if connection.execute("""
            SELECT EXISTS (
                SELECT 1 FROM pg_class AS c JOIN pg_namespace AS n ON n.oid = c.relnamespace
                WHERE n.nspname = 'endy_analysis' AND c.relname = 'pending'
                  AND has_schema_privilege(n.oid, 'USAGE')
                  AND has_table_privilege(c.oid, 'SELECT')
            )
        """).fetchone()[0]:
            backlog = connection.execute("""
                SELECT count(*) FROM (SELECT 1 FROM endy_analysis.pending LIMIT 10001) AS sample
            """).fetchone()[0]

    return {"name": name, "size": size, "connections": connections,
            "datasets": datasets, "events": events[:20], "backlog": backlog,
            "table_sizes": table_sizes}


def restart_unit(unit):
    return subprocess.run(
        ["/usr/bin/sudo", "-n", "/usr/bin/systemctl", "restart", unit],
        capture_output=True, text=True, timeout=12, check=False,
    ).returncode
