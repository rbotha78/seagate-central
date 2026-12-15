# Storage Layout — Seagate Central (CNS3420)

This document records the observed stock disk layout and installation risks.
The new firmware has not been installed or validated on this device.

## Design goals

- **Preserve user data.** The data partition is reused, never reformatted. Only
  the OS/slot areas are written.
- **Keep a recovery path.** A verified independent backup must include the
  shared stock root filesystem, not just a kernel slot.
- **Match stock boot.** Bootloader commands, kernel-slot mapping, and recovery
  must be verified before an installer is enabled.

## Stock layout (confirmed via `tools/discover-stock.sh`)

The stock 2 TB disk (Seagate Video ST2000VM003, 4K physical sectors) is
partitioned as follows:

| Partition | Size | Observed or presumed stock purpose |
|---|---|---|
| `/dev/sda1` | 20 MiB | ext2; captured `bootcmd` loads its `uImage` file |
| `/dev/sda2` | 20 MiB | ext2; role unverified |
| `/dev/sda3` | 1 GiB | **Root filesystem** (`root=/dev/sda3`, ext4) |
| `/dev/sda4` | 1 GiB | Not mounted during discovery; purpose unverified |
| `/dev/sda5` | 1 GiB | Config (`/usr/config`) |
| `/dev/sda6` | 1 GiB | Swap |
| `/dev/sda7` | 1 GiB | Update staging (`/Update`) |
| `/dev/sda8` | ~1.81 TiB | LVM data physical volume |

Sizes are calculated from the 1 KiB block counts in `/proc/partitions`.
The disk has a GPT; the stock `fdisk` warns it cannot interpret the GPT.
The observed root is a single live filesystem on sda3. A preserved kernel
alone is not sufficient to restore the stock system after replacing it.
The captured `bootcmd` loads a `uImage` file from partition 1 and does not
reference `current_kernel`. Writing a raw image to that partition would destroy
its filesystem. The installer is disabled and performs no writes.

> **LVM note:** the stock system mounts `/dev/mapper/vg1-lv1` at `/Data` and
> `/shares/*`. Both LVM metadata and the device-mapper slave listing confirm
> `/dev/sda8` as its backing device. The firmware includes `lvm2` and the
> first-boot script attempts to activate and validate `vg1/lv1` before mounting.

## New layout (OpenWrt)

The proposed firmware requires a verified boot and recovery procedure:

- **Kernel:** uImage (zImage wrapped for u-boot), load/entry `0x20008000`.
- **Rootfs:** OpenWrt squashfs (default) or ext4, per the image profile.
- **Data partition:** the first-boot script is intended to mount the stock
  LVM volume (`vg1/lv1`) at `/srv/data` and export it as an SMB share. This
  behavior has not been verified on the device.

## Data preservation

The disabled installer does not create a backup or modify the NAS. Before any
future installation, make and verify a restorable independent backup,
including the data and stock system. A live full-disk copy is not necessarily
consistent, and a backup on the NAS itself is not independent.

The stock volume group had no free space for an LVM snapshot during discovery,
so a file-level backup needs another way to keep data consistent. The stock
`/Data/anonftp/Public` mount is a bind of `/Data/Public`; an archive must
account for it to avoid duplication or missing hidden files. A temporary
64 KiB-aligned GNU tar preserved a test ACL and user extended attribute on
the data filesystem, but a full backup and restore have not been performed.

## First-boot behavior

`openwrt/files/etc/uci-defaults/10-seagate-central` runs once on first boot:

- Mounts the data partition at `/srv/data`.
- Creates the SMB share.
- Enables Avahi (mDNS/Bonjour) discovery.
- Sets up a USB-hotplug rsync backup job. To opt in a USB filesystem, create
  an empty `.seagate-backup-target` file at its root and configure OpenWrt
  fstab to mount it under `/mnt` or `/media` on insertion. The firmware does
  not automatically enable mounting arbitrary USB disks. Only one marked USB
  filesystem may be mounted at a time. Backups go into its `backup` directory;
  files removed from the NAS are not deleted from the backup.

## Recovery

No recovery method has been verified. Switching kernel slots alone cannot
restore the overwritten shared root. If SSH access is lost, recovery may
require removing the drive and using a powered USB-to-SATA adapter and a
verified independent backup.