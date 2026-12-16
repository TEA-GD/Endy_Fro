#!/usr/bin/python3 -I
"""Privileged, narrowly scoped archive browser, download, and deletion helper for Endy archives."""

from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import gzip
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
PREVIEW_BYTES = 64 * 1024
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
    return day.isoformat()


def older_archive(source, filename):
    day = archive_day(source, filename)
    return bool(day and day < datetime.now(timezone.utc).date().isoformat())


def legacy_archive(source, filename):
    return source in ROOTS and source != AGENT_SOURCE and filename == "events.log"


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
    yesterday = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
    with archive_directory(source, agent) as folder, os.scandir(folder) as entries:
        for entry in entries:
            day = archive_day(source, entry.name)
            if not day and not legacy_archive(source, entry.name):
                continue
            try:
                info = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            if stat.S_ISREG(info.st_mode):
                yield {
                    "source": source, "agent": agent, "filename": entry.name, "date": day,
                    "allocated": info.st_blocks * 512,
                    "deletable": older_archive(source, entry.name),
                    "downloadable": day == yesterday,
                    "previewable": not entry.name.endswith(".zst"),
                    "key": [source, agent, entry.name, fingerprint(info)],
                }


def list_archives(page, selected_source=None, day=None, query=""):
    if selected_source is not None and selected_source not in ROOTS:
        raise ValueError("Invalid archive source")
    if day is not None and date.fromisoformat(day).isoformat() != day:
        raise ValueError("Invalid archive date")
    if not isinstance(query, str) or len(query) > 200:
        raise ValueError("Invalid archive search")
    query = query.strip().casefold()
    records = []
    for source, path in ROOTS.items():
        if selected_source and source != selected_source:
            continue
        try:
            agents = [""]
            if source == AGENT_SOURCE:
                root = os.open(path, DIR_FLAGS)
                try:
                    agents = [name for name in os.listdir(root) if AGENT_DIRECTORY.fullmatch(name)]
                finally:
                    os.close(root)
            for agent in agents:
                if query and query not in source.casefold() and query not in agent.casefold():
                    continue
                try:
                    records.extend(row for row in archive_rows(source, agent) if not day or row["date"] == day)
                except (FileNotFoundError, NotADirectoryError):
                    continue
        except FileNotFoundError:
            continue
    records.sort(key=lambda row: (row["source"], row["agent"], row["filename"]))
    records.sort(key=lambda row: row["date"] or "", reverse=True)
    offset = (page - 1) * PAGE_SIZE
    return {
        "files": records[offset:offset + PAGE_SIZE], "has_next": len(records) > offset + PAGE_SIZE,
        "sources": list(ROOTS),
    }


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


def validate_key(key):
    if (
        not isinstance(key, list) or len(key) != 4
        or not all(isinstance(item, str) for item in key[:3])
        or not isinstance(key[3], list) or len(key[3]) != 4
        or not all(type(value) is int for value in key[3])
    ):
        raise ValueError("Invalid file selection")


def preview_archive(key):
    validate_key(key)
    source, agent, filename, expected = key
    day = archive_day(source, filename)
    if not day and not legacy_archive(source, filename):
        raise ValueError("Invalid archive filename")
    if filename.endswith(".zst"):
        return {"error": "Preview is unavailable for Zstandard-compressed archives."}
    try:
        with archive_directory(source, agent) as folder:
            descriptor = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
            with os.fdopen(descriptor, "rb") as archive:
                info = os.fstat(archive.fileno())
                if not stat.S_ISREG(info.st_mode) or fingerprint(info)[:2] != expected[:2]:
                    return {"error": "This file changed. Return to the archive list and open it again."}
                if filename.endswith(".gz"):
                    with gzip.GzipFile(fileobj=archive) as decoded:
                        content = decoded.read(PREVIEW_BYTES + 1)
                    truncated = len(content) > PREVIEW_BYTES
                    content = content[:PREVIEW_BYTES]
                    part = "Beginning of file"
                else:
                    offset = max(0, info.st_size - PREVIEW_BYTES)
                    archive.seek(offset)
                    content = archive.read(PREVIEW_BYTES)
                    if offset and b"\n" in content:
                        # Drop any partial line at the start of the tail.
                        content = content.split(b"\n", 1)[1]
                    truncated = bool(offset)
                    part = "End of file"
    except (OSError, EOFError):
        return {"error": "Could not read this archive. It may have been removed or compressed."}
    return {
        "source": source, "agent": agent, "filename": filename, "date": day,
        "content": content.decode("utf-8", errors="replace"), "truncated": truncated, "part": part,
    }


def download_archive(key, output):
    validate_key(key)
    source, agent, filename, expected = key
    yesterday = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
    if archive_day(source, filename) != yesterday:
        raise ValueError("Only yesterday's UTC archives can be downloaded")
    with archive_directory(source, agent) as folder:
        descriptor = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
        with os.fdopen(descriptor, "rb") as archive:
            info = os.fstat(archive.fileno())
            if not stat.S_ISREG(info.st_mode) or fingerprint(info) != expected:
                raise ValueError("File changed since it was listed")
            output.write(json.dumps({"size": info.st_size}).encode("ascii") + b"\n")
            output.flush()
            remaining = info.st_size
            while remaining:
                chunk = archive.read(min(256 * 1024, remaining))
                if not chunk:
                    break
                output.write(chunk)
                remaining -= len(chunk)


def delete_archives(keys):
    if not isinstance(keys, list) or not 1 <= len(keys) <= PAGE_SIZE:
        raise ValueError("Select between 1 and 60 archive files")
    for key in keys:
        validate_key(key)

    opened = find_open_archives({tuple(key[3][:2]) for key in keys})
    results = []
    for source, agent, filename, expected in keys:
        status = "Deleted"
        try:
            if not older_archive(source, filename):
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
        result = list_archives(
            page, request.get("source"), request.get("date"), request.get("query", ""),
        )
    elif action == "preview":
        result = preview_archive(request.get("file"))
    elif action == "download":
        download_archive(request.get("file"), sys.stdout.buffer)
        return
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
