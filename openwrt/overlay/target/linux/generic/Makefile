# SPDX-License-Identifier: GPL-2.0-only
#
# OpenWrt target profile for the Seagate Central 1-bay NAS
# (Cavium ECONA CNS3420 SoC: dual-core ARM11 MPCore/ARMv6K SMP).
#
# This file is one of four overlay files layered over the upstream
# OpenWrt "generic" target by scripts/build.sh (copied into
# target/linux/generic/ before the build).

include $(TOPDIR)/rules.mk

ARCH:=arm
BOARD:=generic
BOARDNAME:=Seagate Central (Cavium CNS3420)
FEATURES:=squashfs ext4 usb rtc gpio pci
# The existing ARM1176 toolchain target has not been validated on ARM11 MPCore.
CPU_TYPE:=arm1176jz-s
SUBTARGETS:=generic

KERNEL_PATCHVER:=6.12
KERNELNAME:=zImage

define Target/Description
	OpenWrt for the Seagate Central 1-bay NAS on the Cavium ECONA
	CNS3420: dual-core ARM11 MPCore (ARMv6K) SMP, integrated SATA, USB 2.0
	host and Gigabit Ethernet. The stock boot and recovery paths require
	further validation before installation.
endef

include $(INCLUDE_DIR)/target.mk

# Target-wide defaults: storage kernel modules required for USB backup
# and common filesystems. Device-specific packages are listed in
# image/seagate-central.mk.
DEFAULT_PACKAGES += \
	kmod-usb-storage \
	kmod-fs-ext4 \
	kmod-fs-vfat \
	kmod-fs-ntfs3 \
	kmod-fs-exfat

$(eval $(call BuildTarget))