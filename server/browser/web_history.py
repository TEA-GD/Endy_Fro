from datetime import datetime, date, timedelta
from flask import abort, render_template, request
from psycopg import errors
from process_timeline import REPORT_TZ

SOURCES = {'browser':'Посещения', 'dns':'DNS', 'proxy':'Прокси'}
PERIODS = {'day':'День', 'week':'Неделя', 'month':'Месяц'}


def web_report(db, tables, database, page, download, export):
    period = request.args.get('period','day')
    source = request.args.get('source','')
    if period not in PERIODS or (source and source not in SOURCES):
        abort(400)
    try:
        day = date.fromisoformat(request.args.get('day') or datetime.now(REPORT_TZ).date().isoformat())
        first = day
        if period == 'week':
            first -= timedelta(days=day.weekday())
        if period == 'month':
            first = day.replace(day=1)
        end = ((first + timedelta(days=32)).replace(day=1) if period == 'month'
               else first + timedelta(days=7 if period == 'week' else 1))
    except (ValueError, OverflowError):
        abort(400)
    filters = dict(view='web-history', period=period, day=day.isoformat(), source=source)
    where = ' FROM public.web_history WHERE occurred_at >= %s AND occurred_at < %s'
    params = [first,end]
    for field in ('computer','account','domain','browser'):
        value = request.args.get(field,'').strip()
        if len(value)>255 or '\x00' in value:
            abort(400)
        filters[field] = value
        if value:
            where += f' AND lower({field})=lower(%s)'
            params.append(value)
    if source:
        where += ' AND source=%s'
        params.append(source)
    ctx = dict(web_view=True,tables=tables,database=database,f=filters,sources=SOURCES,
               periods=PERIODS,page=page,first=first,last=end-timedelta(days=1))
    if not any(t[:2] == ('public','web_history') for t in tables):
        ctx['notice'] = 'Проверьте таблицу public.web_history и права чтения.'
    else:
        try:
            with db.transaction():
                db.execute("SET LOCAL statement_timeout = '60s'")
                query = ('SELECT occurred_at,computer,account,domain,source,browser' + where
                         + ' ORDER BY occurred_at DESC,id DESC')
                if download:
                    return export(db,query,params,['occurred_at','computer','account','domain','source','browser'],
                                  f'web-{first}.csv')
                rows = db.execute(query+' LIMIT 100 OFFSET %s',params+[(page-1)*100]).fetchall()
                unit = 'hour' if period=='day' else 'day'
                counts = db.execute(f'SELECT extract({unit} from occurred_at)::int,source,count(*)'
                                    +where+' GROUP BY 1,2',params).fetchall()
                totals = dict.fromkeys(SOURCES,0)
                bars = dict.fromkeys(range(24) if unit=='hour' else
                                     [(first+timedelta(days=i)).day for i in range((end-first).days)],0)
                for bucket,kind,n in counts:
                    bars[bucket] += n
                    totals[kind] += n
                top = db.execute("SELECT domain,count(*)"+where+
                                 " AND source='browser' GROUP BY domain ORDER BY 2 DESC,1 LIMIT 10",params).fetchall()
                requests = db.execute("SELECT domain,count(*)"+where+
                                      " AND source<>'browser' GROUP BY domain ORDER BY 2 DESC,1 LIMIT 10",params).fetchall()
                ctx.update(rows=rows,totals=totals,total=sum(totals.values()),bars=bars,
                           peak=max(bars.values()) or 1,top=top,requests_top=requests)
        except errors.UndefinedColumn:
            ctx['notice'] = 'Установите обновление browser-dns.sql для таблицы public.web_history.'
        except errors.QueryCanceled:
            ctx['notice'] = 'Запрос занял слишком много времени. Выберите день или конкретный ПК.'
    return render_template('index.html',**ctx)
