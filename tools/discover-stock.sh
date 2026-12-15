#!/bin/sh
# discover-stock.sh — inventory the stock Seagate Central (CNS3420) firmware.
#
# Run this ON the NAS over SSH (admin user; prefix with `su` if needed):
#   scp tools/discover-stock.sh admin@NAS-IP:/tmp/
#   ssh admin@NAS-IP
#   sh /tmp/discover-stock.sh
#
# Produces /tmp/seagate-discovery.log — send that file back for the firmware
# design (partition map, u-boot env, RAM size, boot args).

LOG=/tmp/seagate-discovery.log
PATH=/usr/sbin:/usr/bin:/sbin:/bin:$PATH
export PATH

section() {
    echo "" >> "$LOG"
    echo "===== $1 =====" >> "$LOG"
}

run() {
    echo "" >> "$LOG"
    echo "\$ $1" >> "$LOG"
    # shellcheck disable=SC2086
    sh -c "$1" >> "$LOG" 2>&1
}

: > "$LOG"

section "KERNEL"
run "uname -a"
run "cat /proc/version"

section "CPU"
run "cat /proc/cpuinfo"

section "MEMORY"
run "free"
run "head -5 /proc/meminfo"

section "CMDLINE"
run "cat /proc/cmdline"

section "BLOCK DEVICES"
run "cat /proc/partitions"
run "ls -l /dev/sd*"
run "fdisk -l /dev/sda"
run "blkid"
run "ls -l /sys/block/dm-*/slaves"
run "pvs -o pv_name,vg_name,pv_uuid"
run "lvs -o vg_name,lv_name,lv_uuid,devices"

section "MOUNTS"
run "mount"
run "cat /etc/fstab"

section "U-BOOT ENV (best effort)"
run "which fw_printenv fw_setenv"
run "ls -l /sbin/fw_printenv /usr/sbin/fw_printenv /sbin/fw_setenv /usr/sbin/fw_setenv"
run "/sbin/fw_printenv"
run "ls /etc/fw_env.config /etc/uboot_env*"
run "cat /etc/fw_env.config"
run "grep -r current_kernel /etc 2>/dev/null | head -20"
run "cat /etc/init.d/ba-bootup-success"

section "STORAGE CONTROLLERS"
run "lsusb"
run "ls /sys/block"
run "cat /proc/scsi/scsi 2>/dev/null"

section "NETWORK"
run "ifconfig -a 2>/dev/null || ip addr"
run "cat /proc/net/dev"

section "HARDWARE ENUM (dmesg head)"
run "dmesg | head -120"

section "FIRMWARE LAYOUT HINTS"
run "ls -l /run/overlay 2>/dev/null"
run "ls /usr/config 2>/dev/null"
run "cat /proc/mtd 2>/dev/null"

echo "Discovery log written to $LOG"
echo "Please send it back (e.g.: scp admin@NAS-IP:$LOG .)"