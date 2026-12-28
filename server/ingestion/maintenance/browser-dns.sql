-- Apply after web-history.sql, before enabling workstation collection.
BEGIN;
SET LOCAL lock_timeout='5s';
ALTER TABLE public.web_history ADD COLUMN IF NOT EXISTS browser text;
CREATE OR REPLACE FUNCTION public.endy_browser_dns() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE
  name text := NEW.details->>'DOMAIN';
  account_name text := nullif(NEW.details->>'ACCOUNT','');
BEGIN
  IF TG_RELID <> 'public.agent_events'::regclass OR NEW.event_type <> 'BROWSER_DNS'
     OR NEW.process_name IS NULL OR NEW.process_name NOT IN
       ('chrome.exe','msedge.exe','firefox.exe','brave.exe','opera.exe','vivaldi.exe','browser.exe')
     OR name IS NULL OR length(name)>253 OR name !~ '^[a-z0-9-]{1,63}([.][a-z0-9-]{1,63})+$'
     OR length(account_name)>255 OR length(NEW.host) NOT BETWEEN 1 AND 255 THEN
    RETURN NEW;
  END IF;
  INSERT INTO public.web_history(occurred_at,computer,account,domain,source,browser,event_key)
  VALUES(NEW.occurred_at,NEW.host,account_name,name,'dns',NEW.process_name,
         encode(sha256(convert_to(jsonb_build_array('sysmon',NEW.host,extract(epoch FROM NEW.occurred_at),
           account_name,name,NEW.process_name)::text,'UTF8')),'hex'))
  ON CONFLICT (event_key) DO NOTHING;
  RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION public.endy_browser_dns() FROM PUBLIC;
DROP TRIGGER IF EXISTS endy_browser_dns ON public.agent_events;
CREATE TRIGGER endy_browser_dns BEFORE INSERT ON public.agent_events
FOR EACH ROW WHEN (NEW.event_type='BROWSER_DNS') EXECUTE FUNCTION public.endy_browser_dns();
COMMIT;
