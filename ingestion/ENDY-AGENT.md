# Endy endpoint agent

The Watcher Agent sends Listener connection events, endpoint snapshots,
and process and network metadata to PostgreSQL. The Endy receiver supports
plain TCP for a trusted LAN and TLS modes for authenticated endpoints. Events stay in the agent's disk spool
until Endy acknowledges a committed insert. Replayed event IDs are
deduplicated per agent. The optional mail attachment bridge remains
disabled unless explicitly configured in the agent.

## Install the receiver on the Endy server

Use a checkout of Endy's `add-endy-agent` branch and its Python environment
with `ingestion/requirements.txt` installed. Reuse the portal environment if
you already have it. Otherwise, create one with `python3 -m venv .venv`
and run `.venv/bin/pip install -r ingestion/requirements.txt`. Initialize
the PostgreSQL table as the database owner before starting the receiver:

```sh
export LOG_DATABASE_URL='dbname=endy_logs'
.venv/bin/python ingestion/import_logs.py init-module --module EndyAgentEvents
```

The examples use a local peer-authenticated connection as the Endy OS user.
For a separate receiver role, grant CONNECT to `endy_logs`, USAGE on schema
`public`, INSERT on `public.agent_events`, and SELECT on its `source` and
`event_id` columns for deduplication. For the portal's read-only role:

```sql
GRANT SELECT ON public.agent_events TO endy_reader;
```

### Plain TCP on a trusted LAN

An existing Watcher Agent can send directly to this receiver using its
original config. In `endy-agent-receiver.service`, set `ExecStart` to:

```ini
ExecStart=/opt/endy-log-browser/.venv/bin/python /opt/endy-log-browser/ingestion/agent_receiver.py --host 10.10.10.10 --port 7443 --plain-tcp
```

Set the correct Endy LAN IP and keep the existing `LOG_DATABASE_URL` and
service user. Reload and start the service:

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now endy-agent-receiver.service
sudo systemctl restart endy-agent-receiver.service
```

On the agent, set `collector_host` to the Endy LAN IP and `collector_port`
to 7443. Leave the existing agent ID and spool path in place. On versions
that have Endy TLS settings, remove the `endy_tls`, `endy_token` and
`endy_client_*` properties. Restart the agent and check `agent_events`.
No IP registration is needed when a device's DHCP address changes.

This port carries unencrypted, unauthenticated telemetry. Restrict access to
the intended LAN or VPN: any device that can reach it can submit events and
claim another agent's name.

The receiver accepts one UTF-8 JSON event per newline, either wrapped in
an `event` property like Watcher or as a bare event object. A bare event
requires `EVENT_ID` (UUID), `EVENT_TYPE`, `TIMESTAMP_UTC` (ISO timestamp
with offset), and `MONITORED_HOST` or `SOURCE_DOMAIN_NAME`, plus optional
metadata fields. The receiver replies `ACK <event-id>` after PostgreSQL
commits, so clients can retry unacknowledged events.

### TLS with per-endpoint tokens

Create a token per endpoint with `openssl rand -hex 32`. Create an
`agents.json` file with a mapping like the following. Replace the value
with the generated token and keep this file readable only by the receiver
account and its administrators.

```json
{
  "office-pc01": "REPLACE_WITH_64_HEX_CHARACTERS"
}
```

Use a server TLS certificate trusted by the endpoint PCs. Its subject
alternative name must cover the DNS hostname or IP the agents connect to.
Use the actual paths to the certificate chain, key, and token file in place
of the examples below. Keep the private key readable by the receiver account.

```sh
.venv/bin/python ingestion/agent_receiver.py \
  --host 10.10.10.10 --port 7443 \
  --cert /etc/endy-agent/tls/server.crt \
  --key /etc/endy-agent/tls/server.key \
  --agents /etc/endy-agent/agents.json
```

Allow TCP 7443 from the managed endpoints. After confirming the foreground
receiver starts, stop it with Ctrl+C and create
`/etc/systemd/system/endy-agent-receiver.service`. Replace `User=endy`
with the Linux account that can read the certificate, key and token file
and write to PostgreSQL. Adapt the checkout paths and bind IP.

```ini
[Unit]
Description=Endy endpoint agent receiver
Wants=network-online.target
After=network-online.target postgresql.service

[Service]
User=endy
Environment="LOG_DATABASE_URL=dbname=endy_logs"
ExecStart=/opt/endy-log-browser/.venv/bin/python /opt/endy-log-browser/ingestion/agent_receiver.py --host 10.10.10.10 --port 7443 --cert /etc/endy-agent/tls/server.crt --key /etc/endy-agent/tls/server.key --agents /etc/endy-agent/agents.json
Restart=on-failure
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
```

If the database connection contains a password, put it in a protected
`EnvironmentFile` instead of the example `Environment` line. Start the
receiver and check its journal:

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now endy-agent-receiver
sudo journalctl -u endy-agent-receiver -n 30 --no-pager
```

Restart the receiver after changing tokens.

## Token-free mode on a trusted LAN or VPN

For endpoints with stable, dedicated IPv4 addresses, save an
`/etc/endy-agent/agent-ips.json` file such as:

```json
{
  "office-pc01": "10.11.11.10"
}
```

Use the endpoint's source IP as seen by the Endy server. Each agent ID needs
a distinct IPv4 address. Endy checks the TCP peer address and the claimed
agent ID together. This mode trusts the network's IP assignment, so restrict
TCP 7443 to your managed endpoints. For changing addresses or shared NAT, use certificate or token mode.

In the receiver command or service `ExecStart`, replace
`--agents /etc/endy-agent/agents.json` with
`--agent-ips /etc/endy-agent/agent-ips.json`. Keep the certificate and key
options. After editing the systemd unit, run:

```sh
sudo systemctl daemon-reload
sudo systemctl restart endy-agent-receiver
```

On the endpoint, set `endy_tls` to `true` and remove `endy_token` from the
agent config. Use the existing agent ID and spool path. The endpoint still
validates the Endy certificate.

## Token-free mode for dynamic IPs

Use mutual TLS when endpoint addresses change. The agent keeps its stable
`agent_id` and presents a client certificate. Endy verifies that the client
certificate chains to your configured CA and that the certificate's SHA-256
fingerprint matches the entry for that agent ID. The connection can come from
a different IP after a DHCP lease change.

Issue a distinct client certificate to each managed endpoint with the
**Client Authentication** extended key usage. If you use your internal CA,
export its public CA chain as PEM and keep the client private key on the
endpoint. Keep the server's existing TLS certificate and key. Obtain the
public client certificate's SHA-256 fingerprint:

```sh
openssl x509 -in office-pc01-client.pem -noout -fingerprint -sha256
```

In `/etc/endy-agent/agent-certs.json`, map the agent ID to the fingerprint
shown after `=`. Colons and either letter case are accepted.

```json
{
  "office-pc01": "PASTE_THE_CLIENT_CERTIFICATE_SHA256_FINGERPRINT"
}
```

In the receiver's `ExecStart`, replace its current `--agents` or
`--agent-ips` option and file path with:

```text
--agent-certs /etc/endy-agent/agent-certs.json --client-ca /etc/endy-agent/client-ca.pem
```

Make sure the service account can read both files, then run
`sudo systemctl daemon-reload && sudo systemctl restart endy-agent-receiver`.
The endpoint still validates the server certificate. When replacing or
revoking an endpoint certificate, update or remove its fingerprint and
restart the receiver.

## Install the endpoint agent

Use the [Listener `endy-agent` branch](https://github.com/TEA-GD/Listener/tree/endy-agent/Agent).
Its documentation covers building the Windows installer or Linux agent with
.NET 10 and adding the Endy host, port, and authentication settings to `agent.json`. Keep the
existing agent ID if you are migrating its pending spool.

## Verify delivery

In the portal, open `public.agent_events`. It lists the agent ID, event
timestamp and type, source and destination addresses and ports, and process
details where present. The Operations page includes these events in its
collection overview. From PostgreSQL:

```sql
SELECT received_at, host, event_type, source_ip, destination_ip, process_name
FROM public.agent_events
ORDER BY id DESC
LIMIT 20;
```

If you already use the analyzer and want these events forwarded, register
the new dataset once after initializing the table:

```sh
.venv/bin/python analysis/analyze_logs.py setup-source --dataset agent
```

Restart an existing analyzer worker with the updated checkout so it recognizes
the new dataset.
