"""PostgreSQL dataset for Listener agents connected to Endy."""

NAME = "EndyAgentEvents"

INSERT = """
INSERT INTO public.agent_events (
    source, event_id, occurred_at, host, event_type, device_category, protocol,
    source_ip, source_port, destination_ip, destination_port, process_id,
    process_name, executable, message, details
) VALUES (
    %(source)s, %(event_id)s, %(occurred_at)s, %(host)s, %(event_type)s,
    %(device_category)s, %(protocol)s, %(source_ip)s, %(source_port)s,
    %(destination_ip)s, %(destination_port)s, %(process_id)s,
    %(process_name)s, %(executable)s, %(message)s, %(details)s
)
ON CONFLICT (source, event_id) DO NOTHING
"""


def create_events_table(connection):
    connection.execute("""
        CREATE TABLE IF NOT EXISTS public.agent_events (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            source text NOT NULL,
            event_id uuid NOT NULL,
            record_hash text GENERATED ALWAYS AS (event_id::text) STORED,
            occurred_at timestamptz NOT NULL,
            received_at timestamptz NOT NULL DEFAULT now(),
            host text NOT NULL,
            event_type text NOT NULL,
            device_category text,
            protocol text,
            source_ip text,
            source_port integer,
            destination_ip text,
            destination_port integer,
            process_id integer,
            process_name text,
            executable text,
            message text NOT NULL,
            details jsonb NOT NULL,
            UNIQUE (source, event_id)
        )
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS agent_events_time_idx
        ON public.agent_events (occurred_at DESC, id DESC)
    """)


MIGRATIONS = (create_events_table,)
