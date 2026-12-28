import csv
import io
import os
import re
import tempfile
from datetime import datetime, timedelta
from html import unescape
from pathlib import Path
from unittest.mock import patch

import pgserver
import psycopg
from werkzeug.security import generate_password_hash
from app import create_app
from process_timeline import REPORT_TZ, day_bounds


def test_investigation():
    with tempfile.TemporaryDirectory() as tmp:
        server = pgserver.get_server(Path(tmp))
        try:
            day = datetime.now(REPORT_TZ).date() - timedelta(days=1)
            start, end = day_bounds(day)
            with psycopg.connect(server.get_uri()) as db:
                db.execute("""CREATE TABLE agent_events(id bigint, occurred_at timestamptz,
                    host text, event_type text, process_name text, destination_ip text);
                    CREATE TABLE "2FA"(id bigint, occurred_at timestamptz, username text, outcome text);
                    CREATE TABLE ksc_events(id bigint, occurred_at timestamptz, endpoint_name text, event_name text);
                    CREATE TABLE mikrotik_events(id bigint, occurred_at timestamptz, message text);
                    CREATE TABLE endy_mail_log(id bigint, logged_at timestamptz, sender text,
                        recipients text, external boolean, files jsonb)""")
                db.execute("""INSERT INTO agent_events SELECT n,%s,'PC1','TCP_CONNECTED','x.exe',
                    '192.0.2.1' FROM generate_series(1,501) n""", (start,))
                db.execute('INSERT INTO "2FA" VALUES(1,%s,\'employee\',\'success\')', (start,))
                db.execute("INSERT INTO ksc_events VALUES(1,%s,'pc1','detected')", (start,))
                for number, kind in enumerate(("Объект поврежден", "Запущен поиск IOC",
                                               "Завершен поиск IOC", "Завершён поиск IOC",
                                               "Ошибка обновления компонента", "Серверы KSN недоступны"), 2):
                    db.execute("INSERT INTO ksc_events VALUES(%s,%s,'pc1',%s)", (number, start, kind))
                db.execute("INSERT INTO mikrotik_events VALUES(1,%s,'<script>')", (start,))
                db.execute("""INSERT INTO endy_mail_log VALUES
                    (1,%s,'outside','user',true,'[{"name":"invoice.zip"}]'),
                    (2,%s,'nextday','user',false,'[]')""", (end-timedelta(seconds=1),end))
            with patch.dict(os.environ, BROWSER_DATABASE_URL=server.get_uri(),
                            BROWSER_USERNAME='reader', BROWSER_PASSWORD_HASH=generate_password_hash('test')):
                client = create_app().test_client()
            url = '/?view=investigation'
            assert client.get(url).status_code == 401

            def get(path):
                res = client.get(path, auth=('reader','test'))
                assert res.status_code == 200, res.text[:250]
                return res.data.decode('utf-8-sig')

            page = get(url)
            assert 'за сутки: 505' in page and '00:00:00.000' in page
            ids = []
            for _ in range(3):
                ids += re.findall('data-record="([^"]+)"', page)
                link = re.search('href="([^"]+)">Следующие события', page)
                if link:
                    page = get(unescape(link[1]))
            assert not link and len(set(ids)) == len(ids) == 505
            assert '23:59:59.000' in page and 'invoice.zip' in page
            for label in ("Ошибка обновления компонента", "Серверы KSN недоступны"):
                assert label not in get(url+"&source=ksc_events")
                assert label not in get(url+"&export=csv")
            assert "поиск IOC" not in get(url+"&source=ksc_events")
            rows = list(csv.reader(io.StringIO(get(url+'&export=csv'))))
            assert [r[1]+'-'+r[2] for r in rows[1:]] == ids
            assert 'за сутки: 502' in get(url+'&computer=pc1')
            assert "за час: 504" in get(url+"&hour=0")
            assert "за час: 1" in get(url+"&hour=23")
            assert 'за сутки: 1' in get(url+'&q=invoice.zip')
            assert '&lt;script&gt;' in get(url+'&source=mikrotik_events')
            with psycopg.connect(server.get_uri()) as db:
                assert db.execute("SELECT count(*) FROM ksc_events").fetchone() == (7,)
                db.execute("INSERT INTO ksc_events VALUES(8,%s,'pc1','Обнаружен IOC'),(9,%s,'pc1',NULL)", (start,start))
                db.execute('DROP TABLE endy_mail_log')
                db.execute("ALTER TABLE ksc_events ADD COLUMN ksc_count bigint DEFAULT 105, ADD COLUMN ksc_last_at timestamptz")
                db.execute("UPDATE ksc_events SET ksc_last_at=%s", (end-timedelta(seconds=1),))
            assert "за сутки: 3" in get(url+"&source=ksc_events")
            assert "Обнаружен IOC" in get(url+"&source=ksc_events")
            assert "Повторов всего: 105 · Последнее: 23:59:59" in get(url+"&source=ksc_events")
            assert 'нужных полей: Почта' in get(url)
        finally:
            server.cleanup()


if __name__ == '__main__':
    test_investigation()
