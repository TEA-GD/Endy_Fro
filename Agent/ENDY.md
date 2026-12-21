# Use Watcher Agent with Endy

The `endy-agent` branch adds an optional Endy mode to the Watcher Agent.
It keeps the existing local spool and acknowledges events by ID after
the server stores them. When `endy_token` is configured, the agent connects
over TLS and validates the receiver certificate using the OS trust store.
Set `endy_tls` to `true` to use Endy TLS with a receiver configured for
source-IP authorization. When both settings are absent, the agent uses
the existing Listener collector protocol.

## Build or upgrade an endpoint

Use the .NET 10 SDK. On Windows, rebuild the installer with
`Agent\build\Build-Windows.bat` and follow the existing
[Windows installation guide](README-WATCHER.md). On Debian 12 or 13 amd64, use the
[Linux package instructions](README-linux.md). On a machine with the .NET 10
runtime, you can also build and run the agent directly:

```sh
dotnet build Agent/src/WatcherAgent -c Release --no-self-contained -p:PublishSingleFile=false
dotnet Agent/src/WatcherAgent/bin/Release/net10.0/WatcherAgent.dll --config /absolute/path/to/agent.json
```

Deploy the [Endy receiver](https://github.com/TEA-GD/Endy_Fro/blob/add-endy-agent/ingestion/ENDY-AGENT.md)
first. Then stop the installed agent and open its protected configuration file:
`C:\ProgramData\WatcherAgent\agent.json` on Windows or
`/etc/watcher-agent/agent.json` on Linux. Keep the existing `agent_id`,
`spool_dir`, and `device_category`. Set these destination values:

```json
{
  "collector_host": "endy.example.internal",
  "collector_port": 7443,
  "endy_token": "REPLACE_WITH_THIS_AGENTS_64_HEX_TOKEN"
}
```

Merge these properties into the existing JSON object. The token must match
the entry for that exact agent ID on the Endy server. Configure the system
to trust the CA that issued the Endy receiver certificate, and use the
DNS name or IP in that certificate. Then use **Launch Agent** on Windows
or `sudo systemctl restart watcher-agent` on Linux. New data should appear
in Endy's `agent_events` table. Existing unsent records use the destination
selected in the agent configuration.

## Connect without a token

On the Endy server, configure the receiver with `--agent-ips`, using a
mapping from this endpoint's existing ID to the dedicated IPv4 address the
server sees. On the endpoint, keep the configured ID, spool and device
category, and set these destination properties:

```json
{
  "collector_host": "endy.example.internal",
  "collector_port": 7443,
  "endy_tls": true
}
```

Remove any existing `endy_token` property, keep the receiver certificate
trusted on the endpoint, and restart the agent. See the
[receiver's IP authorization instructions](https://github.com/TEA-GD/Endy_Fro/blob/add-endy-agent/ingestion/ENDY-AGENT.md#token-free-mode-on-a-trusted-lan-or-vpn).

## Connect without a token when the IP changes

Use the receiver's [mutual TLS mode](https://github.com/TEA-GD/Endy_Fro/blob/add-endy-agent/ingestion/ENDY-AGENT.md#token-free-mode-for-dynamic-ips).
Keep the existing agent ID and spool. On Windows, enroll the endpoint's
client certificate in **Local Computer → Personal** with its private key
accessible to the agent's service account. The installed Windows agent
runs as SYSTEM. To list the machine certificate thumbprints in PowerShell:

```powershell
Get-ChildItem Cert:\LocalMachine\My |
  Select-Object Subject, Thumbprint, HasPrivateKey
```

Keep the receiver host and port set in `agent.json`, remove any
`endy_token`, and add the client certificate's Windows **Thumbprint**:

```json
{
  "endy_client_thumbprint": "PASTE_THE_WINDOWS_CERTIFICATE_THUMBPRINT"
}
```

The Windows thumbprint identifies the local certificate in the store. On
the receiver, register the SHA-256 fingerprint of the same public
certificate.

On Linux, set `endy_client_cert` and `endy_client_key` to absolute paths
to the PEM certificate and its unencrypted private key, protected so only
the agent account can read the key. Remove any `endy_token` and
`endy_client_thumbprint` settings. Restart the agent after configuring
the certificate.
