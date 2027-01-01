# SPDX-License-Identifier: GPL-2.0-only
#
# Seagate Central (Cavium CNS3420) device profile.
#
# The captured stock bootcmd loads a uImage file from partition 1; whether
# current_kernel selects a different path remains unverified.
# The kernel is an ATAGS-booting zImage wrapped as a uImage; there is
# no device tree. The stock-style low staging address is 0x02000000.
# The CNS3XXX kernel itself uses low RAM and ATAGS 0x00000100; retain
# CNS3XXX_HIGH_PHYS_OFFSET=n as confirmed by the stock hardware.

define Device/seagate-central
	DEVICE_VENDOR := Seagate
	DEVICE_MODEL := Central

	# Kernel: zImage wrapped as a uImage (no compression, no DTB).
	KERNEL_NAME := zImage
	KERNEL := kernel-bin | uImage none
	KERNEL_LOADADDR := 0x02000000
	KERNEL_ENTRY := 0x02000000
	UIMAGE_NAME := Seagate-Central

	# Root filesystem options (squashfs is the default/primary).
	FILESYSTEMS := squashfs ext4

	# Combined sysupgrade image; scripts/make-images.sh also collects the
	# standalone kernel and rootfs for inspection.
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
		smartmontools smartd hdparm usb-modeswitch wireless-tools curl
endef
TARGET_DEVICES += seagate-central