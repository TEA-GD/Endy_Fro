BEGIN;
CREATE TABLE IF NOT EXISTS public.web_history (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 occurred_at timestamptz NOT NULL,
 computer varchar(255) NOT NULL CHECK (computer <> ''),
 account varchar(255),
 domain varchar(253) NOT NULL CHECK (domain ~ '^[a-z0-9-]+([.][a-z0-9-]+)*$'),
 source text NOT NULL CHECK (source IN ('browser','proxy','dns')),
 event_key varchar(64) NOT NULL UNIQUE
);
ALTER TABLE public.web_history ADD COLUMN IF NOT EXISTS browser text;
CREATE INDEX IF NOT EXISTS web_time ON public.web_history(occurred_at DESC,id DESC);
CREATE INDEX IF NOT EXISTS web_pc ON public.web_history(lower(computer),occurred_at);
CREATE INDEX IF NOT EXISTS web_account ON public.web_history(lower(account),occurred_at);
CREATE INDEX IF NOT EXISTS web_domain ON public.web_history(domain,occurred_at);
GRANT USAGE ON SCHEMA public TO endy_reader;
GRANT SELECT ON public.web_history TO endy_reader;
COMMIT;
