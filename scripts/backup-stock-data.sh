#!/usr/bin/env bash
#
# Archive the stock /Data filesystem to an independent local destination.
# System partitions, GPT, LVM metadata and SPI flash require separate backups.
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: scripts/backup-stock-data.sh --host USER@HOST --output ARCHIVE [--run --acknowledge-quiesced]

Without --run, perform read-only checks only. Before --run, stop every writer
to the NAS data volume, unmount all nested mounts under /Data, and keep writers
stopped through comparison. Confirm the destination is independent of the NAS.

The tested 64 KiB-aligned GNU tar must exist locally at
out/backup-tools/tar-arm-static-64k and remotely at /tmp/tar-arm-static-64k.
The installer remains disabled: this archives data only, not the stock system.
EOF
}

HOST=
ARCHIVE=
RUN=0
QUIESCED=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --host) HOST="${2:?--host requires a value}"; shift 2 ;;
    --output) ARCHIVE="${2:?--output requires a value}"; shift 2 ;;
    --run) RUN=1; shift ;;
    --acknowledge-quiesced) QUIESCED=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) printf 'Unknown option: %s\n' "$1" >&2; usage >&2; exit 2 ;;
  esac
done

fail() { printf 'backup-stock-data: %s\n' "$*" >&2; exit 1; }
[[ "$HOST" =~ ^([[:alnum:]_][[:alnum:]_.-]*@)?[[:alnum:]][[:alnum:]_.-]*$ ]] ||
  fail 'provide --host USER@HOST using a hostname or IPv4 address'
[[ -n "$ARCHIVE" ]] || fail 'provide --output ARCHIVE'
if [[ $RUN -eq 1 && $QUIESCED -ne 1 ]]; then
  fail '--run requires --acknowledge-quiesced; stop all data writers first'
fi

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOCAL_TAR="$ROOT/out/backup-tools/tar-arm-static-64k"
TESTED_TAR_SHA256=7b4c4115fbfd3e909e1a76513a2c917eb43b854d8ca4f36b3a4201480230c315
[[ -f "$LOCAL_TAR" ]] || fail "tested GNU tar not found: $LOCAL_TAR"
LOCAL_HASH="$(sha256sum -- "$LOCAL_TAR" | awk '{print $1}')"
[[ "$LOCAL_HASH" == "$TESTED_TAR_SHA256" ]] || fail 'local GNU tar differs from the tested binary'

DIR="$(dirname -- "$ARCHIVE")"
BASE="$(basename -- "$ARCHIVE")"
[[ -d "$DIR" && -w "$DIR" ]] || fail "output directory is not writable: $DIR"
[[ "$BASE" != "." && "$BASE" != ".." ]] || fail 'invalid archive name'
PARTIAL="$ARCHIVE.partial"
CHECKSUM="$ARCHIVE.sha256"
for path in "$ARCHIVE" "$PARTIAL" "$CHECKSUM"; do
  [[ ! -e "$path" && ! -L "$path" ]] || fail "refusing to overwrite: $path"
done

SSH=(ssh -T -- "$HOST")
REMOTE_HASH="$("${SSH[@]}" 'sha256sum /tmp/tar-arm-static-64k' | awk 'NR == 1 {print $1}')"
[[ "$REMOTE_HASH" == "$TESTED_TAR_SHA256" ]] || fail 'NAS GNU tar differs from the tested binary'

check_source() {
  "${SSH[@]}" 'sh -s' <<'REMOTE'
PATH=/usr/sbin:/usr/bin:/sbin:/bin:$PATH
export PATH
[ "$(id -u)" = 0 ] || { echo "NAS SSH user must be root" >&2; exit 1; }
[ -x /tmp/tar-arm-static-64k ] || { echo "GNU tar is not executable" >&2; exit 1; }
[ -b /dev/mapper/vg1-lv1 ] || { echo "stock data LV is unavailable" >&2; exit 1; }
expected=$(readlink -f /dev/mapper/vg1-lv1) || exit 1
mounted=$(awk '$2 == "/Data" { count++; source=$1 } END { if (count == 1) print source; else exit 1 }' /proc/mounts) ||
  { echo "expected exactly one /Data mount" >&2; exit 1; }
actual=$(readlink -f "$mounted") || exit 1
[ "$expected" = "$actual" ] || { echo "/Data is not the expected stock LV" >&2; exit 1; }
awk '
  $5 == "/Data" { roots++; if ($4 != "/") badroot=1 }
  $5 ~ "^/Data/" { print "Nested mount must be unmounted: " $5 > "/dev/stderr"; nested=1 }
  END { if (roots != 1 || badroot || nested) exit 1 }
' /proc/self/mountinfo || { echo "unsafe /Data mount layout" >&2; exit 1; }
REMOTE
}

check_source || fail 'NAS source preflight failed'
USED_KIB="$("${SSH[@]}" "df -Pk /Data | awk 'END {print \$3}'")"
FREE_KIB="$(df -Pk -- "$DIR" | awk 'END {print $4}')"
[[ "$USED_KIB" =~ ^[0-9]+$ && "$FREE_KIB" =~ ^[0-9]+$ ]] ||
  fail 'could not determine source usage and destination free space'
REQUIRED_KIB=$(( USED_KIB + (USED_KIB * 15 + 99) / 100 + 6 * 1024 * 1024 ))
(( FREE_KIB >= REQUIRED_KIB )) ||
  fail "insufficient estimated space: need at least $REQUIRED_KIB KiB free, have $FREE_KIB KiB"

printf 'Source and capacity checks passed. Estimated minimum free space: %s KiB.\n' "$REQUIRED_KIB"
printf 'Ensure the destination is independent of the NAS. This estimate cannot guarantee space.\n'
if [[ $RUN -eq 0 ]]; then
  printf 'Preflight only: no backup created. Read docs/storage-layout.md before --run.\n'
  exit 0
fi

printf 'Archiving to %s; keep all data writers stopped through comparison.\n' "$PARTIAL"
check_source || fail 'NAS source changed before archiving'
set -o noclobber
if ! exec {archive_fd}> "$PARTIAL"; then
  fail "could not exclusively create: $PARTIAL"
fi
set +o noclobber
if ! "${SSH[@]}" '/tmp/tar-arm-static-64k --format=pax --acls --xattrs --xattrs-include="*" --sparse --numeric-owner --one-file-system --atime-preserve=system -C /Data -cf - .' >&"$archive_fd"; then
  exec {archive_fd}>&-
  fail "archive failed; incomplete file retained at $PARTIAL"
fi
exec {archive_fd}>&-

check_source || fail "NAS source changed; archive retained at $PARTIAL"
printf 'Comparing archived file contents against the source; keep writers stopped.\n'
if ! "${SSH[@]}" '/tmp/tar-arm-static-64k --compare --numeric-owner --one-file-system --atime-preserve=system -C /Data -f -' < "$PARTIAL"; then
  fail "content comparison failed; archive retained at $PARTIAL"
fi
check_source || fail "NAS source changed; archive retained at $PARTIAL"

if ! mv -n -- "$PARTIAL" "$ARCHIVE" || [[ -e "$PARTIAL" || -L "$PARTIAL" ]]; then
  fail "could not safely finalize the archive; inspect $PARTIAL and $ARCHIVE"
fi
if ! ( cd "$DIR"; set -o noclobber; sha256sum -- "$BASE" > "$BASE.sha256" ); then
  fail "archive retained at $ARCHIVE, but checksum creation failed"
fi
printf 'Data archive and content comparison completed: %s\n' "$ARCHIVE"
printf 'ACLs and xattrs were not independently compared. Test restoration and separately back up the stock system before installation.\n'
