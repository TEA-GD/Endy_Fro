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

On the Endy server, from the repository root:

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
