# Endy Log Browser

The browser lists all ordinary and partitioned tables in the configured
PostgreSQL database for which its database role has schema usage and table-wide
SELECT. It groups tables by schema and displays 50 rows per page, ordered by
descending primary key when available. For tables without a primary key, rows
follow their physical order. Row-level security applies to every query.

Use **Search this table** to find a word, phrase, username, or IP address
across visible columns. Search is case-insensitive and matches literal text.
Use the sidebar to apply the same keyword search to a different table.
Event tables also offer **From** (inclusive) and **Before** (exclusive)
filters in the database connection's displayed time zone. Either boundary
can be left blank. The filter uses `occurred_at` when available, falling
back to `received_at` or `forwarded_at` for tables with those timestamps.
Use **Download CSV** to export all matching rows from the selected table
with the current search and time range. The CSV includes the visible
columns and uses UTF-8 with a byte-order mark for spreadsheet compatibility.
Values that start like formulas are prefixed with an apostrophe in the file.

## Install on the web server

Use Python 3.10 or newer. From the `server/` directory:

```sh
python3 -m venv .browser-venv
.browser-venv/bin/pip install -r browser/requirements.txt
```

Use a PostgreSQL role with CONNECT on the database, USAGE on the relevant
schemas, and SELECT on the tables you want available. For example, run these
statements as the database or table owner, using whichever tables exist:

```sql
GRANT USAGE ON SCHEMA public TO endy_reader;
GRANT SELECT ON public."2FA", public.mikrotik_events TO endy_reader;
```

To share every current table in a specific schema, the owner can grant
`SELECT ON ALL TABLES IN SCHEMA public` instead. New tables appear when the
browser role receives the relevant privileges.

If PostgreSQL is on a separate host, its network and authentication rules
must permit the web server's IP. For a remote PostgreSQL connection, use
`sslmode=verify-full` with the database server's DNS name and trusted CA.

## Set credentials and start

Set the database connection and web login on the web server. Use a distinct
web password. The web login is shared by users of this app, and all users of
that login see the same tables.

```sh
read -rsp 'PostgreSQL connection string: ' BROWSER_DATABASE_URL && printf '\n'
export BROWSER_DATABASE_URL
export BROWSER_USERNAME=endy-viewer
export BROWSER_PASSWORD_HASH="$(
  .browser-venv/bin/python -c 'from getpass import getpass; from werkzeug.security import generate_password_hash; print(generate_password_hash(getpass("Web password: ")))'
)"

.browser-venv/bin/gunicorn --chdir browser --bind 127.0.0.1:8086 \
  --workers 2 'app:create_app()'
```

The connection string can be a PostgreSQL URL or libpq connection string,
for example `host=db.example.internal dbname=endy_logs user=endy_reader sslmode=verify-full`.
For unattended startup, store the connection settings in a protected service
environment file readable only by administrators and use the same Gunicorn
command with absolute paths in your service manager. A PostgreSQL password
can also be supplied by the service account's protected `.pgpass` file.

## Give users an HTTPS URL

Point your HTTPS reverse proxy at `http://127.0.0.1:8086` and restrict the site
to the intended LAN or VPN. For instance, inside your existing Nginx HTTPS
server block for `logs.example.internal`:

```nginx
location / {
    proxy_pass http://127.0.0.1:8086;
    proxy_set_header Host $host;
    proxy_set_header Authorization $http_authorization;
}
```

Use a dedicated hostname and a certificate trusted by the users' browsers.
Open `https://logs.example.internal/` and enter the configured web login.
The browser sends database credentials only from the web server to
PostgreSQL. HTTP Basic authentication requires HTTPS for remote access.

## Monitor the server and collection

Open **Operations** in the web portal or visit `/operations`. The dashboard
shows the Endy host's uptime, load averages, memory and disk usage, systemd
services, PostgreSQL database size and connections, and recent events from
readable Endy tables. Select **Live refresh every 10s** to poll the dashboard.
The dataset timestamps are the event times on the most recently inserted
rows. The recent-events feed samples the latest ten rows from each readable
Endy table. Set `BROWSER_MONITOR_PATH` to the path on the filesystem you
want to monitor, for example `/var/log`.

The forwarding backlog appears if the browser's PostgreSQL role has schema
USAGE and SELECT on `endy_analysis.pending`. These privileges also let that
role read the queued events. Keep them unset if users should only see logs
from the published event tables.

### View storage usage

The **Storage** section shows the size of the connected PostgreSQL database,
its largest readable tables (including indexes), and the disk blocks used by
the local log folders. The defaults are `/var/log/kaspersky`,
`/var/log/Microti`, and `/var/log/mf2`. To override them, set
`BROWSER_LOG_FOLDERS` to a colon-separated list of absolute paths in the
portal's systemd environment file and restart the portal.

Folder measurements are cached for up to about a minute per portal worker.
A missing, inaccessible, or too-slow folder shows **Unavailable**. The
portal service account needs permission to list and traverse the directories
to measure them. It only measures disk usage. On an ACL-capable filesystem,
grant directory access as needed, for example:

```sh
sudo setfacl -m u:endy-web:r-x /var/log/kaspersky /var/log/Microti /var/log/mf2
```

## Enable administrator restarts

Monitoring works with the existing viewer login. To enable service controls,
add the following settings to `/etc/endy-log-browser.env` and restart the
portal. Use an individual administrator's username distinct from the viewer
and a different password. Use HTTPS for remote access.

```ini
BROWSER_ADMIN_USERNAME=your-admin-login
BROWSER_ADMIN_PASSWORD_HASH="paste-the-generated-hash-here"
BROWSER_RESTART_UNITS="endy-analyzer.service"
```

Generate the hash on the server. The command prompts for the password.

```sh
/opt/endy-log-browser/.venv/bin/python -c 'from getpass import getpass; from werkzeug.security import generate_password_hash; print(generate_password_hash(getpass("Admin web password: ")))'
sudoedit /etc/endy-log-browser.env
```

Use `sudo visudo -f /etc/sudoers.d/endy-log-browser` and add this exact
command grant if the portal runs as `endy-web` and the analyzer unit exists:

```sudoers
endy-web ALL=(root) NOPASSWD: /usr/bin/systemctl restart endy-analyzer.service
```

For a collector installed as its own `endy-collector.service`, add that unit
name to `BROWSER_RESTART_UNITS` and a separate exact sudo rule for
`/usr/bin/systemctl restart endy-collector.service`. Keep these units, their
executables, and their configuration outside the portal account's write
permissions. Existing rsyslog-managed collectors appear through rsyslog
status and database activity. Only separately installed Endy units have
restart controls. The browser does not install those units itself.

```sh
sudo visudo -c
sudo systemctl restart endy-log-browser
sudo journalctl -u endy-log-browser -n 30 --no-pager
```

Open **Service controls** and sign in with the administrator account. If
your browser reuses the viewer credentials, open `/operations/admin` in a
private window. Each restart request and result is recorded in the portal
service journal.

## Schedule parser imports from the portal

The **Admin options → Parser schedules** section provides an interval and
a **Get new** button for each configured parser. **Run all parsers** queues
one import for every configured parser, even if its schedule is off.
The worker processes the imports one at a time. Saved intervals are kept.
Schedules start off.
A worker checks for requests every five seconds and runs one import at a
time. Intervals run from the completion of the previous import. The first
run reads the existing archive. Subsequent runs resume from the last
committed complete line, using the original Endy deduplication keys on
retries. A trailing line without a newline is picked up after the newline
arrives. Keep rotated archives available until the worker has read them.

On the Endy server, create a shared state directory. The example assumes
the portal runs as `endy-web`, and the existing Endy collector and writer run
as `endy`. Replace `endy` with your actual Endy Linux account.

```sh
getent group endy-schedule >/dev/null || sudo groupadd --system endy-schedule
sudo install -d -o endy -g endy-schedule -m 2770 /var/lib/endy-parser
```

Create `/etc/endy-parser-sources.json` as root, including only parsers whose
database table is initialized. Use the same source names as the current
imports or live receivers. The paths are absolute file names or glob
patterns for uncompressed archives. For example:

```json
{
  "KSCeventsparser": {"source": "office-ksc-events", "path": "/var/log/kaspersky/events-*.log"},
  "mikrotik": {"source": "office-mikrotik", "path": "/var/log/Microti/events.log"}
}
```

The worker account needs read access to the source files and write access to
their PostgreSQL tables. The example below uses a local peer-authenticated
database with an existing PostgreSQL role matching the Linux account.
For another database connection, put the existing writer's
`LOG_DATABASE_URL` into a protected systemd `EnvironmentFile` instead of
the example `Environment` line.

```sh
sudo tee /etc/systemd/system/endy-parser-worker.service >/dev/null <<'UNIT'
[Unit]
Description=Endy scheduled parser imports
After=network-online.target postgresql.service

[Service]
User=endy
SupplementaryGroups=endy-schedule
UMask=0007
Environment="LOG_DATABASE_URL=dbname=endy_logs"
ExecStart=/opt/endy-log-browser/.venv/bin/python /opt/endy-log-browser/browser/parser_worker.py --config /etc/endy-parser-sources.json --state /var/lib/endy-parser/schedules.db
Restart=on-failure

[Install]
WantedBy=multi-user.target
UNIT

sudo systemctl daemon-reload
sudo systemctl enable --now endy-parser-worker.service
sudo systemctl status endy-parser-worker --no-pager
```

Add `BROWSER_PARSER_STATE=/var/lib/endy-parser/schedules.db` to
`/etc/endy-log-browser.env`. Give the portal service access to the shared
state through a systemd drop-in. Its database connection remains read-only.

```sh
sudo mkdir -p /etc/systemd/system/endy-log-browser.service.d
sudo tee /etc/systemd/system/endy-log-browser.service.d/parser-schedules.conf >/dev/null <<'UNIT'
[Service]
SupplementaryGroups=endy-schedule
UMask=0007
UNIT
sudo systemctl daemon-reload
sudo systemctl restart endy-log-browser
```

Open **Admin options**, save an interval or click **Get new**, then refresh
to see the outcome. Check worker diagnostics with
`sudo journalctl -u endy-parser-worker -n 40 --no-pager`. If a live receiver
already imports the same archives, set the schedule to **Off** for that
source unless you want scheduled replay. A scheduled run using the same
source name will deduplicate existing records.
