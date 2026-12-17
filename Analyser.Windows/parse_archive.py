"""Stream local archives through Endy's existing parser modules."""

import gzip
from importlib import import_module
import json
from pathlib import Path
import sys

MODULES = {
    "Agent events": "agent_archive",
    "Kaspersky": "KSCeventsparser",
    "MikroTik": "mikrotik",
    "2FA": "cef",
}


def main(source, filename):
    module = import_module(MODULES[source])
    path = Path(filename)
    opener = gzip.open if path.suffix.lower() == ".gz" else open
    splitter = getattr(module, "split_records", None)
    with opener(path, "rt", encoding="utf-8-sig", errors="surrogateescape") as archive:
        for line in archive:
            line = line.rstrip("\r\n")
            for record in splitter(line) if splitter else (line,):
                if not record.strip():
                    continue
                try:
                    row = module.parse(record)
                except (ValueError, RecursionError):
                    print("null")
                    continue
                details = row.get("details")
                details = getattr(details, "obj", details)
                if isinstance(details, dict):
                    for fields in (details.get("body", {}), details.get("extensions", {})):
                        for name, value in fields.items():
                            if name not in row:
                                row[name] = " | ".join(value) if isinstance(value, list) else value
                row["details"] = details
                print(json.dumps({
                    name: "" if value is None else value if isinstance(value, str)
                    else json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list))
                    else str(value)
                    for name, value in row.items()
                }))


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except (ImportError, OSError, ValueError) as error:
        sys.exit(str(error))
