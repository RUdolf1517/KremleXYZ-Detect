#!/bin/sh
# Запуск из корня репозитория. Порты на хосте не публикуются.
set -eu
name="kremle-smoke-$(python3 -c 'import uuid; print(uuid.uuid4().hex)')"
cleanup() {
    docker rm -fv "$name-demo" "$name-redis" >/dev/null 2>&1 || true
    docker network rm "$name" >/dev/null 2>&1 || true
    docker image rm "$name" >/dev/null 2>&1 || true
}
trap cleanup EXIT
docker build -t "$name" .
docker network create "$name"
docker run -d --name "$name-redis" --network "$name" --network-alias redis redis:7-alpine
docker run -d --name "$name-demo" --network "$name" -e KREMLE_REDIS_URL=redis://redis:6379/0 "$name"
for i in $(seq 1 30); do
    if docker exec "$name-demo" python -c '
import json, urllib.request
with urllib.request.urlopen("http://127.0.0.1:8000/kremle/health", timeout=2) as response:
    health = json.load(response)
assert health["storage"] == "redis" and health["storage_ok"] is True, health
print("Redis OK")'; then
        exit 0
    fi
    sleep 1
done
docker logs "$name-demo"
exit 1
