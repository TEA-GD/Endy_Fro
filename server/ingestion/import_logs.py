import argparse
import hashlib
import json
import os
import sys
from contextlib import nullcontext
from importlib import import_module
from pathlib import Path

BUILTIN_MODULES = {"cef": "cef"}
BATCH_SIZE = 500


def write_batch(connection, statement, batch):
    with connection.cursor() as cursor:
        cursor.executemany(statement, batch)
        inserted = cursor.rowcount
    connection.commit()
    batch.clear()
    return inserted


def parse_record(raw, source, module):
    if "\x00" in raw or any(0xDC80 <= ord(char) <= 0xDCFF for char in raw):
        raise ValueError("record contains NUL or invalid UTF-8")
    event = module.parse(raw)
    event.update(
        source=source,
        parser=module.NAME,
        record_hash=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        raw_line=raw,
    )
    return event


def split_line(line, module):
    raw = line.rstrip("\r\n")
    splitter = getattr(module, "split_records", None)
    return splitter(raw) if splitter else (raw,)


def import_stream(stream, args, module, connection=None):
    parsed = rejected = inserted = 0
    batch = []
    for number, line in enumerate(stream, 1):
        for raw in split_line(line, module):
            if not raw.strip():
                continue

            try:
                event = parse_record(raw, args.source, module)
            except ValueError as error:
                rejected += 1
                print(f"{args.file}:{number}: {error}", file=sys.stderr)
                continue

            parsed += 1
            if connection is None:
                print(json.dumps(event, default=str, ensure_ascii=False))
            else:
                batch.append(module.adapt(event))
                if len(batch) == BATCH_SIZE:
                    inserted += write_batch(connection, module.INSERT, batch)

    if batch:
        inserted += write_batch(connection, module.INSERT, batch)

    summary = f"parsed={parsed} rejected={rejected}"
    if connection is not None:
        summary += f" inserted={inserted} duplicates={parsed - inserted}"
    print(summary, file=sys.stderr)
    return 1 if rejected else 0


def run_import(argv):
    parser = argparse.ArgumentParser(
        description="Import system logs into PostgreSQL.",
        epilog="Run setup to create or upgrade the Endy database, or receive for rsyslog.",
    )
    parser.add_argument("--source", required=True, help="Stable name for this log source")
    parser.add_argument("--parser", "--module", required=True, help="cef or an importable Python module")
    parser.add_argument("--dry-run", action="store_true", help="Print JSON without a database")
    parser.add_argument("file", help="UTF-8 log file, or - for standard input")
    args = parser.parse_args(argv)
    module = load_module(parser, args.parser, ("parse", "adapt"))
    if not args.source.strip():
        parser.error("--source must contain a name")
    if not args.dry_run and not os.environ.get("LOG_DATABASE_URL"):
        parser.error("set LOG_DATABASE_URL or use --dry-run")

    try:
        source = (
            nullcontext(sys.stdin)
            if args.file == "-"
            else Path(args.file).open(encoding="utf-8", errors="surrogateescape")
        )
        with source as stream:
            if args.dry_run:
                return import_stream(stream, args, module)

            try:
                import psycopg
            except ImportError:
                parser.error("install ingestion/requirements.txt")

            try:
                with psycopg.connect(os.environ["LOG_DATABASE_URL"]) as connection:
                    return import_stream(stream, args, module, connection)
            except psycopg.Error as error:
                print(f"PostgreSQL import failed ({type(error).__name__}, SQLSTATE {error.sqlstate or 'unavailable'}).",
                      file=sys.stderr)
                return 2
    except OSError as error:
        print(error, file=sys.stderr)
        return 2


def run_receiver(argv):
    parser = argparse.ArgumentParser(
        prog="endy receive", description="Read rsyslog omprog records from standard input.",
    )
    parser.add_argument("--module", required=True)
    parser.add_argument("--source", required=True)
    args = parser.parse_args(argv)
    if not args.source.strip():
        parser.error("--source must contain a name")
    if not os.environ.get("LOG_DATABASE_URL"):
        parser.error("set LOG_DATABASE_URL or use the installed Endy local connection")
    module = load_module(parser, args.module, ("parse", "adapt"))

    try:
        import psycopg
    except ImportError:
        parser.error("install ingestion/requirements.txt")

    try:
        with psycopg.connect(os.environ["LOG_DATABASE_URL"], autocommit=True) as connection:
            # omprog expects readiness first, followed by one OK per handled line.
            print("OK", flush=True)
            for line in sys.stdin.buffer:
                for raw in split_line(line.decode("utf-8", errors="surrogateescape"), module):
                    try:
                        event = parse_record(raw, args.source, module)
                    except ValueError:
                        # The raw archive is written separately by rsyslog.
                        print(f"Rejected {args.module} record from {args.source}; see the raw archive.",
                              file=sys.stderr, flush=True)
                    else:
                        connection.execute(module.INSERT, module.adapt(event))
                print("OK", flush=True)
    except psycopg.Error as error:
        # Exit without acknowledgment so rsyslog can retry the record.
        print(f"PostgreSQL receiver failed ({type(error).__name__}, SQLSTATE {error.sqlstate or 'unavailable'}).",
              file=sys.stderr, flush=True)
        return 2
    return 0


def load_module(parser, name, functions):
    try:
        module = import_module(BUILTIN_MODULES.get(name, name))
    except (ImportError, ValueError) as error:
        parser.error(f"cannot load module {name!r}: {error}")
    for function in functions:
        if not callable(getattr(module, function, None)):
            parser.error(f"module {name!r} must define {function}()")
    if "parse" in functions:
        if not isinstance(getattr(module, "NAME", None), str) or not module.NAME.strip():
            parser.error(f"module {name!r} must define a nonempty NAME")
        if not getattr(module, "INSERT", None):
            parser.error(f"module {name!r} must define INSERT")
    return module


def ensure_database(connection, database):
    from psycopg import sql
    from psycopg.errors import DuplicateDatabase, UniqueViolation

    max_length = int(connection.execute("SHOW max_identifier_length").fetchone()[0])
    encoding = connection.info.encoding
    if not database.strip() or "\x00" in database or len(database.encode(encoding)) > max_length:
        raise ValueError(f"database name must be nonempty and at most {max_length} bytes")

    lookup = "SELECT 1 FROM pg_database WHERE datname = %s"
    if connection.execute(lookup, (database,)).fetchone():
        return
    # CREATE DATABASE requires an autocommit connection.
    try:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
    except (DuplicateDatabase, UniqueViolation):
        if not connection.execute(lookup, (database,)).fetchone():
            raise


def ensure_migration_history(connection):
    connection.execute("SELECT pg_advisory_xact_lock(158712413, 1)")
    connection.execute("""
        CREATE TABLE IF NOT EXISTS public.endy_schema_migrations (
            module text NOT NULL,
            version integer NOT NULL CHECK (version > 0),
            applied_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (module, version)
        )
    """)


def upgrade_module(connection, module):
    migrations = getattr(module, "MIGRATIONS", None)
    if migrations is None:
        module.setup(connection)
        return

    ensure_migration_history(connection)
    applied = [
        row[0] for row in connection.execute(
            "SELECT version FROM public.endy_schema_migrations WHERE module = %s ORDER BY version",
            (module.NAME,),
        )
    ]
    if applied != list(range(1, len(applied) + 1)) or len(applied) > len(migrations):
        raise ValueError(f"database migration history is incompatible with module {module.NAME!r}")

    for version, migrate in enumerate(migrations[len(applied):], start=len(applied) + 1):
        migrate(connection)
        connection.execute(
            "INSERT INTO public.endy_schema_migrations (module, version) VALUES (%s, %s)",
            (module.NAME, version),
        )


def run_setup(command, argv):
    parser = argparse.ArgumentParser(prog=f"import_logs.py {command}")
    if command == "setup":
        parser.add_argument("--database", default="endy_logs")
        selection = parser.add_mutually_exclusive_group()
        selection.add_argument("--module", action="append", help="Repeat for each module (default: cef if installed)")
        selection.add_argument("--core-only", action="store_true", help="Set up Endy without parser modules")
    elif command == "init-db":
        parser.add_argument("database", help="Name of the database to create")
    else:
        parser.add_argument("--module", "--parser", required=True)
    args = parser.parse_args(argv)
    env_key = "LOG_DATABASE_URL" if command == "init-module" else "LOG_ADMIN_DATABASE_URL"
    if not os.environ.get(env_key):
        parser.error(f"set {env_key}")

    module_names = []
    if command == "setup" and not args.core_only:
        module_names = args.module or (["cef"] if Path(__file__).with_name("cef.py").is_file() else [])
    elif command == "init-module":
        module_names = [args.module]

    modules = []
    for name in module_names:
        module = load_module(parser, name, ())
        migrations = getattr(module, "MIGRATIONS", None)
        if migrations is None:
            if not callable(getattr(module, "setup", None)):
                parser.error(f"module {name!r} must define setup() or MIGRATIONS")
        elif (not isinstance(migrations, (tuple, list)) or not migrations
              or not all(callable(migrate) for migrate in migrations)
              or not isinstance(getattr(module, "NAME", None), str) or not module.NAME.strip()):
            parser.error(f"module {name!r} must define a nonempty NAME and a sequence of migration functions")
        modules.append(module)

    try:
        import psycopg
    except ImportError:
        parser.error("install ingestion/requirements.txt")

    try:
        dsn = os.environ[env_key]
        connection_options = {}
        if command != "init-module":
            with psycopg.connect(dsn, autocommit=True) as connection:
                ensure_database(connection, args.database)
            print(f"Database ready: {args.database}")
            connection_options["dbname"] = args.database

        if command == "setup" and not modules:
            with psycopg.connect(dsn, **connection_options) as connection:
                ensure_migration_history(connection)

        for name, module in zip(module_names, modules):
            with psycopg.connect(dsn, **connection_options) as connection:
                upgrade_module(connection, module)
            print(f"Module ready: {name}")
    except ValueError as error:
        print(f"Setup failed: {error}", file=sys.stderr)
        return 2
    except psycopg.Error as error:
        print(f"PostgreSQL setup failed ({type(error).__name__}, SQLSTATE {error.sqlstate or 'unavailable'}).",
              file=sys.stderr)
        return 2
    return 0


def main():
    argv = sys.argv[1:]
    if argv and argv[0] in ("setup", "init-db", "init-module"):
        return run_setup(argv[0], argv[1:])
    if argv and argv[0] == "receive":
        return run_receiver(argv[1:])
    if argv and argv[0] == "import":
        argv = argv[1:]
    return run_import(argv)


if __name__ == "__main__":
    sys.exit(main())
