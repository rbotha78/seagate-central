# Seagate Central NAS — Modern OpenWrt Firmware

Modern firmware for the **Seagate Central 1-bay NAS** (serial <PRIVATE_DEVICE_SERIAL>), built on
the **Cavium ECONA CNS3420** SoC (dual-core ARM11 MPCore, ARMv6 SMP). It aims
to replace the stock Linux 5.14 firmware with **OpenWrt 25.12** (kernel 6.12) on
the `generic` target plus a community-style CNS3XXX board port.

## Intended features

- **SMB/CIFS** file sharing (`samba4-server`)
- **SSH** access (`dropbear`)
- **LuCI** web UI (with `luci-ssl`)
- **Avahi/Bonjour discovery** (`avahi-daemon`, `avahi-autoipd`, `avahi-utils`;
  publishes its hostname and an `_smb._tcp` service so the NAS shows up in
  client network browsers)
- **rsync** USB backup (`rsync`, `block-mount`, USB/storage kmods)
- Drive monitoring (`smartmontools`, `smartd`, `hdparm`, `usbutils`)
- Filesystem support: ext4, vfat, ntfs3, exfat

Ethernet is configured as a **DHCP client** on `eth0` (through `br-lan`); the
first boot sets the DHCP client-id to the stock firmware's `01:<MAC>` so the
NAS receives its existing lease. DHCPv4/DHCPv6 serving, router advertisements,
and the dnsmasq DNS listener are disabled: this device is a NAS, not a router.
Reserve its address on your router if a fixed IP is desired. All of this is
verified on the spare-disk test unit (see `docs/test-report.md`).

## Repository layout

```
seagate/
├── README.md
├── docs/
│   ├── hardware-baseline.md     # discovered hardware facts
│   ├── storage-layout.md        # partition map, data preservation
│   └── test-report.md           # on-device verification results
├── openwrt/
│   ├── config/                  # kernel config fragment + package list
│   ├── patches/kernel/          # CNS3XXX kernel port (mach, arm core, drivers, GIC legacy, timer, ARMv6 fix)
│   ├── files/                   # base-files (first-boot uci-defaults)
│   └── overlay/target/linux/generic/   # target profile + image device
├── scripts/
│   ├── build.sh                 # reproducible OpenWrt build
│   ├── make-images.sh           # collect images into out/
│   ├── build-virtual-kernel.sh  # separate ARM11 RealView test kernel
│   ├── test-virtual-firmware.py # isolated userspace/service checks
│   ├── prepare-stock-test-disk.py # guarded stock restore to a USB spare
│   ├── prepare-openwrt-test-disk.py # guarded OpenWrt boot/root on that spare
│   ├── patch-uboot-ahci-timeout.py  # patched SPI-UBoot image (AHCI wait 19 s)
│   ├── backup-stock-data.sh     # guarded stock-data archive
│   └── install-on-device.sh     # installation safety guard (disabled)
└── tools/
    └── discover-stock.sh        # stock-firmware inventory (run on the NAS)
```

## Build

Requirements: `git`, `make`, a C toolchain, and the usual OpenWrt host
dependencies (e.g. `libncurses-dev`, `zlib1g-dev`).

```sh
scripts/build.sh                 # clone OpenWrt v25.12.6, layer overlay, build
```

Useful options:

```sh
scripts/build.sh --no-build      # set up the tree only (no full build)
scripts/build.sh --clean         # wipe artifacts and rebuild from scratch
scripts/build.sh -j 4            # limit parallel jobs
scripts/build.sh --openwrt-ref v25.12.6   # pin a different OpenWrt ref
```

The build layers the device overlay onto a pinned OpenWrt clone in
`build/openwrt/`, seeds `.config` from `openwrt/config/packages.txt`, applies the
CNS3XXX kernel patches, and produces images in
`build/openwrt/bin/targets/generic/generic/`.
The CPU target is ARM11 MPCore (`mpcore`) with a little-endian kernel.
Ext4 root support and device-mapper are built in, and a host-tool patch fixes
inode-bitmap padding in generated ext4 images.

## Collect build artifacts

```sh
scripts/make-images.sh           # gather kernel uImage + rootfs into out/
python3 scripts/validate-images.py  # check the new images offline
```

Artifacts land in `out/` with `SHA256SUMS` for verification. A production
cleanup build (debug markers removed) was installed on the former spare disk,
now the primary disk, and booted with working Ethernet/DHCP, SSH, LuCI and
SMB — see `docs/test-report.md`. Newly built artifacts require their own
on-device verification.

`make-images.sh` runs `e2fsck` on the ext4 rootfs; when a local OpenWrt
host-tool prefix is in use, put its `usr/sbin` on `PATH` too, not just
`bin`/`usr/bin`.

For the firmware update path see "Firmware upgrades (LuCI / sysupgrade,
A/B slots)" below.

## Virtual userspace test

Additional host tools: `qemu-system-arm`, `debugfs`, `resize2fs`, `e2fsck`,
`ssh`, `ssh-keygen`, `openssl`, and `smbclient`.

```sh
scripts/build-virtual-kernel.sh "$HOME/.cache/seagate-virtual-test"
python3 scripts/test-virtual-firmware.py "$HOME/.cache/seagate-virtual-test"
python3 scripts/test-firmware-host.py
```

This builds a separate RealView ARM11 kernel in the supplied workspace,
copies the ext4 root filesystem, and creates a disposable SD image with a
synthetic `vg1/lv1` data volume. A generated SSH key and random root credential
are added only to the disposable copy. The test checks DHCP-client networking,
SSH, authenticated LuCI, Samba read/write, LVM mounting, Avahi, rejection of
unmarked USB backup destinations, and persistence across a clean guest halt followed by a QMP
hardware reset. QEMU's RealView EB does not implement the guest reboot register;
the reset is explicit, not a successful NAS reboot test. It uses
localhost-only forwarded ports and blocks guest access to the external
network. The VM is stopped afterward; logs and `report.json` remain in the
workspace. An extracted SMB client can be supplied with `--smbclient PATH`.

The RealView test kernel is uniprocessor and supplies module features
built-in; incompatible NAS module autoload entries are removed only from
the disposable copy. This tests firmware userspace, **not** the NAS kernel,
SMP, CNS3420 drivers, U-Boot handoff, or hardware recovery. Original firmware
artifacts are not modified by the virtual test.

## Spare-disk boot preparation

Use a disposable SATA disk connected to the build host through USB. Identify
its exact `/dev/disk/by-id/usb-...` link and byte capacity before authorizing
erasure. The host system disk and original NAS disk must not be targets.

`scripts/prepare-stock-test-disk.py` defaults to a no-write preflight:

```sh
sudo -A python3 scripts/prepare-stock-test-disk.py \
  --device /dev/disk/by-id/usb-YOUR_SPARE \
  --expected-bytes EXACT_BYTES \
  --source /path/to/seagate-system-images \
  --metadata /path/to/seagate-recovery-metadata.tar \
  --workspace /path/to/private-workspace
```

After explicit approval to destroy that disk, adding `--erase-spare USB_ID`
authorizes preparation; `USB_ID` must exactly match the link's basename.
The tool checks source checksums/filesystems and captured GPT CRCs, rejects
mounted/non-USB targets and existing host `vg1` groups, and holds a
device-scoped udev lock during writes. It retains partitions 1–7 and their
identities, adjusts partition 8 to the spare's capacity, restores and
readback-verifies six stock images, and creates fresh swap plus an 8 GiB
ext4 `vg1/lv1` fixture. It does not restore real user data or write SPI.
The synthetic data directory is writable for share testing, not a production
permission change. The test volume is deactivated again after the lock is
released to handle automatic host activation; results remain in `report.json`.

This prepares a **stock recovery/control disk**, not OpenWrt installation.
Actual NAS boot and recovery still require a separately authorized test.
The original disk must be disconnected during that test: restored filesystem
and partition UUIDs and the `vg1/lv1` names can conflict if both are attached.
The captured U-Boot command loads from internal SATA; booting from the NAS
USB port is **unverified**. USB attachment to this host does not prove USB
boot support on the NAS.

The stock spare control test did not obtain a DHCP lease; reinstalling the
original disk restored normal boot. The user subsequently authorized a
spare-only OpenWrt experiment. `scripts/prepare-openwrt-test-disk.py` uses the
stock preparation report, uses a private workspace under the invoking user's
home, preserves the GPT/data volume and untouched partitions, and installs
OpenWrt into **both A/B slots**: the same kernel `uImage` into the ext2
partitions 1 and 2, and the same expanded rootfs into partitions 3 and 4.
The boot slot is selected by the SPI U-Boot environment (`current_kernel`),
which the disk does not record, so installing only slot 1 could leave the
board booting an old slot 2. It expands and checks a private rootfs copy,
adds a test SSH public key, and sets a random root password on a fresh spare;
use SSH-key access and run `passwd` after the first login before using LuCI.
On a reinstall, before removing the disk, inspect `cat /proc/cmdline` on the NAS:
`root=/dev/sda3` means slot 1 and `root=/dev/sda4` means slot 2. Supply
`--config-source 3` or `--config-source 4` to select that root partition.
The installer refuses to guess when an OpenWrt root is present. It reads the
selected configuration into an OpenWrt sysupgrade-style backup
(`sysupgrade.tgz`: `/etc/config`, `/etc/dropbear`, `/etc/shadow` and
the rest of the keep list) and places it in the new rootfs; the preinit hook
`80_mount_root` restores it on first boot, so settings from the selected slot
(hostname, network, firewall, samba, …), SSH host keys and the root password
can survive a reinstall. The board uci-defaults scripts are idempotent,
so they do not overwrite restored values. SSH host keys and the root password
hash are additionally injected directly (fallback for a fresh spare, which
gets dropbear-generated host keys plus the random password). Original build
artifacts are not modified.
Independently back up and verify the live configuration before reinstalling.
The current A/B-aware installer has not yet been tested end-to-end.
Without `--write USB_ID`, it prepares/checks copies without disk writes.
With explicit authorization, it writes and verifies complete readbacks of
partitions 1–4 and the post-lock cleanup. This is still a hardware experiment,
not proof of boot.

## Firmware upgrades (LuCI / sysupgrade, A/B slots)

OpenWrt's own upgrade path works on this board and mirrors the stock firmware:
two A/B slots selected from the SPI U-Boot environment
(`docs/stock-update-mechanism.md` has the stock analysis).

| slot | kernel (ext2 + `uImage` file) | rootfs (ext4) |
|------|-------------------------------|---------------|
| 1 (`kernel1`) | `/dev/sda1` | `/dev/sda3` |
| 2 (`kernel2`) | `/dev/sda2` | `/dev/sda4` |

- `lib/upgrade/platform.sh` validates the ext4 sysupgrade image and writes
  it to the **inactive** slot: fresh ext2 kernel partition + `uImage` file,
  ext4 rootfs image streamed to the other rootfs partition (grown with
  `resize2fs`), then `fw_setenv current_kernel <new> num_boot_tries 0`.
- `etc/init.d/seagate-bootslot` (OpenWrt equivalent of the stock
  `ba-bootup-success`) clears `num_boot_tries` after every successful boot
  and commits whichever slot actually booted (needed for U-Boot's failover).
- The config archive `/tmp/sysupgrade.tgz` is placed in the new rootfs as
  `/sysupgrade.tgz` and restored on first boot (same path as the USB
  installer).
- U-Boot boots the other slot after 3 failed boot tries, so a bad image
  rolls back by itself.

Upload the **gzip ext4** image: `out/seagate-central-ext4-sysupgrade.img.gz`
(LuCI *Backup / Flash Firmware → Flash image…* or
`sysupgrade /tmp/…img.gz`). The squashfs sysupgrade file is rejected.

Support pieces in the image: `uboot-envtools` (`fw_printenv`/`fw_setenv`),
`/etc/fw_env.config` (mtd1/mtd2), `lib/preinit/02_sysinfo` (board name
`seagate-central` without a device tree, so fwtool device matching works) and
`CONFIG_MTD_SPI_NOR_USE_4K_SECTORS=y` — with the default 64 KiB erase blocks
the 32 KiB env partitions are forced read-only by the MTD core and
`fw_setenv` cannot write. Nothing here writes SPI NOR U-Boot itself; only
the `current_kernel` / `num_boot_tries` env variables are touched, which
U-Boot rewrites on every boot anyway.

## Installation status

**The spare disk is the unit's primary disk (2027-01-01).** The original 2 TB
disk was never written by this project; it was retired and repurposed as a
direct attachment on a server. `scripts/prepare-openwrt-test-disk.py` stays
guarded to USB-attached spare disks by `/dev/disk/by-id/usb-*` link.

On the spare test unit the boot chain is verified: the stock SPI U-Boot was
flashed with a patched image whose AHCI command wait is long enough for the
spare drive (`scripts/patch-uboot-ahci-timeout.py`), so the stock `bootcmd`
(`scsi init;ext2load scsi 0:1 0x4000000 uImage;bootm`) autoboots OpenWrt with
no console interaction and no volatile RAM patch.

An eventual SSH installer needs a verified boot procedure and an independent,
restorable backup. If the NAS does not boot, recovery may require removing its
drive and connecting it to a computer with a powered USB-to-SATA adapter.
The NAS USB port is for external drives, not connection to a computer.

See `docs/storage-layout.md` for the observed partition map and safeguards.
On-device status: OpenWrt runs from the spare disk (now the primary disk) and
serves SSH, LuCI, SMB and Avahi/mDNS; A/B sysupgrade, failover rollback, a
counted 3× reboot loop, an abrupt power-cut, an rsync USB-backup run and a
backup restore have passed; SMART (enabled via `smartctl -s on`) reports PASSED
and the stock 1 GiB swap partition `/dev/sda6` is enabled (headroom on 256 MiB
RAM). The USB port needs two image pieces: the EHCI/OHCI host modules
(`kmod-usb-ehci`, `kmod-usb2`, `kmod-usb-ohci` in `packages.txt`) and the
`seagate-usbpower` init script, which drives GPIOA18 high to switch USB VBUS
power (same as the stock `/etc/init.d/usb_on`). Without GPIOA18 the controller
sees no connect and a plugged drive stays unpowered. See `docs/test-report.md`.

The image includes `smartd`, configured to monitor `/dev/sda` and report
SMART warnings to the system log (`logread -e smartd`); it skips checks while
the drive is in standby. These are local, volatile log messages, not email or
push alerts. After flashing, the service was verified running and monitoring
the disk; alert delivery was not tested. Fresh installations enable
`/dev/sda6` swap only if it is identified as swap with a valid UUID; restored
fstab settings are retained. Fresh-install swap detection still requires
on-device verification.

Because the 1-bay board has no readable temperature sensor for the CPU, disk
temperature is monitored instead. `/usr/bin/seagate-smart-sampler` (started by
`/etc/init.d/seagate-smart`, `S90seagate-smart`) samples `smartctl -n standby`
every 20 s and publishes `/tmp/seagate-smart.json`: health, temperature,
power-on hours, reallocated/pending/uncorrectable sectors, UDMA CRC errors and
a temperature history ring of up to 120 points (about 40 minutes). A sleeping
disk is not spun up; those samples keep the previous health and counters with
`temp: null`. LuCI shows the snapshot in a **Disk (SMART)** panel on the
Status → Overview page (`www/luci-static/resources/view/status/include/26_smart.js`)
and as a **Disk Temperature** graph under Status → Realtime Graphs, polled
every 5 s from the same JSON
(`www/luci-static/resources/view/status/smart.js`, menu entry in
`usr/share/luci/menu.d/seagate.json`, ACL in `usr/share/rpcd/acl.d/seagate.json`).
The existing `smartd` still logs SMART warnings to the system log.