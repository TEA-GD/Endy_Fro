"""Temporary PostgreSQL integration test for the migration, routing and web reports."""
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

import pgserver
import psycopg
from werkzeug.security import generate_password_hash

from app import create_app

def test_web_history():
    script = (Path(__file__).resolve().parents[1] / "ingestion/maintenance/web-history.sql").read_text()
    with tempfile.TemporaryDirectory() as tmp:
        server = pgserver.get_server(Path(tmp))
        try:
            with patch.dict(os.environ, BROWSER_DATABASE_URL=server.get_uri(),
                            BROWSER_USERNAME='reader', BROWSER_PASSWORD_HASH=generate_password_hash('test')):
                client = create_app().test_client()
            import subprocess
            import sys

            def view(**kw):
                args = dict(view='web-history', day='2026-02-01')
                args.update(kw)
                res = client.get('/', query_string=args, auth=('reader','test'))
                assert res.status_code == 200
                return res.text

            assert 'public.web_history' in view()
            with psycopg.connect(server.get_uri(),autocommit=True) as db:
                db.execute('CREATE ROLE endy_reader')
                db.execute(script)
                db.execute(script)
                from EndyAgentEvents import create_events_table, INSERT
                from agent_receiver import normalize_event
                create_events_table(db)
                migration = Path('ingestion/maintenance/browser-dns.sql').read_text()
                db.execute(migration)
                db.execute(migration)
                db.execute('SET ROLE endy_reader')
                db.execute('SELECT * FROM public.web_history')

            def load(data,*args):
                sql = subprocess.check_output([sys.executable,'ingestion/import_web.py',*args],
                                              input=data,text=True)
                psql = Path(pgserver.__file__).parent/'pginstall/bin/psql'
                subprocess.run([psql,server.get_uri(),'-X','-v','ON_ERROR_STOP=1'],
                               input=sql,text=True,check=True)

            data = ('occurred_at,computer,account,domain,source\n'
                    '2026-01-31T21:00:00Z,PC1,Alice,EXAMPLE.org,browser\n'
                    '2026-01-31T20:59:59Z,PC2,Bob,other.org,proxy\n')
            load(data)
            load(data)
            load('2026-02-01T00:00:01+03:00 dnsmasq: query[A] x.test from 10.0.0.2\n','--dnsmasq')
            assert 'Журнал · 2' in view()
            assert 'Журнал · 3' in view(period='week')
            assert 'Журнал · 2' in view(period='month')
            assert 'Самые посещаемые сайты' not in view(source='dns')
            csv = view(computer='pc1',account='alice',domain='example.org',download='csv')
            assert 'Alice' in csv and 'x.test' not in csv and len(csv.splitlines())==2
            with psycopg.connect(server.get_uri(),autocommit=True) as db:
                for i in (1,2):
                    event = dict(EVENT_TYPE="BROWSER_DNS", MONITORED_HOST="PC2",
                                 EVENT_ID=f"12345678-1234-1234-1234-12345678901{i}",
                                 TIMESTAMP_UTC="2026-02-01T01:02:03Z", DOMAIN="news.test",
                                 ACCOUNT="Ann", PROCESS_NAME="firefox.exe")
                    db.execute(INSERT,normalize_event(event,"PC2"))
            result = view(browser="Firefox.exe",source="dns",download="csv")
            assert len(result.splitlines()) == 2 and "news.test,dns,firefox.exe" in result
            assert "Ann" in view(browser="firefox.exe")
        finally:
            server.cleanup()


if __name__ == '__main__':
    test_web_history()
