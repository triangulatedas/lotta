#!/bin/bash
# Desktop launcher: run start.sh in the background as the systemd user unit
# "lotta", log to /tmp/lotta.log, and open the app in Chromium.
#   launch.sh        start (or, if already running, just open the browser)
#   launch.sh stop   stop backend and frontend
LOG=/tmp/lotta.log
URL=http://localhost:5173
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ICON="$ROOT/desktop/german-flag.svg"

notify() { notify-send -a Lotta -i "$ICON" "Lotta" "$1"; }

if [ "$1" = stop ]; then
    systemctl --user stop lotta 2>/dev/null
    notify "Stopped."
    exit
fi

if ! systemctl --user is-active --quiet lotta; then
    if ! systemd-run --user --quiet --collect --unit=lotta \
        --working-directory="$ROOT" --property=TimeoutStopSec=15 \
        --property=StandardOutput="truncate:$LOG" --property=StandardError=inherit \
        "$ROOT/start.sh"; then
        notify "Could not start."
        exit 1
    fi
fi

# Wait up to 30 s for the page; it shows its own "Modell lädt" status.
for _ in $(seq 60); do
    if curl -s -o /dev/null -m 2 "$URL"; then
        exec flatpak run org.chromium.Chromium "$URL"
    fi
    systemctl --user is-active --quiet lotta || break
    sleep 0.5
done
notify "The page did not come up. See $LOG"
exit 1
