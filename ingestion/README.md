# PostgreSQL log ingestion

Run these commands from the repository root on the Linux log server. Python 3.10 or newer and a reachable PostgreSQL server are required.

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r ingestion/requirements.txt
```

## 1. Create or select a database

Set `LOG_ADMIN_DATABASE_URL` to a PostgreSQL connection string for a role with `CREATEDB`. Point it at an existing maintenance database such as `postgres`, then run:

```bash
python ingestion/import_logs.py init-db endy_logs
```

You can repeat this command. It reuses a database with that name. If you already have a database, skip this step. The tool creates databases on a running PostgreSQL server.

## 2. Set up a parser module

Set `LOG_DATABASE_URL` to the target database using an account with permission to create the module's tables or migrate its existing tables, then run:

```bash
python ingestion/import_logs.py init-module --module cef
```

The built-in `cef` module creates `public."2FA"` if needed. If the old `public.log_events` table exists and `public."2FA"` does not, it renames the old table in place, preserving its rows and grants. If both exist, it uses `public."2FA"`. Keep the double quotes around the table name in SQL.

For a compatible existing table, skip module setup and import directly. The module's INSERT statement defines the columns and constraints the existing table must support. The 2FA module expects the table defined in [schema.sql](schema.sql).

## 3. Import a file

Set `LOG_DATABASE_URL` to the same database with an importer account. For existing roles named `log_importer` and `portal_reader`, the table owner can grant access as follows. Both roles also need database CONNECT access.

```sql
GRANT USAGE ON SCHEMA public TO log_importer, portal_reader;
GRANT INSERT ON public."2FA" TO log_importer;
GRANT SELECT (source, parser, record_hash) ON public."2FA" TO log_importer;
GRANT SELECT ON public."2FA" TO portal_reader;
```

```bash
python ingestion/import_logs.py import --module cef --source office-2fa /path/to/2fa.log
```

Add `--dry-run` to preview JSON without PostgreSQL. Use `-` as the filename to read standard input. The older invocation with `--parser cef` and no `import` subcommand still works.

Use the same source name every time you import files from the same system. The importer commits in batches of 500. The 2FA module deduplicates identical lines by source and parser, so you can replay a file after an interrupted run. It reports rejected lines by line number, imports valid rows, and returns exit code 1 if any records were rejected. Use completed files for scheduled imports.

```sql
SELECT occurred_at, source, event_type, username, outcome, source_ip
FROM public."2FA"
ORDER BY occurred_at DESC, id DESC
LIMIT 100;
```

## Connect an independent parser

Put your Python module on `PYTHONPATH` or install it into the virtual environment. Load only modules you trust, since they run as Python code with the importer's permissions. A module provides:

- `NAME` is a stable name used for stored event metadata.
- `parse(line)` returns a dictionary of fields, or raises `ValueError` for a malformed record. The importer adds `source`, `parser`, `record_hash`, and `raw_line`.
- `adapt(event)` returns the parameters expected by the INSERT statement. Use it to map field names or adapt types such as JSONB.
- `INSERT` is a parameterized, single-row insert statement. For replay protection, use a unique key and `ON CONFLICT DO NOTHING` for duplicates.
- `setup(connection)` is needed only for `init-module`. It should create or migrate the module's tables and be safe to run again. The tool manages the transaction.

Each module controls its own table and columns. For example, run `init-module --module my_parsers.firewall` if that module needs to create a table, then select it with `import --module my_parsers.firewall`. See [cef.py](cef.py) for an implementation.

The Web Forms incident queue uses its demo database. A Logs page can query PostgreSQL through a separate read-only connection.
