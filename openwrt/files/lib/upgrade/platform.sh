#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Seagate Central (CNS3420) sysupgrade — stock A/B slot scheme.
#
#   slot 1: /dev/sda1 (ext2, label kernel1,  uImage file)  + /dev/sda3 (ext4, Root_File_System_1)
#   slot 2: /dev/sda2 (ext2, label kernel2,  uImage file)  + /dev/sda4 (ext4, Root_File_System_2)
#
# U-Boot (SPI, never written here) selects the slot from the env variable
# current_kernel ("kernel1"/"kernel2"), builds bootcmd/bootargs itself
# (root=/dev/sda3|sda4 rootwait) and falls back to the other slot when
# num_boot_tries > 3.  /etc/init.d/seagate-bootslot commits the slot that
# actually booted and clears num_boot_tries (stock: ba-bootup-success).
#
# The sysupgrade image is the ext4 variant (gzip: uImage + ext4 rootfs image
# + fwtool metadata), written to the inactive slot.  The configuration
# archive is placed in the new rootfs as /sysupgrade.tgz, restored by
# /etc/init.d/done on first boot (same path as the USB installer).

RAMFS_COPY_BIN="mkfs.ext2 resize2fs tail head"
RAMFS_COPY_DATA="/etc/fw_env.config"

slot_from_cmdline() {
	case "$(sed -n 's/.*root=\([^ ]*\).*/\1/p' /proc/cmdline)" in
		/dev/sda4) echo 2 ;;
		*) echo 1 ;;
	esac
}

# target slot for an upgrade from the given active slot:
# prints "<kernel_dev> <rootfs_dev> <kernel_label> <rootfs_label>"
slot_target() {
	if [ "$1" = "1" ]; then
		echo "/dev/sda2 /dev/sda4 kernel2 Root_File_System_2"
	else
		echo "/dev/sda1 /dev/sda3 kernel1 Root_File_System_1"
	fi
}

uimage_data_size() { # <image> -> prints ih_size (decimal)
	local hex
	hex=$(get_image "$1" | dd bs=1 skip=12 count=4 2>/dev/null | \
		hexdump -v -n 4 -e '1/1 "%02x"')
	case "$hex" in
		????????) echo $((0x$hex)) ;;
		*) echo 0 ;;
	esac
}

platform_check_image() {
	local image="$1"
	local ih ksize fsoff fsig

	[ "$#" -gt 1 ] && return 1

	case "$(get_magic_word "$image" cat)" in
		1f8b) ;;
		*)
			v "Not a gzip-compressed ext4 sysupgrade image (use seagate-central-ext4-sysupgrade.img.gz)"
			return 1
			;;
	esac

	[ "$(get_image "$image" | dd bs=1 count=4 2>/dev/null | \
		hexdump -v -n 4 -e '1/1 "%02x"')" = "27051956" ] || {
		v "Invalid image: no ARM uImage header"
		return 1
	}

	ih="$(uimage_data_size "$image")"
	[ "$ih" -gt 0 ] || { v "Invalid image: bad uImage header"; return 1; }

	# the ext4 rootfs follows the uImage directly; its superblock magic
	# (0x53 0xef) sits at fs offset 1024+56
	ksize=$((64 + ih))
	fsoff=$((ksize + 1080))
	fsig=$(get_image "$image" | tail -c +$((fsoff + 1)) | \
		dd bs=2 count=1 2>/dev/null | hexdump -v -n 2 -e '1/1 "%02x"')
	[ "$fsig" = "53ef" ] || { v "Invalid image: no ext4 rootfs after the kernel"; return 1; }

	v "Image OK: uImage + ext4 rootfs"
	return 0
}

platform_do_upgrade() {
	local image="$1"
	local slot kdev rdev klabel rlabel ih ksize

	slot=$(slot_from_cmdline)
	# shellcheck disable=SC2046
	set -- $(slot_target "$slot")
	kdev="$1"; rdev="$2"; klabel="$3"; rlabel="$4"

	v "Active slot $slot -> writing slot kernel $kdev ($klabel) + rootfs $rdev ($rlabel)"

	ih="$(uimage_data_size "$image")"
	[ "$ih" -gt 0 ] || { v "Invalid uImage header"; return 1; }
	ksize=$((64 + ih))

	# kernel partition: fresh ext2, the uImage as a file named uImage
	mkfs.ext2 -F -q -L "$klabel" "$kdev" || { v "mkfs.ext2 $kdev failed"; return 1; }
	mkdir -p /mnt/newboot
	mount "$kdev" /mnt/newboot || { v "mount $kdev failed"; return 1; }
	v "Writing kernel uImage ($ksize bytes) to $kdev"
	get_image "$image" | head -c "$ksize" | dd of=/mnt/newboot/uImage bs=4096 conv=fsync || {
		umount /mnt/newboot
		return 1
	}
	sync
	umount /mnt/newboot || return 1
	rmdir /mnt/newboot 2>/dev/null

	# rootfs partition: stream the rest of the image (ext4 image + trailer),
	# starting exactly at the end of the uImage (byte offset, not sectors)
	v "Writing rootfs image to $rdev"
	get_image "$image" | tail -c +$((ksize + 1)) | dd of="$rdev" bs=4096 conv=fsync || {
		v "dd to $rdev failed"
		return 1
	}
	sync
	resize2fs "$rdev" 2>/dev/null || v "resize2fs $rdev failed (continuing)"

	# select the new slot; both variables in one environment write.
	# -l /tmp: the stage-2 ramfs has no /run for fw_setenv's default lock.
	v "Setting env: current_kernel=$klabel num_boot_tries=0"
	printf 'current_kernel %s\nnum_boot_tries 0\n' "$klabel" | \
		fw_setenv -l /tmp -s - || v "WARNING: fw_setenv failed"

	sync
	sleep 1
	return 0
}

platform_copy_config() {
	local slot rdev
	local kdev klabel rlabel

	slot=$(slot_from_cmdline)
	# shellcheck disable=SC2046
	set -- $(slot_target "$slot")
	rdev="$2"

	mkdir -p /mnt/newroot
	mount "$rdev" /mnt/newroot || { v "ERROR: cannot mount $rdev for config"; return 1; }
	if [ -f "$UPGRADE_BACKUP" ]; then
		cp -f "$UPGRADE_BACKUP" "/mnt/newroot/$BACKUP_FILE" && \
			v "Config backup placed in $rdev as /$BACKUP_FILE" || \
			v "ERROR: copying config backup failed"
	fi
	sync
	umount /mnt/newroot
	rmdir /mnt/newroot 2>/dev/null
	return 0
}
