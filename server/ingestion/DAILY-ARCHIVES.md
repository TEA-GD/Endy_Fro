# Daily log archives

Endy uses the **UTC date of receipt** for archive names. A new file starts
when the source sends its first event of the day. The event's own timestamp
remains available in PostgreSQL.

| Source | Raw archive |
| --- | --- |
| Kaspersky | `/var/log/kaspersky/events-YYYY-MM-DD.log` |
| MikroTik | `/var/log/Microti/events-YYYY-MM-DD.log` |
| 2FA | `/var/log/mf2/events-YYYY-MM-DD.log` |
| Watcher Agent | `/var/log/endy-agent/agent-<agent-id>/events-YYYY-MM-DD.jsonl` |

## Switch the existing rsyslog listeners

On the Endy server, from the `server/` directory:

```sh
sudo install -m 0644 ingestion/endy-daily-archives-rsyslog.conf \
  /etc/rsyslog.d/05-endy-daily-archives.conf

sudo grep -nHiE '/var/log/(kaspersky|Microti|mf2)/' \
  /etc/rsyslog.conf /etc/rsyslog.d/*.conf
```

Edit each source's existing `omfile` action. Replace its fixed
`file="/var/log/.../events.log"` option with the appropriate `dynaFile`
option:

| Source | Replacement option |
| --- | --- |
| Kaspersky | `dynaFile="EndyKscDaily"` |
| MikroTik | `dynaFile="EndyMikrotikDaily"` |
| 2FA | `dynaFile="EndyTwoFaDaily"` |

Keep the action's existing raw-message template, ruleset, and input port.
An action already using `KasperskyDailyFile` already writes daily files.
If another application owns the 2FA archive, configure daily rotation in
that writer and set the parser patterns to its resulting paths.

For scheduled parsing, set `fileGroup="endy-schedule"` and
`fileCreateMode="0640"` in each archive action so future files are readable
by the shared group assigned to the worker. This requires the rsyslog process
to have permission to assign that group. The worker also needs directory
listing and traversal for glob patterns. For the existing directories with
restricted permissions, grant the shared group that access:

```sh
sudo setfacl -m g:endy-schedule:r-x /var/log/kaspersky /var/log/Microti /var/log/mf2
sudo rsyslogd -N1 && sudo systemctl restart rsyslog
```

## Keep scheduled imports working

In `/etc/endy-parser-sources.json` replace each entry's single `path` with
a `paths` list if you want the worker to finish the old file and continue
with new daily archives. Use your existing source names and include only
the modules you have installed:

```json
{
  "KSCeventsparser": {
    "source": "office-ksc-events",
    "paths": ["/var/log/kaspersky/events.log", "/var/log/kaspersky/events-*.log"]
  },
  "mikrotik": {
    "source": "office-mikrotik",
    "paths": ["/var/log/Microti/events.log", "/var/log/Microti/events-*.log"]
  },
  "cef": {
    "source": "office-2fa",
    "paths": ["/var/log/mf2/events.log", "/var/log/mf2/events-*.log"]
  }
}
```

Keep any ACLs on the old files until the worker finishes them. The worker
supports either `path` or `paths`. Restart the updated worker and use
**Run all parsers** in the portal to verify the paths.

```sh
sudo python3 -m json.tool /etc/endy-parser-sources.json >/dev/null &&
sudo systemctl restart endy-parser-worker
sudo journalctl -u endy-parser-worker -n 30 -o cat --no-pager
```

## Archive Watcher Agent events by PC

Add these lines under `[Service]` in the existing
`endy-agent-receiver.service` unit to let systemd provision the archive
directory for the receiver account:

```ini
LogsDirectory=endy-agent
LogsDirectoryMode=0750
```

Append `--archive-dir /var/log/endy-agent` to its existing `ExecStart`
line. Leave its connection mode and existing bind address and port in place.
For example, the ending of a plain TCP command would be:

```text
--host 10.10.10.10 --port 7443 --plain-tcp --archive-dir /var/log/endy-agent
```

```sh
sudo systemctl daemon-reload &&
sudo systemctl restart endy-agent-receiver

sudo find /var/log/endy-agent -maxdepth 2 -type f -name 'events-*.jsonl'
```

Watcher's raw archive contains the event payload without the transport
envelope. The receiver appends validated events before inserting into
PostgreSQL, and only acknowledges after the insert commits. An agent
can resend an event after an outage, so the raw archive can contain
multiple copies of the same event ID. PostgreSQL deduplicates by agent
and event ID. These files are written by the receiver and need no parser
schedule of their own.

The portal's **Storage** section can measure the archive directory when its
service account can list and traverse it and its per-agent directories.
Archive creation is separate from retention. Keep or remove older daily files
according to your retention policy and available disk space.

## Schedule Watcher Agent database imports

The agent receiver can keep listening and writing UTC daily JSONL files
while the parser worker imports those files on a schedule. To enable this
mode on an existing installation:

1. Add this entry to the JSON object in `/etc/endy-parser-sources.json`,
   or the file specified by the worker's `--config`:

   ```json
   "agent_archive": {
     "source": "watcher-agent",
     "path": "/var/log/endy-agent/agent-*/events-*.jsonl"
   }
   ```

2. Give the parser worker read access to the archive directories and files.
   For the standard `endy-schedule` shared group, the commands below set
   the group on existing archives and make new directories inherit it.
   The receiver must create group-readable files and searchable directories.
   If its unit sets a restrictive umask, use `UMask=0027` in its service.

   ```sh
   sudo find /var/log/endy-agent -type d -exec chgrp endy-schedule {} + &&
   sudo find /var/log/endy-agent -type d -exec chmod g+rx,g+s {} + &&
   sudo find /var/log/endy-agent -type f -name 'events-*.jsonl' -exec chgrp endy-schedule {} + &&
   sudo find /var/log/endy-agent -type f -name 'events-*.jsonl' -exec chmod g+r {} +
   ```

3. The scheduled writer needs `INSERT` and `SELECT` on the existing
   `public.agent_events` table. Grant these to the PostgreSQL role from the
   parser worker's connection if needed. For example, for the role `endy`:

   ```sh
   sudo -u postgres psql -X -d endy_logs -c 'GRANT INSERT, SELECT ON public.agent_events TO endy;'
   ```

4. Append `--archive-only` to the receiver's existing `ExecStart`. Keep
   its address, port, transport options, and `--archive-dir /var/log/endy-agent`.
   In this mode it acknowledges events after saving them to disk.
   Validate the worker configuration and restart the three services:

   ```sh
   sudo python3 -m json.tool /etc/endy-parser-sources.json >/dev/null &&
   sudo systemctl daemon-reload &&
   sudo systemctl restart endy-agent-receiver endy-parser-worker endy-log-browser
   ```

5. In **Operations → Admin options → Parser schedules**, choose an interval
   for **Watcher Agent** and click **Save**. **Off** disables automatic
   imports. **Get new** or **Run all parsers** can still start an import
   manually. The first import reads existing matching files and
   deduplicates events already in PostgreSQL by agent and event ID. Later
   runs resume from the saved file positions. Keep archives you intend
   to import until the worker finishes reading them.

## Browse, download, and delete archives in the portal

This admin feature lists daily files in the four archive locations above,
with source and UTC date filters. It includes today's files, per-PC agent
archives and any legacy `events.log` files. **Open** previews up to 64 KiB
from the end of a plain archive or the beginning of a gzip archive.
**Yesterday (UTC)** filters to the previous UTC day. Clear that filter or select
an earlier date to see older files. **Download** streams the original file for
any past UTC date, including gzip and Zstandard files. Today’s files and
undated legacy files remain unavailable for download.
For large transfers, run Gunicorn with threaded workers (for example,
`--threads 2`) so an active download can outlast the sync worker timeout.

Only older dated files can be selected for deletion. Deletion skips files
that changed since listing or are detected as open. Imported PostgreSQL
rows remain in the database. On a server with separate `/var/log` and `/`
filesystems, this cleanup frees space on `/var/log`.

Install or update the helper from the trusted Endy checkout as root.
If the portal already manages archives, keep the existing sudoers grant
and `BROWSER_ARCHIVE_ADMIN=1` setting.

Install the helper and open the sudoers file if you need to add the grant:

```sh
sudo install -o root -g root -m 0755 ingestion/archive_admin.py /usr/local/sbin/endy-archive-admin
sudo visudo -f /etc/sudoers.d/endy-archive-admin
```

In the sudoers file add this line, using your actual browser service account
if it differs from `endy-web`. Keep the empty quotes to restrict the grant
to an invocation without command-line arguments.

```sudoers
endy-web ALL=(root) NOPASSWD: /usr/local/sbin/endy-archive-admin ""
```

Add `BROWSER_ARCHIVE_ADMIN=1` to `/etc/endy-log-browser.env`. The portal
also needs its separate admin login configured. Verify the grant and
restart only the browser service:

```sh
sudo visudo -c
printf '{"action":"list","page":1}\n' |
  sudo -u endy-web sudo -n /usr/local/sbin/endy-archive-admin
sudo systemctl restart endy-log-browser
```

Open **Admin options → Manage archive files**. Filter by source or UTC date
and click **Open** to read a file. To remove older archives, select them,
check the confirmation box, and click **Delete selected files**. The portal
reports a result for each file and records the admin's action in the
browser service journal.

## Daily PC summaries and CSV exports

Each run rebuilds one UTC day in these indexed PostgreSQL tables:

| Table | One row per day and PC for each |
|---|---|
| `endy_daily.ksc_event_types` | Kaspersky event type and event name |
| `endy_daily.observed_software` | Agent program |
| `endy_daily.program_connections` | Agent program, destination IP and port |

The rows include the first and last event timestamps and the event count.
The PC key uses the first hostname label in lowercase. By default the job
processes yesterday in UTC. The three CSV files use UTF-8 with BOM and are
published to `/var/lib/endy-pc-summaries` by the supplied service. Rebuild a
date when late imports arrive. The job replaces the summary rows and CSV
files for that date, so a rerun does not accumulate counts.

From the trusted Endy checkout at `/opt/endy-log-browser`:

```sh
sudo install -m 0644 ingestion/systemd/endy-daily-pc-summaries.service /etc/systemd/system/
sudo install -m 0644 ingestion/systemd/endy-daily-pc-summaries.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now endy-daily-pc-summaries.timer
sudo systemctl start endy-daily-pc-summaries.service
sudo journalctl -u endy-daily-pc-summaries.service -n 30 --no-pager
sudo ls -lh /var/lib/endy-pc-summaries
```

The service assumes a local `endy_logs` database and a PostgreSQL peer login
as `postgres`. It runs daily at 00:15 UTC. To rebuild an earlier date:

```sh
sudo -u postgres env LOG_DATABASE_URL=dbname=endy_logs \
  /opt/endy-log-browser/.venv/bin/python ingestion/daily_pc_summaries.py \
  --date 2026-12-01 --output-dir /var/lib/endy-pc-summaries
```

To make the three tables visible in the portal's table browser, grant its
existing read-only role access after the first successful run. Replace
`endy_reader` below if the portal uses a different database role.

```sh
sudo -u postgres psql -X -d endy_logs <<'SQL'
GRANT USAGE ON SCHEMA endy_daily TO endy_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA endy_daily TO endy_reader;
SQL
```

Example query for an indexed daily summary:

```sql
SELECT *
FROM endy_daily.observed_software
WHERE pc = 'teddybear' AND day = DATE '2026-12-01'
ORDER BY event_count DESC;
```

## Process lifetime pilot

The process lifetime worker consumes new rows from `public.agent_events`,
whether they arrived from live ingestion or through the agent archive
parser. It stores one row per host, PID and process start time in
`public."Processlifetimes"`. Repeated process observations update that row.
A reused PID with a different start timestamp creates a new lifetime.

The current Watcher Agent provides process inventories. Their start
timestamps come from the operating system when available. A process absent
from a verified complete inventory receives a `first_missing_at` timestamp,
which is an upper bound on the exit time. Incomplete inventories and silent
agents provide no evidence of a process exit. An explicit `PROCESS_EXIT`
event carrying `PROCESS_STARTED_UTC` and `PROCESS_ID` can set `ended_at` and
the exact duration. Existing agents do not transmit Windows start/stop
audit events or process owners by default, so these fields may be empty.
The worker accepts `STARTED_BY` and `RUNNING_AS` when present in a source
event. Process observations without a PID or start time are skipped.

Install from `/opt/endy-log-browser`, first creating the tables and trigger.
This example also queues the last 24 hours for a pilot. Omit
`--backfill-hours 24` if you want to process only newly imported events.

```sh
sudo -u postgres env LOG_DATABASE_URL=dbname=endy_logs \
  /opt/endy-log-browser/.venv/bin/python ingestion/process_lifetimes.py \
  --setup --backfill-hours 24
sudo install -m 0644 ingestion/systemd/endy-process-lifetimes.service /etc/systemd/system/
sudo install -m 0644 ingestion/systemd/endy-process-lifetimes.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now endy-process-lifetimes.timer
sudo systemctl start endy-process-lifetimes.service
```

The PostgreSQL account installing the trigger must own the source table or
have the required trigger privileges. The supplied unit uses the local
`postgres` peer login to `endy_logs`. The portal reader can be granted
read-only access after setup:

```sh
sudo -u postgres psql -X -d endy_logs \
  -c 'GRANT SELECT ON public."Processlifetimes" TO endy_reader;'
```

### Catch up process lifetimes from daily agent files

With the receiver in archive-only mode, configure the existing **Watcher
Agent** parser to include both historical and current daily JSONL archives:

```json
"agent_archive": {
  "source": "watcher-agent",
  "path": "/var/log/endy-agent/agent-*/events-????-??-??.jsonl"
}
```

Keep the parser worker's existing `--state` file and set the Watcher Agent
schedule to **Every 10 min**. Historical files are imported oldest first.
Subsequent runs skip unchanged files and resume at the last complete line if
a file grew, including late additions to previous days. The lifetime worker
takes only the queued process events and updates the existing process row,
including runs that span midnight. Run **Get new** and then start the
lifetime service manually if you want to verify the first import immediately.

For process events already in PostgreSQL before the lifetime trigger was
installed, run the documented `--backfill-hours` command for the needed
history once. Old snapshots cannot supply exact exit times absent from the
source data.
