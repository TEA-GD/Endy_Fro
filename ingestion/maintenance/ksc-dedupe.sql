-- psql -X -v day=2026-12-22 [-v apply=on] -f ksc-dedupe.sql
-- Without day, process yesterday (UTC+3). Without apply, report only.
\set ON_ERROR_STOP on
\if :{?apply}
\else
  \set apply off
\endif
BEGIN;
SET LOCAL search_path = pg_catalog, pg_temp;
SET LOCAL TIME ZONE 'Etc/GMT-3';
SET LOCAL lock_timeout = '5s';
SET LOCAL DateStyle = 'ISO, YMD';
\if :{?day}
  SELECT :'day'::date AS target_day \gset
\else
  SELECT current_date - 1 AS target_day \gset
\endif
\echo KSC UTC+3 :target_day apply=:apply
\if :apply
  -- First installation only. Subsequent runs lock candidate rows, not the whole table.
  SELECT NOT EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid='public.ksc_events'::regclass
    AND attname='ksc_times' AND NOT attisdropped) AS install \gset
  \if :install
    ALTER TABLE public.ksc_events
      ADD COLUMN ksc_times text[],
      ADD COLUMN ksc_count bigint NOT NULL DEFAULT 1,
      ADD COLUMN ksc_last_at timestamptz;
  \endif
  -- Abort when foreign keys might cascade deletes into another dataset.
  DO $$
  BEGIN
    IF EXISTS (SELECT FROM pg_constraint WHERE contype='f'
               AND confrelid='public.ksc_events'::regclass) THEN
      RAISE EXCEPTION 'Foreign keys reference ksc_events. Review references before merging.';
    END IF;
  END $$;
\endif

-- Preserve every byte of the wire record except the syslog timestamp token.
-- Unrecognized headers are excluded. Server receipt metadata, if added, remains significant.
CREATE TEMP TABLE ksc_merge ON COMMIT DROP AS
WITH candidates AS (
    SELECT k.* FROM public.ksc_events k
    WHERE occurred_at >= :'target_day'::date
      AND occurred_at < :'target_day'::date + 1
      AND raw_line ~ '^<[0-9]{1,3}>1 [^ ]+ '
\if :apply
    ORDER BY id FOR UPDATE
\endif
), keyed AS (
    SELECT id, occurred_at,
      (to_jsonb(c) - ARRAY['id','occurred_at','record_hash','raw_line',
                           'ksc_times','ksc_count','ksc_last_at']) AS payload,
      regexp_replace(raw_line, '^(<[0-9]{1,3}>1 )[^ ]+ ', '\1 ') COLLATE "C" AS wire
    FROM candidates c
)
SELECT (array_agg(id ORDER BY occurred_at,id))[1] AS keeper,
       array_agg(id) AS members
FROM keyed GROUP BY payload, wire HAVING count(*) > 1;

SELECT count(*) AS groups_to_merge,
       coalesce(sum(cardinality(members)-1),0) AS rows_to_remove
FROM ksc_merge;

SELECT k.id AS keep_id, k.endpoint_name, k.event_code, k.occurred_at,
       cardinality(m.members)-1 AS remove_rows
FROM ksc_merge m JOIN public.ksc_events k ON k.id=m.keeper
ORDER BY remove_rows DESC, keep_id LIMIT 20;

\if :apply
  -- Each wire timestamp identifies one original line within an exact group.
  -- Re-imported lines do not inflate the count on the next pass.
  CREATE TEMP TABLE ksc_plan ON COMMIT DROP AS
    SELECT m.keeper, array_agg(DISTINCT stamp ORDER BY stamp) AS stamps,
           max(greatest(k.occurred_at,k.ksc_last_at)) AS last_at
    FROM ksc_merge m CROSS JOIN LATERAL unnest(m.members) x(id)
    JOIN public.ksc_events k ON k.id=x.id
    CROSS JOIN LATERAL unnest(coalesce(k.ksc_times, ARRAY[split_part(k.raw_line,' ',2)])) s(stamp)
    GROUP BY m.keeper;
  DO $$
  DECLARE affected bigint;
  BEGIN
    UPDATE public.ksc_events k SET ksc_times=p.stamps, ksc_count=cardinality(p.stamps),
           ksc_last_at=p.last_at
    FROM ksc_plan p WHERE k.id=p.keeper;
    GET DIAGNOSTICS affected = ROW_COUNT;
    IF affected <> (SELECT count(*) FROM ksc_merge) THEN
      RAISE EXCEPTION 'Unexpected keeper count';
    END IF;
    DELETE FROM public.ksc_events k USING ksc_merge m, LATERAL unnest(m.members) x(id)
    WHERE k.id=x.id AND x.id<>m.keeper;
    GET DIAGNOSTICS affected = ROW_COUNT;
    IF affected <> (SELECT coalesce(sum(cardinality(members)-1),0) FROM ksc_merge) THEN
      RAISE EXCEPTION 'Unexpected delete count';
    END IF;
    RAISE NOTICE 'Removed % duplicate KSC rows', affected;
  END $$;
  COMMIT;
\else
  ROLLBACK;
\endif
