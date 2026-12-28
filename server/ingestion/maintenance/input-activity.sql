-- Run with psql -X -v ON_ERROR_STOP=1 as the Endy database administrator.
-- Install routing in a short transaction before moving historical events.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL search_path = pg_catalog;
CREATE TABLE IF NOT EXISTS public.input_activity (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    host text NOT NULL CHECK (host <> '' AND host = lower(host)),
    interval_start timestamptz NOT NULL CHECK (mod(extract(epoch FROM interval_start),300) = 0),
    activity smallint NOT NULL CHECK (activity IN (0,1)),
    received_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (host, interval_start)
);
CREATE INDEX IF NOT EXISTS input_activity_time_host_idx
    ON public.input_activity (interval_start, host) INCLUDE (activity);

CREATE OR REPLACE FUNCTION public.endy_route_input_activity()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    IF TG_RELID <> 'public.agent_events'::regclass OR
       NEW.event_type NOT IN ('INPUT_5M_0','INPUT_5M_1') THEN
        RETURN NEW;
    END IF;
    INSERT INTO public.input_activity AS a (host, interval_start, activity, received_at)
    VALUES (lower(NEW.host), to_timestamp(floor(extract(epoch FROM NEW.occurred_at)/300)*300),
            (NEW.event_type='INPUT_5M_1')::int, NEW.received_at)
    ON CONFLICT (host, interval_start) DO UPDATE
       SET activity=greatest(a.activity,excluded.activity),
           received_at=least(a.received_at,excluded.received_at)
       WHERE a.activity < excluded.activity OR a.received_at > excluded.received_at;
    RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION public.endy_route_input_activity() FROM PUBLIC;
DROP TRIGGER IF EXISTS endy_route_input_activity ON public.agent_events;
CREATE TRIGGER endy_route_input_activity BEFORE INSERT ON public.agent_events
FOR EACH ROW WHEN (NEW.event_type IN ('INPUT_5M_0','INPUT_5M_1'))
EXECUTE FUNCTION public.endy_route_input_activity();
COMMIT;

-- Move only binary input reports. Any insertion error rolls back the deletion.
BEGIN;
SET LOCAL search_path = pg_catalog;
WITH moved AS (
    DELETE FROM public.agent_events WHERE event_type IN ('INPUT_5M_0','INPUT_5M_1')
    RETURNING lower(host) AS pc, to_timestamp(floor(extract(epoch FROM occurred_at)/300)*300) AS stamp,
              (event_type='INPUT_5M_1')::int AS bit_value, received_at
)
INSERT INTO public.input_activity AS a (host,interval_start,activity,received_at)
SELECT pc,stamp,max(bit_value),min(received_at) FROM moved GROUP BY pc,stamp
ON CONFLICT (host,interval_start) DO UPDATE
SET activity=greatest(a.activity,excluded.activity), received_at=least(a.received_at,excluded.received_at);
COMMIT;
