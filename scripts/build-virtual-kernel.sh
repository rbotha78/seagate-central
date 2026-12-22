#!/usr/bin/env bash
# Build a separate RealView ARM11 test kernel; never replace the NAS kernel.
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "Usage: scripts/build-virtual-kernel.sh WORKSPACE" >&2
  exit 1
fi

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORKSPACE="$(realpath -m "$1")"
BUILD="$REPO_ROOT/build/openwrt"
SOURCE="$BUILD/build_dir/target-arm_mpcore_musl_eabi/linux-generic_generic/linux-6.12.112"
KERNEL="$WORKSPACE/kernel"
TOOLCHAIN="$BUILD/staging_dir/toolchain-arm_mpcore_gcc-14.3.0_musl_eabi/bin/arm-openwrt-linux-muslgnueabi-"
export STAGING_DIR="$BUILD/staging_dir/target-arm_mpcore_musl_eabi"

case "$WORKSPACE/" in
  "$BUILD/"*) echo "Workspace must be outside the OpenWrt build tree." >&2; exit 1 ;;
esac
[[ -f "$SOURCE/.config" && -x "${TOOLCHAIN}gcc" ]] || {
  echo "Build the current NAS firmware first." >&2
  exit 1
}
mkdir -p "$WORKSPACE"
if [[ ! -d "$KERNEL" ]]; then
  cp -a --reflink=auto "$SOURCE" "$KERNEL"
  touch "$KERNEL/.virtual-test-copy"
  make -C "$KERNEL" ARCH=arm CROSS_COMPILE="$TOOLCHAIN" mrproper
elif [[ ! -f "$KERNEL/.virtual-test-copy" ]]; then
  echo "Refusing to modify an unrecognized kernel directory: $KERNEL" >&2
  exit 1
fi

cp "$SOURCE/.config" "$KERNEL/.config"
# The test kernel provides the NAS module features built-in; NAS .ko files
# cannot be loaded into a kernel configured for a different board.
sed -i 's/=m$/=y/' "$KERNEL/.config"
"$KERNEL/scripts/config" --file "$KERNEL/.config" \
  --disable ARCH_CNS3XXX --disable MACH_SEAGATE_CENTRAL \
  --disable CNS3XXX_HIGH_PHYS_OFFSET --disable CNS3XXX_FAKE_SGNOTIFY_NODE \
  --enable ARCH_REALVIEW --enable MACH_REALVIEW_EB \
  --enable CPU_LITTLE_ENDIAN --disable CPU_BIG_ENDIAN \
  --disable SMP \
  --enable SERIAL_AMBA_PL011 --enable SERIAL_AMBA_PL011_CONSOLE \
  --enable SMC91X --enable MMC --enable MMC_BLOCK --enable MMC_ARMMMCI \
  --enable REGULATOR --enable REGULATOR_FIXED_VOLTAGE \
  --enable DEVTMPFS --enable DEVTMPFS_MOUNT \
  --disable DEBUG_INFO --disable DEBUG_INFO_DWARF_TOOLCHAIN_DEFAULT \
  --enable DEBUG_INFO_NONE \
  --set-str LOCALVERSION "-virtual" --disable LOCALVERSION_AUTO

make -C "$KERNEL" ARCH=arm CROSS_COMPILE="$TOOLCHAIN" olddefconfig
for setting in ARCH_REALVIEW MACH_REALVIEW_EB CPU_V6K CPU_LITTLE_ENDIAN \
               EXT4_FS BLK_DEV_DM MMC_ARMMMCI SMC91X SERIAL_AMBA_PL011_CONSOLE; do
  grep -qx "CONFIG_${setting}=y" "$KERNEL/.config" || {
    echo "Test kernel is missing required configuration: $setting" >&2
    exit 1
  }
done
cp "$REPO_ROOT/openwrt/config/realview-virtual.dts" \
  "$KERNEL/arch/arm/boot/dts/arm/seagate-virtual.dts"
make -C "$KERNEL" ARCH=arm CROSS_COMPILE="$TOOLCHAIN" -j4 \
  zImage arm/seagate-virtual.dtb
printf '\nVirtual test kernel: %s\nDevice tree: %s\n' \
  "$KERNEL/arch/arm/boot/zImage" \
  "$KERNEL/arch/arm/boot/dts/arm/seagate-virtual.dtb"
