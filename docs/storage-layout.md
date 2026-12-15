# Storage Layout — Seagate Central (CNS3420)

This document describes the disk layout used by the new firmware and how user
data is preserved across the upgrade.

## Design goals

- **Preserve user data.** The data partition is reused, never reformatted. Only
  the OS/slot areas are written.
- **Keep a rollback path.** The stock slot is left intact; the new firmware is
  written to the *inactive* A/B slot.
- **Match stock boot.** u-boot must be able to load the new uImage from the
  slot it selects via `current_kernel`.

## Stock layout (confirmed via `tools/discover-stock.sh`)

The stock 2 TB disk (Seagate Video ST2000VM003, 4K physical sectors) is
partitioned as follows:

| Partition | Size | Stock purpose | Touched by upgrade? |
|---|---|---|---|
| `/dev/sda1` | 10 MB | Boot slot A (uImage kernel) | only if A is inactive |
| `/dev/sda2` | 10 MB | Boot slot B (uImage kernel) | only if B is inactive |
| `/dev/sda3` | 512 MB | **Root filesystem** (`root=/dev/sda3`, ext4) | replaced (new rootfs) |
| `/dev/sda4` | 512 MB | Spare / reserved | no |
| `/dev/sda5` | 512 MB | Config (`/usr/config`) | no |
| `/dev/sda6` | 512 MB | Swap | no |
| `/dev/sda7` | 512 MB | Update staging (`/Update`) | no |
| `/dev/sda8` | ~928 GB | **User data** — LVM `vg1-lv1` → `/Data`, `/shares/*` | **never** |

The A/B model is **kernel-only**: `current_kernel` (`kernel1`/`kernel2`)
selects the boot slot (sda1/sda2); the rootfs (sda3) is a single shared
partition. The installer writes the new kernel to the *inactive* slot and the
new rootfs to sda3, leaving sda4–sda8 (including the LVM data volume) intact.
Because sda3 is the live root, the installer's full-disk `dd` backup is the
rollback safety net.

> **LVM note:** user data lives on an LVM logical volume (`vg1-lv1` on
> `/dev/sda8`), not a plain partition. The firmware includes `lvm2` and the
> first-boot script activates the volume group (`vgchange -ay`) before mounting.

## New layout (OpenWrt)

The new firmware reuses the stock A/B boot model:

- **Kernel:** uImage (zImage wrapped for u-boot), load/entry `0x20008000`.
- **Rootfs:** OpenWrt squashfs (default) or ext4, per the image profile.
- **Data partition:** unchanged — the stock LVM volume (`vg1-lv1` on
  `/dev/sda8`) is activated (`vgchange -ay`) and mounted at `/srv/data` by the
  first-boot uci-defaults script, then exported as the SMB share.

## Data preservation

1. `scripts/install-on-device.sh` takes a **full-disk `dd` backup** before any
   write.
2. It writes only to the **inactive** slot's kernel + rootfs areas.
3. The **data partition is never reformatted** — the first-boot script mounts it
   and creates the SMB share over the existing files.

## First-boot behavior

`openwrt/files/etc/uci-defaults/10-seagate-central` runs once on first boot:

- Mounts the data partition at `/srv/data`.
- Creates the SMB share.
- Enables Avahi (mDNS/Bonjour) discovery.
- Sets up a USB-hotplug rsync backup job.

## Recovery

- **Soft rollback:** reboot, interrupt u-boot, set `current_kernel` back to the
  previous slot.
- **Hard recovery:** restore the full-disk `dd` backup, or re-image the disk via
  a USB-SATA adapter (offline last resort).