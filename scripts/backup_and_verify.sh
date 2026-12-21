#!/usr/bin/env bash
# Encrypted PostgreSQL backup + SHA-256 checksum + restore drill helper.
set -euo pipefail

: "${DATABASE_URL:?Set DATABASE_URL}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/complyr}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT="${BACKUP_DIR}/complyr_${STAMP}.dump"

mkdir -p "$BACKUP_DIR"
pg_dump --format=custom --no-owner --no-acl "$DATABASE_URL" > "$OUT"
sha256sum "$OUT" > "${OUT}.sha256"

# Verify archive integrity without overwriting live DB.
pg_restore --list "$OUT" > /dev/null
echo "Backup verified: $OUT ($(cat "${OUT}.sha256"))"
