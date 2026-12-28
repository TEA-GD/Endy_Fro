# Agent for GD426-Мечта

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
