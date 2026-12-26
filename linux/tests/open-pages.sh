#!/bin/bash
# Opens each preview page of the installed app with both toolkits on a virtual
# screen, and fails if one stops early, prints an error or keeps the focus from moving.
set -uo pipefail
if [ -z "${DISPLAY:-}" ]; then
    exec xvfb-run -a -s "-screen 0 1280x800x24" dbus-run-session -- "$0"
fi
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-$(mktemp -d)}" GSK_RENDERER=cairo QT_QUICK_BACKEND=software
LOG="$(mktemp)"
rc=0
for toolkit in gtk qt; do
    for page in checking check not-ready space several no-space review download disk stopped \
        restart installed failed unconfirmed interrupted; do
        timeout 6 finnos-installer --toolkit "$toolkit" --preview "$page" >"$LOG" 2>&1
        code=$?
        # The app has to be open until the time is over.
        if [ "$code" != 124 ] || grep -E 'Traceback|CRITICAL|\.(qml|py):[0-9]+.*(Error|Unable|undefined|is not)|Non-existent|Binding loop|binding loop' "$LOG"; then
            echo "FAILED $toolkit $page ($code)"
            cat "$LOG"
            rc=1
        else
            echo "ok $toolkit $page"
        fi
    done
done
for page in check not-ready space several no-space review stopped restart installed failed unconfirmed; do
    timeout 20 python3 "$(dirname "$0")/tab_order.py" "$page" >"$LOG" 2>&1
    if [ "$(grep -c '^ok' "$LOG")" = 2 ]; then
        echo "ok gtk $page with Tab"
    else
        echo "FAILED gtk $page with Tab"
        cat "$LOG"
        rc=1
    fi
done
exit "$rc"
