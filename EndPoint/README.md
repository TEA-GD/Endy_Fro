# Endy endpoints

## Downloads

- [PC agent · Windows installer source (ZIP)](https://raw.githubusercontent.com/TEA-GD/Endy_Fro/reorganize/endy/EndPoint/downloads/PC-Agent.zip)
- [EndPoint (ZIP)](https://raw.githubusercontent.com/TEA-GD/Endy_Fro/reorganize/endy/EndPoint/downloads/EndPoint.zip)
- [Thunderbird (XPI)](https://raw.githubusercontent.com/TEA-GD/Endy_Fro/reorganize/endy/EndPoint/downloads/Endy-Mail-Log.xpi)

**Windows x64** — Extract the PC agent ZIP. On a Windows build PC with the .NET 10 SDK, open `EndPoint` and double-click `Build-PC-Agent.cmd`. The script opens the output folder after a successful build. Copy `WatcherInstaller.exe` to the target PC and run it as administrator. Choose **Install / Update**. The self-contained installer needs no SDK on the target PC.

Run Watcher build commands from this directory.

- [Watcher for Windows and installer](Agent/README.md)
- [Watcher for Linux](Agent/README-linux.md)
- [Receiver settings](Agent/ENDY.md) and [UDP support](Agent/UDP.md)
- [Thunderbird source](thunderbird/) and [Endy Mail Log 1.3.1 XPI](downloads/Endy-Mail-Log.xpi?raw=true)

Review the [mail setup and privacy notes](../server/MAIL-LOG.md) before deployment. The extension sends default-account mail metadata over plain HTTP to 10.10.10.10 on port 8290. Run `node tests/mail.js` for simulated events.
