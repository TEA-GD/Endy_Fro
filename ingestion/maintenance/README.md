# Kaspersky daily event compaction

Run ksc-dedupe.sql with psql as the owner of public.ksc_events. The default run previews yesterday in UTC+3. Pass -v day=YYYY-MM-DD to select another day. Pass -v apply=on to commit. Run separately for each day you wish to compact. A scheduled run can use the same command without day. Late arrivals and archive reimports need another run for their original date.

Keep a verified backup and raw archives before applying. The first apply alters the table and holds an exclusive lock until commit. Use a maintenance window. Further runs lock the selected rows. Allow temporary disk space for sorting. A failed transaction rolls back. PostgreSQL reuses freed space after vacuum. The script does not shrink the database file immediately.

The earliest row keeps its ID and raw line. Matching requires all business columns including structured details and the original syslog bytes apart from the timestamp token. Unknown headers are skipped. IDs, record hashes, occurred_at and the three compaction columns are excluded. Times embedded in messages remain significant. ksc_times stores distinct original syslog timestamp strings. ksc_count includes the first record. ksc_last_at is set for compacted groups. Deleted IDs are not retained.

The optional portal patch applies to feature/investigation. Reports that count rows see a group once at its first occurrence. Historical hourly totals change and previously materialized summaries are not rebuilt. Use original archives for forensic reconstruction.
