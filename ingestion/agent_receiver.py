"""Receive Endy-mode Watcher Agent events over authenticated TLS."""

import argparse
from datetime import datetime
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


class EventReceiver(socketserver.BaseRequestHandler):
    def handle(self):
        connection = None
        agent = None
        try:
            self.request.settimeout(15)
            with self.server.tls.wrap_socket(self.request, server_side=True) as transport:
                with transport.makefile("rb") as events:
                    for index in range(1000):
                        line = events.readline(MAX_LINE + 1)
                        if not line:
                            return
                        if len(line) > MAX_LINE or not line.endswith(b"\n"):
                            raise ValueError("invalid event length")
                        envelope = json.loads(line.decode("utf-8"))
                        if not isinstance(envelope, dict):
                            raise ValueError("invalid envelope")
                        if index == 0:
                            agent = self.authenticate(envelope)
                        record = normalize_event(envelope.get("event"), agent)
                        if connection is None:
                            connection = psycopg.connect(self.server.database, autocommit=True, connect_timeout=5)
                            connection.execute("SET synchronous_commit = 'on'")
                            connection.execute("SET statement_timeout = '5s'")
                        # A successful autocommit statement finishes before the ACK is sent.
                        connection.execute(INSERT, record)
                        pipeline = " PIPELINE64" if index == 0 and envelope.get("request_pipeline") is True else ""
                        transport.sendall(f"ACK {record['event_id']}{pipeline}\n".encode("ascii"))
        except (OSError, ValueError, RecursionError, psycopg.Error) as error:
            logging.warning("Agent connection ended (%s, %s)", type(error).__name__,
                            getattr(error, "sqlstate", None) or "no SQLSTATE")
        finally:
            if connection is not None:
                connection.close()

    def authenticate(self, envelope):
        agent = envelope.get("endy_agent")
        expected = self.server.agents.get(agent) if isinstance(agent, str) else None
        if not expected:
            raise ValueError("authentication failed")
        if self.server.address_auth:
            if self.client_address[0] != expected:
                raise ValueError("agent source IP is not allowed")
        else:
            token = envelope.get("endy_token")
            if not isinstance(token, str) or not TOKEN.fullmatch(token):
                raise ValueError("authentication failed")
            if not hmac.compare_digest(token, expected):
                raise ValueError("authentication failed")
        return agent


class AgentServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True

    def __init__(self, address, tls, agents, database, max_clients, *, address_auth=False):
        self.tls = tls
        self.agents = agents
        self.address_auth = address_auth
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


def load_agents(path, address_auth):
    agents = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(agents, dict) or not agents or any(
        not AGENT_ID.fullmatch(agent) or not isinstance(value, str)
        for agent, value in agents.items()
    ):
        raise ValueError("invalid agent configuration")
    if address_auth:
        try:
            agents = {agent: str(IPv4Address(value)) for agent, value in agents.items()}
        except ValueError:
            raise ValueError("each agent must have a valid IPv4 address") from None
    elif any(not TOKEN.fullmatch(token) for token in agents.values()):
        raise ValueError("each agent must have a 64-character hex token")
    if len(set(agents.values())) != len(agents):
        raise ValueError("each agent needs its own source IP or token")
    return agents


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1", help="IPv4 bind address")
    parser.add_argument("--port", type=int, default=7443)
    parser.add_argument("--cert", required=True)
    parser.add_argument("--key", required=True)
    auth = parser.add_mutually_exclusive_group(required=True)
    auth.add_argument("--agents", type=Path, help="JSON object mapping agent IDs to tokens")
    auth.add_argument("--agent-ips", type=Path, help="JSON object mapping agent IDs to dedicated source IPv4 addresses")
    parser.add_argument("--max-clients", type=int, default=16)
    args = parser.parse_args()
    database = os.getenv("LOG_DATABASE_URL")
    if not database:
        parser.error("Set LOG_DATABASE_URL to the agent database writer connection")
    if not 1 <= args.port <= 65535 or args.max_clients < 1:
        parser.error("Invalid port or max-clients")
    try:
        address_auth = args.agent_ips is not None
        agents = load_agents(args.agent_ips if address_auth else args.agents, address_auth)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
        tls.load_cert_chain(args.cert, args.key)
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
        with AgentServer((args.host, args.port), tls, agents, database, args.max_clients,
                         address_auth=address_auth) as server:
            logging.info("Endy agent receiver listening on %s:%s", *server.server_address)
            server.serve_forever()
    except (OSError, ValueError) as error:
        parser.exit(1, f"Receiver setup failed: {error}\n")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
