#!/bin/sh
# Usage: sh scripts/kenna.sh setup | install HOST [OPTIONS] | CLI_COMMAND [ARGS]
set -eu
umask 077
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
runtime="${XDG_DATA_HOME:-"$HOME/.local/share"}/kenna-ads/runtime"

ready() {
    "$1" -c 'import sys, ssl; from zoneinfo import ZoneInfo; sys.exit(not (sys.version_info >= (3,10) and ZoneInfo("America/Los_Angeles") and ZoneInfo("UTC")))' </dev/null >/dev/null 2>&1
}

# A working system Python needs no setup, state directory, or network connection.
if ready python3; then
    python=python3
elif [ -f "$runtime/current" ] && IFS= read -r python < "$runtime/current" && ready "$python"; then
    :
else
    case "$(uname -s)" in
        Darwin|Linux) ;;
        *) echo "Automatic runtime setup supports macOS and Linux. Use Python 3.10+ with IANA time zone data on other systems." >&2; exit 1 ;;
    esac
    mkdir -p "$runtime"
    # Each repair uses its own environment. Publish only after verification,
    # so concurrent or interrupted repairs cannot break the active runtime.
    work=$(mktemp -d "$runtime/env.XXXXXXXX")
    trap 'rm -rf "$work"' EXIT
    trap 'exit 1' HUP INT TERM
    echo "Kenna is setting up Python and time zone data for this user." >&2
    if command -v uv >/dev/null 2>&1; then
        uv=uv
    else
        # Keep the pinned Astral installer and binaries out of shell profiles.
        command -v curl >/dev/null 2>&1 || { echo "Runtime setup needs curl or uv to download Python." >&2; exit 1; }
        curl --proto '=https' --proto-redir '=https' --fail --show-error --silent --location \
            https://astral.sh/uv/0.11.8/install.sh --output "$work/install-uv.sh"
        UV_UNMANAGED_INSTALL="$work/tools" sh "$work/install-uv.sh" </dev/null >&2
        uv="$work/tools/uv"
    fi
    export UV_PYTHON_INSTALL_DIR="$runtime/python"
    if python3 -c 'import sys, ssl, zoneinfo; sys.exit(sys.version_info < (3,10))' </dev/null >/dev/null 2>&1; then
        base=$(command -v python3)
    else
        base=3.13
    fi
    "$uv" --no-config venv --python "$base" "$work/venv" </dev/null >&2
    python="$work/venv/bin/python"
    if ! ready "$python"; then
        "$uv" --no-config pip install --python "$python" --only-binary :all: tzdata </dev/null >&2
    fi
    ready "$python" || { echo "Kenna could not verify Python and IANA time zone data after setup." >&2; exit 1; }
    printf '%s\n' "$python" > "$work/current"
    # Disarm cleanup before publishing. An interruption can leave an unused
    # private directory, but never a pointer to a removed environment.
    trap - EXIT
    mv -f "$work/current" "$runtime/current"
fi

case "${1:-}" in
    setup) "$python" -c 'import sys; print("Kenna runtime ready (Python %s)." % sys.version.split()[0])' ;;
    install) shift; exec "$python" "$root/scripts/install.py" "$@" ;;
    *) exec "$python" "$root/kenna_agent.py" "$@" ;;
esac
