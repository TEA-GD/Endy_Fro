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
