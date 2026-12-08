# Endy Log Browser

The browser lists all ordinary and partitioned tables in the configured
PostgreSQL database for which its database role has schema usage and table-wide
SELECT. It groups tables by schema and displays 50 rows per page, ordered by
descending primary key when available. For tables without a primary key, rows
follow their physical order. Row-level security applies to every query.

## Install on the web server

Use Python 3.10 or newer. From the repository root:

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
