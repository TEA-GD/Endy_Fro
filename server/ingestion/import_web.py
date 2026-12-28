"""Normalize approved web logs to a stream for psql. No raw URLs accepted."""
import argparse
import csv
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
import re
import sys


def dns_rows(lines):
    # dnsmasq with ISO timestamps including offset, optionally log-queries=extra
    for line in lines:
        match = re.search(r'query\[(?:A|AAAA)\] (\S+) from (\S+)', line)
        if match:
            yield line.split()[0], str(ipaddress.ip_address(match[2])), '', match[1], 'dns'


def normalize(row):
    stamp, pc, user, domain, source = row
    dt = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
    if not dt.tzinfo or source not in ('browser', 'dns', 'proxy'):
        raise ValueError
    domain = domain.lower().rstrip('.').encode('idna').decode('ascii')
    if len(domain) > 253 or not all(re.fullmatch('[a-z0-9-]{1,63}', x) for x in domain.split('.')):
        raise ValueError
    if not pc.strip() or any(len(v)>255 or not v.isprintable() for v in (pc,user)):
        raise ValueError
    return dt.astimezone(timezone.utc).isoformat(), pc.strip(), user.strip(), domain, source


def convert(stream, dns=False):
    rows = dns_rows(stream) if dns else csv.reader(stream, strict=True)
    if not dns and next(rows, None) != ['occurred_at','computer','account','domain','source']:
        raise SystemExit('Invalid CSV header')
    writer = csv.writer(sys.stdout)
    print('BEGIN; CREATE TEMP TABLE incoming (occurred_at timestamptz, computer text, account text, domain text, source text, event_key text) ON COMMIT DROP;')
    print('COPY incoming FROM STDIN WITH (FORMAT csv);')
    for i, row in enumerate(rows,1):
        try:
            values = normalize(row)
        except (ValueError, UnicodeError):
            raise SystemExit(f'Invalid web record {i}, expected ISO timestamp with offset and domain only') from None
        key = hashlib.sha256(json.dumps(values).encode()).hexdigest()
        writer.writerow((*values,key))
    print(r'\.')
    print('INSERT INTO public.web_history (occurred_at,computer,account,domain,source,event_key) SELECT * FROM incoming ON CONFLICT (event_key) DO NOTHING; COMMIT;')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dnsmasq', action='store_true')
    convert(sys.stdin, parser.parse_args().dnsmasq)
