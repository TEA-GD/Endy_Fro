"""Read-only local-day investigation across Endy's original event tables."""
from datetime import date, datetime, timedelta

from flask import abort, render_template, request
from psycopg import errors, sql

from device_events import text_field
from process_timeline import REPORT_TZ, day_bounds

SOURCES = {"agent_events": "Агент", "2FA": "2FA", "ksc_events": "Kaspersky",
           "mikrotik_events": "MikroTik", "endy_mail_log": "Почта"}
SIZE = 250
HEADERS = ("Время UTC+3", "Источник", "ID", "Узел", "Учётная запись",
           "Событие", "Подробности", "Адрес", "Назначение")


def source_query(table, columns):
    def field(*names):
        return text_field(columns, names)

    mail = table == "endy_mail_log"
    kind = field("event_type", "Тип события", "event_name", "event_code")
    if mail:
        kind = sql.SQL("CASE WHEN external THEN 'Внешнее письмо' ELSE 'Письмо' END")
        info = sql.SQL("concat_ws(' ', sender, '→', recipients, nullif(files::text, '[]'))")
    elif table == "agent_events":
        info = sql.SQL("concat_ws(' · ', {}, {}, {}, {}, {}, {})").format(
            field("process_name"), field("executable"), field("process_id"),
            field("protocol"), field("message"), field("outcome"))
    else:
        info = sql.SQL("concat_ws(' · ', {}, {}, {}, {})").format(
            field("outcome"), field("severity"), field("event_code"), field("message"))
    if table == "ksc_events" and {"ksc_count", "ksc_last_at"} <= columns.keys():
        info = sql.SQL("""concat_ws(' · ', CASE WHEN ksc_count > 1 THEN
            concat('Повторов всего: ', ksc_count, ' · Последнее: ',
                   to_char(ksc_last_at, 'HH24:MI:SS'), ' UTC+3') END, {})""").format(info)
    return sql.SQL("""
        SELECT {} AS ts, {}::text AS src, id, {} AS pc, {} AS account,
               {} AS kind, {} AS info, {} AS addr,
               concat_ws(' ', {}, {}) AS dest
        FROM public.{}
    """).format(sql.Identifier("logged_at" if mail else "occurred_at"), sql.Literal(SOURCES[table]),
                field("endpoint_name", "shost", "host", "computer_name"),
                field("recipients", "username", "Пользователь", "Имя пользователя",
                      "duser", "suser", "account", "user_name"),
                kind, info, field("endpoint_ip", "source_ip"),
                field("destination_ip", "dst"), field("destination_port"), sql.Identifier(table))


def investigation(db, tables, database, visible_columns, csv_download):
    args = request.args
    yesterday = datetime.now(REPORT_TZ).date() - timedelta(days=1)
    try:
        day = date.fromisoformat(args.get("day") or str(yesterday))
        start, end = day_bounds(day)
    except (ValueError, OverflowError):
        abort(400)
    hour = args.get("hour", "")
    if hour:
        if hour not in {str(i) for i in range(24)}:
            abort(400)
        start += timedelta(hours=int(hour))
        end = start + timedelta(hours=1)
    choice = args.get("source", "")
    host, term = (args.get(k, "").strip() for k in ("computer", "q"))
    if choice and choice not in SOURCES or len(host) > 200 or "\x00" in host:
        abort(400)
    params = dict(start=start, end=end, host=host, term=term, take=SIZE+1)
    export = args.get("export") == "csv"
    cursor = args.get("after") if not export else None
    if cursor:
        try:
            stamp, label, number = cursor.split("|")
            at = datetime.fromisoformat(stamp)
            if (at.tzinfo is None or not start <= at < end or label not in SOURCES.values()
                    or not 0 < int(number) < 2**63):
                abort(400)
            params.update(at=at, label=label, number=int(number))
        except (ValueError, OverflowError):
            abort(400)

    context = dict(investigation=True, tables=tables, database=database, day=day,
                   yesterday=yesterday, sources=SOURCES, choice=choice, host=host,
                   search=term, hour=hour, links=dict(hour=hour, view="investigation", day=day, computer=host,
                                           source=choice, q=term))
    queries, missing = [], []
    oids = {t: oid for schema, t, oid in tables if schema == "public"}
    for table, label in SOURCES.items():
        if choice and choice != table:
            continue
        cols = dict(db.execute(visible_columns, (oids[table],))) if table in oids else {}
        mail = table == "endy_mail_log"
        if ("id" not in cols or not cols.get("logged_at" if mail else "occurred_at")
                or mail and not {"external", "sender", "recipients", "files"} <= cols.keys()):
            missing.append(label)
            continue
        query = sql.SQL("SELECT * FROM ({}) e WHERE ts >= %(start)s AND ts < %(end)s").format(
            source_query(table, cols))
        if table == "ksc_events":
            # Match the displayed event type only. Preserve unnamed events and IOC findings.
            params["hidden_ksc"] = ["Объект поврежден", "Запущен поиск IOC", "Завершен поиск IOC",
                                    "Ошибка обновления компонента", "Серверы KSN недоступны"]
            query += sql.SQL("""
                AND translate(coalesce(kind, ''), 'ёЁ', 'еЕ') <> ALL(%(hidden_ksc)s::text[])
            """)
        if host:
            query += sql.SQL(" AND lower(pc) = lower(%(host)s)")
        if term:
            query += sql.SQL(""" AND strpos(lower(concat_ws(' ', pc, account, kind, info, addr, dest)),
                                            lower(%(term)s)) > 0""")
        queries.append(query)
    context.update(missing=missing, rows=[], totals={})
    if not queries:
        return render_template("index.html", **context)

    union = sql.SQL(" UNION ALL ")
    order = sql.SQL(' ORDER BY ts, src COLLATE "C", id')
    try:
        with db.transaction():
            db.execute("SET LOCAL statement_timeout = '20s'")
            if export:
                full = sql.SQL("SELECT * FROM ({}) all_events").format(union.join(queries))
                return csv_download(db, full + order, params, HEADERS, f"investigation-{day}.csv")
            if not cursor:
                counts = union.join(sql.SQL("SELECT src, count(*), min(ts), max(ts), extract(hour FROM ts)::int FROM ({}) s GROUP BY src, 5")
                                    .format(q) for q in queries)
                hourly = [0] * 24
                totals = context["totals"]
                for src, count, first, last, h in db.execute(counts, params):
                    hourly[h] += count
                    n, a, b = totals.get(src, (0, first, last))
                    totals[src] = (n + count, min(a, first), max(b, last))
                context["hourly"] = hourly
            after = sql.SQL(' AND (ts, src COLLATE "C", id) > (%(at)s, %(label)s, %(number)s)') if cursor else sql.SQL("")
            limit = sql.SQL(" LIMIT %(take)s")
            parts = union.join(sql.SQL("({})").format(q + after + order + limit) for q in queries)
            page = sql.SQL("SELECT * FROM ({}) combined").format(parts) + order + limit
            rows = db.execute(page, params).fetchall()
            if len(rows) > SIZE:
                rows.pop()
                stamp, label, number = rows[-1][:3]
                context["next_key"] = f"{stamp.isoformat()}|{label}|{number}"
            context.update(rows=rows, continued=bool(cursor))
    except errors.QueryCanceled:
        context["timeout"] = True
        return render_template("index.html", **context), 503
    return render_template("index.html", **context)
