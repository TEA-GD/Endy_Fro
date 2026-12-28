"""Run with pgserver and browser dependencies in an isolated test environment."""
from pathlib import Path
import os
import tempfile
from unittest.mock import patch

import pgserver
import psycopg
from werkzeug.security import generate_password_hash
from app import create_app
from ingestion.EndyAgentEvents import create_events_table
from ingestion.process_lifetimes import SETUP, drain


def test_process_views():
    with tempfile.TemporaryDirectory() as tmp:
        server = pgserver.get_server(Path(tmp))
        try:
            with psycopg.connect(server.get_uri()) as db:
                create_events_table(db)
                db.execute(SETUP)
                db.execute("""
                    INSERT INTO public."Processlifetimes"
                        (host, process_name, process_id, started_at, first_seen_at, last_seen_at)
                    SELECT 'pc1', 'proc-' || n, n, t, t, t FROM generate_series(1, 170) n
                    CROSS JOIN (VALUES ('2026-01-02 12:00Z'::timestamptz)) x(t);
                    INSERT INTO public."Processlifetimes"
                        (host, process_name, process_id, started_at, first_seen_at, last_seen_at)
                    SELECT h, name, 1, t, t, t FROM (VALUES
                        ('pc1','proc-1','2026-01-02 16:00Z'::timestamptz),
                        ('pc2','other-host','2026-01-02 16:00Z'),
                        ('pc1','other-day','2026-01-03 16:00Z')) x(h,name,t);
                    INSERT INTO public.agent_events
                        (source,event_id,occurred_at,host,event_type,process_name,message,details)
                    SELECT host,gen_random_uuid(),started_at,host,'PROCESS_CONTEXT',
                           process_name,'sample','{}'::jsonb FROM public."Processlifetimes"
                """)
            with patch.dict(os.environ, BROWSER_DATABASE_URL=server.get_uri(),
                            BROWSER_USERNAME="reader", BROWSER_PASSWORD_HASH=generate_password_hash("test")):
                client = create_app().test_client()

            def view(**args):
                response = client.get("/", query_string=args, auth=("reader","test"))
                assert response.status_code == 200, response.status_code
                return response.text

            with psycopg.connect(server.get_uri()) as db:
                db.execute("""
                    INSERT INTO public."Processlifetimes"
                        (host, process_name, process_id, started_at, first_seen_at, last_seen_at)
                    VALUES ('pc1','overnight.exe',999,'2026-01-01 20:00Z',
                            '2026-01-01 20:00Z','2026-01-02 02:00Z')
                """)
            groups = view(view="ip-timeline", mode="processes", computer="PC1", day="2026-01-02")
            assert groups.count('class="process-track"') == 171
            assert "overnight.exe" in groups and "proc-170" in groups
            assert "other-host" not in groups and "other-day" not in groups
            assert groups.count("process-slot online") == 181
            table = dict(schema="public", table="Processlifetimes")
            pc = dict(**table, process_host="pc1", process_day="2026-01-02")
            html = view(**pc, page=2)
            assert html.count('class="process-track"') == 172
            assert "proc-170" in html and "other-host" not in html and "other-day" not in html
            assert view(**pc, q="proc-170").count('class="process-track"') == 1
            assert "Строки 1–50" in view(**table)
            programs = view(order="pc", computer="pc1", start="2026-01-02T00:00", end="2026-01-03T00:00")
            assert "Показано программ: 170." in programs
            with psycopg.connect(server.get_uri()) as db:
                db.execute("""
                    INSERT INTO agent_events
                        (source,event_id,occurred_at,host,event_type,process_name,message,details)
                    SELECT 'pc1',gen_random_uuid(),t,'pc1','PROCESS_CONTEXT','late.exe','test','{}'
                    FROM (VALUES ('2026-01-02 11:00Z'::timestamptz),('2026-01-02 19:00Z')) v(t)
                """)
            groups = view(view="ip-timeline", mode="processes", computer="PC1", day="2026-01-02")
            assert 'Последнее событие агента: 22:00:00' in groups
            assert 'observed" title="14:00 UTC+3' in groups
            assert 'observed" title="22:00 UTC+3' in groups
            assert 'Последнее событие: 22:00:00' in view(**pc)
            with psycopg.connect(server.get_uri()) as db:
                db.execute("""
                    INSERT INTO agent_events
                        (source,event_id,occurred_at,host,event_type,process_id,process_name,message,details)
                    VALUES ('pc1',gen_random_uuid(),'2026-01-02 12:00Z','pc1','PROCESS_CONTEXT',
                            500,'viewer.exe','test',jsonb_build_object('CONTEXT_JSON',
                            jsonb_build_object('entry_type','process','started_utc','2026-01-02T11:00:00Z',
                                               'started_by','SYSTEM','running_as','user<1>')::text))
                """)
                drain(db)
            for result in (view(**pc), view(view="ip-timeline", mode="processes",
                                            computer="pc1", day="2026-01-02")):
                assert 'SYSTEM</td>' in result and 'user&lt;1&gt;</td>' in result
                assert 'Нет данных' in result
            with psycopg.connect(server.get_uri()) as db:
                db.execute("""
                    INSERT INTO agent_events
                        (source,event_id,occurred_at,host,event_type,message,details)
                    SELECT 'pc1',gen_random_uuid(),t::timestamptz,'pc1',kind,'input','{}'
                    FROM (VALUES ('2026-01-01 21:00Z','INPUT_5M_0'),
                                 ('2026-01-02 20:55Z','INPUT_5M_1'),
                                 ('2026-01-02 21:00Z','INPUT_5M_1')) v(t,kind)
                """)
            for result in (view(**pc), view(view="ip-timeline", mode="processes",
                                            computer="pc1", day="2026-01-02")):
                assert 'Получено: 2/288' in result
                assert 'title="00:00 UTC+3">0</td>' in result
                assert 'title="23:55 UTC+3">1</td>' in result
                assert 'title="00:05 UTC+3">—</td>' in result
                assert 'Последнее событие: 22:00:00' in result
        finally:
            server.cleanup()


if __name__ == "__main__":
    test_process_views()
