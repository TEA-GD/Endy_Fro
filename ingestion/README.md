# Import 2FA logs into PostgreSQL

Run these commands from the repository root on the Linux log server. The importer supports Python 3.10 or newer.

## Preview an import

```bash
python3 ingestion/import_logs.py --source office-2fa --parser cef --dry-run /path/to/2fa.log
```

The CEF parser handles the sample RFC 5424 lines with empty structured data and one event per line. It uses the syslog timestamp for ordering. The raw CEF extension fields remain in `details.extensions`. Invalid IP addresses leave `source_ip` empty in the database. The original line is retained for troubleshooting.

## Set up PostgreSQL and import

Apply the schema with a database owner or migration account. It creates `public."2FA"` on a fresh database. If your database has the previous `public.log_events` table and no `public."2FA"` table, it renames the old table in place, preserving rows and grants. If both tables already exist, the importer uses `public."2FA"` and the old table stays as it is. Keep the double quotes when writing SQL because the name starts with a digit. Then set `LOG_DATABASE_URL` for the importer through your environment or secret manager. Use separate database roles for the importer and the portal. Real log files and connection strings belong on your server.

```bash
psql -d your_database -v ON_ERROR_STOP=1 -f ingestion/schema.sql
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r ingestion/requirements.txt
python ingestion/import_logs.py --source office-2fa --parser cef /path/to/2fa.log
```


For existing roles named `log_importer` and `portal_reader`, apply these grants as the table owner. Both accounts also need database CONNECT access.

```sql
GRANT USAGE ON SCHEMA public TO log_importer, portal_reader;
GRANT INSERT ON public."2FA" TO log_importer;
GRANT SELECT (source, parser, record_hash) ON public."2FA" TO log_importer;
GRANT SELECT ON public."2FA" TO portal_reader;
```

Use the same source name when replaying that source's files. Identical lines for the same source and parser are treated as duplicates, including physically repeated identical lines. The importer commits in batches of 500. If the run fails partway through, you can replay the file. Rejected records stay in the input file and are reported by line number. An exit code of 1 indicates one or more rejected records and valid records are still imported. This is a batch importer. Use completed files for scheduled runs. For a pipe, use `-` as the filename.

```sql
SELECT occurred_at, source, host, event_type, username, outcome, source_ip
FROM public."2FA"
ORDER BY occurred_at DESC, id DESC
LIMIT 100;
```

## Add another log format

Implement a function that accepts a single raw line and returns the normalized fields in `cef.py`'s return value. Keep format-specific values in `details`, raise `ValueError` for malformed input, and register the function in `PARSERS` in `import_logs.py`. Give each system a stable `--source` value. Systems that produce the same format can share a parser.

The Web Forms incident queue continues to use its demo database. A Logs page can query `public."2FA"` through a PostgreSQL connection.
