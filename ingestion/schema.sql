BEGIN;

DO $$
BEGIN
    IF to_regclass('public."2FA"') IS NULL AND to_regclass('public.log_events') IS NOT NULL THEN
        ALTER TABLE public.log_events RENAME TO "2FA";
        ALTER INDEX IF EXISTS public.log_events_time_idx RENAME TO two_fa_time_idx;
        ALTER INDEX IF EXISTS public.log_events_source_time_idx RENAME TO two_fa_source_time_idx;
    END IF;
END;
$$;

CREATE TABLE IF NOT EXISTS public."2FA" (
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

CREATE INDEX IF NOT EXISTS two_fa_time_idx
    ON public."2FA" (occurred_at DESC, id DESC);

CREATE INDEX IF NOT EXISTS two_fa_source_time_idx
    ON public."2FA" (source, occurred_at DESC, id DESC);

COMMIT;
