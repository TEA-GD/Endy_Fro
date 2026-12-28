"""Run from the server directory with PYTHONPATH=. and pgserver installed."""
import csv, io, re
from html import unescape
from urllib.parse import parse_qs, urlsplit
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
                        ('pc1','2026-01-01 21:00Z','2001:db8::1','ACTIVE_AT_START','incoming'),
                        ('pc2','2026-01-02 00:00Z','other-host','TCP_CONNECTED','outgoing'),
                        ('pc1','2026-01-02 21:00Z','other-day','TCP_CONNECTED','unknown')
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
            html = get(mode="summary")
            assert html.count('process-slot online') == 3
            assert 'other-host' not in html and 'other-day' not in html
            assert 'Исходящее</td><td>1</td>' in html and 'Входящее</td><td>0</td>' in html
            assert 'Последнее: 04:30:00' in html
            detail = get(peer='192.0.2.2')
            assert '05:00:00.000' in detail and 'sample.exe' in detail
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
            assert get(mode="summary").count('class="process-track"') == 82
            with psycopg.connect(server.get_uri()) as db:
                db.execute("""
                    INSERT INTO agent_events
                        (source,event_id,host,occurred_at,protocol,destination_ip,destination_port,
                         event_type,message,details)
                    SELECT 'pc1',gen_random_uuid(),'pc1','2026-01-02 15:00Z',
                           CASE WHEN n<=2050 THEN 'TCP' ELSE 'UDP' END,
                           CASE WHEN n=2052 THEN '' ELSE '192.0.2.2' END,80,
                           CASE WHEN n<=2050 THEN 'TCP_CONNECTED' ELSE 'UDP_SNAPSHOT' END,
                           'sample','{}' FROM generate_series(1,2052) n
                """)
            ids = []
            html = get()
            for size in (1000, 1000, 135):
                batch = re.findall(r'data-event="(\d+)"', html)
                assert len(batch) == size, len(batch)
                ids.extend(batch)
                link = re.search('id="log-more" href="([^"]+)"', html)
                if link:
                    html = get(after=parse_qs(urlsplit(unescape(link[1])).query)['after'][0])
            assert not link and len(set(ids)) == 2135 and 'UDP</td>' in html
            res = client.get('/', query_string={**args,'export':'csv'}, auth=('reader','test'))
            rows = list(csv.reader(io.StringIO(res.data.decode('utf-8-sig'))))
            assert [r[-1] for r in rows[1:]] == ids
            assert rows[0][0] == 'Время UTC+3' and '00:00:00' in rows[1][0]
            assert 'other-day' in get(day='2026-01-03')
            with psycopg.connect(server.get_uri()) as db:
                db.execute("""UPDATE agent_events SET process_name =
                    CASE WHEN id % 2 = 0 THEN 'App.EXE' ELSE 'app.exe' END,
                    process_id = id % 2 + 1 WHERE occurred_at = '2026-01-02 15:00Z'""")
            with psycopg.connect(server.get_uri()) as db:
                db.execute("""INSERT INTO agent_events
                    (source,event_id,host,occurred_at,event_type,process_name,message,details)
                    VALUES ('pc1',gen_random_uuid(),'pc1','2026-01-02 09:00Z',
                            'PROCESS_START','local.exe','sample','{}')""")
            groups = get(mode='processes')
            assert groups.count('class="process-track"') == 4
            assert "local.exe" in groups
            assert "local.exe" not in get(mode="processes", peer="192.0.2.2")
            assert '<td>2051</td><td>1</td><td>2</td>' in groups
            assert 'program=app.exe' in groups and 'program=' in groups
            assert get(program='').count('data-event=') == 80
            assert get(program='sample.exe', peer='192.0.2.2').count('data-event=') == 3
            detail = get(program='app.exe')
            assert 'program=app.exe&amp;after=' in detail
            res = client.get('/', query_string={**args,'program':'app.exe','export':'csv'},
                             auth=('reader','test'))
            assert len(list(csv.reader(io.StringIO(res.data.decode('utf-8-sig'))))) == 2052
            with psycopg.connect(server.get_uri()) as db:
                db.execute("""UPDATE agent_events SET process_name=' ', executable='/opt/second.exe'
                              WHERE event_type='TCP_SNAPSHOT' AND host='pc1'""")
            summary = get(mode='summary')
            assert '/opt/second.exe<br>sample.exe' in summary
            assert '/opt/second.exe' in get(peer='192.0.2.2')
            assert '/opt/second.exe' in get(mode='processes')
            assert get(program='/opt/second.exe').count('data-event=') == 1
            all_events = client.get('/', query_string={'end':'2026-01-02T06:00'}, auth=('reader','test'))
            assert '<td>/opt/second.exe</td>' in all_events.text
            with psycopg.connect(server.get_uri()) as db:
                db.execute("""UPDATE agent_events SET executable =
                    CASE WHEN id % 2 = 0 THEN '/opt/App.exe' ELSE '/tmp/App.exe' END
                    WHERE lower(process_name)='app.exe'""")
            for page in (get(mode='processes'), get(mode='summary'), get(program='app.exe')):
                assert '/opt/App.exe' in page and '/tmp/App.exe' in page
            csv_data = client.get('/', query_string={**args,'export':'csv'}, auth=('reader','test'))
            exported = list(csv.reader(io.StringIO(csv_data.data.decode('utf-8-sig'))))
            assert exported[0][-3] == 'Полный путь'
            assert {r[-3] for r in exported[1:] if r[-4].lower() == 'app.exe'} == {
                '/opt/App.exe', '/tmp/App.exe'}
        finally:
            server.cleanup()


if __name__ == '__main__':
    test_connections()
