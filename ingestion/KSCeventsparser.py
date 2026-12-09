import ipaddress
import re
from datetime import datetime

NAME = "KSCeventsparser"
HEADER = re.compile(
    r'^<(?P<priority>\d{1,3})>1 (?P<timestamp>\S+) (?P<host>\S+) '
    r'(?P<app>\S+) (?P<process>\S+) (?P<event>\S+) '
    r'\[event@23668(?P<attrs>(?: [^=\s"\[\]]+="(?:\\.|[^"\\])*")*)\]'
    r'(?: (?P<message>.*))?$'
)
PARAMETER = re.compile(r' ([^=\s"\[\]]+)="((?:\\.|[^"\\])*)"')
STRUCTURED_ESCAPE = re.compile(r'\\(["\\\]:])')

INSERT = """
INSERT INTO public.ksc_events (
    source, record_hash, occurred_at, syslog_priority, host, application,
    event_code, event_name, category, endpoint_name, endpoint_ip, group_name,
    ksc_server, message, details, raw_line
) VALUES (
    %(source)s, %(record_hash)s, %(occurred_at)s, %(syslog_priority)s,
    %(host)s, %(application)s, %(event_code)s, %(event_name)s, %(category)s,
    %(endpoint_name)s, %(endpoint_ip)s, %(group_name)s, %(ksc_server)s,
    %(message)s, %(details)s, %(raw_line)s
)
ON CONFLICT (source, record_hash) DO NOTHING
"""


def parse(line):
    match = HEADER.fullmatch(line)
    if not match:
        raise ValueError("expected a Kaspersky syslog event with event@23668 data")

    timestamp = datetime.fromisoformat(match["timestamp"].replace("Z", "+00:00"))
    priority = int(match["priority"])
    if timestamp.utcoffset() is None or priority > 191:
        raise ValueError("invalid syslog timezone or priority")

    attrs = {
        key: STRUCTURED_ESCAPE.sub(r"\1", value)
        for key, value in PARAMETER.findall(match["attrs"])
    }
    endpoint_ip = None
    if attrs.get("hip") and "%" not in attrs["hip"]:
        try:
            endpoint_ip = str(ipaddress.ip_address(attrs["hip"]))
        except ValueError:
            pass

    # Kaspersky writes literal escape sequences between body fields.
    message_lines = (match["message"] or "").split(r"\r\n")
    body = {}
    for message_line in message_lines:
        label, separator, value = message_line.partition(": ")
        if separator:
            body.setdefault(label, []).append(value.replace(r"\:", ":"))

    return {
        "occurred_at": timestamp,
        "syslog_priority": priority,
        "host": match["host"],
        "application": match["app"],
        "event_code": attrs.get("et") or match["event"],
        "event_name": attrs.get("etdn"),
        "category": attrs.get("tdn"),
        "endpoint_name": attrs.get("hdn"),
        "endpoint_ip": endpoint_ip,
        "group_name": attrs.get("gn"),
        "ksc_server": attrs.get("kscfqdn"),
        "message": "\n".join(message_lines),
        "details": {
            "structured_data": attrs,
            "body": body,
            "syslog_message_id": match["event"],
            "syslog_process_id": match["process"],
        },
    }


def create_events_table(connection):
    connection.execute("""
        CREATE TABLE IF NOT EXISTS public.ksc_events (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            source text NOT NULL,
            record_hash text NOT NULL,
            occurred_at timestamptz NOT NULL,
            syslog_priority smallint NOT NULL,
            host text NOT NULL,
            application text NOT NULL,
            event_code text NOT NULL,
            event_name text,
            category text,
            endpoint_name text,
            endpoint_ip inet,
            group_name text,
            ksc_server text,
            message text NOT NULL,
            details jsonb NOT NULL,
            raw_line text NOT NULL,
            UNIQUE (source, record_hash)
        )
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS ksc_events_time_idx
        ON public.ksc_events (occurred_at DESC, id DESC)
    """)


def add_message_columns(connection):
    # The parser preserves every occurrence under details.body.
    connection.execute("""
        ALTER TABLE public.ksc_events
            ADD COLUMN "Пользователь" text
                GENERATED ALWAYS AS (details #>> '{body,Пользователь,0}') STORED,
            ADD COLUMN "Компонент" text
                GENERATED ALWAYS AS (details #>> '{body,Компонент,0}') STORED,
            ADD COLUMN "Описание результата" text
                GENERATED ALWAYS AS (details #>> '{body,Описание результата,0}') STORED,
            ADD COLUMN "Название" text
                GENERATED ALWAYS AS (details #>> '{body,Название,0}') STORED,
            ADD COLUMN "Объект" text
                GENERATED ALWAYS AS (details #>> '{body,Объект,0}') STORED,
            ADD COLUMN "Тип объекта" text
                GENERATED ALWAYS AS (details #>> '{body,Тип объекта,0}') STORED,
            ADD COLUMN "Название объекта" text
                GENERATED ALWAYS AS (details #>> '{body,Название объекта,0}') STORED,
            ADD COLUMN "Дополнительно" text
                GENERATED ALWAYS AS (details #>> '{body,Дополнительно,0}') STORED,
            ADD COLUMN "Подозрительный" text
                GENERATED ALWAYS AS (details #>> '{body,Подозрительный,0}') STORED,
            ADD COLUMN "Дата выпуска баз" text
                GENERATED ALWAYS AS (details #>> '{body,Дата выпуска баз,0}') STORED
    """)


MIGRATIONS = (create_events_table, add_message_columns)


def adapt(event):
    from psycopg.types.json import Jsonb

    return {**event, "details": Jsonb(event["details"])}
