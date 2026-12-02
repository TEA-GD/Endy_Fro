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


def import_stream(stream, args, module, connection=None):
    parsed = rejected = inserted = 0
    batch = []
    for number, line in enumerate(stream, 1):
        raw = line.rstrip("\r\n")
        if not raw.strip():
            continue

        try:
            if "\x00" in raw or any(0xDC80 <= ord(char) <= 0xDCFF for char in raw):
                raise ValueError("record contains NUL or invalid UTF-8")
            event = module.parse(raw)
        except ValueError as error:
            rejected += 1
            print(f"{args.file}:{number}: {error}", file=sys.stderr)
            continue

        parsed += 1
        event.update(
            source=args.source,
            parser=module.NAME,
            record_hash=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
            raw_line=raw,
        )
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
        epilog="Setup commands: init-db DATABASE and init-module --module MODULE.",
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


def run_setup(command, argv):
    parser = argparse.ArgumentParser(prog=f"import_logs.py {command}")
    if command == "init-db":
        parser.add_argument("database", help="Name of the database to create")
        env_key = "LOG_ADMIN_DATABASE_URL"
    else:
        parser.add_argument("--module", "--parser", required=True)
        env_key = "LOG_DATABASE_URL"
    args = parser.parse_args(argv)
    if not os.environ.get(env_key):
        parser.error(f"set {env_key}")

    try:
        import psycopg
        from psycopg import sql
        from psycopg.errors import DuplicateDatabase, UniqueViolation
    except ImportError:
        parser.error("install ingestion/requirements.txt")

    try:
        if command == "init-db":
            # PostgreSQL requires CREATE DATABASE to run outside a transaction.
            with psycopg.connect(os.environ[env_key], autocommit=True) as connection:
                max_length = int(connection.execute("SHOW max_identifier_length").fetchone()[0])
                if not args.database.strip() or len(args.database.encode("utf-8")) > max_length:
                    parser.error(f"database name must be nonempty and at most {max_length} UTF-8 bytes")
                exists = connection.execute(
                    "SELECT 1 FROM pg_database WHERE datname = %s", (args.database,)
                ).fetchone()
                if not exists:
                    try:
                        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(args.database)))
                    except (DuplicateDatabase, UniqueViolation):
                        if not connection.execute(
                            "SELECT 1 FROM pg_database WHERE datname = %s", (args.database,)
                        ).fetchone():
                            raise
            print(f"Database ready: {args.database}")
        else:
            module = load_module(parser, args.module, ("setup",))
            with psycopg.connect(os.environ[env_key]) as connection:
                module.setup(connection)
            print(f"Module ready: {args.module}")
    except psycopg.Error as error:
        print(f"PostgreSQL setup failed ({type(error).__name__}, SQLSTATE {error.sqlstate or 'unavailable'}).",
              file=sys.stderr)
        return 2
    return 0


def main():
    argv = sys.argv[1:]
    if argv and argv[0] in ("init-db", "init-module"):
        return run_setup(argv[0], argv[1:])
    if argv and argv[0] == "import":
        argv = argv[1:]
    return run_import(argv)


if __name__ == "__main__":
    sys.exit(main())
