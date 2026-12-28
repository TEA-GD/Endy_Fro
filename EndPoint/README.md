# Endy endpoints

Run Watcher build commands from this directory.

- [Watcher for Windows and installer](Agent/README.md)
- [Watcher for Linux](Agent/README-linux.md)
- [Receiver settings](Agent/ENDY.md) and [UDP support](Agent/UDP.md)
- [Thunderbird source](thunderbird/) and [Endy Mail Log 1.3.1 XPI](downloads/Endy-Mail-Log.xpi?raw=true)

Review the [mail setup and privacy notes](../server/MAIL-LOG.md) before deployment. The extension sends default-account mail metadata over plain HTTP to 10.10.10.10 on port 8290. Run `node tests/mail.js` for simulated events.
