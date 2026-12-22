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

### Preparing a data archive

`scripts/backup-stock-data.sh` can preflight and create a data-only GNU tar
archive on an independent computer. It is not an installer or a full recovery
backup: the GPT, stock system partitions, LVM metadata, and SPI flash require
separate backup and restoration procedures.

The script requires the specific GNU tar binary previously tested on the NAS:
`out/backup-tools/tar-arm-static-64k` locally and `/tmp/tar-arm-static-64k`
on the NAS. The local binary is gitignored and `/tmp` is temporary; the script
checks both against the tested SHA-256 and refuses replacements. If either is
gone, do not substitute an untested build.

The script requires the SSH session itself to run as root; it does not
elevate a non-root account with sudo. Root SSH with the device-specific key
has been verified. Legacy SSH options and that key can be supplied to the
script through a local SSH host alias.

Before using it:

1. Stop **all** clients and services that can write to the data volume, and
   keep them stopped until comparison completes. There is no snapshot, and
   the script cannot prove that the filesystem is quiescent.
2. Resolve and unmount every nested mount under `/Data`, including
   `/Data/anonftp/Public`, without discarding files hidden beneath those
   mounts. Unmounting may interrupt stock services. Do not proceed if the
   underlying directory cannot be safely inspected.
3. Ensure the output directory is on an independent device with ample free
   space. The script's estimate includes a 15% data allowance and 6 GiB for
   separate system backups, but is not a guarantee of available space.
4. Once root SSH access is established, run a read-only preflight:

   ```sh
   scripts/backup-stock-data.sh --host root@NAS-IP --output /path/to/backup/seagate-data.tar
   ```

After preflight succeeds and a separate decision to start is made, use the
same command with `--run --acknowledge-quiesced`. It streams a PAX archive,
compares archived content to the source, then writes a SHA-256 checksum.
An interrupted or failed operation leaves a `.partial` file for inspection;
existing archives are never intentionally overwritten.

The comparison does **not** independently verify ACLs or extended attributes,
detect files added after archiving, or prove a restorable backup. The earlier
metadata round trip covered only a small sample. Restore and verify a backup
before any installation, and keep the installer disabled until a complete
recovery procedure is established.

### Comparing a retained archive on WSL

The verifier compares regular-file contents and paths locally on WSL against
a NAS-generated hash manifest. It writes every mismatch, missing or extra
path, and source-scan warning to a report instead of stopping at the first
difference. An interrupted manifest is still compared, but the report marks
it incomplete; a clean comparison cannot certify files absent from that
manifest.

The report-capable verifier is copied to
`<PRIVATE_LOCAL_PATH>`. To copy it again, use
a new destination filename or check that the destination does not exist:

```sh
test ! -e <PRIVATE_LOCAL_PATH> &&
  cp scripts/verify-stock-archive.py <PRIVATE_LOCAL_PATH>
```

Then in WSL:

```sh
cd <PRIVATE_LOCAL_PATH>
python3 verify-seagate-stock-archive-report.py \
  seagate-source-manifest-v2.partial \
  seagate-data.tar.partial \
  --report seagate-data-verification.txt
```

The report may list content mismatches even when the path sets match. Exit
status 1 means the scan was incomplete or findings were reported; inspect
`seagate-data-verification.txt` before deciding whether the archive is
acceptable. A full content comparison reads the archive and can take hours.
The verifier prints archive-read percentage, throughput, estimated time
remaining, and entries processed while it runs.
The current partial manifest contains all 177,852 scanned entries but has no
completion marker. The verifier will still compare the entries it contains
and explicitly report that the scan was incomplete; it will not silently
declare the backup verified.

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

`tools/capture-recovery-metadata.py` runs as root with stock Python 2.6 and
streams a small tar containing CRC-validated primary and backup GPT regions,
disk geometry and offsets, the four SPI flash partitions, current LVM
metadata, and system layout captures. Its LVM export uses a temporary file
which is removed after capture. It does not write disk partitions or flash.
The captured `seagate-recovery-metadata.tar` and checksum are on the Windows
backup share; their embedded file checksums were verified.

This is **metadata only**, not consistent system-partition images. The stock
root, configuration and update filesystems remain mounted read-write; capture
their images offline or using a separately verified quiescence procedure.

An authorized in-band attempt succeeded in remounting `/`, `/usr/config`,
and `/Update` read-only after stopping syslog; fresh SSH remained available.
`scripts/backup-stock-system.py` captures sda1-sda5 and sda7 only when all
their observed mounts are read-only (or absent), checks the NAS stream hash,
and rereads each persisted image before finalizing it. It does not capture
swap or the data physical volume. Images go into `seagate-system-images` on
the Windows share. Keep system mounts read-only throughout capture, and do
not restore services or mount flags without a separate decision.

No recovery method has been verified. Switching kernel slots alone cannot
restore the overwritten shared root. If SSH access is lost, recovery may
require removing the drive and using a powered USB-to-SATA adapter and a
verified independent backup.