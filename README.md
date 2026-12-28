# Endy

## Downloads

- [PC agent · Windows installer source (ZIP)](https://raw.githubusercontent.com/TEA-GD/Endy_Fro/reorganize/endy/EndPoint/downloads/PC-Agent.zip)
- [EndPoint (ZIP)](https://raw.githubusercontent.com/TEA-GD/Endy_Fro/reorganize/endy/EndPoint/downloads/EndPoint.zip)
- [Server (ZIP)](https://raw.githubusercontent.com/TEA-GD/Endy_Fro/reorganize/endy/server/downloads/server.zip)
- [ExtraFeatures (ZIP)](https://raw.githubusercontent.com/TEA-GD/Endy_Fro/reorganize/endy/ExtraFeatures/downloads/ExtraFeatures.zip)
- [Thunderbird (XPI)](https://raw.githubusercontent.com/TEA-GD/Endy_Fro/reorganize/endy/EndPoint/downloads/Endy-Mail-Log.xpi)

**Windows x64** — Extract the PC agent ZIP. On a Windows build PC with the .NET 10 SDK, open `EndPoint` and double-click `Build-PC-Agent.cmd`. The script opens the output folder after a successful build. Copy `WatcherInstaller.exe` to the target PC and run it as administrator. Choose **Install / Update**. The self-contained installer needs no SDK on the target PC.

| Directory | Contents |
| --- | --- |
| [server](server/) | Linux portal, PostgreSQL ingestion, receivers, analysis and maintenance |
| [EndPoint](EndPoint/) | Windows and Linux Watcher agents, installers and Thunderbird extension |
| [ExtraFeatures](ExtraFeatures/) | Desktop analyzers, Service Desk demo and historical updates |

## Deployment

Run server commands from `server/` and agent build commands from `EndPoint/`. Keep the full checkout for desktop analyzer builds because they reuse server parsers.

Existing installations keep their current paths. For example, an installation that expects `/opt/endy-log-browser/browser/app.py` uses the **contents** of `server/` under `/opt/endy-log-browser/`. Keep existing service settings, credentials, databases and virtual environments. Moving files on GitHub does not update running services.

The portal includes the investigation timeline, UTC+3 process and network views, executable paths and KSC filtering. Historical patches are for older installations. A fresh checkout already contains the portal changes.

## Sources

This layout combines [Endy portal and Watcher](https://github.com/TEA-GD/Endy_Fro/tree/2f2ed54c6fcd0de9684c854bb5021e1eea9ca27257e3272027174fd4c61509cb), [desktop analyzers](https://github.com/TEA-GD/Endy_Fro/tree/f31b68d6257e9050b188fbe56096f52a8d25c66355ccbdd6f76c616dcc9d266b) and the [mail receiver and extension 1.3.1](https://github.com/TEA-GD/MAIL_agents/tree/cb7da2ec71ce6aad8ab213b0524b3813930792d1). Mail files are a snapshot. Changes in MAIL_agents require a separate sync.

Maintainers can rebuild ZIPs from the staged files with `python3 ExtraFeatures/package.py` at the repository root. Stage the updated ZIPs and SHA256SUMS before committing.
