#!/usr/bin/env bash
# Daily kb-sync run on the VM, started by system cron (see deploy/crontab).
# Updates the checkout, rebuilds the image if needed, runs one sync in Docker, then exits.
# Log: ~/kb-sync/logs/sync.log · run report: ~/kb-sync/logs/last_run.json (+ public Gist if GIST_ID is set)
set -u
cd "$HOME/kb-sync" || exit 1
mkdir -p logs
exec 9>"logs/.lock"
flock -n 9 || { echo "$(date -u +%FT%TZ) previous run still active, skipping"; exit 0; }

trigger="${KB_TRIGGER:-manual}"
echo "===== $(date -u +%FT%TZ) run start trigger=$trigger ====="

if git pull --ff-only -q && docker build -q -t kb-sync . >/dev/null; then
  echo "$(date -u +%FT%TZ) image up to date at $(git rev-parse --short HEAD)"
else
  echo "$(date -u +%FT%TZ) update failed, running the existing image"
fi

docker run --rm \
  --user "$(id -u):$(id -g)" \
  --env-file .env \
  -e OUTPUT_DIR=/out/articles \
  -e LAST_RUN_PATH=/out/last_run.json \
  -v "$HOME/kb-sync/logs:/out" \
  kb-sync main.py
code=$?

echo "===== $(date -u +%FT%TZ) run end trigger=$trigger exit=$code ====="
exit $code
