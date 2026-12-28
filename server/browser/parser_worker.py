"""Run scheduled Endy archive imports and checkpoint completed physical lines."""

import argparse
import fcntl
from glob import glob
import json
import logging
import os
from pathlib import Path
import stat
import sys
from time import sleep, time
from types import SimpleNamespace

import psycopg

from parser_schedules import INTERVALS, PARSERS, initialize, schedule_db

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ingestion"))
from import_logs import import_stream, load_module


def import_file(state, module_name, module, source, path, database):
    """Return None when the archive has no new bytes at its saved checkpoint."""
    with open(path, "rb") as log:
        info = os.fstat(log.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("only regular log files are supported")
        with schedule_db(state) as connection:
            previous = connection.execute(
                "SELECT * FROM checkpoints WHERE module = ? AND path = ?", (module_name, path)
            ).fetchone()
        offset = 0
        anchor = b""
        if (
            previous and (previous["device"], previous["inode"]) == (info.st_dev, info.st_ino)
            and 0 <= previous["offset"] <= info.st_size
        ):
            end = previous["offset"]
            log.seek(max(0, end - len(previous["anchor"])))
            if log.read(len(previous["anchor"])) == previous["anchor"]:
                offset = end
                anchor = previous["anchor"]

        if offset == info.st_size:
            return None
        log.seek(offset)

        def complete_lines():
            nonlocal offset, anchor
            while offset < info.st_size:
                line = log.readline(info.st_size - offset)
                if not line.endswith(b"\n"):
                    return
                offset += len(line)
                anchor = (anchor + line[-64:])[-64:]
                yield line.decode("utf-8", errors="surrogateescape")

        args = SimpleNamespace(source=source, file=path)
        with psycopg.connect(database, connect_timeout=5) as connection:
            result = import_stream(complete_lines(), args, module, connection)
        with schedule_db(state) as connection:
            connection.execute("""
                INSERT INTO checkpoints VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(module, path) DO UPDATE SET device = excluded.device,
                inode = excluded.inode, offset = excluded.offset, anchor = excluded.anchor
            """, (module_name, path, info.st_dev, info.st_ino, offset, anchor))
        return result


def run_due(state, configs, database):
    with schedule_db(state) as connection:
        schedules = connection.execute("SELECT * FROM schedules ORDER BY module").fetchall()
    for row in schedules:
        name = row["module"]
        minutes = row["minutes"]
        manual = row["requested"] > row["handled"]
        if name not in configs or minutes not in INTERVALS:
            continue
        if not manual and (not minutes or time() < (row["finished"] or 0) + minutes * 60):
            continue
        module, source, patterns = configs[name]
        status = "Completed"
        matched = {file for pattern in patterns for file in glob(pattern)}
        # Agent archives span per-PC directories. Read older daily files first
        # across all PCs while preserving the cursor for every individual file.
        paths = sorted(matched, key=lambda file: (Path(file).name, file)) if name == "agent_archive" else sorted(matched)
        unchanged = 0
        logging.info("Starting %s for %d archive files", name, len(paths))
        if not paths:
            status = "No matching archives"
        for path in paths:
            try:
                result = import_file(state, name, module, source, path, database)
                if result is None:
                    unchanged += 1
                elif result and status != "Failed":
                    status = "Completed with rejected lines"
            except (OSError, ValueError, psycopg.Error) as error:
                status = "Failed"
                logging.error("%s could not import %s (%s)", name, path, type(error).__name__)
        with schedule_db(state) as connection:
            connection.execute("""
                UPDATE schedules SET finished = ?, handled = ?, status = ? WHERE module = ?
            """, (time(), row["requested"], status, name))
        logging.info("%s: %s (%d unchanged archives skipped)", name, status, unchanged)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    raw_configs = json.loads(args.config.read_text())
    configs = {}
    for name, config in raw_configs.items():
        source = config.get("source")
        paths = config.get("paths") if "paths" in config else [config.get("path")]
        if (
            name not in PARSERS or not isinstance(source, str) or not source.strip()
            or ("path" in config and "paths" in config)
            or not isinstance(paths, list) or not paths
            or any(not isinstance(path, str) or not Path(path).is_absolute() for path in paths)
        ):
            parser.error("Use a supported parser, absolute archive paths or globs, and a nonempty source")
        configs[name] = (load_module(parser, name, ("parse", "adapt")), source, paths)
    database = os.environ.get("LOG_DATABASE_URL")
    if not database:
        parser.error("Set LOG_DATABASE_URL to the writer connection")

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    with Path(str(args.state) + ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error("A parser worker already uses that state file")
        with schedule_db(args.state, create=True) as connection:
            args.state.chmod(0o660)
            initialize(connection, configs)
        while True:
            run_due(args.state, configs, database)
            if args.once:
                break
            sleep(5)


if __name__ == "__main__":
    main()
