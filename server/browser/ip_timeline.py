"""UTC+3 daily remote TCP and UDP observations, scoped to the selected Watcher host."""

from datetime import date, datetime

import psycopg
from psycopg import sql
from flask import abort, render_template, request
from process_timeline import REPORT_TZ, day_bounds, event_strip


# A disconnection is evidence of disappearance, not an active connection.
PROGRAM = "coalesce(nullif(trim(process_name), ''), nullif(trim(executable), ''))"
REMOTE = """destination_ip IS NOT NULL
      AND destination_ip NOT IN ('', '*', '::', '0.0.0.0')
      AND ((protocol = 'TCP' AND event_type IN
            ('ACTIVE_AT_START','TCP_CONNECTED','TCP_SNAPSHOT','TCP_DISCONNECTED'))
        OR (protocol = 'UDP' AND event_type IN
            ('UDP_ENDPOINT_AT_START','UDP_ENDPOINT_OPENED','UDP_SNAPSHOT','UDP_ENDPOINT_CLOSED')))
"""
BASE = f"""
    SELECT id, occurred_at, protocol, occurred_at AT TIME ZONE INTERVAL '+03:00' AS stamp, destination_ip AS peer,
           destination_port AS port, source_ip, source_port, nullif(trim(executable), '') AS path, {PROGRAM} AS process_name, process_id,
           event_type, CASE details->>'CONNECTION_DIRECTION'
             WHEN 'incoming' THEN 'Входящее'
             WHEN 'outgoing' THEN 'Исходящее'
             ELSE 'Неизвестно' END AS direction
    FROM public.agent_events
    WHERE lower(host) = lower(%(host)s)
      AND occurred_at >= %(start)s AND occurred_at < %(end)s
      AND ({REMOTE})
"""
SUMMARY = """
    SELECT peer, port, direction, min(stamp), max(stamp),
           count(*) FILTER (WHERE event_type = 'TCP_CONNECTED'),
           array_agg(DISTINCT floor(extract(epoch FROM stamp::time) / 1800)::int),
           array_agg(DISTINCT concat_ws(' · ', process_name, nullif(path, process_name))
                     ORDER BY concat_ws(' · ', process_name, nullif(path, process_name))) FILTER (WHERE process_name IS NOT NULL)
    FROM (""" + BASE + """) AS observations
    WHERE protocol = 'TCP' AND event_type <> 'TCP_DISCONNECTED'
    GROUP BY peer, port, direction
    ORDER BY max(stamp) DESC, peer, port, direction
"""
BATCH = 1000
DETAIL = """
    SELECT stamp, protocol, peer, port, direction, source_ip, source_port,
           event_type, process_name, path, process_id, id
    FROM (""" + BASE + """) AS observations
    WHERE (%(peer)s = '' OR peer = %(peer)s)
"""
LIFETIMES = f"""
    UNION ALL
    SELECT process_name, process_id, a, b, false, NULL::text, slot, path, creator, owner_name
    FROM (
        SELECT {PROGRAM} AS process_name, process_id, nullif(trim(executable), '') AS path,
               nullif(trim(started_by), '') AS creator, nullif(trim(running_as), '') AS owner_name,
               greatest(started_at, %(start)s) AT TIME ZONE INTERVAL '+03:00' AS a,
               least(coalesce(ended_at, last_seen_at), %(end)s - interval '1 microsecond')
                   AT TIME ZONE INTERVAL '+03:00' AS b
        FROM public."Processlifetimes"
        WHERE lower(host) = lower(%(host)s) AND started_at < %(end)s
          AND coalesce(ended_at, last_seen_at) >= %(start)s
    ) lifetimes
    CROSS JOIN LATERAL generate_series(
        floor(extract(epoch FROM a::time)/1800)::int,
        floor(extract(epoch FROM greatest(a, b - interval '1 microsecond')::time)/1800)::int
    ) AS slot
"""


def process_groups(with_lifetimes):
    # Point observations occupy exactly one slot. Only intervals need expansion.
    return f"""
    WITH evidence(process_name, process_id, a, b, raw, peer, slot, path, creator, owner_name) AS (
        SELECT {PROGRAM}, process_id, occurred_at AT TIME ZONE INTERVAL '+03:00',
               occurred_at AT TIME ZONE INTERVAL '+03:00', true,
               CASE WHEN ({REMOTE}) AND (%(peer)s = '' OR destination_ip = %(peer)s)
                    THEN destination_ip END,
               floor(extract(epoch FROM (occurred_at - %(start)s::timestamptz))/1800)::int,
               nullif(trim(executable), ''), NULL::text, NULL::text
        FROM public.agent_events
        WHERE lower(host) = lower(%(host)s)
          AND occurred_at >= %(start)s AND occurred_at < %(end)s
          AND ({PROGRAM} IS NOT NULL OR process_id IS NOT NULL
               OR destination_ip NOT IN ('', '*', '::', '0.0.0.0'))
    """ + (LIFETIMES if with_lifetimes else "") + """
    )
    SELECT lower(coalesce(trim(process_name), '')) AS name,
           count(peer), count(DISTINCT peer), count(DISTINCT process_id),
           min(a), max(b), array_agg(DISTINCT slot),
           array_agg(DISTINCT slot) FILTER (WHERE raw), max(a) FILTER (WHERE raw),
           array_agg(DISTINCT path ORDER BY path) FILTER (WHERE path IS NOT NULL),
           array_agg(DISTINCT creator ORDER BY creator) FILTER (WHERE creator IS NOT NULL),
           array_agg(DISTINCT owner_name ORDER BY owner_name) FILTER (WHERE owner_name IS NOT NULL)
    FROM evidence
    GROUP BY 1
    HAVING %(peer)s = '' OR count(peer) > 0
    ORDER BY name
    """


ORDER = " ORDER BY occurred_at, id"
HEADERS = ("Время UTC+3", "Протокол", "Удалённый IP", "Удалённый порт", "Направление",
           "Локальный IP", "Локальный порт", "Событие", "Программа / процесс", "Полный путь", "PID", "ID")


def ip_view(connection, tables, database, csv_download):
    if not any(row[:2] == ("public", "agent_events") for row in tables):
        abort(404)
    host = request.args.get("computer", "").strip()
    peer = request.args.get("peer", "").strip()
    if any(len(value) > 200 or "\x00" in value for value in (host, peer)):
        abort(400)
    try:
        raw = request.args.get("day")
        day = date.fromisoformat(raw) if raw else datetime.now(REPORT_TZ).date()
        start, end = day_bounds(day)
    except (ValueError, OverflowError):
        abort(400)
    summary = request.args.get("mode") == "summary" and not peer
    params = dict(host=host, start=start, end=end, peer=peer)
    grouped = request.args.get("mode") == "processes"
    process = request.args.get("program") if not (summary or grouped) else None
    query = DETAIL
    if process is not None:
        if "\x00" in process:
            abort(400)
        params["program"] = process
        query += " AND lower(coalesce(trim(process_name), '')) = lower(%(program)s)"
    export_query = query + ORDER
    cursor = request.args.get("after")
    next_cursor = None
    if cursor and not summary:
        try:
            stamp, event_id = cursor.split("|")
            params["after"] = datetime.fromisoformat(stamp).replace(tzinfo=REPORT_TZ)
            params["last_id"] = int(event_id)
            if not start <= params["after"] < end or not 0 < params["last_id"] < 2**63:
                abort(400)
        except ValueError:
            abort(400)
        query += " AND (occurred_at, id) > (%(after)s, %(last_id)s)"
    if host and request.args.get("export") == "csv":
        return csv_download(connection, sql.SQL(export_query), params, HEADERS,
                            f"connections-{day}.csv")
    strip = None
    rows, hosts, warning = [], [], None
    try:
        with connection.transaction():
            if host and grouped:
                connection.execute("SET LOCAL jit = off")
                strip = event_strip(connection, host, day, tables)
                connection.execute("SET LOCAL statement_timeout = '15s'")
                available = any(row[:2] == ("public", "Processlifetimes") for row in tables)
                rows = connection.execute(process_groups(available), params).fetchall()
            elif host and summary:
                rows = connection.execute(SUMMARY, params).fetchall()
            elif host:
                rows = connection.execute(query + ORDER + " LIMIT %(take)s",
                                          {**params, "take": BATCH + 1}).fetchall()
                if len(rows) > BATCH:
                    rows.pop()
                    next_cursor = f"{rows[-1][0].isoformat()}|{rows[-1][-1]}"
            else:
                hosts = connection.execute("""
                    SELECT DISTINCT host FROM public.agent_events
                    WHERE occurred_at >= %(start)s AND occurred_at < %(end)s ORDER BY host
                """, params).fetchall()
    except psycopg.errors.QueryCanceled:
        warning = ("Запрос занял слишком много времени. Повторите попытку."
                   if host else "Введите имя компьютера вручную.")
    return render_template("index.html", tables=tables, database=database, ip_view=True,
                           computer=host, day=day, peer=peer, ip_hosts=hosts, warning=warning,
                           strip=strip, grouped=grouped, program_filter=process,
                           ip_rows=rows, summary=summary, cursor=cursor, next_cursor=next_cursor)
