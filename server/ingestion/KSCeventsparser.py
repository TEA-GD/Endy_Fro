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

MESSAGE_LABELS = (
    "Пользователь", "Компонент", "Описание результата", "Название", "Объект",
    "Тип объекта", "Название объекта", "Дополнительно", "Подозрительный", "Дата выпуска баз",
)
WEB_CONTROL_LABELS = (
    "Тип события", "Приложение", "Путь к приложению", "ID процесса",
    "Запрашиваемый веб-адрес", "Результат", "Правило", "Категория содержания",
    "Источник категории содержания", "Маска адреса",
)
LABEL_PATTERN = "|".join(map(re.escape, MESSAGE_LABELS + WEB_CONTROL_LABELS))
# Treat a literal backslash-n as a delimiter only before a known label:
# a Windows account or path can contain the same sequence.
MESSAGE_BREAK = re.compile(
    rf"\r\n?|\n|\\r\\n|#015#012|#012|\\n(?=[^\S\r\n]*(?:{LABEL_PATTERN})\s*\\?:)"
)
KNOWN_FIELD = re.compile(rf"(?:^|(?<=\s))(?P<label>{LABEL_PATTERN})[^\S\r\n]*\\?:[^\S\r\n]*")
USER_STATUS = re.compile(r"(?P<account>.+?)\s+\((?P<status>[^()]+)\)$")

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


def parse_body(lines):
    body = {}
    for line in lines:
        line = line.lstrip().lstrip("\ufeff").lstrip()
        fields = list(KNOWN_FIELD.finditer(line))
        prefix = line[:fields[0].start()] if fields else line
        label, separator, value = prefix.partition(": ")
        if separator:
            body.setdefault(label.strip(), []).append(value.replace(r"\:", ":").strip())
        for index, field in enumerate(fields):
            end = fields[index + 1].start() if index + 1 < len(fields) else len(line)
            value = line[field.end():end].replace(r"\:", ":").strip()
            body.setdefault(field["label"], []).append(value)
    return body


def user_identity(body):
    values = body.get("Пользователь") or []
    if not values or not values[0].strip():
        return {}
    account = values[0].strip()
    if account.startswith('"') and account.endswith('"'):
        account = account[1:-1].strip()

    status = None
    if match := USER_STATUS.fullmatch(account):
        account, status = match["account"], match["status"]
    domain, separator, username = account.partition("\\")
    if not separator:
        domain, username = None, domain
    return {"domain": domain or None, "username": username or None, "status": status}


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

    message_lines = MESSAGE_BREAK.split(match["message"] or "")
    body = parse_body(message_lines)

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
            "user_identity": user_identity(body),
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


def repair_message_details(connection):
    from psycopg.types.json import Jsonb

    # Keep old receivers from inserting rows between the backfill and the schema change.
    connection.execute("LOCK TABLE public.ksc_events IN ACCESS EXCLUSIVE MODE")
    # Repair old bodies from the stored message, including escaped separators.
    # A server-side cursor bounds memory while updates run in the same transaction.
    with connection.cursor(name="ksc_message_backfill") as events, connection.cursor() as updates:
        events.execute("SELECT id, message, details FROM public.ksc_events")
        while rows := events.fetchmany(500):
            batch = []
            for event_id, message, details in rows:
                body = {**details.get("body", {}), **parse_body(MESSAGE_BREAK.split(message))}
                repaired = {**details, "body": body}
                identity = user_identity(body)
                if identity:
                    repaired["user_identity"] = identity
                if repaired != details:
                    batch.append((Jsonb(repaired), event_id))
            if batch:
                updates.executemany("UPDATE public.ksc_events SET details = %s WHERE id = %s", batch)


def add_user_identity_columns(connection):
    repair_message_details(connection)
    connection.execute("""
        ALTER TABLE public.ksc_events
            ADD COLUMN "Домен" text
                GENERATED ALWAYS AS (details #>> '{user_identity,domain}') STORED,
            ADD COLUMN "Имя пользователя" text
                GENERATED ALWAYS AS (details #>> '{user_identity,username}') STORED,
            ADD COLUMN "Статус пользователя" text
                GENERATED ALWAYS AS (details #>> '{user_identity,status}') STORED
    """)


def add_web_control_columns(connection):
    repair_message_details(connection)
    connection.execute("""
        ALTER TABLE public.ksc_events
            ADD COLUMN "Тип события" text
                GENERATED ALWAYS AS (details #>> '{body,Тип события,0}') STORED,
            ADD COLUMN "Приложение" text
                GENERATED ALWAYS AS (details #>> '{body,Приложение,0}') STORED,
            ADD COLUMN "Путь к приложению" text
                GENERATED ALWAYS AS (details #>> '{body,Путь к приложению,0}') STORED,
            ADD COLUMN "ID процесса" text
                GENERATED ALWAYS AS (details #>> '{body,ID процесса,0}') STORED,
            ADD COLUMN "Запрашиваемый веб-адрес" text
                GENERATED ALWAYS AS (details #>> '{body,Запрашиваемый веб-адрес,0}') STORED,
            ADD COLUMN "Результат" text
                GENERATED ALWAYS AS (details #>> '{body,Результат,0}') STORED,
            ADD COLUMN "Правило" text
                GENERATED ALWAYS AS (details #>> '{body,Правило,0}') STORED,
            ADD COLUMN "Категория содержания" text
                GENERATED ALWAYS AS (details #>> '{body,Категория содержания,0}') STORED,
            ADD COLUMN "Источник категории содержания" text
                GENERATED ALWAYS AS (details #>> '{body,Источник категории содержания,0}') STORED,
            ADD COLUMN "Маска адреса" text
                GENERATED ALWAYS AS (details #>> '{body,Маска адреса,0}') STORED
    """)


MIGRATIONS = (
    create_events_table, add_message_columns, add_user_identity_columns, add_web_control_columns,
)


def adapt(event):
    from psycopg.types.json import Jsonb

    return {**event, "details": Jsonb(event["details"])}
