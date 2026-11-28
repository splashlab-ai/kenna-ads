#!/bin/sh
# Compatibility entry point for source checkouts and local plugins.
set -eu
umask 077
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
scripts="$root/skills/launch-meta-ads/scripts"
if [ "${1:-}" = install ]; then
    shift
    . "$scripts/python-runtime.sh"
    exec "$python" "$root/scripts/install.py" "$@"
fi
exec sh "$scripts/kenna.sh" "$@"
