"""Read a common event timeline from the installed Endy tables."""

from psycopg import errors, sql

DATASETS = {
    "agent_events": ("Агент", ("host",), ("source_ip",), ("destination_ip",)),
    "ksc_events": ("Kaspersky", ("endpoint_name", "host"), ("endpoint_ip",), ()),
    "2FA": ("2FA", ("shost", "host"), ("source_ip",), ("dst",)),
    "mikrotik_events": ("MikroTik", ("host",), ("source_ip",), ()),
}


def event_union(connection, tables, visible_columns, time_columns):
    queries = []
    for schema, table, oid in tables:
        if schema != "public" or table not in DATASETS:
            continue
        label, names, addresses, destinations = DATASETS[table]
        columns = dict(connection.execute(visible_columns, (oid,)))
        moment = next((name for name in time_columns if columns.get(name)), None)
        if not moment:
            continue

        def field(names):
            options = [
                sql.SQL("nullif(btrim({}::text), '')").format(sql.Identifier(name))
                for name in names if name in columns
            ]
            return sql.SQL("coalesce({}, NULL::text)").format(sql.SQL(", ").join(options)) if options else sql.SQL("NULL::text")

        queries.append(sql.SQL("""
            SELECT {moment} AS occurred_at, {label} AS dataset,
                   lower(rtrim({computer}, '.') COLLATE "default") AS computer,
                   split_part({address}, '/', 1) AS address,
                   split_part({destination}, '/', 1) AS destination,
                   {message} AS message, {identity} AS identity
            FROM {table}
        """).format(
            moment=sql.Identifier(moment), label=sql.Literal(label),
            computer=field(names), address=field(addresses), destination=field(destinations),
            message=field(("message", "event_name", "event_type", "event_code")),
            identity=field(("id", "event_id")),
            table=sql.Identifier(schema, table),
        ))
    if queries:
        return sql.SQL("WITH events AS ({}) ").format(sql.SQL(" UNION ALL ").join(queries))
    return None


def read_events(connection, events, filters, grouped, page, page_size):
    if events is None:
        return [], [], [], False
    options_unavailable = False
    try:
        with connection.transaction():
            options = connection.execute(events + sql.SQL("""
                SELECT DISTINCT kind, value
                FROM events
                CROSS JOIN LATERAL (VALUES ('computer', computer), ('ip', address), ('ip', destination)) AS choices(kind, value)
                WHERE value IS NOT NULL
                ORDER BY kind, value
            """)).fetchall()
    except errors.QueryCanceled:
        options = []
        options_unavailable = True

    prefix = sql.SQL("computer NULLS LAST, address NULLS LAST, ") if grouped else sql.SQL("")
    rows = connection.execute(events + sql.SQL("""
        SELECT occurred_at, dataset, computer, address, destination, message
        FROM events
        WHERE occurred_at IS NOT NULL
          AND (%(computer)s = '' OR computer = lower(rtrim(%(computer)s, '.') COLLATE "default"))
          AND (%(address)s = '' OR address = %(address)s OR destination = %(address)s)
          AND (%(start)s::timestamptz IS NULL OR occurred_at >= %(start)s::timestamptz)
          AND (%(end)s::timestamptz IS NULL OR occurred_at < %(end)s::timestamptz)
        ORDER BY {}occurred_at DESC, dataset, identity
        LIMIT %(limit)s OFFSET %(offset)s
    """).format(prefix), {
        **filters, "limit": page_size + 1, "offset": (page - 1) * page_size,
    }).fetchall()
    computers = [value for kind, value in options if kind == "computer"]
    addresses = [value for kind, value in options if kind == "ip"]
    return rows, computers, addresses, options_unavailable
