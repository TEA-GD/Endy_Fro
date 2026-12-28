import os
import re
import secrets
from ipaddress import ip_address, ip_network

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from flask import Flask, request, abort

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 512 * 1024


def connect():
    return psycopg.connect(os.environ["LOG_DATABASE_URL"], row_factory=dict_row)


def setup():
    global domains, writer, networks
    domains = {d.strip().lower() for d in os.environ["ENDY_DOMAINS"].split(",")}
    writer = None if os.getenv("ENDY_KEYLESS") == "1" else os.environ["ENDY_WRITE_KEY"]
    sources = os.environ["ENDY_CLIENT_NETWORKS"].strip()
    networks = None if sources.lower() == "any" else [
        ip_network(n.strip()) for n in sources.split(",")
    ]
    if networks is not None and any(n.prefixlen == 0 for n in networks):
        raise ValueError("Specify corporate client subnets")
    if not all(re.fullmatch(r"[a-z0-9.-]+", d) for d in domains):
        raise ValueError("Supply comma-separated ASCII domains")
    if writer is not None and not re.fullmatch(r"[!-~]{32,128}", writer):
        raise ValueError("Invalid write key")
    with connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS public.endy_mail_log (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            event_id uuid UNIQUE NOT NULL,
            logged_at timestamptz NOT NULL DEFAULT now(),
            sender text NOT NULL, recipients text NOT NULL,
            external boolean NOT NULL, files jsonb NOT NULL
        )""")


def valid(value, limit):
    return isinstance(value, str) and 0 < len(value) <= limit and all(
        ord(c) >= 32 and not 0xd800 <= ord(c) <= 0xdfff for c in value)


@app.post("/api/mail")
def ingest():
    if networks is not None and not any(ip_address(request.remote_addr) in network for network in networks):
        abort(403)
    if writer is not None and not secrets.compare_digest(request.headers.get("Authorization", "").encode(),
                                  ("Bearer " + writer).encode()):
        abort(401)
    data = request.get_json()
    if not isinstance(data, dict) or set(data) != {"id", "sender", "recipients", "files"}:
        abort(400)
    sender, files = data["sender"], data["files"]
    if not (valid(data["id"], 36) and re.fullmatch(r"[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}", data["id"])
            and valid(sender, 512) and valid(data["recipients"], 32768)
            and isinstance(files, list) and len(files) <= 500):
        abort(400)
    for f in files:
        if not (isinstance(f, dict) and set(f) == {"name", "mime", "bytes"}
                and valid(f["name"], 1024) and valid(f["mime"], 256)
                and type(f["bytes"]) is int and 0 <= f["bytes"] < 2**53):
            abort(400)
    external = not (re.fullmatch(r"[^@\s<>]+@[^@\s<>]+", sender)
                    and sender.rsplit("@", 1)[1].lower() in domains)
    if external or files:
        with connect() as db:
            db.execute("""INSERT INTO public.endy_mail_log
                (event_id, sender, recipients, external, files)
                VALUES (%s,%s,%s,%s,%s) ON CONFLICT (event_id) DO NOTHING""",
                       (data["id"], sender, data["recipients"], external, Jsonb(files)))
    return "", 204


def create_app():
    setup()
    return app
