#!/usr/bin/env bash
set -euo pipefail

if [[ ${1:-} == --help ]]; then
    printf '%s\n' 'Usage: install-endy.sh [DATABASE]' 'DATABASE defaults to endy_logs.' 'Uses local PostgreSQL by default. For another server, set LOG_ADMIN_DATABASE_URL.' 'Set ENDY_PREFIX to customize the install location (default: ~/.local).'
    exit 0
fi

if (( $# > 1 )); then
    printf '%s\n' 'Usage: install-endy.sh [DATABASE]' >&2
    exit 2
fi

source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
prefix=${ENDY_PREFIX:-"$HOME/.local"}
app_dir="$prefix/lib/endy"
bin_dir="$prefix/bin"
database=${1:-endy_logs}

python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || {
    printf '%s\n' 'Endy requires Python 3.10 or newer.' >&2
    exit 2
}

mkdir -p -- "$app_dir" "$bin_dir"
python3 -m venv "$app_dir/venv"
"$app_dir/venv/bin/python" -m pip install -r "$source_dir/requirements.txt"

python="$app_dir/venv/bin/python"
local_database_url=
if [[ -n ${LOG_ADMIN_DATABASE_URL:-} ]]; then
    "$python" "$source_dir/import_logs.py" setup --core-only --database="$database"
else
    local_role=$(id -un)
    mapfile -t connections < <("$python" - "$local_role" "$database" <<'PYTHON'
import sys
from psycopg.conninfo import make_conninfo

role, database = sys.argv[1:]
if not database.strip() or len(database.encode("utf-8")) > 63:
    sys.exit("Database name must contain 1 to 63 UTF-8 bytes.")
if any(char in role + database for char in "\r\n"):
    sys.exit("Database and role names must fit on one line.")
print(make_conninfo(dbname="postgres", user=role, connect_timeout=5))
print(make_conninfo(dbname=database, user=role, connect_timeout=5))
PYTHON
    )
    if (( ${#connections[@]} != 2 )); then
        exit 2
    fi

    if ! LOG_ADMIN_DATABASE_URL="${connections[0]}" "$python" "$source_dir/import_logs.py" \
        setup --core-only --database="$database"; then
        if ! id -u postgres >/dev/null 2>&1; then
            printf '%s\n' \
                'Local PostgreSQL setup could not connect, and this server has no postgres OS account.' \
                'Install and start the PostgreSQL server locally, then rerun this installer.' \
                'For a PostgreSQL server on another machine, set LOG_ADMIN_DATABASE_URL instead.' >&2
            exit 2
        fi
        if ! command -v psql >/dev/null; then
            printf '%s\n' 'Install the PostgreSQL client (psql) for local administration, then rerun this installer.' >&2
            exit 2
        fi
        printf '%s\n' 'Trying local PostgreSQL administration as the postgres account.'
        if ! command -v sudo >/dev/null; then
            printf '%s\n' 'Local setup requires an authorized PostgreSQL role or sudo access to the postgres account.' >&2
            exit 2
        fi
        sudo -u postgres -- psql -X -w --dbname=postgres -v ON_ERROR_STOP=1 \
            --set=endy_role="$local_role" --set=endy_database="$database" <<'SQL'
SELECT pg_advisory_lock(158712413, 2);
SELECT format('CREATE ROLE %I LOGIN', :'endy_role')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'endy_role')
\gexec
SELECT format('CREATE DATABASE %I OWNER %I', :'endy_database', :'endy_role')
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'endy_database')
\gexec
SQL
        LOG_ADMIN_DATABASE_URL="${connections[0]}" "$python" "$source_dir/import_logs.py" \
            setup --core-only --database="$database"
    fi
    local_database_url=${connections[1]}
fi

install -m 644 -- "$source_dir/import_logs.py" "$app_dir/import_logs.py"
if [[ -n $local_database_url ]]; then
    printf '%s\n' "$local_database_url" > "$app_dir/local-database"
else
    rm -f -- "$app_dir/local-database"
fi
launcher=$(mktemp -- "$bin_dir/.endy.XXXXXX")
trap 'rm -f -- "$launcher"' EXIT
cat > "$launcher" <<'LAUNCHER'
#!/usr/bin/env bash
set -euo pipefail
bin_dir=$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")
app_dir="$bin_dir/../lib/endy"
if [[ -z ${LOG_DATABASE_URL:-} && -f "$app_dir/local-database" ]]; then
    LOG_DATABASE_URL=$(cat -- "$app_dir/local-database")
    export LOG_DATABASE_URL
fi
exec "$app_dir/venv/bin/python" "$app_dir/import_logs.py" "$@"
LAUNCHER
chmod 755 "$launcher"
mv -f -- "$launcher" "$bin_dir/endy"
printf 'Endy installed at %s\n' "$bin_dir/endy"
