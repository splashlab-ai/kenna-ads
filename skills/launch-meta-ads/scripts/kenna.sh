#!/bin/sh
# Run from any directory: sh /path/to/the/skill/scripts/kenna.sh COMMAND
set -eu
umask 077
scripts=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
. "$scripts/python-runtime.sh"
case "${1:-}" in
    setup) "$python" -c 'import sys; print("Kenna runtime ready (Python %s)." % sys.version.split()[0])' ;;
    *) exec "$python" "$scripts/kenna_agent.py" "$@" ;;
esac
