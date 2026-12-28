# Endy server

## Downloads

- [Server (ZIP)](https://raw.githubusercontent.com/TEA-GD/Endy_Fro/reorganize/endy/server/downloads/server.zip)

Run the linked instructions from this directory.

1. [Install Endy and configure PostgreSQL ingestion](ingestion/README.md) for 2FA, Kaspersky and MikroTik.
2. [Configure the Watcher receiver](ingestion/ENDY-AGENT.md) and [mail receiver](MAIL-LOG.md).
3. [Set up the portal](browser/README.md). Keep browser and ingestion together.
4. [Configure analysis and forwarding](analysis/README.md).

See [daily archives](ingestion/DAILY-ARCHIVES.md), [systemd units](ingestion/systemd/) and [KSC maintenance](ingestion/maintenance/). The optional [process indexes](ingestion/maintenance/process-indexes.sql) are for large databases.

Run the portal tests with the browser requirements and pgserver installed in an isolated environment.

```bash
for test in browser/test_*.py; do PYTHONPATH=. python "$test" || exit 1; done
```

## Input activity

After initializing public.agent_events, back up the database. Run the following as an administrator from server/ on the PostgreSQL host. Replace endy_reader if the portal uses a different database role.

```bash
sudo -u postgres psql -X -v ON_ERROR_STOP=1 -d endy_logs < ingestion/maintenance/input-activity.sql
sudo -u postgres psql -X -v ON_ERROR_STOP=1 -d endy_logs -c 'GRANT SELECT ON public.input_activity TO endy_reader'
```

The first transaction installs a trigger for INPUT_5M_0 and INPUT_5M_1 only. The second moves historical input rows into the dedicated table and removes them from agent_events. If the second transaction fails, fix the error and run the script again. Source event IDs and duplicate reports are discarded. Existing archive files are unchanged. Reimporting archived input reports will repopulate their intervals. Retention for the new table is independent. No automatic deletion schedule is installed.

One row represents one computer and five-minute interval. Host names are lowercased. Any observed 1 wins over a 0 and the earliest receipt time is retained. The table contains no typed keys, account names or per-input timestamps. All users sharing the granted portal database role can view these activity records. Grant access only to authorized readers.

Open Активность пользователей. Select a PC and choose a calendar day, Monday–Sunday week or month in UTC+3. The overview lists PCs reporting in that period. Enter an exact PC name to check a missing PC. Counts refer to observed intervals, not hours worked. Missing reports are distinct from zero. The portal also shows the daily grid under Processlifetimes and По процессам. The Windows agent needs the optional activity feature enabled.
