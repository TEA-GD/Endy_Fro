#!/usr/bin/env bash
set -euo pipefail

if [[ ${1:-} == --help ]]; then
    printf '%s\n' 'Usage: install-endy.sh [DATABASE]' 'DATABASE defaults to endy_logs.' 'Set LOG_ADMIN_DATABASE_URL to a PostgreSQL maintenance database connection.' 'Set ENDY_PREFIX to customize the install location (default: ~/.local).'
    exit 0
fi

if (( $# > 1 )); then
    printf '%s\n' 'Usage: install-endy.sh [DATABASE]' >&2
    exit 2
fi

: "${LOG_ADMIN_DATABASE_URL:?Set LOG_ADMIN_DATABASE_URL before installing Endy.}"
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

# Run setup with the incoming code before replacing the installed entry point.
"$app_dir/venv/bin/python" "$source_dir/import_logs.py" setup --core-only --database="$database"

install -m 644 -- "$source_dir/import_logs.py" "$app_dir/import_logs.py"
launcher=$(mktemp -- "$bin_dir/.endy.XXXXXX")
trap 'rm -f -- "$launcher"' EXIT
cat > "$launcher" <<'LAUNCHER'
#!/usr/bin/env bash
set -euo pipefail
bin_dir=$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")
app_dir="$bin_dir/../lib/endy"
exec "$app_dir/venv/bin/python" "$app_dir/import_logs.py" "$@"
LAUNCHER
chmod 755 "$launcher"
mv -f -- "$launcher" "$bin_dir/endy"
printf 'Endy installed at %s\n' "$bin_dir/endy"
