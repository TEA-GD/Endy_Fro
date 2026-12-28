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
