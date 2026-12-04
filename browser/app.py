"""Read-only browser for the tables accessible to a PostgreSQL role."""

import hmac
import json
import os

import psycopg
from flask import Flask, Response, abort, render_template, request
from psycopg import sql
from werkzeug.security import check_password_hash


PAGE_SIZE = 50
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
PRIMARY_KEY = """
SELECT a.attname
FROM pg_catalog.pg_index AS i
CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum, position)
JOIN pg_catalog.pg_attribute AS a ON a.attrelid = i.indrelid AND a.attnum = k.attnum
WHERE i.indrelid = %s AND i.indisprimary AND k.position <= i.indnkeyatts
ORDER BY k.position
"""


def create_app():
    app = Flask(__name__)
    database_url = os.environ["BROWSER_DATABASE_URL"]
    username = os.environ["BROWSER_USERNAME"]
    password_hash = os.environ["BROWSER_PASSWORD_HASH"]
    if not username or not password_hash:
        raise ValueError("Set BROWSER_USERNAME and BROWSER_PASSWORD_HASH")

    @app.before_request
    def authenticate():
        auth = request.authorization
        if (
            auth and auth.type == "basic"
            and hmac.compare_digest((auth.username or "").encode(), username.encode())
            and check_password_hash(password_hash, auth.password or "")
        ):
            return None
        return Response(
            "Sign in to Endy Log Browser.", 401,
            {"WWW-Authenticate": 'Basic realm="Endy Log Browser", charset="UTF-8"'},
        )

    @app.after_request
    def protect(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'self'; img-src 'self'; "
            "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.template_filter("cell")
    def cell(value):
        if isinstance(value, (dict, list, bool)):
            return json.dumps(value, ensure_ascii=False)
        return value

    @app.get("/")
    def index():
        schema = request.args.get("schema")
        table = request.args.get("table")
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
            tables = connection.execute(CATALOG).fetchall()
            database = connection.info.dbname
            selected = next((entry for entry in tables if entry[:2] == (schema, table)), None)
            if table is not None and selected is None:
                abort(404)
            if selected is None and tables:
                selected = tables[0]

            records = []
            columns = []
            if selected:
                schema, table, oid = selected
                key = connection.execute(PRIMARY_KEY, (oid,)).fetchall()
                order = sql.SQL(", ").join(
                    sql.SQL("t.{} DESC").format(sql.Identifier(name)) for (name,) in key
                ) if key else sql.SQL("t.tableoid, t.ctid")
                rows = connection.execute(
                    sql.SQL("SELECT t.* FROM {} AS t ORDER BY {} LIMIT %s OFFSET %s")
                    .format(sql.Identifier(schema, table), order),
                    (PAGE_SIZE + 1, (page - 1) * PAGE_SIZE),
                )
                columns = [column.name for column in rows.description]
                records = rows.fetchall()

        return render_template(
            "index.html", database=database, tables=tables, selected=selected,
            columns=columns, records=records[:PAGE_SIZE], page=page,
            first_row=(page - 1) * PAGE_SIZE + 1,
            has_next=len(records) > PAGE_SIZE, error=None,
        )

    @app.errorhandler(psycopg.Error)
    def database_error(error):
        app.logger.warning("Database request failed (%s)", error.sqlstate or type(error).__name__)
        return render_template(
            "index.html", database=None, tables=[], selected=None, records=[],
            error="The database request failed. Try again or contact your administrator.",
        ), 503

    return app
