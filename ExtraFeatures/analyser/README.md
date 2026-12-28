# Endy Analyser for Windows

Review repeated events from Endy and save a local Safe, Unsafe, or Unreviewed
decision for each event group. Decisions are annotations for the analyst.

## Start

1. Download and extract the entire Endy repository branch on Windows.
2. Install Python 3.11 or later from python.org with Tcl/Tk and the Windows
   Python launcher.
3. Open the `ExtraFeatures/analyser` folder and double-click `Start-Analyser.cmd`.

No Python packages or PostgreSQL credentials are required. The application
keeps counts, a sample per group, and verdicts in
`%LOCALAPPDATA%\EndyAnalyser\review.sqlite3`. Close the application before
copying the file for backup.

## Import and review

1. Export a table from the Endy portal using **Download CSV**, or export as
   CSV with column headers and UTF-8 from DBeaver.
2. Select the corresponding **Log source** and choose **Import files**.
   You can also import the matching daily Endy `.log` or agent `.jsonl`
   files, including gzip versions. Import one source type at a time.
3. Select a group and click **View sample** to inspect a representative event.
   Click **Mark safe**, **Mark unsafe**, or **Mark unreviewed**. Future events
   matching that group inherit its current verdict.
4. Use the verdict filter and search to review the remaining groups.

Try `sample-agent-events.csv` with **Agent events** selected. The six
connection rows appear as one group with a count of six, and the process
event appears separately. Mark the connection group Safe, close the app,
and launch it again to verify the verdict persists.

## Grouping and counts

- Agent and router connection events with an identified source, destination,
  protocol, and destination port are grouped by those values plus process,
  event type and outcome, when present. Source port and timestamp do not
  enter the group key.
- Process events use the reporting host, program, event type, and outcome.
  Kaspersky groups use the endpoint, event code, program, object, result
  and message fields. 2FA groups include the account and outcome.
- Agent event UUIDs and Endy table row IDs help identify repeated imports.
  Exact copies of raw records without identifiers are counted once.
  Importing the same non-agent events as both raw archives and CSV can count
  them twice. For consistent totals, use one export format per dataset.
- Counts reflect the files imported into the local database. Timestamps
  with a timezone are displayed in UTC. Labels apply to the recorded
  group signature, so newly observed destinations or programs can be
  reviewed independently.
