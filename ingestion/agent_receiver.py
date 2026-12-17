"""Receive Watcher Agent events over TLS or explicitly enabled plaintext TCP."""

import argparse
from datetime import datetime, timezone
import hashlib
import hmac
from ipaddress import IPv4Address
import json
import logging
import os
from pathlib import Path
import re
import socketserver
import ssl
from threading import BoundedSemaphore
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from EndyAgentEvents import INSERT


MAX_LINE = 32768
AGENT_ID = re.compile(r"[A-Za-z0-9_.-]{1,120}")
TOKEN = re.compile(r"[A-Fa-f0-9]{64}")
EVENT_TYPE = re.compile(r"[A-Z0-9_]{1,64}")


def whole_number(value, maximum):
    if value and value.isascii() and value.isdecimal() and len(value) <= 10:
        number = int(value)
        return number if number <= maximum else None
    return None


def normalize_event(event, agent):
    if not isinstance(event, dict) or any(
        not isinstance(value, str) or "\x00" in key or "\x00" in value
        for key, value in event.items()
    ):
        raise ValueError("invalid event fields")
    hosts = [event[field] for field in ("MONITORED_HOST", "SOURCE_DOMAIN_NAME") if event.get(field)]
    if not hosts or any(host != agent for host in hosts):
        raise ValueError("event host does not match the authenticated agent")
    event_type = event.get("EVENT_TYPE", "")
    if not EVENT_TYPE.fullmatch(event_type):
        raise ValueError("invalid event type")
    occurred_at = datetime.fromisoformat(event.get("TIMESTAMP_UTC", "").replace("Z", "+00:00"))
    if occurred_at.utcoffset() is None:
        raise ValueError("event timestamp must include its timezone")
    event_id = event.get("EVENT_ID", "")
    if str(UUID(event_id)) != event_id.lower():
        raise ValueError("invalid event id")

    context = {}
    if event_type in {"PROCESS_CONTEXT", "NETWORK_CONTEXT"}:
        context = json.loads(event.get("CONTEXT_JSON", "{}"))
        if not isinstance(context, dict):
            raise ValueError("invalid context")
    process = event.get("PROCESS_NAME") or context.get("name")
    if not isinstance(process, str):
        process = None
    executable = event.get("SOFTWARE_THAT_USED") or context.get("path")
    if not isinstance(executable, str):
        executable = None
    return {
        "source": agent, "event_id": event_id, "occurred_at": occurred_at,
        "host": agent, "event_type": event_type, "device_category": event.get("DEVICE_CATEGORY") or None,
        "protocol": event.get("PROTOCOL") or None, "source_ip": event.get("SOURCE_IP") or None,
        "source_port": whole_number(event.get("SOURCE_PORT"), 65535),
        "destination_ip": event.get("RECIEVER_IP") or None,
        "destination_port": whole_number(event.get("PORT_USED"), 65535),
        "process_id": whole_number(event.get("PROCESS_ID") or str(context.get("pid", "")), 2147483647),
        "process_name": process, "executable": executable,
        "message": f"{event_type} · {process}" if process else event_type,
        "details": Jsonb(event),
    }


def archive_event(root, agent, event, received_at):
    import fcntl

    # Prefix the validated ID so even "." and ".." remain ordinary directory names.
    folder = root / f"agent-{agent}"
    folder.mkdir(mode=0o750, exist_ok=True)
    path = folder / f"events-{received_at.date().isoformat()}.jsonl"
    entry = json.dumps(event, ensure_ascii=True, separators=(",", ":")).encode("utf-8") + b"\n"
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o640)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        size = os.fstat(descriptor).st_size
        try:
            if os.write(descriptor, entry) != len(entry):
                raise OSError("Short write in the agent archive")
            os.fsync(descriptor)
        except OSError:
            os.ftruncate(descriptor, size)
            raise
    finally:
        os.close(descriptor)


class EventReceiver(socketserver.BaseRequestHandler):
    def handle(self):
        connection = None
        agent = None
        try:
            self.request.settimeout(15)
            tls = self.server.tls
            with tls.wrap_socket(self.request, server_side=True) if tls else self.request as transport:
                with transport.makefile("rb") as events:
                    for index in range(1000):
                        line = events.readline(MAX_LINE + 1)
                        if not line:
                            return
                        received_at = datetime.now(timezone.utc)
                        if len(line) > MAX_LINE or not line.endswith(b"\n"):
                            raise ValueError("invalid event length")
                        envelope = json.loads(line.decode("utf-8"))
                        if not isinstance(envelope, dict):
                            raise ValueError("invalid envelope")
                        event = envelope.get("event")
                        if tls is None:
                            event = envelope.get("event", envelope)
                            agent = self.reported_agent(event)
                        elif index == 0:
                            agent = self.authenticate(envelope, transport)
                        record = normalize_event(event, agent)
                        if self.server.archive_dir is not None:
                            archive_event(self.server.archive_dir, agent, event, received_at)
                        if self.server.database is not None:
                            if connection is None:
                                connection = psycopg.connect(self.server.database, autocommit=True, connect_timeout=5)
                                connection.execute("SET synchronous_commit = 'on'")
                                connection.execute("SET statement_timeout = '5s'")
                            connection.execute(INSERT, record)
                        # Archive writes are synced, and live database writes commit, before ACK.
                        pipeline = " PIPELINE64" if index == 0 and envelope.get("request_pipeline") is True else ""
                        transport.sendall(f"ACK {record['event_id']}{pipeline}\n".encode("ascii"))
        except (OSError, ValueError, RecursionError, psycopg.Error) as error:
            logging.warning("Agent connection ended (%s, %s)", type(error).__name__,
                            getattr(error, "sqlstate", None) or "no SQLSTATE")
        finally:
            if connection is not None:
                connection.close()

    @staticmethod
    def reported_agent(event):
        if not isinstance(event, dict):
            raise ValueError("invalid event")
        agent = event.get("MONITORED_HOST") or event.get("SOURCE_DOMAIN_NAME")
        if not isinstance(agent, str) or not AGENT_ID.fullmatch(agent):
            raise ValueError("invalid reported agent ID")
        return agent

    def authenticate(self, envelope, transport):
        agent = envelope.get("endy_agent")
        expected = self.server.agents.get(agent) if isinstance(agent, str) else None
        if not expected:
            raise ValueError("authentication failed")
        if self.server.auth_mode == "address":
            if self.client_address[0] != expected:
                raise ValueError("agent source IP is not allowed")
        elif self.server.auth_mode == "certificate":
            certificate = transport.getpeercert(binary_form=True)
            if not certificate or not hmac.compare_digest(hashlib.sha256(certificate).hexdigest(), expected):
                raise ValueError("client certificate does not match the configured agent")
        else:
            token = envelope.get("endy_token")
            if not isinstance(token, str) or not TOKEN.fullmatch(token):
                raise ValueError("authentication failed")
            if not hmac.compare_digest(token, expected):
                raise ValueError("authentication failed")
        return agent


class AgentServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True

    def __init__(self, address, tls, agents, database, max_clients, *, auth_mode="token", archive_dir=None):
        self.tls = tls
        self.agents = agents
        self.auth_mode = auth_mode
        self.archive_dir = archive_dir
        if database is None and archive_dir is None:
            raise ValueError("An archive directory is required without a database")
        self.database = database
        self.slots = BoundedSemaphore(max_clients)
        super().__init__(address, EventReceiver)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


def load_agents(path, auth_mode):
    agents = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(agents, dict) or not agents or any(
        not AGENT_ID.fullmatch(agent) or not isinstance(value, str)
        for agent, value in agents.items()
    ):
        raise ValueError("invalid agent configuration")
    if auth_mode == "address":
        try:
            agents = {agent: str(IPv4Address(value)) for agent, value in agents.items()}
        except ValueError:
            raise ValueError("each agent must have a valid IPv4 address") from None
    elif auth_mode == "certificate":
        agents = {agent: fingerprint.replace(":", "").lower() for agent, fingerprint in agents.items()}
        if any(not TOKEN.fullmatch(fingerprint) for fingerprint in agents.values()):
            raise ValueError("each agent must have a valid SHA-256 certificate fingerprint")
    elif any(not TOKEN.fullmatch(token) for token in agents.values()):
        raise ValueError("each agent must have a 64-character hex token")
    if len(set(agents.values())) != len(agents):
        raise ValueError("each agent needs its own credential or source IP")
    return agents


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1", help="IPv4 bind address")
    parser.add_argument("--port", type=int, default=7443)
    parser.add_argument("--cert")
    parser.add_argument("--key")
    auth = parser.add_mutually_exclusive_group(required=True)
    auth.add_argument("--plain-tcp", action="store_true", help="Accept plaintext Watcher JSON on a trusted network")
    auth.add_argument("--agents", type=Path, help="JSON object mapping agent IDs to tokens")
    auth.add_argument("--agent-ips", type=Path, help="JSON object mapping agent IDs to dedicated source IPv4 addresses")
    auth.add_argument("--agent-certs", type=Path, help="JSON object mapping agent IDs to SHA-256 certificate fingerprints")
    parser.add_argument("--client-ca", help="PEM CA certificate for client certificates (required with --agent-certs)")
    parser.add_argument("--archive-dir", type=Path, help="Directory for daily per-agent raw JSON archives")
    parser.add_argument("--archive-only", action="store_true",
                        help="Acknowledge durable daily archives and defer database imports")
    parser.add_argument("--max-clients", type=int, default=16)
    args = parser.parse_args()
    if args.archive_only and args.archive_dir is None:
        parser.error("--archive-only requires --archive-dir")
    database = None if args.archive_only else os.getenv("LOG_DATABASE_URL")
    if not args.archive_only and not database:
        parser.error("Set LOG_DATABASE_URL to the agent database writer connection")
    if not 1 <= args.port <= 65535 or args.max_clients < 1:
        parser.error("Invalid port or max-clients")
    if bool(args.client_ca) != bool(args.agent_certs):
        parser.error("--agent-certs and --client-ca must be used together")
    if args.plain_tcp and (args.cert or args.key):
        parser.error("--plain-tcp does not use --cert or --key")
    if not args.plain_tcp and not (args.cert and args.key):
        parser.error("TLS modes require --cert and --key")
    if args.archive_dir is not None and not args.archive_dir.is_absolute():
        parser.error("--archive-dir must be an absolute path")
    try:
        if args.archive_dir is not None:
            args.archive_dir.mkdir(mode=0o750, parents=True, exist_ok=True)
        tls = None
        agents = {}
        auth_mode = "plaintext"
        if not args.plain_tcp:
            auth_mode, path = next(
                (mode, path) for mode, path in (
                    ("token", args.agents), ("address", args.agent_ips), ("certificate", args.agent_certs),
                ) if path is not None
            )
            agents = load_agents(path, auth_mode)
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.minimum_version = ssl.TLSVersion.TLSv1_2
            tls.load_cert_chain(args.cert, args.key)
            if args.client_ca:
                tls.load_verify_locations(cafile=args.client_ca)
                tls.verify_mode = ssl.CERT_REQUIRED
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
        with AgentServer((args.host, args.port), tls, agents, database, args.max_clients,
                         auth_mode=auth_mode, archive_dir=args.archive_dir) as server:
            logging.info("Endy agent receiver listening on %s:%s (%s)", *server.server_address, auth_mode)
            server.serve_forever()
    except (OSError, ValueError) as error:
        parser.exit(1, f"Receiver setup failed: {error}\n")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
