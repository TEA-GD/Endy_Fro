"""Temporary PostgreSQL integration test for the migration, routing and web reports."""
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

import pgserver
import psycopg
from werkzeug.security import generate_password_hash

from app import create_app
from ingestion.EndyAgentEvents import create_events_table
from ingestion.process_lifetimes import SETUP


def test_input_activity():
    script = (Path(__file__).resolve().parents[1] / "ingestion/maintenance/input-activity.sql").read_text()
    with tempfile.TemporaryDirectory() as tmp:
        server = pgserver.get_server(Path(tmp))
        try:
            with patch.dict(os.environ, BROWSER_DATABASE_URL=server.get_uri(),
                            BROWSER_USERNAME='reader', BROWSER_PASSWORD_HASH=generate_password_hash('test')):
                client = create_app().test_client()

            def view(**args):
                res = client.get('/', query_string=dict({'view':'input-activity','day':'2026-01-01'}, **args),
                                 auth=('reader', 'test'))
                assert res.status_code == 200, res.status_code
                return res.text

            assert client.get('/?view=input-activity').status_code == 401
            assert 'нет доступа' in view()
            assert "view=input-activity" in view() and "Активность пользователей" in view()
            with psycopg.connect(server.get_uri(), autocommit=True) as db:
                create_events_table(db)
                db.execute(SETUP)
                def add(t, kind, pc='PC1'):
                    db.execute("""INSERT INTO public.agent_events
                        (source,event_id,host,occurred_at,event_type,message,details)
                        VALUES ('agent', gen_random_uuid(),%s,%s,%s,'test','{}')
                        ON CONFLICT (source,event_id) DO NOTHING""", (pc,t,kind))
                add('2025-12-31 21:00Z', 'INPUT_5M_0')
                add('2025-12-31 21:00Z', 'INPUT_5M_1','pc1')
                add('2025-12-31 21:01Z', 'PROCESS_START')
                db.execute(script)
                db.execute("CREATE ROLE reporter")
                db.execute("GRANT INSERT, SELECT(source,event_id) ON public.agent_events TO reporter")
                db.execute("SET ROLE reporter")
                add('2025-12-31 21:05Z', 'INPUT_5M_0')
                add('2025-12-31 21:00Z', 'INPUT_5M_0')
                add('2026-01-01 21:00Z', 'INPUT_5M_1')
                add('2026-01-01 11:00Z', 'INPUT_5M_0', 'pc2')
                db.execute("RESET ROLE")
                db.execute(script)
                assert db.execute('SELECT event_type FROM public.agent_events').fetchall()==[('PROCESS_START',)]
                assert db.execute('SELECT count(*),sum(activity) FROM public.input_activity').fetchone()==(4,2)
            assert 'pc2' in view()
            day = view(computer='PC1')
            assert 'title="00:00 UTC+3">1</td>' in day
            assert 'title="00:05 UTC+3">0</td>' in day
            assert 'title="00:10 UTC+3">—</td>' in day
            assert '286</strong>' in day
            assert '1/2</td>' in view(computer='PC1',period='week')
            assert '1/2</td>' in view(computer='PC1',period='month')
            assert 'Получено: 2/288' in view(view='ip-timeline', computer='PC1',mode='processes')
            assert 'INPUT_5M' not in view(view='investigation')
        finally:
            server.cleanup()


if __name__ == '__main__':
    test_input_activity()
