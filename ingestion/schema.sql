CREATE TABLE IF NOT EXISTS public.log_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source text NOT NULL,
    parser text NOT NULL,
    record_hash text NOT NULL,
    occurred_at timestamptz NOT NULL,
    host text,
    event_type text NOT NULL,
    external_id text,
    severity text,
    message text,
    username text,
    outcome text,
    source_ip inet,
    details jsonb NOT NULL,
    raw_line text NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (source, parser, record_hash)
);

CREATE INDEX IF NOT EXISTS log_events_time_idx
    ON public.log_events (occurred_at DESC, id DESC);

CREATE INDEX IF NOT EXISTS log_events_source_time_idx
    ON public.log_events (source, occurred_at DESC, id DESC);
