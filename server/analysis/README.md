# Endy log analyzer

The analyzer reads events already parsed by Endy. It backfills history from
`public."2FA"`, `public.ksc_events`, or `public.mikrotik_events`, normalizes each event, and forwards
it to a separate PostgreSQL database or an HTTPS JSON receiver.

## Set up the source and destination

From the `server/` directory, use the ingestion virtual environment or install
`ingestion/requirements.txt` in a Python virtual environment.

Set `LOG_DATABASE_URL` to the collector database using the source setup account.
It must be able to create the `endy_analysis` schema, read the selected tables
and create triggers on them. Register only the modules installed in that
database.

```sh
python analysis/analyze_logs.py setup-source --dataset 2fa --dataset ksc --dataset mikrotik
```

The registration queues existing rows and installs an insert trigger in the
same transaction. Registration is safe to repeat. The first setup takes a
write-blocking lock on each selected table while it copies history. For large
tables, schedule the initial backfill during a maintenance window and budget
space in the source database for a copy of the pending history. Later inserts
queue within the collector's own transaction. The queue retains a snapshot
even if a source event is later deleted. Updates to existing rows are outside
the insert-based feed.

Choose one destination.

- **PostgreSQL**. Provision a separate database, set `ANALYZER_DATABASE_URL`
  to that database using its setup role, and run
  `python analysis/analyze_logs.py setup-destination`.
- **HTTPS**. Set `ANALYZER_HTTP_URL` to an ingestion endpoint that accepts one
  JSON event per POST, such as a Logstash HTTP input. Set
  `ANALYZER_HTTP_TOKEN` if the endpoint uses bearer authentication. A 2xx status
  acknowledges receipt. For SIEMs with a vendor-specific envelope or auth
  scheme, use a compatible gateway to map the request.

## Run continuously

For ongoing operation, set `LOG_DATABASE_URL` to the analyzer's source
connection and keep the chosen destination environment variable set. Give
each collector database a unique, stable `ANALYZER_SOURCE_ID`, such as
`office-endy-prod`. It is part of the event ID, so keep it stable across
restarts. Run the worker under a process supervisor with these settings.

```sh
python analysis/analyze_logs.py run
```

Use `run --once` to drain the current queue and exit. The default batch size
is 100, with a two-second poll or retry interval. Override them with
`--batch-size` and `--interval`. For a separate source worker role, grant
`USAGE` on schema `endy_analysis` and `SELECT, DELETE` on
`endy_analysis.pending`. A separate destination worker role needs `INSERT`
on `public.endy_analyzed_events` and `SELECT` on its `event_id` column for
the conflict target. Both roles also need database CONNECT.

The worker acknowledges a batch only after PostgreSQL commits it or HTTPS
accepts every event. Failed batches stay queued and retry in continuous
mode. PostgreSQL deduplicates retries by `event_id`. HTTP delivery is
at least once, and receivers should deduplicate by `event_id` or the
matching `Idempotency-Key` header. A rejected HTTP event keeps the batch
pending, so check worker logs and destination responses if the queue grows.
One worker and one destination consume each source queue. Changing the
destination forwards the pending and future events to the new destination.
Previously acknowledged events stay at the previous destination.

## Read the results

Events have a common timestamp, source, dataset, event type, severity,
outcome, host and message, plus user or endpoint fields where available.
The `original` field preserves the source row, including its raw line and
vendor fields. Send only to a destination authorized to retain those logs.
The first release classifies 2FA outcomes and maps CEF and RFC 5424 syslog
severity. Events without a recognized authentication outcome use
`unknown`.

```sql
SELECT occurred_at, source, event_type, severity, outcome
FROM public.endy_analyzed_events
ORDER BY occurred_at DESC
LIMIT 100;
```

To check backlog on the collector database:

```sql
SELECT dataset, count(*) FROM endy_analysis.pending GROUP BY dataset;
```
