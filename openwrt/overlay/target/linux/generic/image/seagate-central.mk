# SPDX-License-Identifier: GPL-2.0-only
#
# Seagate Central (Cavium CNS3420) device profile.
#
# Boot model (stock, preserved): u-boot loads a uImage from the active
# A/B firmware slot, selected by the "current_kernel" u-boot env var.
# The kernel is an ATAGS-booting zImage wrapped as a uImage; there is
# no device tree. Load/entry address 0x20008000 matches
# arch/arm/mach-cns3xxx/Makefile.boot with CNS3XXX_HIGH_PHYS_OFFSET=y
# (RAM base 0x20000000 + 0x8000). Validate against the stock device
# with tools/discover-stock.sh before flashing.

define Device/seagate-central
	DEVICE_VENDOR := Seagate
	DEVICE_MODEL := Central

	# Kernel: zImage wrapped as a uImage (no compression, no DTB).
	KERNEL_NAME := zImage
	KERNEL := kernel-bin | uImage none
	KERNEL_LOADADDR := 0x20008000
	KERNEL_ENTRY := 0x20008000
	UIMAGE_NAME := Seagate-Central

	# Root filesystem options (squashfs is the default/primary).
	FILESYSTEMS := squashfs ext4

	# Single combined sysupgrade image; scripts/make-images.sh assembles
	# the A/B-slot disk images from the kernel + rootfs artifacts.
	IMAGES := sysupgrade
	IMAGE/sysupgrade := append-kernel | append-rootfs | pad-rootfs | append-metadata

	DEVICE_PACKAGES := \
		luci luci-ssl luci-app-firewall luci-mod-status \
		dropbear \
		samba4-server \
		avahi-daemon avahi-autoipd avahi-utils \
		usbutils rsync block-mount lvm2 \
		kmod-usb-storage kmod-usb-storage-uas \
		kmod-fs-ext4 kmod-fs-vfat kmod-fs-ntfs3 kmod-fs-exfat \
		smartmontools hdparm usb-modeswitch wireless-tools curl
endef
TARGET_DEVICES += seagate-central