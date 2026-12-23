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
