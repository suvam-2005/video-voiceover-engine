#!/bin/sh
# Health watchdog for Docker: runs the given check; after 3 failures in a row it stops the
# container's main process, so `restart: unless-stopped` brings a frozen service back.
# (Docker Compose's restart policy alone only restarts containers that exit, not hung ones.)
#   usage: sh /app/healthcheck.sh <check command...>
# The check gets its own time limit (CHECK_TIMEOUT, default 4 s), shorter than Docker's healthcheck
# timeout, so a hung check is counted here instead of Docker killing this script before it counts.
# The failure count belongs to the current main process (it resets when PID 1 restarts: /tmp survives
# a container restart), and nothing is counted in the first GRACE_S seconds after it starts.
STATE=/tmp/.healthcheck_failures
GRACE_S=${GRACE_S:-60}
started=$(awk '{print $22}' /proc/1/stat 2>/dev/null)   # PID 1 start time, in clock ticks since boot
hz=$(getconf CLK_TCK 2>/dev/null || echo 100)
uptime_s=$(awk '{print int($1)}' /proc/uptime)
age_s=$(( uptime_s - ${started:-0} / hz ))

if timeout "${CHECK_TIMEOUT:-4}" "$@" >/dev/null 2>&1; then
  echo "$started 0" > "$STATE"
  exit 0
fi
read -r saved n < "$STATE" 2>/dev/null
[ "$saved" = "$started" ] || n=0
if [ "$age_s" -lt "$GRACE_S" ]; then
  echo "$started 0" > "$STATE"
  exit 1
fi
n=$(( ${n:-0} + 1 ))
echo "$started $n" > "$STATE"
# Only act in the real service containers (uvicorn/arq as PID 1), not one-off `docker compose run` ones.
if [ "$n" -ge 3 ] && grep -qaE "uvicorn|arq" /proc/1/cmdline; then
  echo "healthcheck: $n failures in a row, restarting" > /proc/1/fd/1 2>/dev/null
  kill -TERM 1
fi
exit 1
