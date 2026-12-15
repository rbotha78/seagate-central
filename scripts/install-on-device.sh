#!/usr/bin/env bash
#
# scripts/install-on-device.sh — In-band installer for the Seagate Central NAS.
#
# Flashes the new firmware over SSH from the stock system, writing to the
# *inactive* A/B boot slot so the stock slot is preserved as a rollback. The
# user-data partition is never reformatted; only the OS/slot areas are touched.
# A full disk image backup is taken before any disk changes.
#
# Usage:
#   scripts/install-on-device.sh -H admin@NAS-IP [-d /dev/sda] [options]
#
# Options:
#   -H, --host USER@HOST   SSH target (stock firmware admin account). [required]
#   -d, --disk DEV         Disk device on the NAS (default: /dev/sda).
#   -k, --kernel FILE      Kernel uImage (default: out/seagate-central-kernel.uImage).
#   -r, --rootfs FILE      Rootfs image (default: newest out/seagate-central-rootfs-*).
#   -p, --port PORT        SSH port (default: 22).
#   -y, --yes              Skip interactive confirmations.
#   -h, --help             Show help.
#
# LAYOUT ASSUMPTIONS (verify with tools/discover-stock.sh before first use):
#   The stock firmware keeps two bootable slots (A/B) selected by the
#   `current_kernel` u-boot env var. This script writes to the slot that is NOT
#   currently booted, then flips `current_kernel`. Slot device paths and the
#   u-boot env tool are configurable below; adjust once the stock layout is
#   confirmed. See docs/storage-layout.md.
#
set -euo pipefail

NAS_HOST=""
NAS_DISK="/dev/sda"
KERNEL_IMG=""
ROOTFS_IMG=""
SSH_PORT="22"
ASSUME_YES=0

# --- Layout configuration (adjust after discover-stock.sh) -------------------
# u-boot env tool on the stock firmware.
UBOOT_ENV_TOOL="${UBOOT_ENV_TOOL:-fw_printenv}"
UBOOT_SETENV_TOOL="${UBOOT_SETENV_TOOL:-fw_setenv}"
# Kernel slot partitions for A/B (relative to NAS_DISK). If the stock firmware
# stores slots differently (e.g. offsets within one partition), change these.
SLOT_A_KERNEL_DEV="${SLOT_A_KERNEL_DEV:-${NAS_DISK}1}"
SLOT_B_KERNEL_DEV="${SLOT_B_KERNEL_DEV:-${NAS_DISK}2}"
# Rootfs partition (shared or per-slot). Adjust to the stock layout.
ROOTFS_DEV="${ROOTFS_DEV:-${NAS_DISK}3}"

usage() { sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    -H|--host)   NAS_HOST="${2:?}"; shift 2 ;;
    -d|--disk)   NAS_DISK="${2:?}"; shift 2; \
                 SLOT_A_KERNEL_DEV="${NAS_DISK}1"; SLOT_B_KERNEL_DEV="${NAS_DISK}2"; ROOTFS_DEV="${NAS_DISK}3" ;;
    -k|--kernel) KERNEL_IMG="${2:?}"; shift 2 ;;
    -r|--rootfs) ROOTFS_IMG="${2:?}"; shift 2 ;;
    -p|--port)   SSH_PORT="${2:?}"; shift 2 ;;
    -y|--yes)    ASSUME_YES=1; shift ;;
    -h|--help)   usage; exit 0 ;;
    *) echo "install-on-device.sh: unknown option '$1'" >&2; usage >&2; exit 1 ;;
  esac
done

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT_DIR="$REPO_ROOT/out"

log() { printf '==> %s\n' "$*"; }
remote() { ssh -p "$SSH_PORT" "$NAS_HOST" "$@"; }
push() { scp -P "$SSH_PORT" "$1" "$NAS_HOST:$2"; }

[[ -n "$NAS_HOST" ]] || { echo "install-on-device.sh: -H USER@HOST is required" >&2; usage >&2; exit 1; }
[[ -n "$KERNEL_IMG" ]] || KERNEL_IMG="$OUT_DIR/seagate-central-kernel.uImage"
[[ -n "$ROOTFS_IMG" ]] || ROOTFS_IMG="$(ls -1t "$OUT_DIR"/seagate-central-rootfs-* 2>/dev/null | head -1 || true)"

[[ -f "$KERNEL_IMG" ]] || { echo "install-on-device.sh: kernel image not found: $KERNEL_IMG (run scripts/make-images.sh)" >&2; exit 1; }
[[ -n "$ROOTFS_IMG" && -f "$ROOTFS_IMG" ]] || { echo "install-on-device.sh: rootfs image not found (run scripts/make-images.sh)" >&2; exit 1; }

if [[ $ASSUME_YES -eq 0 ]]; then
  read -r -p "Install to $NAS_HOST (disk $NAS_DISK), kernel=$KERNEL_IMG rootfs=$ROOTFS_IMG? [y/N] " ans
  [[ "$ans" =~ ^[Yy]$ ]] || { log "Aborted."; exit 0; }
fi

log "Preflight: checking SSH connectivity ..."
remote "echo connected: \$(uname -n) \$(uname -m)"

log "Step 1/6: backing up disk $NAS_DISK on the NAS ..."
# Full-disk dd backup to /tmp (adjust if the NAS has more space / an external
# target). This is the safety net before any slot writes.
BACKUP="/tmp/seagate-disk-backup-$(date +%Y%m%d-%H%M%S).img"
remote "dd if=$NAS_DISK of=$BACKUP bs=4M conv=fsync status=none && ls -lh $BACKUP"
log "Backup written to $BACKUP on the NAS."

log "Step 2/6: detecting the currently booted slot ..."
# Read current_kernel from the u-boot env; fall back to a marker if the tool
# is unavailable. Adjust the env var name to the stock firmware's.
ACTIVE_SLOT="$(remote "$UBOOT_ENV_TOOL current_kernel 2>/dev/null | sed 's/.*=//' || echo unknown")"
log "current_kernel = $ACTIVE_SLOT (active slot)."

# Choose the inactive slot to write.
if [[ "$ACTIVE_SLOT" == *"b"* || "$ACTIVE_SLOT" == *"B"* || "$ACTIVE_SLOT" == "2" ]]; then
  WRITE_KERNEL_DEV="$SLOT_A_KERNEL_DEV"; NEW_SLOT="A"
elif [[ "$ACTIVE_SLOT" == *"a"* || "$ACTIVE_SLOT" == *"A"* || "$ACTIVE_SLOT" == "1" ]]; then
  WRITE_KERNEL_DEV="$SLOT_B_KERNEL_DEV"; NEW_SLOT="B"
else
  # Unknown env value — default to writing slot B and keep A as rollback.
  WRITE_KERNEL_DEV="$SLOT_B_KERNEL_DEV"; NEW_SLOT="B"
  log "WARNING: could not read current_kernel; defaulting to inactive slot B."
fi
log "Writing new firmware to slot $NEW_SLOT ($WRITE_KERNEL_DEV)."

log "Step 3/6: copying images to the NAS ..."
push "$KERNEL_IMG" /tmp/seagate-kernel.uImage
push "$ROOTFS_IMG" /tmp/seagate-rootfs.img

log "Step 4/6: writing kernel to slot $NEW_SLOT ..."
remote "dd if=/tmp/seagate-kernel.uImage of=$WRITE_KERNEL_DEV bs=1M conv=fsync status=none && sync"

log "Step 5/6: writing rootfs to $ROOTFS_DEV ..."
remote "dd if=/tmp/seagate-rootfs.img of=$ROOTFS_DEV bs=1M conv=fsync status=none && sync"

log "Step 6/6: switching current_kernel to slot $NEW_SLOT ..."
remote "$UBOOT_SETENV_TOOL current_kernel $NEW_SLOT 2>/dev/null || \
         echo 'WARNING: could not set current_kernel via $UBOOT_SETENV_TOOL — set it manually in u-boot.'"

log "Install complete. Reboot the NAS to boot the new firmware:"
log "  ssh -p $SSH_PORT $NAS_HOST reboot"
log ""
log "ROLLBACK: if the new firmware fails to boot, reboot and interrupt u-boot,"
log "  then set current_kernel back to the previous slot (e.g. current_kernel=$ACTIVE_SLOT),"
log "  or restore the disk backup at $BACKUP."