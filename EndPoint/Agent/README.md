# Agent for GD426-Мечта

## Downloads

- [PC agent · Windows installer source (ZIP)](https://raw.githubusercontent.com/TEA-GD/Endy_Fro/reorganize/endy/EndPoint/downloads/PC-Agent.zip)

**Windows x64** — Extract the PC agent ZIP. On a Windows build PC with the .NET 10 SDK, open `EndPoint` and double-click `Build-PC-Agent.cmd`. The script opens the output folder after a successful build. Copy `WatcherInstaller.exe` to the target PC and run it as administrator. Choose **Install / Update**. The self-contained installer needs no SDK on the target PC.

This folder contains the Watcher Agent and Windows installer sources from
the Listener `endy-agent` branch at commit `353245d`, together with the shared
files required to build them from this repository.

## Build and install on Windows

1. Extract the repository and install the **.NET 10 SDK**.
2. Run `Agent\build\Build-Windows.bat`.
3. Run `Agent\output\windows-installer\WatcherInstaller.exe`. Enter your
   GD426-Мечта receiver address and port, then install or update the agent.
   For the existing receiver setup, use `10.10.10.10` and TCP port `7443`.
4. Check the portal's `agent_events` table after the PC sends a batch.

Use the existing agent configuration and spool when upgrading a PC.
For the plaintext receiver, use it only on the trusted network and leave the
TLS and token settings unset. The [server setup guide](../../server/ingestion/ENDY-AGENT.md)
covers collector installation and archive imports. For authenticated
connections see [Endy modes](ENDY.md).

The solution for Visual Studio is `Agent\Watcher-Compiled-Installer.sln`.
The agent sends process snapshots used by `Processlifetimes`.

## Process accounts

In Endy open Processlifetimes and select a computer and day. The portal shows the launch account and execution account separately. The grouped process view lists distinct accounts across launches. Use the individual PID history to see the pair for each launch.

Windows snapshots read the process token account when available. On Windows, **Install / Update** calls the agent once as administrator to check and, if necessary, enable local **Audit Process Creation → Success**. The installer logs the result and continues if verification fails. This computer-wide setting increases Security log volume and stays enabled after uninstall. If a separate command-line logging policy is already active, Windows may include command arguments in its own Security log. Watcher does not enable that policy or forward those arguments.

For an existing updated agent, run `& "C:\Program Files\Watcher\Agent\WatcherAgent.exe" --enable-process-audit` from elevated PowerShell to repeat the check. Managed policy can override local settings. Watcher does not enforce the setting on each heartbeat.

 The agent needs read access to Security event 4688. Command line recording is unnecessary. The agent matches the creator subject by PID, executable path and creation time within one second. It checks at most 512 recent events within five minutes with a time budget. An account can belong to an automated task or service. This match alone cannot identify a human operator.

Linux snapshots record the effective UID, including root. They do not identify the launch account. The lifetime parser keeps the first available account per launch. Snapshot gaps, protected processes, missed audit events and older agents can leave these values unknown. The default lifetime timer runs every ten minutes. Account names are included in process metadata. Restrict portal and collector access accordingly.

## Optional Windows input activity

The installer checkbox **Report keyboard or mouse activity every 5 minutes** is off by default. Install / Update saves the selection as `collect_input_activity` in agent.json. Clear the box and update to stop future reporting. Notify users and confirm the deployment is authorized before enabling it.

The Windows x64 agent checks the OS last-input time in active desktop and Remote Desktop sessions in its regular polling loop. It uses no keyboard hooks and collects no keys, text, pointer positions, click details or counts. One PC-wide event is sent for each observed, completed clock interval (00:00–00:05, 00:05–00:10, etc.). The time is the interval start. INPUT_5M_1 means input was observed and INPUT_5M_0 means no input was observed with sufficient coverage. Only the bit and standard host, category, interval and event ID metadata enter the upload queue and Endy database. Exact last-input times and session IDs are not sent.

In Processlifetimes or IP-подключения → По процессам expand Активность ввода. Gaps, unsupported sessions, no active session, restarts and ambiguous boundaries can leave an interval blank. The first partial interval can report observed activity but cannot establish inactivity. The signal can include automated input and does not establish a person's identity, presence or productivity. Historical activity cannot be recovered. Linux does not collect this signal.

## Optional browser DNS reporting on Windows

Install the Endy browser-dns.sql migration first. Select Browser DNS domains and accounts (Sysmon 22) in Install / Update, or set collect_browser_dns to true in agent.json and restart Watcher. Disabled by default. Requires Sysmon Operational event 22 on the workstation, with read permission. No DC or browser configuration is changed. Use only on managed machines with user notification and authorized access to the receiver, logs, and reports. The default plain TCP transport exposes domains and accounts on the network. Use a protected network.

The collector polls at most every 30 seconds, reading up to 4096 recent DNS events over two minutes. A busy log, slow polling, downtime, browser DNS over HTTPS or cached results can leave gaps. Event 22 may include background and failed queries. The process image basename is an indicator only. browser.exe is ambiguous. No browser profile, cookie store, page title or URL is read. The process account may be absent. Stop future collection by clearing the option and updating. Already queued events can still arrive.
