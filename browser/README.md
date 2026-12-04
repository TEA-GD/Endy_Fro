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
