"""Per-PC input observations. No account identity or unobserved zeroes."""
from datetime import date, datetime, timedelta

from flask import abort, render_template, request
from psycopg import errors
from process_timeline import REPORT_TZ, day_bounds


def activity_view(db, tables, database):
    host = request.args.get("computer", "").strip().lower()
    period = request.args.get("period", "day")
    if len(host) > 120 or "\x00" in host or period not in ("day", "week", "month"):
        abort(400)
    now = datetime.now(REPORT_TZ)
    try:
        day = date.fromisoformat(request.args.get("day") or now.date().isoformat())
        first = day
        if period == "week":
            first -= timedelta(days=day.weekday())
        elif period == "month":
            first = day.replace(day=1)
        stop = ((first + timedelta(days=32)).replace(day=1) if period == "month"
                else first + timedelta(days=7 if period == "week" else 1))
        start, end = day_bounds(first)[0], day_bounds(stop)[0]
    except (ValueError, OverflowError):
        abort(400)
    days = [first + timedelta(days=i) for i in range((stop-first).days)]
    elapsed = max(0, int((min(now, end)-start).total_seconds()//300))
    ctx = dict(input_view=True, tables=tables, database=database, host=host, day=day,
               period=period, days=days, elapsed=elapsed, hosts=[], cells={}, ones=0, zeros=0)
    if not any(t[:2] == ("public", "input_activity") for t in tables):
        ctx["notice"] = "Таблица public.input_activity не установлена или нет доступа на чтение."
    else:
        try:
            with db.transaction():
                db.execute("SET LOCAL statement_timeout = '15s'")
                if not host:
                    ctx["hosts"] = db.execute("""
                        SELECT host, sum(activity), count(*)-sum(activity), max(interval_start)
                        FROM public.input_activity WHERE interval_start >= %s AND interval_start < %s
                        GROUP BY host ORDER BY host
                    """, (start, end)).fetchall()
                else:
                    rows = db.execute("""
                        SELECT interval_start, activity FROM public.input_activity
                        WHERE host=%s AND interval_start >= %s AND interval_start < %s
                    """, (host, start, end)).fetchall()
                    cells = {int((ts-start).total_seconds()//300): bit for ts, bit in rows}
                    ctx.update(cells=cells, ones=sum(cells.values()), zeros=len(cells)-sum(cells.values()))
        except errors.QueryCanceled:
            ctx["notice"] = "Превышено время запроса. Укажите точное имя ПК или выберите день."
    return render_template("index.html", **ctx)
