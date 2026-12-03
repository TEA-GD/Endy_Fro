import ipaddress
import re
from datetime import datetime
from pathlib import Path

SYSLOG = re.compile(
    r"^<\d+>\d+ (?P<timestamp>\S+) (?P<host>\S+) "
    r"(?P<app>\S+) \S+ \S+ - CEF:(?P<body>.*)$"
)
HEADER_FIELD = re.compile(r"(?:\\.|[^\\|])*\|")
EXTENSION_KEY = re.compile(r"(?:^|[ \t]+)([A-Za-z][A-Za-z0-9_]*)=")


def parse_cef(line):
    match = SYSLOG.fullmatch(line)
    if not match:
        raise ValueError("expected RFC 5424 with empty structured data and a CEF message")

    timestamp = datetime.fromisoformat(match["timestamp"].replace("Z", "+00:00"))
    if timestamp.utcoffset() is None:
        raise ValueError("timestamp must include a timezone")

    event = parse_payload(match["body"])
    event.update(occurred_at=timestamp, host=match["host"])
    event["details"]["app"] = match["app"]
    return event


def parse_payload(body):
    """Parse the CEF payload after the CEF: marker."""
    header = []
    for _ in range(7):
        field = HEADER_FIELD.match(body)
        if not field:
            raise ValueError("incomplete CEF header")
        header.append(re.sub(r"\\([\\|])", r"\1", field[0][:-1]))
        body = body[field.end():]

    version, vendor, product, product_version, event_type, message, severity = header
    if not version.isdecimal() or not event_type:
        raise ValueError("missing CEF version or event type")

    keys = list(EXTENSION_KEY.finditer(body))
    if body.strip() and (not keys or keys[0].start() != 0):
        raise ValueError("invalid CEF extension")

    fields = {}
    for index, key in enumerate(keys):
        end = keys[index + 1].start() if index + 1 < len(keys) else len(body)
        fields[key[1]] = re.sub(
            r"\\([\\=nr])",
            lambda escaped: {"n": "\n", "r": "\r"}.get(escaped[1], escaped[1]),
            body[key.end():end],
        )

    source_ip = None
    if fields.get("src"):
        try:
            # Some exports append backslashes to the final IP field.
            candidate = ipaddress.ip_address(fields["src"].rstrip("\\"))
            if "%" not in str(candidate):
                source_ip = str(candidate)
        except ValueError:
            pass

    return {
        "event_type": event_type,
        "external_id": fields.get("externalId"),
        "severity": severity,
        "message": message,
        "username": fields.get("duser"),
        "outcome": fields.get("outcome"),
        "source_ip": source_ip,
        "details": {
            "vendor": vendor,
            "product": product,
            "product_version": product_version,
            "cef_version": version,
            "extensions": fields,
        },
    }


NAME = "cef"
parse = parse_cef
INSERT = """
INSERT INTO public."2FA" (
    source, parser, record_hash, occurred_at, host, event_type, external_id,
    severity, message, username, outcome, source_ip, details, raw_line
) VALUES (
    %(source)s, %(parser)s, %(record_hash)s, %(occurred_at)s, %(host)s,
    %(event_type)s, %(external_id)s, %(severity)s, %(message)s, %(username)s,
    %(outcome)s, %(source_ip)s, %(details)s, %(raw_line)s
)
ON CONFLICT (source, parser, record_hash) DO NOTHING
"""


def setup(connection):
    connection.execute(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))


# Append new migrations here and leave earlier migrations unchanged.
MIGRATIONS = (setup,)


def adapt(event):
    from psycopg.types.json import Jsonb

    return {**event, "details": Jsonb(event["details"])}
