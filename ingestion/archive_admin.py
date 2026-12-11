#!/usr/bin/python3 -I
"""Privileged, narrowly scoped metadata and deletion helper for Endy archives."""

from contextlib import contextmanager
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import re
import stat
import sys

ROOTS = {
    "Kaspersky": "/var/log/kaspersky",
    "MikroTik": "/var/log/Microti",
    "2FA": "/var/log/mf2",
    "Watcher Agent": "/var/log/endy-agent",
}
AGENT_SOURCE = "Watcher Agent"
AGENT_DIRECTORY = re.compile(r"agent-[A-Za-z0-9_.-]{1,120}")
DAILY_FILE = re.compile(r"events-(\d{4}-\d{2}-\d{2})\.(log|jsonl)(?:\.(?:gz|zst))?")
PAGE_SIZE = 60
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def archive_day(source, filename):
    if not isinstance(filename, str):
        return None
    match = DAILY_FILE.fullmatch(filename)
    if not match or match[2] != ("jsonl" if source == AGENT_SOURCE else "log"):
        return None
    try:
        day = date.fromisoformat(match[1])
    except ValueError:
        return None
    return day.isoformat() if day < datetime.now(timezone.utc).date() else None


@contextmanager
def archive_directory(source, agent):
    if source not in ROOTS or not isinstance(agent, str):
        raise ValueError("Invalid archive source")
    if source == AGENT_SOURCE:
        if not AGENT_DIRECTORY.fullmatch(agent):
            raise ValueError("Invalid agent archive directory")
    elif agent:
        raise ValueError("Unexpected archive subdirectory")

    root = os.open(ROOTS[source], DIR_FLAGS)
    try:
        if not agent:
            yield root
            return
        folder = os.open(agent, DIR_FLAGS, dir_fd=root)
        try:
            yield folder
        finally:
            os.close(folder)
    finally:
        os.close(root)


def fingerprint(info):
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]


def archive_rows(source, agent):
    with archive_directory(source, agent) as folder, os.scandir(folder) as entries:
        for entry in entries:
            day = archive_day(source, entry.name)
            if not day:
                continue
            try:
                info = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            if stat.S_ISREG(info.st_mode):
                yield {
                    "source": source, "agent": agent, "filename": entry.name, "date": day,
                    "allocated": info.st_blocks * 512,
                    "key": [source, agent, entry.name, fingerprint(info)],
                }


def list_archives(page):
    records = []
    for source, path in ROOTS.items():
        try:
            agents = [""]
            if source == AGENT_SOURCE:
                root = os.open(path, DIR_FLAGS)
                try:
                    agents = [name for name in os.listdir(root) if AGENT_DIRECTORY.fullmatch(name)]
                finally:
                    os.close(root)
            for agent in agents:
                try:
                    records.extend(archive_rows(source, agent))
                except (FileNotFoundError, NotADirectoryError):
                    continue
        except FileNotFoundError:
            continue
    records.sort(key=lambda row: (row["date"], row["source"], row["agent"], row["filename"]))
    offset = (page - 1) * PAGE_SIZE
    return {"files": records[offset:offset + PAGE_SIZE], "has_next": len(records) > offset + PAGE_SIZE}


def find_open_archives(wanted):
    opened = set()
    for process in Path("/proc").iterdir():
        if not process.name.isdecimal():
            continue
        try:
            handles = list((process / "fd").iterdir())
        except OSError:
            continue
        for handle in handles:
            try:
                info = handle.stat()
            except OSError:
                continue
            identity = (info.st_dev, info.st_ino)
            if identity in wanted:
                opened.add(identity)
        if opened == wanted:
            break
    return opened


def delete_archives(keys):
    if not isinstance(keys, list) or not 1 <= len(keys) <= PAGE_SIZE:
        raise ValueError("Select between 1 and 60 archive files")
    for key in keys:
        if (
            not isinstance(key, list) or len(key) != 4
            or not all(isinstance(item, str) for item in key[:3])
            or not isinstance(key[3], list) or len(key[3]) != 4
            or not all(type(value) is int for value in key[3])
        ):
            raise ValueError("Invalid file selection")

    opened = find_open_archives({tuple(key[3][:2]) for key in keys})
    results = []
    for source, agent, filename, expected in keys:
        status = "Deleted"
        try:
            if not archive_day(source, filename):
                raise ValueError("Only archives from earlier UTC days can be deleted")
            with archive_directory(source, agent) as folder:
                info = os.stat(filename, dir_fd=folder, follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode) or fingerprint(info) != expected:
                    raise ValueError("File changed since it was listed")
                if tuple(expected[:2]) in opened:
                    raise ValueError("File is in use")
                os.unlink(filename, dir_fd=folder)
        except ValueError as error:
            status = str(error)
        except FileNotFoundError:
            status = "File no longer exists"
        except OSError:
            status = "Could not delete file"
        results.append({"source": source, "agent": agent, "filename": filename, "status": status})
    return {"results": results}


def main():
    if len(sys.argv) != 1:
        raise ValueError("This helper accepts JSON on standard input only")
    request = json.loads(sys.stdin.buffer.read(65536))
    action = request["action"]
    if action == "list":
        page = request.get("page", 1)
        if type(page) is not int or not 1 <= page <= 100000:
            raise ValueError("Invalid page")
        result = list_archives(page)
    elif action == "delete":
        result = delete_archives(request.get("files"))
    else:
        raise ValueError("Unknown action")
    print(json.dumps(result))


if __name__ == "__main__":
    try:
        main()
    except (KeyError, TypeError, ValueError, OSError) as error:
        sys.exit(f"Archive request failed: {error}")
