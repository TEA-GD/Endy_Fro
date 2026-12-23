"""Run with PYTHONPATH=. and pgserver/psycopg installed."""
from pathlib import Path
import subprocess
import tempfile

import pgserver
import psycopg

from ingestion import KSCeventsparser as ksc
from ingestion.import_logs import parse_record


def test_merge():
    with tempfile.TemporaryDirectory() as tmp:
        server = pgserver.get_server(Path(tmp))
        try:
            cmd = [str(Path(pgserver.__file__).parent/'pginstall/bin/psql'), '-X',
                   server.get_uri(), '-v', 'day=2026-12-22', '-f',
                   str(Path(__file__).parents[1]/'maintenance/ksc-dedupe.sql')]
            with psycopg.connect(server.get_uri(), autocommit=True) as db:
                for migrate in ksc.MIGRATIONS:
                    with db.transaction():
                        migrate(db)

                def add(t, host='PC1', msg='test', source='ksc', detail=False):
                    raw = f'<13>1 2026-12-22T{t}Z srv app 1 evt [event@23668 hdn="{host}"] {msg}'
                    row = parse_record(raw, source, ksc)
                    if detail:
                        row['details']['extra'] = 1
                    db.execute(ksc.INSERT, ksc.adapt(row))

                for n in reversed(range(105)):
                    add(f'10:{n//60:02}:{n%60:02}')
                add('11:00:00',host='PC2')
                add('11:00:01',msg='different')
                add('11:00:02',source='other')
                add('11:00:03',detail=True)
                add('21:00:00')
                subprocess.run(cmd,check=True)
                assert db.execute('SELECT count(*) FROM public.ksc_events').fetchone()==(110,)
                apply = cmd + ['-v','apply=on']
                subprocess.run(apply,check=True)
                assert db.execute('SELECT count(*),max(ksc_count) FROM public.ksc_events').fetchone()==(6,105)
                add('10:00:02')
                add('09:00:00')
                for _ in range(2):
                    subprocess.run(apply,check=True)
                assert db.execute('SELECT count(*),max(ksc_count) FROM public.ksc_events').fetchone()==(6,106)
                assert db.execute("""SELECT cardinality(ksc_times),ksc_last_at-occurred_at FROM
                    public.ksc_events WHERE ksc_count>1""").fetchone()[1].total_seconds()==3704
        finally:
            server.cleanup()


if __name__ == '__main__':
    test_merge()
