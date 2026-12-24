CREATE INDEX CONCURRENTLY IF NOT EXISTS endy_agent_host_time_id_idx
    ON public.agent_events (lower(host), occurred_at, id);
SELECT to_regclass('public."Processlifetimes"') IS NOT NULL AS has_lifetimes \gset
\if :has_lifetimes
CREATE INDEX CONCURRENTLY IF NOT EXISTS endy_lifetime_host_end_start_idx
    ON public."Processlifetimes" (lower(host), (coalesce(ended_at, last_seen_at)), started_at);
ANALYZE public."Processlifetimes";
\endif
ANALYZE public.agent_events;
