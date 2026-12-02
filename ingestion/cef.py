import ipaddress
import re
from datetime import datetime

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

    body = match["body"]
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
        "occurred_at": timestamp,
        "host": match["host"],
        "event_type": event_type,
        "external_id": fields.get("externalId"),
        "severity": severity,
        "message": message,
        "username": fields.get("duser"),
        "outcome": fields.get("outcome"),
        "source_ip": source_ip,
        "details": {
            "app": match["app"],
            "vendor": vendor,
            "product": product,
            "product_version": product_version,
            "cef_version": version,
            "extensions": fields,
        },
    }
