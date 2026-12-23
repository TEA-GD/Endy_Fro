"""Run from the repository root with PYTHONPATH=. and pgserver installed."""
from pathlib import Path
import os
import tempfile
from unittest.mock import patch

import pgserver
import psycopg
from werkzeug.security import generate_password_hash

from app import create_app
from ingestion.EndyAgentEvents import create_events_table


def test_connections():
    with tempfile.TemporaryDirectory() as tmp:
        server = pgserver.get_server(Path(tmp))
        try:
            with psycopg.connect(server.get_uri()) as db:
                create_events_table(db)
                db.execute("""
                    INSERT INTO agent_events
                        (source,event_id,host,occurred_at,protocol,destination_ip,destination_port,
                         process_name,event_type,message,details)
                    SELECT h,gen_random_uuid(),h,t::timestamptz,'TCP',ip,443,'sample.exe',e,'sample',
                           jsonb_build_object('CONNECTION_DIRECTION',dir)
                    FROM (VALUES
                        ('pc1','2026-01-02 00:00Z','192.0.2.2','TCP_CONNECTED','outgoing'),
                        ('pc1','2026-01-02 01:30Z','192.0.2.2','TCP_SNAPSHOT','outgoing'),
                        ('pc1','2026-01-02 02:00Z','192.0.2.2','TCP_DISCONNECTED','outgoing'),
                        ('pc1','2026-01-02 23:59Z','2001:db8::1','ACTIVE_AT_START','incoming'),
                        ('pc2','2026-01-02 00:00Z','other-host','TCP_CONNECTED','outgoing'),
                        ('pc1','2026-01-03 00:00Z','other-day','TCP_CONNECTED','unknown')
                    ) x(h,t,ip,e,dir)
                """)
            with patch.dict(os.environ, BROWSER_DATABASE_URL=server.get_uri(),
                            BROWSER_USERNAME='reader', BROWSER_PASSWORD_HASH=generate_password_hash('test')):
                client = create_app().test_client()
            args = dict(view='ip-timeline', computer='PC1', day='2026-01-02')
            assert client.get('/',query_string=args).status_code == 401

            def get(**more):
                res = client.get('/', query_string={**args,**more}, auth=('reader','test'))
                assert res.status_code == 200, res.status_code
                return res.text

            assert 'pc1' in get(computer='')
            html = get()
            assert html.count('process-slot online') == 3
            assert 'other-host' not in html and 'other-day' not in html
            assert 'Исходящее</td><td>1</td>' in html and 'Входящее</td><td>0</td>' in html
            assert 'Последнее: 01:30:00' in html
            detail = get(peer='192.0.2.2')
            assert '02:00:00.000' in detail and 'sample.exe' in detail
            assert '2001:db8::1' not in detail
            with psycopg.connect(server.get_uri()) as db:
                db.execute("""
                    INSERT INTO agent_events
                        (source,event_id,host,occurred_at,protocol,destination_ip,destination_port,
                         event_type,message,details)
                    SELECT 'pc1',gen_random_uuid(),'pc1','2026-01-02 14:00Z','TCP',
                           '198.51.100.' || n,80,'TCP_CONNECTED','sample','{}'
                    FROM generate_series(1,80) n
                """)
            assert get().count('class="process-track"') == 82
        finally:
            server.cleanup()


if __name__ == '__main__':
    test_connections()
