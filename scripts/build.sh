#!/usr/bin/env bash
#
# scripts/build.sh — Reproducible OpenWrt build for the Seagate Central NAS
# (Cavium ECONA CNS3420 SoC, dual-core ARM11 MPCore/ARMv6K SMP).
#
# Layers the device overlay (target profile, kernel patches, kernel-config
# fragment, base files) onto a pinned OpenWrt clone, seeds .config, and
# builds. Idempotent: re-running re-syncs the overlay and rebuilds.
#
set -euo pipefail

OPENWRT_REF="v25.12.6"
JOBS="$(nproc 2>/dev/null || echo 4)"
DO_BUILD=1
CLEAN=0
KEEP_CONFIG=0

usage() {
  cat <<'EOF'
scripts/build.sh — Reproducible OpenWrt build for the Seagate Central NAS.

Usage: scripts/build.sh [options]

Options:
  --openwrt-ref REF   OpenWrt git ref to clone (default: v25.12.6).
                      Only affects a fresh clone.
  -j, --jobs N        Parallel build jobs (default: nproc).
  --no-build          Set up the tree only; skip the full build.
  --clean             Remove build artifacts and .config before building.
  --keep-config       Preserve an existing .config (don't re-seed).
  -h, --help          Show this help and exit.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --openwrt-ref) OPENWRT_REF="${2:?--openwrt-ref needs a value}"; shift 2 ;;
    -j|--jobs)     JOBS="${2:?--jobs needs a value}"; shift 2 ;;
    --no-build)    DO_BUILD=0; shift ;;
    --clean)       CLEAN=1; shift ;;
    --keep-config) KEEP_CONFIG=1; shift ;;
    -h|--help)     usage; exit 0 ;;
    *) echo "build.sh: unknown option '$1'" >&2; usage >&2; exit 1 ;;
  esac
done

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OPENWRT_DIR="$REPO_ROOT/build/openwrt"

log() { printf '==> %s\n' "$*"; }

# --- Preflight ----------------------------------------------------------------
command -v git  >/dev/null 2>&1 || { echo "build.sh: 'git' is required" >&2; exit 1; }
command -v make >/dev/null 2>&1 || { echo "build.sh: 'make' is required" >&2; exit 1; }

required=(
  "openwrt/config/kernel-cns3xxx.cfg"
  "openwrt/config/packages.txt"
  "openwrt/patches/kernel/100-mach-cns3xxx.patch"
  "openwrt/patches/kernel/110-arm-core-cns3xxx.patch"
  "openwrt/patches/kernel/120-cns3xxx-drivers.patch"
  "openwrt/patches/kernel/130-arm-mpcore-cpu-arch.patch"
  "openwrt/patches/kernel/150-irq-gic-cns3xxx-legacy.patch"
  "openwrt/patches/kernel/181-timer-trigger-level.patch"
  "openwrt/overlay/target/linux/generic/Makefile"
  "openwrt/overlay/target/linux/generic/generic/target.mk"
  "openwrt/overlay/target/linux/generic/image/Makefile"
  "openwrt/overlay/target/linux/generic/image/seagate-central.mk"
  "openwrt/files/etc/uci-defaults/10-seagate-central"
  "openwrt/files/etc/uci-defaults/09-seagate-fstab-state"
  "openwrt/files/etc/uci-defaults/13-seagate-smartd"
  "openwrt/files/lib/functions/seagate.sh"
  "openwrt/files/lib/functions/seagate-swap.sh"
  "openwrt/files/etc/board.d/01-seagate-network"
  "openwrt/files/etc/uci-defaults/11-seagate-dhcp"
  "openwrt/files/usr/bin/seagate-smart-sampler"
  "openwrt/files/etc/init.d/seagate-smart"
  "openwrt/files/etc/rc.d/S90seagate-smart"
  "openwrt/files/usr/share/luci/menu.d/seagate.json"
  "openwrt/files/usr/share/rpcd/acl.d/seagate.json"
  "openwrt/files/www/luci-static/resources/view/status/include/26_smart.js"
  "openwrt/files/www/luci-static/resources/view/status/smart.js"
  "openwrt/patches/host/100-inode-bitmap-padding.patch"
)
for f in "${required[@]}"; do
  [[ -e "$REPO_ROOT/$f" ]] || { echo "build.sh: missing required file: $f" >&2; exit 1; }
done

# --- 1. OpenWrt clone ----------------------------------------------------------
if [[ ! -d "$OPENWRT_DIR/.git" ]]; then
  log "Cloning OpenWrt $OPENWRT_REF into build/openwrt ..."
  mkdir -p "$(dirname "$OPENWRT_DIR")"
  git clone --depth 1 --branch "$OPENWRT_REF" \
    https://git.openwrt.org/openwrt/openwrt.git "$OPENWRT_DIR"
else
  log "OpenWrt clone present: $(git -C "$OPENWRT_DIR" describe --tags 2>/dev/null || echo '(unknown ref)')"
fi

# --- 2. Optional clean ---------------------------------------------------------
if [[ $CLEAN -eq 1 ]]; then
  log "Cleaning build artifacts (build_dir, staging_dir, bin, tmp, .config) ..."
  rm -rf "$OPENWRT_DIR"/build_dir "$OPENWRT_DIR"/staging_dir \
         "$OPENWRT_DIR"/bin "$OPENWRT_DIR"/tmp "$OPENWRT_DIR"/.config
fi

# --- 3. Feeds ------------------------------------------------------------------
# feeds.conf drives `feeds update`; fall back to the shipped default on a fresh clone.
[[ -f "$OPENWRT_DIR/feeds.conf" ]] || cp "$OPENWRT_DIR/feeds.conf.default" "$OPENWRT_DIR/feeds.conf"
if [[ ! -d "$OPENWRT_DIR/feeds/luci" ]]; then
  log "Updating + installing feeds (first run; requires network) ..."
  ( cd "$OPENWRT_DIR" && ./scripts/feeds update -a && ./scripts/feeds install -a )
else
  log "Feeds present; re-syncing symlinks ..."
  ( cd "$OPENWRT_DIR" && ./scripts/feeds install -a )
fi

# --- 3b. Exclude optional feed packages ----------------------------------------
# weechat ships as multiple VARIANTs behind a virtual PROVIDES name; LuCI's
# expansion of "+weechat" for luci-app-weechat emits a kconfig expression that
# references the package itself (recursive dependency). Neither weechat nor its
# LuCI app is needed for a headless NAS, so drop the installed feed symlinks
# after install. Re-applied on every run, so it survives feed re-syncs.
log "Excluding optional feed packages (weechat, luci-app-weechat) ..."
rm -rf "$OPENWRT_DIR/package/feeds/packages/weechat" \
       "$OPENWRT_DIR/package/feeds/luci/luci-app-weechat"

# --- 4. Kernel config fragment -------------------------------------------------
log "Installing ext4 image-tool patch ..."
host_patch_dir="$OPENWRT_DIR/tools/make-ext4fs/patches"
mkdir -p "$host_patch_dir"
host_patch="$host_patch_dir/100-inode-bitmap-padding.patch"
if ! cmp -s "$REPO_ROOT/openwrt/patches/host/100-inode-bitmap-padding.patch" "$host_patch"; then
  cp "$REPO_ROOT/openwrt/patches/host/100-inode-bitmap-padding.patch" "$host_patch"
  ( cd "$OPENWRT_DIR" && make tools/make-ext4fs/clean )
fi

# env/kernel-config is appended to LINUX_KCONFIG_LIST (include/target.mk) and
# merged last, so these symbols override the generic target defaults.
log "Installing kernel config fragment -> env/kernel-config ..."
mkdir -p "$OPENWRT_DIR/env"
cp "$REPO_ROOT/openwrt/config/kernel-cns3xxx.cfg" "$OPENWRT_DIR/env/kernel-config"

# --- 5. Target overlay ---------------------------------------------------------
# Adds the top-level target Makefile, the "generic" subtarget, and the image
# device profile on top of the upstream generic target.
log "Layering target overlay -> target/linux/generic/ ..."
cp -a "$REPO_ROOT/openwrt/overlay/target/linux/generic/." "$OPENWRT_DIR/target/linux/generic/"

# --- 6. Kernel patches ---------------------------------------------------------
# Board patches land in pending-6.12/ (applied after backport/hack/generic
# patches by include/quilt.mk Kernel/Patch/Default). 940/950/960/970 sort after
# the existing generic pending patches (which end at 920-).
log "Installing kernel patches -> target/linux/generic/pending-6.12/ ..."
patch_dest="$OPENWRT_DIR/target/linux/generic/pending-6.12"
mkdir -p "$patch_dest"
# Drop board patches from an earlier run (numbering/names can change; upstream
# pending patches end at 920-, so everything 940-999 belongs to this repo).
for n in 940 950 960 970 980 990 995 996 997 998 999; do
  rm -f "$patch_dest/$n"-*.patch
done
cp "$REPO_ROOT/openwrt/patches/kernel/100-mach-cns3xxx.patch"     "$patch_dest/940-mach-cns3xxx.patch"
cp "$REPO_ROOT/openwrt/patches/kernel/110-arm-core-cns3xxx.patch" "$patch_dest/950-arm-core-cns3xxx.patch"
cp "$REPO_ROOT/openwrt/patches/kernel/120-cns3xxx-drivers.patch"  "$patch_dest/960-cns3xxx-drivers.patch"
cp "$REPO_ROOT/openwrt/patches/kernel/130-arm-mpcore-cpu-arch.patch" "$patch_dest/970-arm-mpcore-cpu-arch.patch"
cp "$REPO_ROOT/openwrt/patches/kernel/150-irq-gic-cns3xxx-legacy.patch" "$patch_dest/990-irq-gic-cns3xxx-legacy.patch"
cp "$REPO_ROOT/openwrt/patches/kernel/181-timer-trigger-level.patch" "$patch_dest/998-timer-trigger-level.patch"

# --- 7. Base files (rootfs) ----------------------------------------------------
# The base-files package copies $(GENERIC_PLATFORM_DIR)/base-files/* into the
# rootfs (package/base-files/Makefile Package/base-files/install).
log "Merging base files -> target/linux/generic/base-files/ ..."
mkdir -p "$OPENWRT_DIR/target/linux/generic/base-files"
# Remove the former base-files override: dnsmasq owns this configuration.
rm -f "$OPENWRT_DIR/target/linux/generic/base-files/etc/config/dhcp"
cp -a "$REPO_ROOT/openwrt/files/." "$OPENWRT_DIR/target/linux/generic/base-files/"

# --- 8. Seed .config -----------------------------------------------------------
if [[ $KEEP_CONFIG -eq 0 || ! -f "$OPENWRT_DIR/.config" ]]; then
  log "Seeding .config (target + packages) ..."
  {
    echo "CONFIG_HAVE_DOT_CONFIG=y"
    echo "CONFIG_TARGET_generic=y"
    echo "CONFIG_TARGET_generic_generic=y"
    echo "# CONFIG_KERNEL_DEBUG_LL is not set"
    echo "# CONFIG_KERNEL_EARLY_PRINTK is not set"
    while IFS= read -r line || [[ -n "$line" ]]; do
      line="${line%%#*}"                          # strip comments
      line="${line#"${line%%[![:space:]]*}"}"      # trim leading ws
      line="${line%"${line##*[![:space:]]}"}"      # trim trailing ws
      [[ -n "$line" ]] && echo "CONFIG_PACKAGE_${line}=y"
    done < "$REPO_ROOT/openwrt/config/packages.txt"
  } > "$OPENWRT_DIR/.config"
else
  log "Preserving existing .config (--keep-config)"
fi

# --- 9. defconfig + build ------------------------------------------------------
log "Running make defconfig ..."
( cd "$OPENWRT_DIR" && make defconfig )

# --keep-config preserves a tuned .config, but packages added to packages.txt
# must still end up in the image.  Re-enable any listed package that the kept
# config explicitly disabled (e.g. "# CONFIG_PACKAGE_smartd is not set" while
# the image profile still lists it in DEFAULT_PACKAGES), then re-run defconfig.
re_enabled=()
while IFS= read -r line || [[ -n "$line" ]]; do
  line="${line%%#*}"
  line="${line#"${line%%[![:space:]]*}"}"
  line="${line%"${line##*[![:space:]]}"}"
  [[ -n "$line" ]] || continue
  if grep -q "^CONFIG_PACKAGE_${line}=y$" "$OPENWRT_DIR/.config"; then
    continue
  elif grep -q "^# CONFIG_PACKAGE_${line} is not set$" "$OPENWRT_DIR/.config"; then
    # Explicitly disabled but listed in packages.txt (e.g. a kept .config that
    # disabled smartd while the image profile still lists it as a default).
    re_enabled+=("$line")
    sed -i "s|^# CONFIG_PACKAGE_${line} is not set\$|CONFIG_PACKAGE_${line}=y|" "$OPENWRT_DIR/.config"
  elif grep -q "^CONFIG_PACKAGE_${line}=" "$OPENWRT_DIR/.config"; then
    re_enabled+=("$line")
    sed -i "s|^CONFIG_PACKAGE_${line}=.*|CONFIG_PACKAGE_${line}=y|" "$OPENWRT_DIR/.config"
  elif grep -q "^CONFIG_DEFAULT_${line}=y$" "$OPENWRT_DIR/.config"; then
    # Installed through the image profile DEFAULT_PACKAGES; defconfig keeps
    # the selection as CONFIG_DEFAULT_<name> only.
    continue
  else
    re_enabled+=("$line")
    echo "CONFIG_PACKAGE_${line}=y" >> "$OPENWRT_DIR/.config"
  fi
done < "$REPO_ROOT/openwrt/config/packages.txt"
if (( ${#re_enabled[@]} > 0 )); then
  log "Re-enabled packages listed in packages.txt: ${re_enabled[*]}"
  ( cd "$OPENWRT_DIR" && make defconfig )
fi
for line in "${re_enabled[@]}"; do
  grep -q "^CONFIG_PACKAGE_${line}=y$" "$OPENWRT_DIR/.config" || \
    grep -q "^CONFIG_DEFAULT_${line}=y$" "$OPENWRT_DIR/.config" || \
    { echo "build.sh: package from packages.txt not selected in .config: $line" >&2; exit 1; }
done

if [[ $DO_BUILD -eq 1 ]]; then
  log "Building OpenWrt with $JOBS jobs (this takes a while) ..."
  ( cd "$OPENWRT_DIR" && make -j"$JOBS" )
  log "Build finished. Image output directory:"
  ls -1 "$OPENWRT_DIR"/bin/targets/generic/generic/ 2>/dev/null || \
    echo "  (no images yet — check the build log above)"
else
  log "Setup complete (--no-build). Tree is ready; run 'make' in build/openwrt to build."
fi