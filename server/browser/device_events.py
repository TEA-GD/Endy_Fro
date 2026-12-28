"""Read a common event timeline from the installed Endy tables."""

from process_timeline import REPORT_TZ

from psycopg import errors, sql

RECENT_PER_SOURCE = 5000

DATASETS = {
    "agent_events": ("Агент", ("host",), ("source_ip",), ("destination_ip",)),
    "ksc_events": ("Kaspersky", ("endpoint_name", "host"), ("endpoint_ip",), ()),
    "2FA": ("2FA", ("shost", "host"), ("source_ip",), ("dst",)),
    "mikrotik_events": ("MikroTik", ("host",), ("source_ip",), ()),
}


def text_field(columns, names):
    options = [
        sql.SQL("nullif(btrim({}::text), '')").format(sql.Identifier(name))
        for name in names if name in columns
    ]
    return sql.SQL("coalesce({}, NULL::text)").format(sql.SQL(", ").join(options)) if options else sql.SQL("NULL::text")


KSC_TYPE_FIELDS = ("Тип события", "event_type", "event_code")


def ksc_group_filter(columns):
    return sql.SQL("""
        split_part(lower(rtrim({}, '.') COLLATE "default"), '.', 1)
          = split_part(lower(%(ksc_computer)s COLLATE "default"), '.', 1)
        AND {} IS NOT DISTINCT FROM nullif(%(ksc_type)s, '')
        AND {} IS NOT DISTINCT FROM nullif(%(ksc_name)s, '')
    """).format(
        text_field(columns, ("endpoint_name", "host")),
        text_field(columns, KSC_TYPE_FIELDS),
        text_field(columns, ("event_name",)),
    )


def event_sources(connection, tables, visible_columns, time_columns, *, ksc_identity_only=False, include_other_tables=False, search_all_fields=False, labels=None):
    queries = []
    for schema, table, oid in tables:
        if (schema, table) == ("public", "input_activity"):
            continue
        standard = DATASETS.get(table) if schema == "public" else None
        known_dataset = standard is not None
        if not known_dataset and not include_other_tables:
            continue
        columns = dict(connection.execute(visible_columns, (oid,)))
        if standard is None:
            names = ("endpoint_name", "device_name", "hostname", "host", "computer_name")
            if not search_all_fields and not any(name in columns for name in names):
                continue
            standard = (f"{schema}.{table}", names, ("endpoint_ip", "source_ip"), ("destination_ip",))
        label, names, addresses, destinations = standard
        if ksc_identity_only and table == "ksc_events":
            names = ("endpoint_name",)
        moment = next((name for name in time_columns if columns.get(name)), None)
        if not moment:
            continue

        search_text = sql.SQL("NULL::text")
        if search_all_fields:
            fields = sql.SQL(", ").join(
                sql.SQL("{}::text").format(sql.Identifier(column)) for column in columns
            )
            search_text = sql.SQL("array_to_string(ARRAY[{}], chr(10))").format(fields)

        queries.append(sql.SQL("""
            SELECT {moment} AS occurred_at, {label}::text AS dataset,
                   lower(rtrim({computer}, '.') COLLATE "default") AS computer,
                   split_part({address}, '/', 1) AS address,
                   split_part({destination}, '/', 1) AS destination,
                   {message} AS message, {event_type} AS event_type, {event_name} AS event_name, {account} AS account, {program} AS program, {path} AS program_path, {port} AS port, {identity} AS identity, {search_text} AS search_text
            FROM {table}
        """).format(
            moment=sql.Identifier(moment), label=sql.Literal(label),
            computer=text_field(columns, names), address=text_field(columns, addresses), destination=text_field(columns, destinations),
            message=text_field(columns, ("message", "event_name", "event_type", "event_code")),
            event_type=text_field(columns, KSC_TYPE_FIELDS),
            event_name=text_field(columns, ("event_name",)),
            path=text_field(columns, ("executable",)) if table == "agent_events" else sql.SQL("NULL::text"),
            program=text_field(columns, ("process_name", "executable")) if table == "agent_events" else sql.SQL("NULL::text"),
            port=text_field(columns, ("destination_port",)) if table == "agent_events" else sql.SQL("NULL::text"),
            account=text_field(columns, ("Пользователь", "username", "duser", "suser", "user_name", "account", "Имя пользователя")),
            identity=(
                sql.Identifier("id") if known_dataset and "id" in columns
                else sql.SQL("hashtextextended(tableoid::text || ':' || ctid::text, 0)")
            ),
            table=sql.Identifier(schema, table), search_text=search_text,
        ))
        if labels is not None:
            labels.append(label)
    return queries


DATE_FILTERS = sql.SQL("""
    WHERE occurred_at IS NOT NULL
      AND (%(start)s::timestamptz IS NULL OR occurred_at >= %(start)s::timestamptz)
      AND (%(end)s::timestamptz IS NULL OR occurred_at < %(end)s::timestamptz)
""")

EVENT_FILTERS = DATE_FILTERS + sql.SQL("""
      AND (%(computer)s = '' OR computer = lower(rtrim(%(computer)s, '.') COLLATE "default"))
      AND (%(address)s = '' OR address = %(address)s OR destination = %(address)s)
""")


HOST_FILTERS = DATE_FILTERS + sql.SQL("""
      AND strpos(lower(search_text COLLATE "default"),
                 split_part(lower(%(computer)s COLLATE "default"), '.', 1)) > 0
      AND (%(address)s = '' OR strpos(address, %(address)s) > 0
                           OR strpos(destination, %(address)s) > 0)
""")

PC_FILTERS = DATE_FILTERS + sql.SQL("""
      AND (split_part(computer, '.', 1) = split_part(lower(%(computer)s COLLATE "default"), '.', 1)
           OR (dataset = '2FA' AND address = ANY(%(pc_addresses)s::text[])))
""")


def recent_source(source):
    return sql.SQL("""
        SELECT * FROM ({}) AS recent_source {}
        ORDER BY occurred_at DESC, identity DESC LIMIT %(recent_limit)s
    """).format(source, DATE_FILTERS)


def pc_addresses(connection, sources, filters):
    """Find addresses observed for the selected short hostname in Kaspersky."""
    if filters["address"]:
        return [filters["address"]], False
    if not sources:
        return [], False
    source = sources[0]
    query = sql.SQL("""
        SELECT DISTINCT address
        FROM ({}) AS ksc_events {}
          AND address IS NOT NULL
          AND split_part(computer, '.', 1) = split_part(lower(%(computer)s COLLATE "default"), '.', 1)
        ORDER BY address
    """)
    try:
        with connection.transaction():
            return [ip for ip, in connection.execute(query.format(source, DATE_FILTERS), filters)], False
    except errors.QueryCanceled:
        try:
            with connection.transaction():
                latest = recent_source(source)
                scoped = {**filters, "recent_limit": RECENT_PER_SOURCE}
                return [ip for ip, in connection.execute(query.format(latest, DATE_FILTERS), scoped)], True
        except errors.QueryCanceled:
            return [], True


def find_devices(connection, sources, filters, page, page_size, *, recent=False):
    if not sources:
        return []
    if recent:
        sources = [recent_source(source) for source in sources]
        filters = {**filters, "recent_limit": RECENT_PER_SOURCE}
    return connection.execute(sql.SQL("""
        SELECT computer, address, max(occurred_at) AS last_seen
        FROM ({}) AS events {}
          AND computer IS NOT NULL
          AND (dataset <> 'Kaspersky' OR address IS NOT NULL)
          AND strpos(computer COLLATE "default", lower(%(computer)s COLLATE "default")) > 0
          AND (%(address)s = '' OR strpos(address, %(address)s) > 0)
        GROUP BY computer, address
        ORDER BY last_seen DESC, computer, address
        LIMIT %(limit)s OFFSET %(offset)s
    """).format(sql.SQL(" UNION ALL ").join(sql.SQL("({})").format(source) for source in sources), DATE_FILTERS), {
        **filters, "limit": page_size + 1, "offset": (page - 1) * page_size,
    }).fetchall()


TIMELINE_INTERVALS = 48


def pc_activity(connection, sources, labels, filters):
    """Bucket recorded activity. Gaps are estimates, not confirmed outages."""
    start, end = connection.execute("""
        SELECT coalesce(%(start)s::timestamptz, coalesce(%(end)s::timestamptz, now()) - interval '24 hours'),
               coalesce(%(end)s::timestamptz, now())
    """, filters).fetchone()
    start, end = start.astimezone(REPORT_TZ), end.astimezone(REPORT_TZ)
    result = {"start": start, "end": end, "rows": [], "limited": [], "skipped": [], "evidence": False}
    if start >= end:
        return result

    width = (end - start) / TIMELINE_INTERVALS
    rows = [
        {"start": start + width * index, "end": min(end, start + width * (index + 1)),
         "agent": 0, "network": 0, "software": 0, "ksc": 0, "auth": 0}
        for index in range(TIMELINE_INTERVALS)
    ]
    rows[-1]["end"] = end
    params = {**filters, "start": start, "end": end, "buckets": TIMELINE_INTERVALS}
    query = sql.SQL("""
        SELECT width_bucket(extract(epoch FROM occurred_at),
                            extract(epoch FROM %(start)s::timestamptz),
                            extract(epoch FROM %(end)s::timestamptz), %(buckets)s) AS bucket,
               count(*) FILTER (WHERE dataset = 'Агент'),
               count(*) FILTER (WHERE dataset = 'Агент' AND destination IS NOT NULL),
               count(*) FILTER (WHERE dataset = 'Агент' AND program IS NOT NULL),
               count(*) FILTER (WHERE dataset = 'Kaspersky'),
               count(*) FILTER (WHERE dataset = '2FA')
        FROM ({}) AS source {}
        GROUP BY bucket
    """)
    for label, source in zip(labels, sources, strict=True):
        if label not in {"Агент", "Kaspersky", "2FA"}:
            continue
        try:
            with connection.transaction():
                buckets = connection.execute(query.format(source, PC_FILTERS), params).fetchall()
        except errors.QueryCanceled:
            try:
                with connection.transaction():
                    buckets = connection.execute(
                        query.format(recent_source(source), PC_FILTERS),
                        {**params, "recent_limit": RECENT_PER_SOURCE},
                    ).fetchall()
                result["limited"].append(label)
            except errors.QueryCanceled:
                result["skipped"].append(label)
                continue
        for index, agent, network, software, ksc, auth in buckets:
            row = rows[index - 1]
            for key, value in zip(("agent", "network", "software", "ksc", "auth"),
                                  (agent, network, software, ksc, auth), strict=True):
                row[key] += value

    result["evidence"] = any(row["agent"] or row["ksc"] for row in rows)
    incomplete_evidence = any(
        source in {"Агент", "Kaspersky"} for source in result["limited"] + result["skipped"]
    )
    for row in rows:
        if row["agent"] or row["ksc"]:
            row["state"] = "online"
        elif incomplete_evidence or not result["evidence"]:
            row["state"] = "unknown"
        else:
            row["state"] = "offline"
    result["rows"] = rows
    return result


def history_summary(connection, sources, filters, page, page_size, *, kind):
    """Summarize matching events for a source in the selected PC history."""
    if not sources:
        return [], None, False
    if kind == "ksc":
        query = sql.SQL("""
            SELECT event_type, event_name, min(occurred_at), count(*), max(occurred_at)
            FROM ({}) AS ksc_events {}
              AND (event_type IS NOT NULL OR event_name IS NOT NULL)
            GROUP BY event_type, event_name
            ORDER BY count(*) DESC, event_type, event_name
            LIMIT %(limit)s OFFSET %(offset)s
        """)
    elif kind == "software":
        query = sql.SQL("""
            SELECT lower(program COLLATE "default"), min(occurred_at), count(*), max(occurred_at)
            FROM ({}) AS agent_events {}
              AND dataset = 'Агент' AND program IS NOT NULL
            GROUP BY lower(program COLLATE "default")
            ORDER BY max(occurred_at) DESC, lower(program COLLATE "default")
        """)
    else:
        query = sql.SQL("""
            SELECT program, destination, port, count(*)
            FROM ({}) AS agent_events {}
              AND dataset = 'Агент' AND program IS NOT NULL AND destination IS NOT NULL
            GROUP BY program, destination, port
            ORDER BY program, count(*) DESC, destination, port
            LIMIT %(limit)s OFFSET %(offset)s
        """)
    params = {**filters, "limit": page_size + 1, "offset": (page - 1) * page_size}
    source = sources[0]
    try:
        with connection.transaction():
            rows = connection.execute(query.format(source, PC_FILTERS), params).fetchall()
        return rows, None, False
    except errors.QueryCanceled:
        try:
            with connection.transaction():
                rows = connection.execute(
                    query.format(recent_source(source), PC_FILTERS),
                    {**params, "recent_limit": RECENT_PER_SOURCE},
                ).fetchall()
            return rows, None, True
        except errors.QueryCanceled:
            return [], "Не удалось собрать сводку вовремя. Укажите более короткий период.", False


def event_counts(connection, sources, labels, filters, visible_rows, *, pc_history):
    """Count matches before pagination, reporting timeouts per source."""
    conditions = PC_FILTERS if pc_history else HOST_FILTERS
    query = sql.SQL("""
        SELECT count(*), array_agg(DISTINCT address ORDER BY address) FILTER (WHERE address IS NOT NULL),
               array_agg(DISTINCT account ORDER BY account) FILTER (WHERE account IS NOT NULL)
        FROM ({}) AS source {}
    """)
    fallback_filters = {**filters, "recent_limit": RECENT_PER_SOURCE}
    visible_counts = {}
    visible_ips = {}
    visible_accounts = {}
    for _, label, _, address, _, _, account, _, _ in visible_rows:
        visible_counts[label] = visible_counts.get(label, 0) + 1
        if address:
            visible_ips.setdefault(label, set()).add(address)
        if account:
            visible_accounts.setdefault(label, set()).add(account)

    counts = []
    with connection.transaction():
        connection.execute("SET LOCAL statement_timeout = '1500ms'")
        for label, source in zip(labels, sources, strict=True):
            try:
                with connection.transaction():
                    count, addresses, accounts = connection.execute(query.format(source, conditions), filters).fetchone()
                scope = "full"
            except errors.QueryCanceled:
                try:
                    with connection.transaction():
                        count, addresses, accounts = connection.execute(
                            query.format(recent_source(source), conditions), fallback_filters,
                        ).fetchone()
                    scope = "recent"
                except errors.QueryCanceled:
                    count, addresses, accounts, scope = None, None, None, "unavailable"
                visible = visible_counts.get(label, 0)
                if visible and (count is None or visible > count):
                    count, scope = visible, "page"
            observed_ips = set(addresses or ())
            observed_accounts = set(accounts or ())
            if scope != "full":
                observed_ips.update(visible_ips.get(label, ()))
                observed_accounts.update(visible_accounts.get(label, ()))
            counts.append((label, count, scope, sorted(observed_ips), sorted(observed_accounts, key=str.casefold)))
    return counts


def read_events_by_source(connection, sources, labels, filters, grouped, page, page_size, *, pc_history, host_search):
    """Keep successful full searches when another source exceeds its budget."""
    conditions = PC_FILTERS if pc_history else HOST_FILTERS if host_search else EVENT_FILTERS
    group_order = (
        sql.SQL('computer COLLATE "C" NULLS LAST, address COLLATE "C" NULLS LAST, ')
        if grouped else sql.SQL("")
    )
    offset = (page - 1) * page_size
    params = {**filters, "take": offset + page_size + 1, "recent_limit": RECENT_PER_SOURCE}
    query = sql.SQL("""
        SELECT occurred_at, dataset, computer, address, destination, message, account, program, program_path, identity
        FROM ({}) AS source {}
        ORDER BY {}occurred_at DESC, identity DESC
        LIMIT %(take)s
    """)
    rows = []
    limited = False
    skipped = []
    with connection.transaction():
        connection.execute("SET LOCAL statement_timeout = '1500ms'")
        for label, source in zip(labels, sources, strict=True):
            try:
                with connection.transaction():
                    rows.extend(connection.execute(query.format(source, conditions, group_order), params).fetchall())
            except errors.QueryCanceled:
                limited = True
                try:
                    with connection.transaction():
                        sample = recent_source(source)
                        rows.extend(connection.execute(query.format(sample, conditions, group_order), params).fetchall())
                except errors.QueryCanceled:
                    skipped.append(label)

    def order(row):
        time, dataset, computer, address, _, _, _, _, _, identity = row
        chronology = (-time.timestamp(), dataset, -identity)
        if grouped:
            return (computer is None, computer or "", address is None, address or "", *chronology)
        return chronology

    rows.sort(key=order)
    return [row[:-1] for row in rows[offset:offset + page_size + 1]], limited, skipped


def read_events(connection, sources, filters, grouped, page, page_size, *, recent=False, pc_history=False, host_search=False):
    if not sources:
        return [], [], [], False

    if recent:
        sources = [recent_source(source) for source in sources]
        filters = {**filters, "recent_limit": RECENT_PER_SOURCE}

    group_order = sql.SQL('computer COLLATE "C" NULLS LAST, address COLLATE "C" NULLS LAST, ') if grouped else sql.SQL("")
    # A source cannot contribute rows below its own offset + limit to the
    # combined page. Use the same ordering in both places to preserve ties.
    conditions = PC_FILTERS if pc_history else HOST_FILTERS if host_search else EVENT_FILTERS
    limited = [
        sql.SQL("(SELECT * FROM ({}) AS source {} ORDER BY {}occurred_at DESC, identity DESC LIMIT %(take)s)")
        .format(source, conditions, group_order)
        for source in sources
    ]
    offset = (page - 1) * page_size
    rows = connection.execute(sql.SQL("""
        SELECT occurred_at, dataset, computer, address, destination, message, account, program, program_path
        FROM ({}) AS events
        ORDER BY {}occurred_at DESC, dataset, identity DESC
        LIMIT %(limit)s OFFSET %(offset)s
    """).format(sql.SQL(" UNION ALL ").join(limited), group_order), {
        **filters, "take": offset + page_size + 1, "limit": page_size + 1, "offset": offset,
    }).fetchall()

    options_unavailable = False
    try:
        with connection.transaction():
            options = connection.execute(sql.SQL("""
                SELECT DISTINCT kind, value
                FROM ({}) AS events
                CROSS JOIN LATERAL (VALUES ('computer', computer), ('ip', address), ('ip', destination)) AS choices(kind, value)
                WHERE value IS NOT NULL
                ORDER BY kind, value
            """).format(sql.SQL(" UNION ALL ").join(sql.SQL("({})").format(source) for source in sources)),
                filters if recent else None,
            ).fetchall()
    except errors.QueryCanceled:
        options = []
        options_unavailable = True

    computers = [value for kind, value in options if kind == "computer"]
    addresses = [value for kind, value in options if kind == "ip"]
    return rows, computers, addresses, options_unavailable
