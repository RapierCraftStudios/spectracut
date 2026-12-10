#!/usr/bin/env bash
# Start/stop a nice-19 static server for demo_app, bound to localhost inside the WSL distro (never a public interface).
set -eu
D="$(cd "$(dirname "$0")" && pwd)"
case "$1" in
  start)
    cd "$D/app"
    setsid nohup nice -n19 python3 -m http.server "$2" --bind 127.0.0.1 >"$D/server.log" 2>&1 &
    echo $! >"$D/server.pid"
    for _ in 1 2 3 4 5 6 7 8 9 10; do curl -sf -o /dev/null "http://127.0.0.1:$2/index.html" && exit 0; sleep 0.5; done
    echo "server did not start" >&2; exit 1 ;;
  stop)
    kill "$(cat "$D/server.pid")" 2>/dev/null || true
    rm -rf "$D" ;;
esac
