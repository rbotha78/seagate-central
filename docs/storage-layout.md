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

## Stock layout *(verify with `tools/discover-stock.sh`)*

The stock disk is expected to contain, at minimum:

| Area | Purpose | Touched by upgrade? |
|---|---|---|
| Boot slot A | uImage kernel (slot A) | only if A is inactive |
| Boot slot B | uImage kernel (slot B) | only if B is inactive |
| Rootfs | stock root filesystem | replaced in the inactive slot |
| Data | user files | **never** |

Exact partition numbers/offsets must be confirmed from `fdisk -l` / `blkid`
output captured by `tools/discover-stock.sh`. Adjust the `SLOT_*` / `ROOTFS_DEV`
variables in `scripts/install-on-device.sh` to match.

## New layout (OpenWrt)

The new firmware reuses the stock A/B boot model:

- **Kernel:** uImage (zImage wrapped for u-boot), load/entry `0x20008000`.
- **Rootfs:** OpenWrt squashfs (default) or ext4, per the image profile.
- **Data partition:** unchanged; mounted at `/srv/data` by the first-boot
  uci-defaults script and exported as the SMB share.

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