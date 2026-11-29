#!/bin/sh
# Update SERP Monitor on its server: the latest code, rebuilt and restarted,
# then what the previous build left behind removed, so images and build cache
# do not pile up on a disk the server's other tools share (user, 2026-11-29:
# "what about docker images and log rotation can we build something?"). The
# logs are capped in docker-compose.yml.
#
#   ./deploy.sh              update, restart, clean up
#   FORCE=1 ./deploy.sh      the same while a run is in progress (it stops it)
#
# More compose files (a Traefik overlay, say) go in .env, where compose reads
# them: COMPOSE_FILE=docker-compose.yml:docker-compose.traefik.yml
set -eu
cd "$(dirname "$0")"

# A rebuild restarts the API, and a restart stops a run in progress. Nothing
# to ask before the first deploy, when there is no API yet.
running=$(docker compose exec -T api python -c 'import sqlite3; print(sqlite3.connect("/data/serp.db").execute("SELECT count(*) FROM job_runs WHERE status IN (?, ?)", ("pending", "running")).fetchone()[0])' 2>/dev/null || echo 0)
if [ "$running" != "0" ] && [ "${FORCE:-0}" != "1" ]; then
    echo "A run is in progress ($running): a deploy now would stop it. Wait for it, or: FORCE=1 ./deploy.sh" >&2
    exit 1
fi

git pull --ff-only
docker compose up -d --build

# The images this app's earlier builds left untagged, and only this app's.
# Never `-a`: that would also take other tools' images no running container uses.
docker image prune -f --filter label=com.docker.compose.project=serp-monitor
# Build cache unused for a week. Docker keeps one cache for the whole server,
# so this trims the other tools' too: that only makes their next build slower,
# never breaks it.
docker builder prune -f --filter until=168h

docker system df
