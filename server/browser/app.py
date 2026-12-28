"""Read-only browser for the tables accessible to a PostgreSQL role."""

import csv
import hmac
import json
import os
import select
import subprocess
import sqlite3
from datetime import date, datetime, timedelta, timezone
from io import TextIOWrapper
from tempfile import SpooledTemporaryFile

import psycopg
from flask import Flask, Response, abort, redirect, render_template, request, send_file, url_for
from psycopg import sql
from itsdangerous import BadData, URLSafeTimedSerializer
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash
from werkzeug.utils import secure_filename

from device_events import RECENT_PER_SOURCE, history_summary, event_counts, event_sources, find_devices, ksc_group_filter, pc_activity, pc_addresses, read_events, read_events_by_source
from ip_timeline import ip_view
from investigation import investigation
from input_activity import activity_view
from web_history import web_report
from process_timeline import REPORT_TZ, day_bounds, event_strip, process_lines
from parser_schedules import INTERVALS, PARSERS, schedule_db
from operations import ENDY_UNITS, MONITORED_UNITS, database_status, folder_sizes, format_bytes, host_status, restart_unit, service_status


PAGE_SIZE = 50
SEARCH_MAX_LENGTH = 200
TIME_COLUMNS = ("occurred_at", "received_at", "forwarded_at")
DATE_TIME_FORMAT = "%Y-%m-%dT%H:%M"
CATALOG = """
SELECT n.nspname, c.relname, c.oid
FROM pg_catalog.pg_class AS c
JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p')
  AND n.nspname <> 'information_schema'
  AND left(n.nspname, 3) <> 'pg_'
  AND pg_catalog.has_schema_privilege(n.oid, 'USAGE')
  AND pg_catalog.has_table_privilege(c.oid, 'SELECT')
ORDER BY n.nspname, c.relname
"""
VISIBLE_COLUMNS = """
SELECT attname, atttypid = 'timestamptz'::regtype
FROM pg_catalog.pg_attribute
WHERE attrelid = %s AND attnum > 0 AND NOT attisdropped
  AND attname NOT IN ('raw_line', 'details', 'record_hash')
ORDER BY attnum
"""
PRIMARY_KEY = """
SELECT a.attname
FROM pg_catalog.pg_index AS i
CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum, position)
JOIN pg_catalog.pg_attribute AS a ON a.attrelid = i.indrelid AND a.attnum = k.attnum
WHERE i.indrelid = %s AND i.indisprimary AND k.position <= i.indnkeyatts
ORDER BY k.position
"""


def format_cell(value):
    if isinstance(value, (dict, list, bool)):
        return json.dumps(value, ensure_ascii=False)
    return value


def csv_cell(value):
    value = format_cell(value)
    # Spreadsheet programs can evaluate attacker-controlled log text as a formula.
    if isinstance(value, str) and (
        value.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠"))
        or value.startswith(("\t", "\r", "\n"))
    ):
        return "'" + value
    return value


def csv_download(connection, query, params, columns, filename):
    output = SpooledTemporaryFile(max_size=2 * 1024 * 1024, mode="w+b")
    try:
        text = TextIOWrapper(output, encoding="utf-8-sig", newline="")
        try:
            writer = csv.writer(text)
            writer.writerow(csv_cell(name) for name in columns)
            with connection.cursor(name="endy_csv_export") as rows:
                rows.execute(query, params)
                for row in rows:
                    writer.writerow(csv_cell(value) for value in row)
        finally:
            text.detach()
        output.seek(0)
        return send_file(output, mimetype="text/csv", as_attachment=True, download_name=filename)
    except BaseException:
        output.close()
        raise


ARCHIVE_COMMAND = ["/usr/bin/sudo", "-n", "/usr/local/sbin/endy-archive-admin"]


def archive_request(payload):
    result = subprocess.run(
        ARCHIVE_COMMAND,
        input=json.dumps(payload), text=True, capture_output=True, timeout=12, check=True,
    )
    return json.loads(result.stdout)


def stream_archive(key):
    process = subprocess.Popen(
        ARCHIVE_COMMAND, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )

    def close():
        process.stdout.close()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    try:
        with process.stdin as payload:
            payload.write(json.dumps({"action": "download", "file": key}).encode("ascii"))
        if not select.select([process.stdout], [], [], 12)[0]:
            raise TimeoutError("Archive helper did not respond")
        size = json.loads(process.stdout.readline(128))["size"]
        if type(size) is not int or size < 0:
            raise ValueError("Invalid archive length")
        response = Response(iter(lambda: process.stdout.read(256 * 1024), b""),
                            mimetype="application/octet-stream")
        response.content_length = size
        response.headers.set("Content-Disposition", "attachment", filename=secure_filename(key[2]))
        response.call_on_close(close)
        return response
    except BaseException:
        close()
        raise


STATUS_LABELS = {
    "active": "Работает",
    "inactive": "Остановлена",
    "failed": "Сбой",
    "activating": "Запускается",
    "deactivating": "Останавливается",
    "reloading": "Перезагружает настройки",
    "Completed": "Завершено",
    "Completed with rejected lines": "Завершено с пропущенными строками",
    "No matching archives": "Подходящие архивы не найдены",
    "Failed": "Ошибка",
    "Deleted": "Удалён",
    "File no longer exists": "Файл больше не существует",
    "Could not delete file": "Не удалось удалить файл",
    "Only archives from earlier UTC days can be deleted": "Можно удалить только архивы за прошедшие дни по UTC",
    "File changed since it was listed": "Файл изменился после загрузки списка",
    "File is in use": "Файл используется",
    "Beginning of file": "Начало файла",
    "End of file": "Конец файла",
    "Preview is unavailable for Zstandard-compressed archives.": "Предпросмотр архивов Zstandard недоступен.",
    "This file changed. Return to the archive list and open it again.": "Файл изменился. Откройте его снова из списка архивов.",
    "Could not read this archive. It may have been removed or compressed.": "Не удалось прочитать архив. Возможно, он удалён или сжат.",
}


def create_app():
    app = Flask(__name__)
    database_url = os.environ["BROWSER_DATABASE_URL"]
    username = os.environ["BROWSER_USERNAME"]
    password_hash = os.environ["BROWSER_PASSWORD_HASH"]
    if not username or not password_hash:
        raise ValueError("Set BROWSER_USERNAME and BROWSER_PASSWORD_HASH")

    admin = os.getenv("BROWSER_ADMIN_USERNAME")
    admin_hash = os.getenv("BROWSER_ADMIN_PASSWORD_HASH")
    enabled = set(os.getenv("BROWSER_RESTART_UNITS", "").split())
    parser_state = os.getenv("BROWSER_PARSER_STATE")
    archive_admin = os.getenv("BROWSER_ARCHIVE_ADMIN") == "1"
    if bool(admin) != bool(admin_hash) or admin == username:
        raise ValueError("Configure a separate admin username and password hash together")
    if not enabled.issubset(ENDY_UNITS) or (enabled and not admin):
        raise ValueError("Restart controls require an admin and allowlisted Endy service units")
    tokens = URLSafeTimedSerializer(admin_hash, salt="endy-service-restart") if admin_hash else None

    @app.before_request
    def authenticate():
        if request.endpoint == "static":
            return None
        auth = request.authorization
        admin_route = request.endpoint in {
            "admin_operations", "restart", "update_schedule", "run_all_parsers", "archive_files", "archive_preview",
            "archive_download",
        }
        if auth and auth.type == "basic":
            supplied_name = (auth.username or "").encode()
            if admin and hmac.compare_digest(supplied_name, admin.encode()):
                if check_password_hash(admin_hash, auth.password or ""):
                    return None
            if (
                not admin_route and hmac.compare_digest(supplied_name, username.encode())
                and check_password_hash(password_hash, auth.password or "")
            ):
                return None
        realm = "Endy Operations Admin" if admin_route else "Endy Log Browser"
        return Response(
            "Войдите в «GD426-Мечта».", 401,
            {"WWW-Authenticate": f'Basic realm="{realm}", charset="UTF-8"'},
        )

    @app.after_request
    def protect(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'self'; img-src 'self'; "
            "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
        )
        if request.endpoint == "index" and request.args.get("view") == "ip-timeline":
            response.headers["Content-Security-Policy"] += "; script-src 'self'; connect-src 'self'"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    app.add_template_filter(lambda value: STATUS_LABELS.get(value, value), "status_label")
    app.add_template_filter(format_cell, "cell")
    app.add_template_filter(format_bytes, "disk_size")

    @app.get("/")
    def index():
        schema = request.args.get("schema")
        table = request.args.get("table")
        term = request.args.get("q", "").strip()
        date_from = request.args.get("start", "")
        date_before = request.args.get("end", "")
        ksc_args = {}
        if request.args.get("ksc_group") == "1":
            if (schema, table) != ("public", "ksc_events"):
                abort(400)
            ksc_args = {
                "ksc_group": "1",
                **{name: request.args.get(name, "") for name in ("ksc_computer", "ksc_type", "ksc_name")},
            }
            if not ksc_args["ksc_computer"].split(".", 1)[0] or any(
                len(value) > 2000 or "\x00" in value for value in ksc_args.values()
            ):
                abort(400)
        summary_pc = request.args.get("summary_pc", "").strip().split(".", 1)[0]
        if summary_pc and (schema != "endy_daily" or table not in {
            "ksc_event_types", "observed_software", "program_connections",
        } or len(summary_pc) > SEARCH_MAX_LENGTH or "\x00" in summary_pc):
            abort(400)
        process_host = request.args.get("process_host", "").strip()
        strip = None
        process_day = None
        if (schema, table) == ("public", "Processlifetimes"):
            if len(process_host) > SEARCH_MAX_LENGTH or "\x00" in process_host:
                abort(400)
            try:
                requested_day = request.args.get("process_day")
                process_day = date.fromisoformat(requested_day) if requested_day else datetime.now(REPORT_TZ).date()
                process_start, process_end = day_bounds(process_day)
            except (ValueError, OverflowError):
                abort(400, "Укажите корректную дату.")
        process_hosts = []
        download = request.args.get("download") == "csv"
        try:
            start = datetime.strptime(date_from, DATE_TIME_FORMAT) if date_from else None
            end = datetime.strptime(date_before, DATE_TIME_FORMAT) if date_before else None
        except ValueError:
            abort(400, "Укажите корректные дату и время начала и окончания.")
        if start and end and start >= end:
            abort(400, "Время окончания должно быть позже времени начала.")
        if len(term) > SEARCH_MAX_LENGTH or "\x00" in term:
            abort(400)
        try:
            page = int(request.args.get("page", "1"))
        except ValueError:
            abort(400)
        if page < 1 or page > 1_000_000 or (schema is None) != (table is None):
            abort(400)

        with psycopg.connect(database_url, connect_timeout=5) as connection:
            connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            connection.execute("SET LOCAL statement_timeout = '5s'")
            connection.execute("SET LOCAL search_path = pg_catalog")
            # IANA Etc/GMT offsets use reversed signs. Scope this to the portal transaction.
            connection.execute("SET LOCAL TIME ZONE 'Etc/GMT-3'")
            tables = connection.execute(CATALOG).fetchall()
            database = connection.info.dbname
            if table is None and request.args.get("view") == "web-history":
                return web_report(connection, tables, database, page, download, csv_download)
            if table is None and request.args.get("view") == "input-activity":
                return activity_view(connection, tables, database)
            if table is None and request.args.get("view") == "investigation":
                return investigation(connection, tables, database, VISIBLE_COLUMNS, csv_download)
            if table is None and not download:
                computer = request.args.get("computer", "").strip()
                address = request.args.get("ip", "").strip()
                if any(len(value) > SEARCH_MAX_LENGTH or "\x00" in value for value in (computer, address)):
                    abort(400)
                order = request.args.get("order", "time")
                view = request.args.get("view")
                discover = view == "pc"
                pc_history = order == "pc" and not (discover or view == "hosts")
                host_search = not (pc_history or discover) and bool(computer or view == "hosts")
                if (pc_history or host_search) and not computer.split(".", 1)[0]:
                    abort(400, "Введите имя компьютера или его часть.")
                grouped = order == "device" and not pc_history
                if view == "ip-timeline":
                    return ip_view(connection, tables, database, csv_download)
                if discover:
                    identity_tables = [
                        entry for entry in tables
                        if entry[0] == "public" and entry[1] in {"ksc_events", "agent_events"}
                    ]
                    sources = event_sources(connection, identity_tables, VISIBLE_COLUMNS, TIME_COLUMNS, ksc_identity_only=True)
                    filters = {"computer": computer, "address": address, "start": start, "end": end}
                    recent = False
                    timeline_error = None
                    try:
                        try:
                            with connection.transaction():
                                candidates = find_devices(connection, sources, filters, page, PAGE_SIZE)
                        except psycopg.errors.QueryCanceled:
                            recent = True
                            with connection.transaction():
                                candidates = find_devices(connection, sources, filters, page, PAGE_SIZE, recent=True)
                    except psycopg.errors.QueryCanceled:
                        candidates = []
                        timeline_error = "Поиск компьютеров занял слишком много времени. Сократите период."
                    return render_template(
                        "index.html", database=database, tables=tables, selected=None,
                        timeline=True, discover=True, candidates=candidates[:PAGE_SIZE],
                        computer=computer, address=address, date_from=date_from, date_before=date_before,
                        page=page, has_next=len(candidates) > PAGE_SIZE, timeline_error=timeline_error,
                        recent_limit=RECENT_PER_SOURCE if recent else None,
                    )
                source_labels = []
                events = event_sources(
                    connection, tables, VISIBLE_COLUMNS, TIME_COLUMNS,
                    include_other_tables=pc_history or host_search, search_all_fields=host_search,
                    labels=source_labels,
                )
                timeline_error = None
                filters = {"computer": computer, "address": address, "start": start, "end": end}
                inferred_addresses = []
                address_lookup_limited = False
                if pc_history:
                    ksc = [entry for entry in tables if entry[:2] == ("public", "ksc_events")]
                    ksc_sources = event_sources(
                        connection, ksc, VISIBLE_COLUMNS, TIME_COLUMNS, ksc_identity_only=True,
                    )
                    inferred_addresses, address_lookup_limited = pc_addresses(connection, ksc_sources, filters)
                    filters["pc_addresses"] = inferred_addresses
                recent = not (pc_history or host_search) and start is None and end is None
                partial_sources = False
                skipped_sources = False
                try:
                    with connection.transaction():
                        try:
                            with connection.transaction():
                                rows, computers, addresses, options_unavailable = read_events(
                                    connection, events, filters, grouped, page, PAGE_SIZE, recent=recent, pc_history=pc_history,
                                    host_search=host_search,
                                )
                        except psycopg.errors.QueryCanceled:
                            if recent:
                                raise
                            rows, partial_sources, skipped_sources = read_events_by_source(
                                connection, events, source_labels, filters, grouped, page, PAGE_SIZE,
                                pc_history=pc_history, host_search=host_search,
                            )
                            computers = sorted({row[2] for row in rows if row[2]})
                            addresses = sorted({ip for row in rows for ip in row[3:5] if ip})
                            options_unavailable = True
                except psycopg.errors.QueryCanceled:
                    app.logger.warning("Unified event query timed out (SQLSTATE 57014)")
                    rows, computers, addresses = [], [], []
                    options_unavailable = False
                    timeline_error = "Не удалось загрузить события вовремя. Укажите более короткий период."
                connections_page = request.args.get("connections_page", 1, type=int)
                ksc_page = request.args.get("ksc_page", 1, type=int)
                if not all(1 <= number <= 1_000_000 for number in (connections_page, ksc_page)):
                    abort(400)
                connection_rows, connection_error, connections_limited = [], None, False
                software_rows, software_error, software_limited = [], None, False
                ksc_rows, ksc_error, ksc_limited = [], None, False
                if pc_history:
                    agent_sources = [
                        source for label, source in zip(source_labels, events, strict=True) if label == "Агент"
                    ]
                    connection_rows, connection_error, connections_limited = history_summary(
                        connection, agent_sources, filters, connections_page, PAGE_SIZE, kind="connections",
                    )
                    software_rows, software_error, software_limited = history_summary(
                        connection, agent_sources, filters, 1, PAGE_SIZE, kind="software",
                    )
                    ksc_sources = [
                        source for label, source in zip(source_labels, events, strict=True) if label == "Kaspersky"
                    ]
                    ksc_rows, ksc_error, ksc_limited = history_summary(
                        connection, ksc_sources, filters, ksc_page, PAGE_SIZE, kind="ksc",
                    )
                activity = pc_activity(connection, events, source_labels, filters) if pc_history else None
                counts = event_counts(
                    connection, events, source_labels, filters, rows[:PAGE_SIZE], pc_history=pc_history,
                ) if (host_search or pc_history) and not timeline_error else []
                return render_template(
                    "index.html", database=database, tables=tables, selected=None,
                    timeline=True, grouped=grouped, pc_history=pc_history, timeline_rows=rows[:PAGE_SIZE],
                    timeline_error=timeline_error, host_search=host_search, counts=counts, activity=activity, count_limit=RECENT_PER_SOURCE,
                    inferred_addresses=inferred_addresses, address_lookup_limited=address_lookup_limited,
                    partial_sources=partial_sources, skipped_sources=skipped_sources,
                    connection_rows=connection_rows[:PAGE_SIZE], connection_error=connection_error,
                    connections_limited=connections_limited,
                    software_rows=software_rows, software_error=software_error,
                    software_limited=software_limited,
                    ksc_rows=ksc_rows[:PAGE_SIZE], ksc_error=ksc_error, ksc_limited=ksc_limited,
                    ksc_page=ksc_page, more_ksc=len(ksc_rows) > PAGE_SIZE,
                    connections_page=connections_page, more_connections=len(connection_rows) > PAGE_SIZE,
                    recent_limit=RECENT_PER_SOURCE if recent else None,
                    computers=computers, addresses=addresses, computer=computer, address=address,
                    options_unavailable=options_unavailable, date_from=date_from, date_before=date_before,
                    page=page, has_next=len(rows) > PAGE_SIZE,
                )
            selected = next((entry for entry in tables if entry[:2] == (schema, table)), None)
            if table is not None and selected is None:
                abort(404)
            if selected is None and tables:
                selected = tables[0]

            records = []
            columns = []
            time_column = None
            time_zone = None
            if selected:
                schema, table, oid = selected
                column_types = dict(connection.execute(VISIBLE_COLUMNS, (oid,)))
                columns = list(column_types)
                if process_day and not download:
                    try:
                        with connection.transaction():
                            process_hosts = [
                                host for host, in connection.execute("""
                                    SELECT DISTINCT host FROM public."Processlifetimes"
                                    ORDER BY host
                                """)
                            ]
                    except psycopg.errors.QueryCanceled:
                        pass  # The host field also accepts manual input.
                time_column = next((name for name in TIME_COLUMNS if column_types.get(name)), None)
                if time_column:
                    time_zone = "UTC+3"
                elif start or end:
                    abort(400, "В таблице нет подходящего столбца с датой и временем.")
                if (schema, table) == ("public", "ksc_events") and "endpoint_name" in columns:
                    identity = ["Пользователь", "Домен", "Имя пользователя", "Статус пользователя"]
                    adjacent = [name for name in identity if name in columns]
                    columns = [name for name in columns if name not in adjacent]
                    position = columns.index("endpoint_name") + 1
                    columns[position:position] = adjacent
                    if "message" in columns:
                        columns.remove("message")
                        columns.append("message")
                if columns:
                    key = connection.execute(PRIMARY_KEY, (oid,)).fetchall()
                    order = sql.SQL(", ").join(
                        sql.SQL("t.{} DESC").format(sql.Identifier(name)) for (name,) in key
                    ) if key else sql.SQL("t.tableoid, t.ctid")
                    identifiers = [sql.Identifier("t", name) for name in columns]
                    projection = sql.SQL(", ").join(identifiers)
                    filters = []
                    params = {}
                    if process_day and process_host:
                        filters.append(sql.SQL("""
                            t.host = %(process_host)s AND t.started_at < %(process_end)s
                            AND coalesce(t.ended_at, t.first_missing_at, t.last_seen_at) >= %(process_start)s
                        """))
                        params.update(process_host=process_host, process_start=process_start, process_end=process_end)
                        order = sql.SQL("t.started_at, t.process_id")
                    if summary_pc:
                        filters.append(sql.SQL('t.pc = lower(%(summary_pc)s COLLATE "default")'))
                        params["summary_pc"] = summary_pc
                        order = sql.SQL("t.day DESC, t.event_count DESC, t.tableoid, t.ctid")
                    if ksc_args:
                        filters.append(ksc_group_filter(column_types))
                        params.update({name: value for name, value in ksc_args.items() if name != "ksc_group"})
                        if time_column:
                            timestamp = sql.Identifier("t", time_column)
                            filters.append(sql.SQL("{} IS NOT NULL").format(timestamp))
                            order = sql.SQL("{} DESC, {}").format(timestamp, order)
                    if term:
                        matches = sql.SQL(" OR ").join(
                            sql.SQL("strpos(lower({}::text COLLATE \"default\"), lower(%(term)s)) > 0")
                            .format(identifier)
                            for identifier in identifiers
                        )
                        filters.append(sql.SQL("({})").format(matches))
                        params["term"] = term
                    if time_column:
                        timestamp = sql.Identifier("t", time_column)
                        if start:
                            filters.append(sql.SQL("{} >= %(start)s::timestamptz").format(timestamp))
                            params["start"] = start
                        if end:
                            filters.append(sql.SQL("{} < %(end)s::timestamptz").format(timestamp))
                            params["end"] = end
                    conditions = sql.SQL(" WHERE ") + sql.SQL(" AND ").join(filters) if filters else sql.SQL("")
                    query = sql.SQL("SELECT {} FROM {} AS t{} ORDER BY {}").format(
                        projection, sql.Identifier(schema, table), conditions, order,
                    )
                    if download:
                        filename = secure_filename(f"{schema}.{table}") or "endy-logs"
                        return csv_download(connection, query, params, columns, filename + ".csv")
                    # A PC/day is one timeline, including every PID and launch.
                    if process_day and process_host:
                        page = 1
                        records = connection.execute(query, params).fetchall()
                        if any(t[:2] == ("public", "agent_events") for t in tables):
                            strip = event_strip(connection, process_host, process_day, tables)
                    else:
                        records = connection.execute(
                            query + sql.SQL(" LIMIT %(limit)s OFFSET %(offset)s"),
                            {**params, "limit": PAGE_SIZE + 1, "offset": (page - 1) * PAGE_SIZE},
                        ).fetchall()

        if (start or end) and not time_column:
            abort(400, "В таблице нет подходящего столбца с датой и временем.")

        if download:
            abort(404, "Нет столбцов для экспорта.")

        full_day = bool(process_day and process_host)
        visible_records = records if full_day else records[:PAGE_SIZE]
        return render_template(
            "index.html", database=database, tables=tables, selected=selected,
            columns=columns, records=visible_records, page=page,
            first_row=(page - 1) * PAGE_SIZE + 1,
            has_next=not full_day and len(records) > PAGE_SIZE, error=None,
            term=term, search_max_length=SEARCH_MAX_LENGTH,
            time_column=time_column, time_zone=time_zone, date_from=date_from, date_before=date_before,
            ksc_args=ksc_args, summary_pc=summary_pc,
            process_host=process_host, process_day=process_day, process_hosts=process_hosts,
            strip=strip, process_rows=process_lines(visible_records, columns, process_day) if full_day else [],
        )

    def dashboard(admin_page=False, notice=None, status=200):
        try:
            database = database_status(database_url)
        except psycopg.Error as error:
            app.logger.warning("Operations database request failed (%s)",
                               error.sqlstate or type(error).__name__)
            database = None
        units = service_status()
        restart_tokens = {
            unit: tokens.dumps(unit) for unit in enabled
            if admin_page and units.get(unit, {}).get("LoadState") == "loaded"
        }
        schedules = []
        schedule_unavailable = False
        if parser_state:
            try:
                with schedule_db(parser_state) as state:
                    for row in state.execute("SELECT * FROM schedules ORDER BY module"):
                        if row["module"] not in PARSERS:
                            continue
                        schedule = dict(row)
                        if row["finished"]:
                            schedule["finished"] = datetime.fromtimestamp(row["finished"], timezone.utc)
                        if admin_page:
                            schedule["token"] = tokens.dumps(["schedule", row["module"]])
                        schedules.append(schedule)
            except (sqlite3.Error, OverflowError, ValueError):
                schedule_unavailable = True
                app.logger.warning("Parser schedule state unavailable")
        return render_template(
            "operations.html", host=host_status(), database=database, folders=folder_sizes(),
            units=units, monitored=MONITORED_UNITS, restart_tokens=restart_tokens,
            admin_configured=bool(admin), admin_page=admin_page, notice=notice,
            archive_admin=archive_admin,
            live=request.args.get("live") == "1",
            schedules=schedules, parser_labels=PARSERS, intervals=INTERVALS,
            schedule_unavailable=schedule_unavailable,
            run_all_token=tokens.dumps(["schedule", "all"]) if admin_page and schedules
            and not schedule_unavailable else None,
        ), status

    @app.get("/operations")
    def operations():
        return dashboard()

    @app.get("/operations/admin")
    def admin_operations():
        return dashboard(admin_page=True)

    @app.route("/operations/admin/archives", methods=["GET", "POST"])
    def archive_files():
        if not archive_admin:
            abort(404)
        page = request.args.get("page", 1, type=int)
        if not 1 <= page <= 100000:
            abort(400)
        query = request.args.get("q", "").strip()
        if len(query) > SEARCH_MAX_LENGTH:
            abort(400, "Запрос поиска по архивам ограничен 200 символами.")
        source = request.args.get("source") or None
        day = request.args.get("day") or None
        if day:
            try:
                day = date.fromisoformat(day).isoformat()
            except ValueError:
                abort(400, "Укажите корректную дату в UTC.")
        results = []
        try:
            if request.method == "POST":
                selections = request.form.getlist("file")
                if request.form.get("confirm") != "yes" or not 1 <= len(selections) <= 60:
                    abort(400, "Выберите архивные файлы и подтвердите безвозвратное удаление.")
                try:
                    signed = [tokens.loads(value, max_age=600) for value in dict.fromkeys(selections)]
                except BadData:
                    abort(403, "Обновите список архивов и выберите файлы снова.")
                if any(not isinstance(item, list) or len(item) != 2 or item[0] != "archive"
                       for item in signed):
                    abort(403)
                app.logger.warning("Archive deletion requested by %r for %d files", admin, len(signed))
                results = archive_request({"action": "delete", "files": [item[1] for item in signed]})["results"]
                for row in results:
                    app.logger.warning("Archive deletion by %r: %s/%s/%s: %s", admin,
                                       row["source"], row["agent"], row["filename"], row["status"])
                page = 1
            inventory = archive_request({
                "action": "list", "page": page, "source": source, "date": day, "query": query,
            })
        except (OSError, subprocess.SubprocessError, ValueError, KeyError) as error:
            app.logger.warning("Archive helper request failed (%s)", type(error).__name__)
            return render_template(
                "archives.html", files=[], page=page, has_next=False, results=results,
                error="Служба архивов недоступна. Если вы отправили запрос на удаление, обновите страницу и проверьте оставшиеся файлы.",
            ), 503

        files = inventory["files"]
        for archive in files:
            if archive.get("deletable"):
                archive["token"] = tokens.dumps(["archive", archive["key"]])
            if archive.get("previewable"):
                archive["preview_token"] = tokens.dumps(["archive-preview", archive["key"]])
            if archive.get("downloadable"):
                archive["download_token"] = tokens.dumps(["archive-download", archive["key"]])
        return render_template(
            "archives.html", files=files, page=page, has_next=inventory["has_next"],
            results=results, error=None, sources=inventory.get("sources", ()),
            source=source, day=day, q=query, yesterday=(datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat(),
        )

    @app.get("/operations/admin/archives/download")
    def archive_download():
        if not archive_admin:
            abort(404)
        try:
            reference = tokens.loads(request.args.get("file", ""), max_age=600)
        except BadData:
            abort(403, "Обновите список архивов и выберите файл снова.")
        if not isinstance(reference, list) or len(reference) != 2 or reference[0] != "archive-download":
            abort(403)
        try:
            return stream_archive(reference[1])
        except (OSError, subprocess.SubprocessError, ValueError, KeyError) as error:
            app.logger.warning("Archive download failed (%s)", type(error).__name__)
            abort(503, "Не удалось скачать архив. Обновите список файлов и повторите попытку.")

    @app.get("/operations/admin/archives/view")
    def archive_preview():
        if not archive_admin:
            abort(404)
        try:
            reference = tokens.loads(request.args.get("file", ""), max_age=600)
        except BadData:
            abort(403, "Обновите список архивов и откройте файл снова.")
        if not isinstance(reference, list) or len(reference) != 2 or reference[0] != "archive-preview":
            abort(403)
        try:
            preview = archive_request({"action": "preview", "file": reference[1]})
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            app.logger.warning("Archive preview failed (%s)", type(error).__name__)
            preview = {"error": "Предпросмотр архива недоступен."}
        return render_template(
            "archive_preview.html", preview=preview,
            source=request.args.get("source"), day=request.args.get("day"), q=request.args.get("q"),
            page=request.args.get("page", 1, type=int),
        ), 503 if preview.get("error") else 200

    @app.post("/operations/admin/run-all-parsers")
    def run_all_parsers():
        if not parser_state:
            abort(404)
        try:
            action_token = tokens.loads(request.form.get("token", ""), max_age=300)
        except BadData:
            abort(403)
        if action_token != ["schedule", "all"]:
            abort(403)

        try:
            with schedule_db(parser_state) as state:
                placeholders = ", ".join("?" for _ in PARSERS)
                queued = state.execute(
                    f"UPDATE schedules SET requested = requested + 1 WHERE module IN ({placeholders})",
                    tuple(PARSERS),
                ).rowcount
        except sqlite3.Error:
            return dashboard(True, "Не удалось поставить запуск парсеров в очередь.", 503)
        if not queued:
            return dashboard(True, "Парсеры не настроены.", 409)
        app.logger.warning("Manual run requested by %r for %d configured parsers", admin, queued)
        return redirect(url_for("admin_operations"), code=303)

    @app.post("/operations/admin/schedules/<module>")
    def update_schedule(module):
        if not parser_state or module not in PARSERS:
            abort(404)
        try:
            action_token = tokens.loads(request.form.get("token", ""), max_age=300)
        except BadData:
            abort(403)
        if action_token != ["schedule", module]:
            abort(403)
        action = request.form.get("action")
        try:
            with schedule_db(parser_state) as state:
                if action == "run":
                    result = state.execute("""
                        UPDATE schedules SET requested = requested + 1 WHERE module = ?
                    """, (module,))
                elif action == "save":
                    try:
                        minutes = int(request.form.get("minutes", ""))
                    except ValueError:
                        abort(400)
                    if minutes not in INTERVALS:
                        abort(400)
                    result = state.execute("UPDATE schedules SET minutes = ? WHERE module = ?",
                                           (minutes, module))
                else:
                    abort(400)
                if result.rowcount != 1:
                    abort(404)
        except sqlite3.Error:
            return dashboard(True, "Не удалось сохранить расписание парсера.", 503)
        app.logger.warning("Parser schedule action %s by %r for %s", action, admin, module)
        return redirect(url_for("admin_operations"), code=303)

    @app.post("/operations/admin/restart/<unit>")
    def restart(unit):
        if unit not in enabled:
            abort(404)
        try:
            requested_unit = tokens.loads(request.form.get("token", ""), max_age=300)
        except BadData:
            abort(403)
        if unit != requested_unit:
            abort(403)
        if service_status().get(unit, {}).get("LoadState") != "loaded":
            return dashboard(True, f"Служба {unit} недоступна.", 409)
        app.logger.warning("Endy restart requested by %r for %s", admin, unit)
        try:
            result = restart_unit(unit)
        except OSError:
            result = None
        except subprocess.TimeoutExpired:
            app.logger.warning("Endy restart for %s timed out", unit)
            return dashboard(True, f"Результат перезапуска {unit} неизвестен. Проверьте состояние службы.", 504)
        app.logger.warning("Endy restart for %s returned %s", unit, result)
        if result == 0:
            return dashboard(True, f"Служба {unit} перезапущена.")
        return dashboard(True, f"Не удалось перезапустить {unit}. Проверьте журнал службы и правило sudo.", 502)

    @app.errorhandler(HTTPException)
    def request_error(error):
        defaults = {
            400: "Некорректный запрос.",
            403: "Доступ запрещён.",
            404: "Страница не найдена.",
            405: "Метод запроса не поддерживается.",
            500: "Внутренняя ошибка сервера.",
            503: "Служба недоступна.",
        }
        response = error.get_response()
        description = error.description
        if description == type(error).description:
            description = defaults.get(error.code, "Не удалось выполнить запрос.")
        response.set_data(description)
        response.content_type = "text/plain; charset=utf-8"
        return response

    @app.errorhandler(psycopg.Error)
    def database_error(error):
        app.logger.warning("Database request failed (%s)", error.sqlstate or type(error).__name__)
        return render_template(
            "index.html", database=None, tables=[], selected=None, records=[],
            error="Не удалось выполнить запрос к базе данных. Повторите попытку или обратитесь к администратору.",
        ), 503

    return app
