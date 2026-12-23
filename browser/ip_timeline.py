"""UTC daily remote TCP observations, scoped to the selected Watcher host."""

from datetime import date, datetime, timezone

import psycopg
from flask import abort, render_template, request
from process_timeline import day_bounds


# A disconnection is evidence of disappearance, not an active connection.
BASE = """
    SELECT id, occurred_at AT TIME ZONE 'UTC' AS stamp, destination_ip AS peer,
           destination_port AS port, source_ip, source_port, process_name, process_id,
           event_type, CASE details->>'CONNECTION_DIRECTION'
             WHEN 'incoming' THEN 'Входящее'
             WHEN 'outgoing' THEN 'Исходящее'
             ELSE 'Неизвестно' END AS direction
    FROM public.agent_events
    WHERE lower(host) = lower(%(host)s)
      AND occurred_at >= %(start)s AND occurred_at < %(end)s
      AND protocol = 'TCP' AND destination_ip IS NOT NULL
      AND destination_ip NOT IN ('', '*', '::', '0.0.0.0')
      AND event_type IN ('ACTIVE_AT_START','TCP_CONNECTED','TCP_SNAPSHOT','TCP_DISCONNECTED')
"""
SUMMARY = """
    SELECT peer, port, direction, min(stamp), max(stamp),
           count(*) FILTER (WHERE event_type = 'TCP_CONNECTED'),
           array_agg(DISTINCT floor(extract(epoch FROM stamp::time) / 1800)::int)
    FROM (""" + BASE + """) AS observations
    WHERE event_type <> 'TCP_DISCONNECTED'
    GROUP BY peer, port, direction
    ORDER BY max(stamp) DESC, peer, port, direction
"""
DETAIL = """
    SELECT stamp, event_type, direction, source_ip, source_port, port, process_name, process_id
    FROM (""" + BASE + """) AS observations
    WHERE peer = %(peer)s
    ORDER BY stamp, id LIMIT 101 OFFSET %(offset)s
"""


def ip_view(connection, tables, database, page):
    if not any(row[:2] == ("public", "agent_events") for row in tables):
        abort(404)
    host = request.args.get("computer", "").strip()
    peer = request.args.get("peer", "").strip()
    if any(len(value) > 200 or "\x00" in value for value in (host, peer)):
        abort(400)
    try:
        raw = request.args.get("day")
        day = date.fromisoformat(raw) if raw else datetime.now(timezone.utc).date()
        start, end = day_bounds(day)
    except (ValueError, OverflowError):
        abort(400)
    params = dict(host=host, start=start, end=end, peer=peer, offset=(page - 1) * 100)
    rows, hosts, warning = [], [], None
    try:
        with connection.transaction():
            if host:
                rows = connection.execute(DETAIL if peer else SUMMARY, params).fetchall()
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
                           ip_rows=rows[:100] if peer else rows, page=page, has_next=len(rows)>100)
