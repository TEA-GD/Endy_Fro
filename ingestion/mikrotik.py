"""Parse RouterOS CEF and BSD syslog records archived by rsyslog."""

import ipaddress
import re
from datetime import datetime, timedelta, timezone

from cef import parse_payload

NAME = "mikrotik"
SEVERITIES = ("emergency", "alert", "critical", "error", "warning",
              "notice", "informational", "debug")
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
BSD_TIME = re.compile(
    r"(?P<month>[A-Z][a-z]{2}) +(?P<day>\d{1,2}) "
    r"(?P<time>\d{2}:\d{2}:\d{2}) "
)
ISO_TIME = re.compile(r"(?P<time>\d{4}-\d{2}-\d{2}T\S+) ")
RFC5424 = re.compile(
    r"1 (?P<time>\S+) (?P<host>\S+) (?P<app>\S+) (?P<proc>\S+) (?P<msgid>\S+) "
    r'(?P<sd>-|(?:\[(?:[^\]"\\]|"(?:\\.|[^"\\])*")*\])+)(?: (?P<message>.*))?'
)
TOPICS = re.compile(r"(?P<topics>[\w-]+(?:,[\w-]+)*):? (?P<message>.+)")
LOGIN = re.compile(
    r"(?:(?:login failure for user (?P<failed>.+?))|"
    r"(?:user (?P<passed>.+?) logged in)) from (?P<ip>\S+)(?: via (?P<via>\S+))?"
)
INSERT = """
INSERT INTO public.mikrotik_events (
    source, parser, record_hash, occurred_at, host, event_type, severity,
    message, username, outcome, source_ip, details, raw_line
) VALUES (
    %(source)s, %(parser)s, %(record_hash)s, COALESCE(%(occurred_at)s, now()),
    %(host)s, %(event_type)s, %(severity)s, %(message)s, %(username)s,
    %(outcome)s, %(source_ip)s, %(details)s, %(raw_line)s
)
ON CONFLICT (source, parser, record_hash) DO NOTHING
"""


def create_events_table(connection):
    connection.execute("""
        CREATE TABLE IF NOT EXISTS public.mikrotik_events (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            source text NOT NULL,
            parser text NOT NULL,
            record_hash text NOT NULL,
            occurred_at timestamptz NOT NULL,
            received_at timestamptz NOT NULL DEFAULT now(),
            host text,
            event_type text NOT NULL,
            severity text,
            message text NOT NULL,
            username text,
            outcome text,
            source_ip inet,
            details jsonb NOT NULL,
            raw_line text NOT NULL,
            UNIQUE (source, parser, record_hash)
        )
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS mikrotik_events_time_idx
        ON public.mikrotik_events (occurred_at DESC, id DESC)
    """)


MIGRATIONS = (create_events_table,)


def adapt(event):
    from psycopg.types.json import Jsonb

    return {**event, "details": Jsonb(event["details"])}


def iso_timestamp(value):
    timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if timestamp.utcoffset() is None:
        # Match BSD timestamps, which use the collector's local timezone.
        return timestamp.astimezone()
    return timestamp


def bsd_timestamp(match):
    now = datetime.now().astimezone()
    month = MONTHS.index(match["month"]) + 1
    clock = datetime.strptime(match["time"], "%H:%M:%S").time()
    # Try previous years as needed for Feb 29 and December-to-January backfills.
    for year in range(now.year, now.year - 9, -1):
        try:
            date = datetime(year, month, int(match["day"]), clock.hour,
                            clock.minute, clock.second).astimezone()
        except ValueError:
            continue
        if date <= now + timedelta(days=1):
            return date
    raise ValueError("invalid BSD syslog date")


def cef_timestamp(value):
    if not value:
        return None
    try:
        if value.isascii() and value.isdecimal():
            seconds, milliseconds = divmod(int(value), 1000)
            return datetime.fromtimestamp(seconds, timezone.utc) + timedelta(milliseconds=milliseconds)
        return iso_timestamp(value)
    except (ValueError, OverflowError, OSError):
        return None


def split_header(line):
    if line.startswith("CEF:"):
        return None, None, None, None, line
    header = re.fullmatch(r"<(?P<priority>\d{1,3})>(?P<body>.+)", line)
    if header is None or int(header["priority"]) > 191:
        raise ValueError("expected a RouterOS CEF or syslog record")
    priority = int(header["priority"])
    body = header["body"]
    if body.startswith("CEF:"):
        return priority, None, None, None, body
    if match := RFC5424.fullmatch(body):
        timestamp = iso_timestamp(match["time"]) if match["time"] != "-" else None
        return priority, timestamp, match["host"], match["app"], match["message"] or ""
    if match := BSD_TIME.match(body):
        timestamp = bsd_timestamp(match)
    elif match := ISO_TIME.match(body):
        timestamp = iso_timestamp(match["time"])
    else:
        raise ValueError("expected a syslog timestamp")
    rest = body[match.end():]
    if rest.startswith("CEF:") or re.match(r"[\w-]+,[\w-]+", rest):
        return priority, timestamp, None, None, rest
    host, separator, message = rest.partition(" ")
    if not host or not separator:
        raise ValueError("expected a syslog host and message")
    return priority, timestamp, host, None, message.lstrip()


def parse(line):
    priority, timestamp, host, app, body = split_header(line)
    severity = SEVERITIES[priority % 8] if priority is not None else None
    if body.startswith("CEF:"):
        event = parse_payload(body[4:])
        extensions = event["details"]["extensions"]
        extension_time = cef_timestamp(extensions.get("rt"))
        timestamp_source = "ingestion"
        if extension_time is not None:
            timestamp_source = "cef_rt"
        elif timestamp is not None:
            timestamp_source = "syslog"
        event.update(
            occurred_at=extension_time or timestamp,
            host=extensions.get("deviceHostName") or (host if host != "-" else None),
            username=event["username"] or extensions.get("suser"),
        )
        event["details"].update(
            format="cef", syslog_priority=priority, app=app,
            timestamp_source=timestamp_source,
        )
        return event

    topics = []
    message = body
    if match := TOPICS.fullmatch(body):
        candidate = match["topics"].split(",")
        if len(candidate) > 1 or body.startswith(match["topics"] + ":"):
            topics = candidate
            message = match["message"]
    username = outcome = source_ip = None
    event_type = topics[0] if topics else app if app and app != "-" else "syslog"
    if login := LOGIN.fullmatch(message):
        username = login["failed"] or login["passed"]
        outcome = "failure" if login["failed"] else "success"
        event_type = "login"
        try:
            source_ip = str(ipaddress.ip_address(login["ip"]))
        except ValueError:
            pass
    return {
        "occurred_at": timestamp,
        "host": host if host != "-" else None,
        "event_type": event_type,
        "severity": severity,
        "message": message,
        "username": username,
        "outcome": outcome,
        "source_ip": source_ip,
        "details": {
            "format": "syslog",
            "syslog_priority": priority,
            "topics": topics,
            "app": app,
            "timestamp_source": "syslog" if timestamp is not None else "ingestion",
        },
    }
