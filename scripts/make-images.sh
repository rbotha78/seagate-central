#!/usr/bin/env bash
#
# scripts/make-images.sh — Collect and prepare Seagate Central firmware images
# from the OpenWrt build output for in-band installation.
#
# Boot model (stock Seagate Central, CNS3420):
#   The captured bootcmd loads a uImage file from partition 1. The behavior of
#   `current_kernel` and recovery remains unverified. The observed command line
#   uses mem=256M and ATAGS (not device tree); the intended kernel load/entry
#   address is 0x02000000, matching the stock low-RAM staging convention.
#
# This script gathers the built artifacts into out/ with SHA256 checksums:
#   - kernel uImage      (zImage wrapped for u-boot)
#   - rootfs image       (squashfs and/or ext4)
#   - combined sysupgrade image (OpenWrt sysupgrade format, for reference)
#
# IMPORTANT: The exact stock partition layout MUST be verified on the device
# with tools/discover-stock.sh before flashing. See docs/storage-layout.md.
#
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD_DIR="$REPO_ROOT/build/openwrt"
TARGET_DIR="$BUILD_DIR/bin/targets/generic/generic"
OUT_DIR="$REPO_ROOT/out"

log() { printf '==> %s\n' "$*"; }

if [[ ! -d "$TARGET_DIR" ]]; then
  echo "make-images.sh: no build output at $TARGET_DIR — run scripts/build.sh first." >&2
  exit 1
fi

mkdir -p "$OUT_DIR"

shopt -s nullglob

# Select the current target, not an older toolchain's retained build output.
ARCH_PACKAGES="$(sed -n 's/^CONFIG_TARGET_ARCH_PACKAGES="\(.*\)"$/\1/p' "$BUILD_DIR/.config")"
if [[ "$ARCH_PACKAGES" != "arm_mpcore" ]]; then
  echo "make-images.sh: expected the ARM11 MPCore target; rebuild first." >&2
  exit 1
fi
mapfile -t zimages < <(find "$BUILD_DIR/build_dir" -maxdepth 3 -name zImage \
  -path "$BUILD_DIR/build_dir/target-${ARCH_PACKAGES}_*/linux-generic_generic/zImage")
if [[ ${#zimages[@]} -ne 1 ]]; then
  echo "make-images.sh: expected exactly one current target zImage." >&2
  exit 1
fi
KDIR="$(dirname "${zimages[0]}")"
log "kernel build dir: $KDIR"

# u-boot image parameters (match openwrt/overlay/target/linux/generic/image/seagate-central.mk).
UIMAGE_ARCH="arm"
UIMAGE_LOADADDR="0x02000000"
UIMAGE_ENTRY="0x02000000"
UIMAGE_NAME="Seagate-Central"

# mkimage (u-boot tool) from the OpenWrt host staging dir.
MKIMAGE="$BUILD_DIR/staging_dir/host/bin/mkimage"
[[ -x "$MKIMAGE" ]] || MKIMAGE="$(command -v mkimage || true)"

# --- Kernel uImage -----------------------------------------------------------
# The profile builds the kernel as `kernel-bin | uImage none` but only keeps the
# combined sysupgrade image in bin/. Wrap the built zImage into a u-boot uImage
# here so out/ has the standalone kernel that u-boot boots from a slot.
zimg="$KDIR/zImage"
[[ -f "$zimg" ]] || { echo "make-images.sh: zImage not found at $zimg." >&2; exit 1; }
[[ -n "$MKIMAGE" ]] || { echo "make-images.sh: mkimage not found (install u-boot tools)." >&2; exit 1; }
"$MKIMAGE" -A "$UIMAGE_ARCH" -O linux -T kernel -C none \
  -a "$UIMAGE_LOADADDR" -e "$UIMAGE_ENTRY" \
  -n "$UIMAGE_NAME" -d "$zimg" "$OUT_DIR/seagate-central-kernel.uImage"
log "kernel uImage: zImage -> out/seagate-central-kernel.uImage (mkimage -A $UIMAGE_ARCH -C none -a/-e $UIMAGE_LOADADDR)"

# --- Rootfs images -----------------------------------------------------------
# FILESYSTEMS:=squashfs ext4 — the build writes per-filesystem rootfs images
# (root.squashfs, root.ext4) into the kernel build dir; collect them.
rootfs_count=0
for fs in squashfs ext4; do
  src="$KDIR/root.$fs"
  [[ -f "$src" ]] || continue
  if [[ "$fs" == ext4 ]]; then
    e2fsck -fn "$src"
  fi
  cp -a "$src" "$OUT_DIR/seagate-central-rootfs-$fs.img"
  log "rootfs ($fs): root.$fs -> out/seagate-central-rootfs-$fs.img"
  rootfs_count=$((rootfs_count+1))
done
if [[ $rootfs_count -eq 0 ]]; then
  log "WARNING: no rootfs images (root.squashfs/root.ext4) found in $KDIR."
fi

# --- Combined sysupgrade images (reference) ----------------------------------
# The profile emits <prefix>-<fs>-sysupgrade (squashfs) and
# <prefix>-<fs>-sysupgrade.gz (ext4). Collect all sysupgrade variants.
sysc_count=0
for cand in "$TARGET_DIR"/*sysupgrade*; do
  [[ -f "$cand" ]] || continue
  base="$(basename "$cand")"
  fs="unknown"
  for f in squashfs ext4; do
    [[ "$base" == *"$f"* ]] && fs="$f" && break
  done
  case "$base" in
    *.gz) suffix=".img.gz" ;;
    *)    suffix=".img" ;;
  esac
  cp -a "$cand" "$OUT_DIR/seagate-central-$fs-sysupgrade$suffix"
  log "sysupgrade: $base -> out/seagate-central-$fs-sysupgrade$suffix"
  sysc_count=$((sysc_count+1))
done
if [[ $sysc_count -eq 0 ]]; then
  log "WARNING: no sysupgrade images found in $TARGET_DIR."
fi

# --- Checksums ---------------------------------------------------------------
log "Computing SHA256 checksums ..."
( cd "$OUT_DIR" && sha256sum seagate-central-* > SHA256SUMS )
log "Wrote $OUT_DIR/SHA256SUMS"

log "Artifacts in $OUT_DIR:"
ls -1 "$OUT_DIR"