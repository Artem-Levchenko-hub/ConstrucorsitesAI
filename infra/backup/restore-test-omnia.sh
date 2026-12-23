#!/usr/bin/env bash
# Prove the latest backup is RESTORABLE. It verifies every payload checksum,
# restores both PostgreSQL dumps into scratch databases, and extracts MinIO and
# project archives into a temporary directory. Live databases/volumes are never
# used as restore targets.
set -euo pipefail

BACKUP_ROOT="${BACKUP_ROOT:-/opt/omnia-runtime/backups}"
CELLS_SCRIPT="${CELLS_SCRIPT:-/opt/omnia/apps/orchestrator/scripts/backup_cells.py}"
RUNTIME_BACKUP_SCRIPT="${RUNTIME_BACKUP_SCRIPT:-$(dirname "$0")/runtime-backup.py}"
CELLS_PYTHON="${CELLS_PYTHON:-/opt/omnia/apps/orchestrator/.venv/bin/python}"
BACKUP_PYTHON="${BACKUP_PYTHON:-/opt/omnia/apps/orchestrator/.venv/bin/python}"
[ -x "$CELLS_PYTHON" ] || CELLS_PYTHON="$(command -v python3 || true)"
ORCHESTRATOR_ENV="${ORCHESTRATOR_ENV:-/opt/omnia/apps/orchestrator/.env}"
pick_ctr() { local n; for n in "$@"; do docker inspect "$n" >/dev/null 2>&1 && { echo "$n"; return; }; done; echo "$1"; }
PLATFORM_CTR="${PLATFORM_CTR:-$(pick_ctr yleum-prod-postgres omnia-prod-postgres)}"
# ВНИМАНИЕ: это НЕ «ещё не переименовано». На проде база платформы живёт на
# хостовом PostgreSQL (режим host), и роль там берётся из строки подключения —
# с 26.09 это `yleum`. Значение ниже используется ТОЛЬКО в режиме container, то
# есть на пути отката к остановленному контейнеру с базой, где роли `yleum`
# никогда не существовало. Поменять его на `yleum` значит сломать откат.
PLATFORM_USER="${PLATFORM_USER:-omnia}"
PLATFORM_DB="${PLATFORM_DB:-omnia}"
# Same switch as backup-omnia.sh: `container` restores the scratch DB inside
# yleum-prod-postgres; `host` (platform DB on the host PostgreSQL of core) creates
# the scratch DB on the host as the `postgres` superuser and reads the live DB
# over PLATFORM_DSN. `auto` follows PLATFORM_DATABASE_URL in the compose .env.
PLATFORM_DB_MODE="${PLATFORM_DB_MODE:-auto}"
PLATFORM_CREDS="${PLATFORM_CREDS:-/etc/max-studio/platform-postgres.env}"
PLATFORM_DSN="${PLATFORM_DSN:-}"
FULLSTACK_ENV="${FULLSTACK_ENV:-/opt/omnia/apps/llm-gateway/deploy/full/.env}"
USERS_CTR="${USERS_CTR:-omnia-postgres-users}"
USERS_USER="${USERS_USER:-omnia_root}"
USERS_DB="${USERS_DB:-omnia_users}"
scratch_nonce="$(python3 -c 'import uuid; print(uuid.uuid4().hex)')"
PLATFORM_SCRATCH_DB="omnia_restore_test_${scratch_nonce}"
USERS_SCRATCH_DB="omnia_users_restore_test_${scratch_nonce}"
platform_scratch_created=0
users_scratch_created=0
extract_dir=""

# Choose by absolute modification time, not the directory text. This remains
# correct across the one-time migration from legacy VPS-local names to UTC.
latest="$(
  find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d -name '20*' \
    -printf '%T@ %p\n' 2>/dev/null \
    | sort -n \
    | tail -1 \
    | cut -d' ' -f2-
)"
[ -n "$latest" ] || { echo "[restore-test] no backup dir in $BACKUP_ROOT"; exit 1; }
platform_dump="${latest}/platform-${PLATFORM_DB}.sql.gz"
users_dump="${latest}/projects-${USERS_DB}.sql.gz"
encrypted="$(find "$latest" -maxdepth 1 -type f -name 'omnia-backup-*.cms' -print -quit)"
backup_sha256=""
if [ -f "$encrypted" ]; then backup_sha256="$(sha256sum "$encrypted" | cut -d' ' -f1)"; fi
verdict=false
write_verdict(){
  python3 - "$BACKUP_ROOT" "$verdict" "$backup_sha256" "$(basename "$latest")" <<'RESTORE_VERDICT'
import datetime, json, os, pathlib, sys, tempfile
root, verdict, sha, timestamp = sys.argv[1:]
fd, temporary = tempfile.mkstemp(prefix=".restore-verdict-", dir=root)
try:
    with os.fdopen(fd, "w") as output:
        json.dump({"ok": verdict == "true", "coverage_complete": verdict == "true",
                   "scope": "platform-and-project-databases", "backup_sha256": sha,
                   "verification_source": "local-plaintext-payloads", "ciphertext_restore_verified": False,
                   "backup_timestamp": timestamp, "source": timestamp,
                   "tested_at": datetime.datetime.now(datetime.UTC).isoformat()}, output)
        output.flush(); os.fsync(output.fileno())
    os.replace(temporary, pathlib.Path(root) / "RESTORE_TEST.json")
finally:
    if os.path.exists(temporary): os.unlink(temporary)
RESTORE_VERDICT
}
# A failed recheck must invalidate an earlier success for the same encrypted copy.
write_verdict
for required in \
  "$platform_dump" \
  "$users_dump" \
  "${latest}/projects-src.tgz" \
  "${latest}/minio-data.tgz" \
  "${latest}/runtime-config.tgz" \
  "${latest}/cells.tgz" \
  "${latest}/peers.tgz" \
  "${latest}/SHA256SUMS" \
  "${latest}/OFFHOST_SHA256" \
  "$encrypted"; do
  [ -f "$required" ] || { echo "[restore-test] missing required payload: $required"; exit 1; }
done
echo "[restore-test] source: $latest"
echo "[restore-test] scratch DBs: $PLATFORM_SCRATCH_DB, $USERS_SCRATCH_DB (live DBs untouched)"

if [ "$PLATFORM_DB_MODE" = auto ]; then
  if [ -z "$PLATFORM_CTR" ] || { [ -r "$FULLSTACK_ENV" ] && grep -q '^PLATFORM_DATABASE_URL=' "$FULLSTACK_ENV"; }; then
    PLATFORM_DB_MODE=host
  else
    PLATFORM_DB_MODE=container
  fi
fi
if [ "$PLATFORM_DB_MODE" = host ]; then
  if [ -z "$PLATFORM_DSN" ] && [ -r "$PLATFORM_CREDS" ]; then
    PLATFORM_DSN="$(sed -n 's/^PLATFORM_PG_DSN=//p' "$PLATFORM_CREDS" | tail -1)"
  fi
  if [ -z "$PLATFORM_DSN" ] && [ -r "$FULLSTACK_ENV" ]; then
    PLATFORM_DSN="$(sed -n 's/^PLATFORM_DATABASE_URL=//p' "$FULLSTACK_ENV" | tail -1 | sed 's#^postgresql+asyncpg://#postgresql://#')"
  fi
  [ -n "$PLATFORM_DSN" ] || { echo "[restore-test] host mode needs PLATFORM_DSN"; exit 1; }
fi
echo "[restore-test] platform DB mode: ${PLATFORM_DB_MODE}"
# Scratch DB lifecycle needs CREATEDB: the container role has it, on the host it
# is the local `postgres` superuser. The live DB is only ever READ.
platform_admin_psql(){
  if [ "$PLATFORM_DB_MODE" = host ]; then (cd /tmp && sudo -u postgres psql -X -d postgres "$@")
  else docker exec "$PLATFORM_CTR" psql -U "$PLATFORM_USER" -d postgres "$@"; fi
}
platform_scratch_psql(){
  if [ "$PLATFORM_DB_MODE" = host ]; then (cd /tmp && sudo -u postgres psql -X -d "$PLATFORM_SCRATCH_DB" "$@")
  else docker exec -i "$PLATFORM_CTR" psql -U "$PLATFORM_USER" -d "$PLATFORM_SCRATCH_DB" "$@"; fi
}
platform_live_psql(){
  if [ "$PLATFORM_DB_MODE" = host ]; then psql "$PLATFORM_DSN" "$@"
  else docker exec "$PLATFORM_CTR" psql -U "$PLATFORM_USER" -d "$PLATFORM_DB" "$@"; fi
}

# The verdict is left next to the backups so the off-host status endpoint (and the
# scheduled workflow that raises the alarm) can see WHEN a restore was last proven.
cleanup(){
  if [ "$platform_scratch_created" = 1 ]; then
    platform_admin_psql -c "DROP DATABASE \"$PLATFORM_SCRATCH_DB\";" >/dev/null 2>&1 || verdict=false
  fi
  if [ "$users_scratch_created" = 1 ]; then
    docker exec "$USERS_CTR" psql -U "$USERS_USER" -d postgres \
      -c "DROP DATABASE \"$USERS_SCRATCH_DB\";" >/dev/null 2>&1 || verdict=false
  fi
  [ -z "$extract_dir" ] || rm -rf "$extract_dir"
  write_verdict
  # The verdict is also published next to the bundles in MinIO: /api/backups/offhost
  # reads it from there first (the host directory is only a fallback).
  if [ -f "${BACKUP_ROOT}/RESTORE_TEST.json" ] && docker inspect "${MINIO_CONTAINER:-$(pick_ctr yleum-prod-minio omnia-prod-minio)}" >/dev/null 2>&1; then
    docker exec -i "${MINIO_CONTAINER:-$(pick_ctr yleum-prod-minio omnia-prod-minio)}" sh -c 'mc alias set l http://127.0.0.1:9000 "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD" >/dev/null 2>&1 && mc pipe "l/${1}/RESTORE_TEST.json"' sh "${MINIO_BACKUP_BUCKET:-backups}" \
      < "${BACKUP_ROOT}/RESTORE_TEST.json" >/dev/null 2>&1 || echo "[restore-test] MinIO verdict upload failed (host file kept)"
  fi
  if [ "$verdict" = true ]; then
    echo "[restore-test] OK — local database payloads and coverage verified; ciphertext decrypt not tested."
  else
    echo "[restore-test] FAIL — verification or owned scratch cleanup is incomplete" >&2
    exit 1
  fi
}
trap cleanup EXIT

echo "[restore-test] verifying checksums and encrypted envelope..."
( cd "$latest" && sha256sum -c SHA256SUMS && sha256sum -c OFFHOST_SHA256 )
python3 "$(dirname "$0")/cms-envelope.py" "$encrypted" --sha256-file "${latest}/OFFHOST_SHA256"

echo "[restore-test] verifying Studio owners and native repositories..."
python3 -I "$(dirname "$0")/project-coverage.py" verify "$latest" "$platform_dump"

echo "[restore-test] extracting file/object archives to scratch..."
extract_dir="$(mktemp -d "${TMPDIR:-/tmp}/omnia-restore-test.XXXXXX")"
tar -xzf "${latest}/projects-src.tgz" -C "$extract_dir"
mkdir -p "${extract_dir}/minio"
tar -xzf "${latest}/minio-data.tgz" -C "${extract_dir}/minio"
mkdir -p "${extract_dir}/config"
tar -xzf "${latest}/runtime-config.tgz" -C "${extract_dir}/config"
for config in \
  "${extract_dir}/config/opt/omnia-runtime/.env" \
  "${extract_dir}/config/opt/omnia/apps/orchestrator/.env" \
  "${extract_dir}/config/opt/omnia/apps/llm-gateway/deploy/full/.env"; do
  [ -s "$config" ] || { echo "[restore-test] missing restored runtime config"; exit 1; }
done
source_files=$(find "$extract_dir" -type f | wc -l | tr -d '[:space:]')
[ "${source_files:-0}" -ge 1 ] || { echo "[restore-test] archives restored 0 files"; exit 1; }

platform_admin_psql -c "CREATE DATABASE \"$PLATFORM_SCRATCH_DB\";" >/dev/null
platform_scratch_created=1
gunzip -c "$platform_dump" | platform_scratch_psql -v ON_ERROR_STOP=1 -q \
  >/tmp/omnia-platform-restore-test.log 2>&1
platform_tables=$(platform_scratch_psql -tAc \
  "SELECT count(*) FROM information_schema.tables WHERE table_schema='public';" | tr -d '[:space:]')

docker exec "$USERS_CTR" psql -U "$USERS_USER" -d postgres \
  -c "CREATE DATABASE \"$USERS_SCRATCH_DB\";" >/dev/null
users_scratch_created=1
gunzip -c "$users_dump" | docker exec -i "$USERS_CTR" psql \
  -v ON_ERROR_STOP=1 -U "$USERS_USER" -d "$USERS_SCRATCH_DB" -q \
  >/tmp/omnia-users-restore-test.log 2>&1
users_tables=$(docker exec "$USERS_CTR" psql -U "$USERS_USER" -d "$USERS_SCRATCH_DB" -tAc \
  "SELECT count(*) FROM information_schema.tables
   WHERE table_schema NOT IN ('pg_catalog', 'information_schema');" | tr -d '[:space:]')

# The restored databases are compared with the LIVE ones instead of a fixed floor:
# the legacy per-project database is legitimately empty since MAX apps moved into
# Project Cells, and "at least one table" made every restore test fail.
live_platform_tables=$(platform_live_psql -tAc \
  "SELECT count(*) FROM information_schema.tables WHERE table_schema='public';" | tr -d '[:space:]')
live_users_tables=$(docker exec "$USERS_CTR" psql -U "$USERS_USER" -d "$USERS_DB" -tAc \
  "SELECT count(*) FROM information_schema.tables
   WHERE table_schema NOT IN ('pg_catalog', 'information_schema');" | tr -d '[:space:]')

echo "[restore-test] platform tables: ${platform_tables:-0} (live ${live_platform_tables:-?})"
echo "[restore-test] project-schema tables: ${users_tables:-0} (live ${live_users_tables:-?})"
echo "[restore-test] extracted files: ${source_files:-0}"
[ "${platform_tables:-0}" -ge 1 ] || {
  echo "[restore-test] FAIL — platform dump restored 0 tables"; exit 1;
}
# A table created or dropped between the dump and this test is possible, a large
# gap is not: the restore must reproduce (almost) everything the live DB has.
[ "${platform_tables:-0}" -ge "$(( ${live_platform_tables:-0} - 2 ))" ] || {
  echo "[restore-test] FAIL — platform dump restored ${platform_tables} of ${live_platform_tables} live tables"; exit 1;
}
[ "${users_tables:-0}" -ge "$(( ${live_users_tables:-0} - 2 ))" ] || {
  echo "[restore-test] FAIL — project DB dump restored ${users_tables} of ${live_users_tables} live tables"; exit 1;
}
# The owners' MAX apps live in Project Cell databases, not in the two above. Their
# dumps are restored into throwaway PostgreSQL instances by the same tool that took
# them; live cells are never touched.
if [ -f "${latest}/cells.tgz" ]; then
  mkdir -p "${extract_dir}/cells"
  tar -xzf "${latest}/cells.tgz" -C "${extract_dir}/cells"
  cells_dir="${extract_dir}/cells/cells"
  [ -f "${cells_dir}/MANIFEST.json" ] || {
    echo "[restore-test] FAIL — Project Cell archive holds no manifest"; exit 1;
  }
  if [ -f "$CELLS_SCRIPT" ] && [ -n "$CELLS_PYTHON" ]; then
    for name in CELL_POSTGRES_IMAGE CELL_BACKUP_IMAGE; do
      if [ -z "${!name:-}" ] && [ -r "$ORCHESTRATOR_ENV" ]; then
        value="$(sed -n "s/^${name}=//p" "$ORCHESTRATOR_ENV" | tail -1)"
        [ -n "$value" ] && export "${name}=${value}"
      fi
    done
    [ -f "$RUNTIME_BACKUP_SCRIPT" ] || { echo "[restore-test] runtime coverage verifier missing"; exit 1; }
    mkdir -p "${extract_dir}/peers"
    tar -xzf "${latest}/peers.tgz" -C "${extract_dir}/peers"
    cells_status=0
    "$BACKUP_PYTHON" "$RUNTIME_BACKUP_SCRIPT" verify --cells-script "$CELLS_SCRIPT" \
      --core-cells "$cells_dir" --peers "${extract_dir}/peers" \
      --postgres-image "$CELL_POSTGRES_IMAGE" || cells_status=$?
    case "$cells_status" in
      0) cells_note="restored" ;;
      *) echo "[restore-test] FAIL — Project Cell dumps are not restorable"; exit 1 ;;
    esac
  else
    echo "[restore-test] FAIL — required database verifier missing"; exit 1
  fi
else
  echo "[restore-test] FAIL — required database archive missing"; exit 1
fi
echo "[restore-test] Project Cell databases: ${cells_note}"

verdict=true
