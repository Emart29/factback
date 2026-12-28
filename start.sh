#!/bin/sh
# Starts Meko, waits until it answers, then runs the given command with Meko's token.
set -eu
meko serve > /tmp/meko.log 2>&1 &
for _ in $(seq 1 90); do
  if meko status --json 2>/dev/null | grep -q '"state":"ready"},"data_dir'; then
    MEKO_TOKEN=$(meko token)
    export MEKO_TOKEN
    exec "$@"
  fi
  sleep 1
done
tail -20 /tmp/meko.log
exit 1
