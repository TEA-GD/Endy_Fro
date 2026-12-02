#!/usr/bin/env bash
set -euo pipefail

if [[ ${1:-} == --help ]]; then
    printf '%s\n' 'Usage: install-2fa.sh' 'Set LOG_DATABASE_URL to the existing Endy database using a table owner account.' 'Use the same ENDY_PREFIX as the Endy installer.'
    exit 0
fi

if (( $# != 0 )); then
    printf '%s\n' 'Usage: install-2fa.sh' >&2
    exit 2
fi

: "${LOG_DATABASE_URL:?Set LOG_DATABASE_URL to the Endy database before installing 2FA.}"
source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
prefix=${ENDY_PREFIX:-"$HOME/.local"}
app_dir="$prefix/lib/endy"

if [[ ! -x "$prefix/bin/endy" || ! -x "$app_dir/venv/bin/python" || ! -f "$app_dir/import_logs.py" ]]; then
    printf '%s\n' 'Install Endy first with install-endy.sh.' >&2
    exit 2
fi

# Initialize with the incoming module before replacing the installed module.
# Import the installer module under a separate name so it cannot resolve to
# an older cef.py in the installed application's script directory.
staging_dir=$(mktemp -d)
trap 'rm -rf -- "$staging_dir"' EXIT
install -m 644 -- "$source_dir/cef.py" "$staging_dir/endy_2fa_install.py"
install -m 644 -- "$source_dir/schema.sql" "$staging_dir/schema.sql"
PYTHONPATH="$staging_dir${PYTHONPATH:+:$PYTHONPATH}" \
    "$prefix/bin/endy" init-module --module endy_2fa_install

install -m 644 -- "$source_dir/schema.sql" "$app_dir/schema.sql"
install -m 644 -- "$source_dir/cef.py" "$app_dir/cef.py"
printf '%s\n' '2FA installed. Select it with endy import --module cef.'
