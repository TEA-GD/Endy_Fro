# PostgreSQL log ingestion

## Install Endy and 2FA on Linux

Run the installers from a checkout or from the bundles below. They require Bash, Python 3.10 or newer with venv support, and a running PostgreSQL server. The Endy installer also needs access to the configured Python package index.

1. Run `bash ingestion/install-endy.sh` as the Linux user who will run Endy. It installs `~/.local/bin/endy` and creates or reuses `endy_logs` on local PostgreSQL. If your Linux user cannot create the database directly, the installer tries `sudo -u postgres` with the local `psql` client. This creates a matching PostgreSQL login role if needed and makes it the owner of a new database. Local PostgreSQL must allow that user to connect, typically through peer authentication. Pass a database name as the first argument to use a different name.
2. Run `bash ingestion/install-2fa.sh`. It uses the local connection saved by Endy and creates or upgrades `public."2FA"`.
3. Import a log file:

   ```bash
   ~/.local/bin/endy import --module cef --source office-2fa /path/to/2fa.log
   ```

For remote PostgreSQL, set `LOG_ADMIN_DATABASE_URL` before installing Endy and `LOG_DATABASE_URL` before installing 2FA or importing. The remote setup account needs database creation and migration permissions. Explicit environment values override the saved local connection for imports. The installer leaves ownership of existing databases and roles as configured.

Set `ENDY_PREFIX` to an absolute path to choose a different installation location. Use the same prefix for both installers. Run the corresponding installer again to update Endy or 2FA. The database stays in PostgreSQL. The saved local connection contains the database and role names and does not contain a password.

To prepare two independent bundles from the `server/` directory:

```bash
git archive --format=tar.gz --output=endy-linux.tar.gz HEAD:server \
  ingestion/install-endy.sh ingestion/import_logs.py ingestion/requirements.txt
git archive --format=tar.gz --output=endy-2fa-linux.tar.gz HEAD:server \
  ingestion/install-2fa.sh ingestion/cef.py ingestion/schema.sql
```

Extract each archive, then run its installer using the steps above. The commands below also show how to run Endy directly from a checkout.

## Run directly from a checkout

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r ingestion/requirements.txt
```

### Create or upgrade Endy's database

Set `LOG_ADMIN_DATABASE_URL` to a PostgreSQL connection string pointing to a maintenance database such as `postgres`. The account needs `CREATEDB` for first install and must own the Endy tables or have the privileges required by the migrations. Then run:

```bash
python ingestion/import_logs.py setup
```

On the first run, Endy creates `endy_logs` and initializes the built-in 2FA module. After updating Endy, run the same command. It opens the existing database, applies pending migrations, and preserves existing events. Use `--database NAME` if an earlier installation used a different database name. The database server must already be running.

The 2FA module creates `public."2FA"` if needed. If the older `public.log_events` table exists and `public."2FA"` does not, Endy renames the old table in place, preserving rows and grants. If both tables exist, it uses `public."2FA"`. Keep the double quotes around the table name in SQL.

For a separate module, specify `--module my_parsers.firewall`. Repeat `--module` for every module you want to set up or upgrade, including `--module cef` for 2FA. With no module options, Endy sets up 2FA. The older `init-db` and `init-module` commands remain available for separate administration. For a compatible existing table managed elsewhere, import directly without module setup.

## Import a file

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

## Browse 2FA fields as columns

In `public."2FA"`, the syslog application and CEF header fields are available
as `app`, `vendor`, `product`, `product_version`, and `cef_version`. Common
CEF extensions are available as `src`, `duser`, `suser`, `dst`, `shost`,
`dhost`, `act`, and `reason`. The `src` column preserves the extension
value as text. Use the existing `source_ip` column for validated IP addresses.
The full set of CEF extensions stays under `details->'extensions'`, and the
original syslog line stays in `raw_line`.

For an existing installation, rerun the 2FA installer as the Endy user
with the same installation prefix and source database:

```bash
bash ingestion/install-2fa.sh
```

For a checkout installation, use
`python ingestion/import_logs.py init-module --module cef` with the
existing `LOG_DATABASE_URL`. Run the migration as the table owner. It
fills the generated columns from stored events without reimporting logs.
PostgreSQL rewrites the table under an exclusive lock, so schedule the
migration during a quiet window for large tables. Refresh the table in
DBeaver to see the new columns.

```sql
SELECT occurred_at, app, vendor, product, src, duser, outcome, message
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
- `MIGRATIONS` is an ordered tuple of functions that take a PostgreSQL connection. Endy records applied versions in `public.endy_schema_migrations` in the same transaction as the schema changes. Append new functions to the tuple in future releases and leave earlier entries unchanged. Migration functions should let Endy manage the transaction.
- Older modules can keep using `setup(connection)`. Endy calls it on every setup, so it must be safe to rerun. Modules for tables managed externally can omit both hooks and import directly.

Each module controls its own table and columns. For example, run `setup --module my_parsers.firewall` if that module needs to create a table, then select it with `import --module my_parsers.firewall`. See [cef.py](cef.py) for an implementation.

The Web Forms incident queue uses its demo database. A Logs page can query PostgreSQL through a separate read-only connection.

## Kaspersky Security Center events

The independent module **KSCeventsparser** handles the first Kaspersky file
format, with one UTF-8 RFC 5424 message per physical line and an
`event@23668` structured data block. Install it next to the Endy importer:

~~~bash
endy_prefix="${ENDY_PREFIX:-$HOME/.local}"
install -m 644 ingestion/KSCeventsparser.py "$endy_prefix/lib/endy/"
"$endy_prefix/bin/endy" init-module --module KSCeventsparser
~~~

Import using the exact path to the first KSC log file:

~~~bash
"$endy_prefix/bin/endy" import --module KSCeventsparser \
  --source office-ksc-events /path/to/ksc-events.log
~~~

If reading the log requires elevated permissions, use
sudo cat /path/to/ksc-events.log and pipe the result to the same command
with a final `-` in place of the filename. Run Endy as the user who installed it.

Events are stored in `public.ksc_events`. The module uses the syslog timestamp
as the event time, preserves the original line, and stores the structured
parameters and message fields under `details`. Message field values are arrays
to retain repeated labels. Use the same source name to deduplicate exact lines
on replay.

### Browse KSC message fields as columns

The table exposes `Пользователь`, `Компонент`, `Описание результата`,
`Название`, `Объект`, `Тип объекта`, `Название объекта`, `Дополнительно`,
`Подозрительный`, and `Дата выпуска баз` as text columns. Missing fields
are SQL NULL. When a label repeats, the column shows its first value and
`details->'body'` retains all values. The original message also remains
available. `Пользователь` shows the full account value, and
`Домен`, `Имя пользователя`, and `Статус пользователя` split a value such
as `DOMAIN\user (Активный пользователь)` into separate fields. The portal
places these fields next to the endpoint name.

To upgrade an existing installation, reinstall the updated
`KSCeventsparser.py` and rerun `endy init-module --module KSCeventsparser`
as the KSC table owner, using the same database and prefix. The migration
reparses stored messages to populate fields that were missed in earlier
imports. Restart rsyslog if it runs the installed KSC receiver, so it loads
the updated parser. If you use the portal's scheduled parser worker, update its
checkout to the same revision and restart `endy-parser-worker`. The migration rewrites the table
under an exclusive lock, so run it during a quiet period for large archives.

```sql
SELECT occurred_at, "Пользователь", "Компонент", "Описание результата",
       "Название", "Объект", "Тип объекта", "Название объекта",
       "Дополнительно", "Подозрительный", "Дата выпуска баз"
FROM public.ksc_events
ORDER BY occurred_at DESC, id DESC
LIMIT 100;
```

KSC web-control events also expose `Тип события`, `Приложение`,
`Путь к приложению`, `ID процесса`, `Запрашиваемый веб-адрес`,
`Результат`, `Правило`, `Категория содержания`,
`Источник категории содержания`, and `Маска адреса`. The existing
`Название` and `Пользователь` columns apply to these events too.
The requested URL is stored as text with the escaped colon decoded.
The portal places the original KSC `message` after the parsed columns.

### Listen on TCP 1514 and save a raw file each day

1. From the updated checkout, rerun `bash ingestion/install-endy.sh` as the
   Endy user to install the `receive` command. Use the same database name
   and prefix as before. Install and initialize `KSCeventsparser` using the
   steps above if it is new on this machine.
2. Use [kaspersky-rsyslog.conf](kaspersky-rsyslog.conf) in place of your
   existing Kaspersky listener configuration. In the `binary` line, replace
   the example Linux user `endy` and executable path with the account and
   absolute path from your Endy installation. The example uses `runuser` for
   rsyslog running as root. If rsyslog already runs as the Endy user, use
   the absolute executable path directly, without `runuser`. The process
   must be able to connect to PostgreSQL as the Endy user.
3. Make sure each module load and TCP 1514 input appears only once. The
   disk queue uses rsyslog's configured `workDirectory`, which must be
   writable by rsyslog. Restrict inbound TCP 1514 to your KSC sender in your
   firewall, or enable the sender filter in the snippet with the real TCP
   peer address. Keep `office-ksc-events` if you want replay deduplication
   against your existing imports.
4. After saving the edited configuration under `/etc/rsyslog.d/`, validate
   it and apply it:

   ~~~bash
   sudo rsyslogd -N1
   sudo systemctl restart rsyslog
   ~~~

New records are archived under `/var/log/kaspersky/events-YYYY-MM-DD.log`
using the **UTC date at receipt**. The event timestamp stored in PostgreSQL
comes from the log itself. Each valid event is committed immediately and
acknowledged after the commit. If PostgreSQL is unavailable, the rsyslog
disk queue retries. Malformed records remain in the raw archive, with a
diagnostic in `/var/log/kaspersky/endy-receiver.log`.

To check the latest stored events:

~~~bash
psql -d endy_logs -c '
SELECT occurred_at, endpoint_name, event_code, event_name
FROM public.ksc_events
ORDER BY id DESC LIMIT 10;
'
~~~

The previous `events.log` file can be imported separately with the normal
batch command if you want to backfill old events.

## MikroTik RouterOS events

The `mikrotik` module reads CEF and syslog lines from the raw archive at
`/var/log/Microti/events.log`. It writes to `public.mikrotik_events` and
preserves the original line, CEF extensions or syslog topics, and parsed
fields. BSD timestamps are interpreted in the collector's local timezone
with the year inferred relative to the current date. When CEF has neither
a usable timestamp extension nor a syslog timestamp, PostgreSQL uses the
ingestion time. Check `details->>'timestamp_source'` to see which was used.

A physical archive line can contain multiple RouterOS records. Endy splits
them at each priority-and-ISO-timestamp header for both archive import and
live receive. A fragment before the first header is reported as rejected
while complete records on the same line are still imported. DNS events
expose query IDs, names, types, and responses where present. DHCP and
bridge/STP messages expose fields such as transaction ID, option name,
interface, and packet direction where present. Related messages remain
separate rows.

If updating an existing installation, rerun `bash ingestion/install-endy.sh`
with the same database and prefix to update its importer before installing
the parser below.

Preview from a checkout without PostgreSQL:

```bash
python ingestion/import_logs.py import --module mikrotik --source office-mikrotik \
  --dry-run /var/log/Microti/events.log
```

To use the installed Endy command, install the module and its CEF helper
as the Endy user. The updated helper also supports the existing 2FA module.

```bash
endy_prefix="${ENDY_PREFIX:-$HOME/.local}"
install -m 644 ingestion/mikrotik.py ingestion/cef.py "$endy_prefix/lib/endy/"
"$endy_prefix/bin/endy" init-module --module mikrotik
"$endy_prefix/bin/endy" import --module mikrotik --source office-mikrotik \
  /var/log/Microti/events.log
```

If the Endy user cannot read the archive, pipe `sudo cat /var/log/Microti/events.log`
to the same import command with `-` in place of the filename. Run Endy as its
installed user. Use the same source name for the backfill and live receiver
so identical archived lines are deduplicated.

For live ingestion, keep the current TCP 2514 input and `omfile` action.
Load `module(load="omprog")` once across the rsyslog configuration. Add
the following action inside `ruleset(name="MicrotiEvents")`, after the
`omfile` action. Replace the example Endy account and absolute path in
`binary` with your installation values. If rsyslog already runs as that
account, use the absolute Endy path directly without `runuser`.

```rsyslog
action(
    type="omprog"
    binary="/usr/sbin/runuser -u endy -- /home/endy/.local/bin/endy receive --module mikrotik --source office-mikrotik"
    template="MicrotiRaw"
    confirmMessages="on"
    confirmTimeout="30000"
    output="/var/log/Microti/endy-receiver.log"
    action.resumeRetryCount="-1"
    queue.type="Disk"
    queue.filename="endy-mikrotik-events"
    queue.maxDiskSpace="1g"
    queue.checkpointInterval="1"
    queue.syncQueueFiles="on"
)
```

The queue uses the configured rsyslog work directory, which must be writable
by the rsyslog service. Validate and restart with
`sudo rsyslogd -N1 && sudo systemctl restart rsyslog`. Import the archive
after enabling the action to cover events received before it started.

On the analyzer checkout, register the new dataset with
`python analysis/analyze_logs.py setup-source --dataset mikrotik` to forward
its existing and future rows through the configured destination.
