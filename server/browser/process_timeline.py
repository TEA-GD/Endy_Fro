"""Render daily process intervals based on recorded lifetime evidence."""

from datetime import datetime, time, timedelta, timezone


REPORT_TZ = timezone(timedelta(hours=3))


def day_bounds(day):
    start = datetime.combine(day, time.min, REPORT_TZ)
    return start, start + timedelta(days=1)


def process_lines(records, columns, day):
    start, end = day_bounds(day)
    step = timedelta(minutes=30)
    lines = []
    for values in records:
        row = dict(zip(columns, values, strict=True))
        launched = row["started_at"]
        last_seen = row["last_seen_at"]
        ended = row["ended_at"]
        active_until = ended or last_seen
        uncertain_until = row["first_missing_at"] or end
        slots = []
        for index in range(48):
            left = start + index * step
            right = left + step
            overlaps = launched < right and active_until > left
            instant = launched == active_until and left <= launched < right
            if overlaps or instant:
                slots.append("online")
            elif not ended and active_until < right and uncertain_until > left:
                slots.append("unknown")
            else:
                slots.append("offline")
        lines.append({**row, "slots": slots})
    return lines


def event_strip(connection, host, day, tables=()):
    """Independent of the lifetime parser. Never infer runtime between samples."""
    import psycopg
    start, end = day_bounds(day)
    try:
        with connection.transaction():
            rows = connection.execute("""
                SELECT floor(extract(epoch FROM (occurred_at - %s::timestamptz))/300)::int,
                       CASE event_type WHEN 'INPUT_5M_1' THEN 1 WHEN 'INPUT_5M_0' THEN 0 END,
                       count(*), max(occurred_at),
                       max(occurred_at) FILTER (WHERE event_type = 'PROCESS_CONTEXT')
                FROM public.agent_events
                WHERE lower(host) = lower(%s) AND occurred_at >= %s AND occurred_at < %s
                  AND (nullif(trim(process_name), '') IS NOT NULL OR process_id IS NOT NULL
                       OR event_type IN ('PROCESS_CONTEXT','PROCESS_START','PROCESS_EXIT','INPUT_5M_0','INPUT_5M_1'))
                GROUP BY 1, 2 ORDER BY 1
            """, (start, host, start, end)).fetchall()
    except psycopg.errors.QueryCanceled:
        return {"timeout": True}
    counts, inputs = {}, {}
    latest = snapshot = None
    for index, bit, count, last, context_at in rows:
        if bit is not None:
            inputs[index] = max(bit, inputs.get(index, 0))
            continue
        slot = index // 6
        counts[slot] = counts.get(slot, 0) + count
        latest = last
        if context_at:
            snapshot = context_at
    if any(t[:2] == ("public", "input_activity") for t in tables):
        with connection.transaction():
            for stamp, bit in connection.execute("""
                SELECT interval_start, activity FROM public.input_activity
                WHERE host=lower(%s) AND interval_start >= %s AND interval_start < %s
            """, (host, start, end)):
                index = int((stamp-start).total_seconds()//300)
                inputs[index] = max(bit, inputs.get(index, 0))
    return {"counts": counts, "latest": latest, "snapshot": snapshot, "inputs": inputs}
