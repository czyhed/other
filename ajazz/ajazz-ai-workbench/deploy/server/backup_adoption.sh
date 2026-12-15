#!/usr/bin/env bash
set -euo pipefail
umask 077

release=${1:?Supply the release number}
[[ "$release" =~ ^[0-9]{8}-[0-9]{2}$ ]]
[[ $(id -u) == 0 ]]

backup=$(mktemp -d "/var/backups/ajazz-${release}.XXXXXXXX")
pg=ajazz-shared-server-postgres-1
redis=ajazz-shared-server-redis-1
magpie=ajazz-shared-server-magpie-1
old=ajazz-admin-release-writable

docker exec "$pg" sh -ec 'export PGPASSWORD="$(cat "$POSTGRES_PASSWORD_FILE")"; exec pg_dump -Fc -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > "$backup/postgres.dump"
test -s "$backup/postgres.dump"
docker exec -i "$pg" pg_restore --list < "$backup/postgres.dump" > "$backup/postgres.toc"
grep -Fq 'TABLE public alembic_version' "$backup/postgres.toc"
grep -Fq 'TABLE DATA public employees' "$backup/postgres.toc"
docker exec -i "$pg" pg_restore --file=/dev/null < "$backup/postgres.dump"

# Stream a Redis-consistent RDB without exposing auth values or touching live AOF files.
docker exec "$redis" sh -ec '
    while read -r option value rest; do
        if [ "$option" = requirepass ]; then export REDISCLI_AUTH="$value"; fi
    done </run/secrets/redis.conf
    test -n "$REDISCLI_AUTH"
    exec redis-cli --rdb -
' > "$backup/redis.rdb" 2> "$backup/redis-backup.log"
test -s "$backup/redis.rdb"
# Check with the same installed Redis binaries using stdin, with no deployment volumes.
redis_image=$(docker inspect -f '{{.Image}}' "$redis")
docker run --rm --pull never --network none -i --entrypoint sh "$redis_image" -ec 'cat > /tmp/redis.rdb; redis-check-rdb /tmp/redis.rdb' < "$backup/redis.rdb" > "$backup/redis-verify.log" 2>&1

cp /etc/ajazz-tls/edge.conf "$backup/edge.conf"
mkdir "$backup/private-config"
for file in api.env gateway-deployment.json magpie-gateway-key magpie-web.env postgres-credential redis.conf; do
    cp "/etc/ajazz-server/$file" "$backup/private-config/$file"
done
# Preserve the private Magpie configuration separately. Live native state remains
# mounted in its untouched container and is not replaced during an API rollback.
for file in settings.json providers.json; do
    cp "/etc/ajazz-server/magpie-config/magpie/$file" "$backup/private-config/magpie-$file"
    cmp -s "/etc/ajazz-server/magpie-config/magpie/$file" "$backup/private-config/magpie-$file"
done

docker inspect "$old" > "$backup/old-api.inspect.json"
docker inspect -f '{{.Id}} {{.Image}} {{.State.StartedAt}}' "$pg" "$redis" "$magpie" ajazz-ip-edge > "$backup/baseline.txt"
(
    cd "$backup"
    sha256sum postgres.dump redis.rdb edge.conf baseline.txt old-api.inspect.json > SHA256SUMS
    sha256sum -c SHA256SUMS --quiet
)
printf 'PASS: PostgreSQL and Redis backup verified, production baseline recorded at %s\n' "$backup"
