# Test Report — Seagate Central (CNS3420) Firmware

Offline build/image and on-device verification results. Record actual results,
not just intentions.

**Status (2027-01-01):** OpenWrt 25.12.6 (Linux 6.12.112) runs from the
Samsung HM500JI spare disk in the internal SATA bay, which is now the unit's
primary disk; the original 2 TB disk was retired and repurposed as a direct
attachment on a server. It brings up Ethernet + DHCP, SSH, LuCI, SMB and
Avahi — see "Physical bring-up" below. SPI U-Boot carries the AHCI timeout
patch and autoboots with no console interaction. The three counted reboot
cycles and an abrupt power cut passed (see Resilience), as did the A/B
sysupgrade cycle and U-Boot failover rollback.

## Build & image

| Check | Command / method | Result |
|---|---|---|
| OpenWrt build completes | corrected overlay, `make -C build/openwrt -j4` | Passed |
| Kernel (CNS3XXX) compiles | build log; ARM little-endian ELF, soft-float EABI | Passed |
| Images produced | `scripts/make-images.sh` → `out/` | Passed, all five artifacts |
| Checksums recorded | `out/SHA256SUMS` | Passed, all five verified |
| Offline image validation | `python3 scripts/validate-images.py` | Passed |

## Virtual userspace

The current firmware ext4 rootfs boots with a separate Linux 6.12.112 RealView
test kernel under QEMU 10.2.1: ARM11 MPCore, one CPU and 256 MiB RAM. Only a
disposable disk copy is modified; no NAS flashing or reboot is involved.
This does **not** validate the CNS3420 kernel, drivers, SMP, U-Boot handoff,
physical reboot or recovery.

| Check | Method | Result |
|---|---|---|
| SSH and completed first boot | SSH key; both NAS defaults scripts removed after success | Passed |
| DHCP-client lease | `network.interface.lan` reports up, DHCP and an IPv4 lease | Passed |
| DHCP/DNS serving disabled | UCI settings and TCP/UDP socket inspection | Passed |
| LVM data mount | Synthetic `vg1/lv1`, `/srv/data` fixture read | Passed |
| Canonical LVM alias lookup | Shared helper returns `dm-N`; `block info` identifies ext4 | Passed |
| Authenticated LuCI | Normal login form, session cookie and HTTP overview page | Passed |
| Samba read/write | Anonymous client download/upload; contents compared | Passed |
| Avahi process | `pidof avahi-daemon` | Passed; multicast discovery not tested |
| USB backup negative guard | Unmarked destination rejected with the expected timeout error | Passed; successful USB backup not tested |
| Clean halt and virtual reset | Guest `sync; halt`, then QMP `system_reset` | Passed |
| Data/configuration persistence | Regain SSH; check DHCP configuration, data mount and uploaded file | Passed |
| Original firmware preserved; VM stopped | Source rootfs SHA-256 unchanged; QEMU terminated and waited for | Passed |

The complete harness finished successfully; its workspace `report.json` records
all 12 automated checks as passed.

Virtual testing exposed a real first-boot bug: LVM's mapper alias is a separate
block node, so `readlink -f /dev/vg1/lv1` need not resolve to `/dev/dm-0`.
`block info` did not identify ext4 through that alias. The shared
`/lib/functions/seagate.sh` helper now finds the unique `vg1-lv1` kernel device
through sysfs; first boot and USB backup use the same canonical path.
Firmware was rebuilt with this fix and all five artifacts passed offline
validation before the fresh virtual service tests.

QEMU's RealView EB ignores writes to the guest reboot register. An attempted
guest reboot therefore halted instead of restarting. The harness explicitly
uses a clean guest halt followed by a QMP hardware reset, rather than treating
that failure as a successful reboot or changing production authentication.

## Spare stock-system disk

A 500 GB USB-connected SATA spare was explicitly authorized for erasure.
`scripts/prepare-stock-test-disk.py` prepared it without NAS writes or reboot.
The first seven partition boundaries/identities match the captured stock GPT;
partition 8 was shortened for this disk rather than copying the 2 TB GPT raw.

| Check | Method | Result |
|---|---|---|
| Source metadata and six system images | Archive/member hashes, GPT CRCs, image SHA-256 and read-only `e2fsck` | Passed |
| Six stock images restored | Partitions 1–5 and 7; flush buffers and SHA-256 readback | Passed |
| Adapted GPT | `sgdisk --verify`; all eight entries compared with expected geometry/identities | Passed |
| Swap and synthetic data | Fresh partition 6 swap; 8 GiB ext4 `vg1/lv1`, compatible stock features, fixture read and filesystem check | Passed |
| Safe host disconnect state | Unmounted; test volume deactivated after udev lock release | Passed |
| Stock NAS boots this spare | Internal-SATA attempt: spinning disk, steady orange LED, no DHCP lease | Failed to reach observable network startup; precise stage unknown |
| Original-disk fallback | Reinstall original disk | Passed, reported by user |
| NAS USB boot | Captured command does not initialize USB; U-Boot capability not established | Unverified |

The USB bridge did not expose SMART and rejected direct I/O. Ordinary reads
at the start/end worked, and all restored system images passed ordinary-read
SHA-256 verification after flushing block buffers. These checks do not certify
the disk's entire surface.

Read-only post-attempt inspection found unchanged root/alternate-root/config/
update mount counters and a zero mount count on the synthetic data filesystem.
This is not proof that U-Boot or the kernel never ran, but provides no evidence
of normal mounted-filesystem startup. The stock `Linux-5.14.0-sc` uImage passed
header/payload CRCs. NAS root/admin SSH key access was rejected after the
original disk rebooted; previous maintenance mount/service state is unverified.

## Authorized OpenWrt spare experiment

The user explicitly chose to replace only the spare's boot/root with OpenWrt,
using internal SATA with the original disk removed. Preparation completed
successfully in shell `1399`; the user subsequently attempted a physical boot.

| Check | Method | Result |
|---|---|---|
| Entry-trace firmware build | `scripts/build.sh -j 4`; image collection; `python3 scripts/validate-images.py` | Passed |
| Decompressor diagnostics effective | Merged kernel `.config` has `CONFIG_DEBUG_UNCOMPRESS=y`; compressed-image link includes `debug.o` | Passed |
| Pre-MMU entry trace | `stext` prints incoming `r0/r1/r2`; linked `printch` and `printhex8` verified | Passed offline |
| Current diagnostic uImage identity | Header/load address, image and payload SHA-256, payload CRC | Passed; load/entry `0x02000000`, 3,229,816 bytes; payload CRC `d5b2d6ef`, SHA-256 `da0d3b3210f3565d30fa1e17f0b56ebbb185eba316e67e4836341a0084447073`; full uImage SHA-256 `03f83fcdc6582bc006d09eb3c39717dfc5c9d367a57cc9d11a81b3f3ebf874a5` |
| Prior decompressor diagnostic image on spare | Partitions 1/3 written; whole-partition readbacks passed | Full U-Boot `ext2load` read 3,223,360 bytes; payload CRC matched; decompressor completed, then kernel console went silent |
| Current entry-trace image on spare | Guarded writer using exact USB by-id alias; complete partition readbacks | Passed; partitions 1 and 3 SHA-256 `280c7ac7c6107ce5bb3b882869300effc1d7a8c6e6bfc6891ce94a3df7ca1ec6` and `6767610210955bdd18aa0e26d88f8f17982dfebf286710d7ea26b373b6ce7e43`; host test volume left inactive |
| Captured SPI U-Boot/environment inspection | Archive checksum, environment CRCs, ARM disassembly, serial `bdinfo` | Passed; U-Boot hardcodes `arch_number=0xAD8` and `boot_params=0x20000100`; both saved env copies have valid CRCs |
| Boot filesystem | Replace `uImage` in a private ext2 copy; export and compare kernel SHA-256 | Passed |
| Expanded rootfs | 1 GiB private copy; repair resize-inode inconsistency there, then read-only filesystem check | Passed |
| Test authentication | SSH public key injected; random root password hash, no plaintext credential retained | Prepared; physical login pending |
| Boot/root writes | Complete flushed-buffer partition 1/3 SHA-256 readbacks | Passed |
| GPT preserved | Primary/backup CRCs and before/after header/entry identity | Passed |
| Safe host disconnect state | Unmounted, no active test-volume holders, flushed | Passed |
| Original build artifacts | Kernel/rootfs SHA-256 unchanged | Passed |
| Actual OpenWrt NAS boot | Internal spare, original disconnected | Full image loaded; decompressor completed; pre-MMU trace printed `R0=00000000 R1=00000ad8 R2=20000100`. Output then ends; root/network/SSH remain unverified |

Partitions 2/4 and the synthetic data volume were retained, but are not claimed
as automatic fallback. No original-disk or SPI/U-Boot writes were performed by
the preparation tools. An early SATA/U-Boot failure may also prevent this image
from booting; a failed network-only test would require serial-console diagnosis.
The prior physical boot used a decompressor-diagnostic image and printed
decompressor completion, but the console remained silent afterward even after
the user temporarily added `earlyprintk` to U-Boot's volatile bootargs. The
new image's trace confirms kernel entry with `r0=0` and `r1=0x0ad8`; its
`r2=0x20000100` matches the value hardcoded into captured SPI U-Boot, not the
kernel board's ATAGS offset `0x100`. U-Boot reports DRAM
`[0x00000000, 0x10000000)`, excluding that pointer. A read of `0x100` showed
ARM instructions rather than ATAGS. Whether `0x20000000` is a valid RAM mirror
remains unverified, as do subsequent kernel startup, root mount, network, and
SSH.

## Physical bring-up (spare disk, 2026-12-30/31)

Test unit: spare Samsung HM500JI in the internal SATA bay, original disk
removed. Bring-up initially needed the volatile RAM patch `nm 0x2221c` =
`4b1ca0e3` at the `Whitney #` prompt (advances the U-Boot AHCI wait, see
below); since the patched SPI U-Boot was flashed the stock `bootcmd`
(`scsi init` → `ext2load scsi 0:1 0x4000000 uImage` → `bootm`) autoboots with
no console interaction. Bring-up fixes that are now part of the kernel patch
set:

| Subsystem | Result |
|---|---|
| GIC / timer / SMP | GIC legacy identity mapping (virq == GIC ID, SPIs 32..95); timer fwspec hwirq 89 + `IRQ_TYPE_LEVEL_HIGH`; 2 CPUs up, 277.70 BogoMIPS |
| ARMv6 | ARM11MPCORE forced to `CPU_ARCH_ARMv6` (bogus ARMv7 MMFR0 path) |
| PCIe | Both ports report no link; init skipped instead of hanging |
| SATA (AHCI) | Spare disk, 8 partitions, root ext4 on sda3, LVM `vg1/lv1` → `/srv/data` (`dm-0`) |
| Ethernet | 6.12 PHY core + `PHY_POLL` (status IRQ never fires on this board): `eth0: link up, speed 1000 Mb/s, full duplex`, `br-lan` forward |
| DHCP | `ifstatus lan` up, <PRIVATE_LAN_IP>/24, gw <PRIVATE_LAN_IP>; stock client-id `01:<MAC>` via `12-seagate-clientid` (OpenWrt default DUID-derived id gave a different lease) |
| SSH (dropbear) | test key login from host works |
| LuCI | login works with a root password set via `passwd` (installer randomizes the hash; no default password) |
| SMB (`samba4`) | `<PRIVATE_NETWORK_SHARE>` share over `/srv/data/Public` (stock layout), guest ok + read/write. Windows 11 blocks guest logons by default → Samba user `nas` created (`smbpasswd`). Note: `smb.conf` `interfaces=<ip>` is generated at start — after an IP change run `/etc/init.d/samba4 restart` |
| Production cleanup build | no `CONFIG_DEBUG_CNS3XXX` markers/prints; fresh install boots clean (dmesg has no debug lines); DHCP stock lease with no manual uci |

The GPT "Alternate header not at end of disk" warning and the LVM PV-size
warning were resolved on 2026-12-31 (the adapted spare
GPT placed the backup header 48 sectors short of the disk end; fixed in
place — see `docs/storage-layout.md`). Boot-time random initialization
warnings require follow-up, as recorded below. `poweroff` writes the SoC
hibernate state and does not cut board power, so the switch still has to be turned off
after the console goes quiet. The earlier post-shutdown RCU warning
(irq_work to the stopped CPU) is fixed by the WFI park in
`cns3xxx_power_off` (`local_irq_disable(); for(;;) wfi();`):
with that build installed, `poweroff` is silent after `powering system
down...`, and power-cycling boots OpenWrt again with no manual intervention
(verified 2026-12-31).

## U-Boot AHCI timeout (SPI fix — flashed and verified)

`scripts/patch-uboot-ahci-timeout.py` turns the captured stock SPI-UBoot
image (`spi/mtd0.bin`, sha256 `37fa0b75…`) into a fixed image by changing the
AHCI command-wait constant at 0x2221c from `mov r1, #300` (300 ms) to
`mov r1, #0x4b00` (19200 ms) — the same change as the volatile RAM patch
`nm 0x2221c = 4b1ca0e3` that made `scsi init` succeed. Exactly one byte
differs (0x2221d: 0x1f → 0x1c); output sha256 `a76ebf07…` (192 KiB).

Flashed by the user on 2026-12-31 with the separate SPI authorization, from
Linux (`mtd -f write /tmp/uboot-ahci-timeout-19200ms.bin SPI-UBoot`; on-device
backup `/tmp/mtd0-before.bin` verified as `37fa0b75…` first, readback
`a76ebf07…` after). After a cold reboot the stock `bootcmd`
(`scsi init;ext2load scsi 0:1 0x4000000 uImage;bootm`) autobooted OpenWrt with
**no RAM patch and no console interaction**: box up at <PRIVATE_LAN_IP>, dmesg
clean; SPI readback still `a76ebf07…`. The `Whitney` prompt + `nm 0x2221c`
workflow is no longer needed.

Note: SPI write risk was accepted for this step; a corrupted write would need
an SPI programmer (the stock image is preserved in the recovery-metadata
tar).

## Status LED

The cns3xxx LED driver exposes `/proc/cns3xxx/leds` (0 off, 1 solid green,
2 solid yellow, 3 amber, 4 blink green, …) and starts at boot in state 4
(blink green) — that is the "keeps flashing" seen on OpenWrt. A netifd
interface hotplug script (`openwrt/files/etc/hotplug.d/iface/90-seagate-led`)
writes `1` (solid green) when the `lan` interface comes up (address
assigned) and `4` again if it goes down, matching the stock firmware's
"solid green when ready" behaviour. Verified: proc writes toggle 1/4 on the
running box; after the 18:52 flash the LED reads back `current state: 1`
(solid green) following the lan ifup event.

## Reinstall behaviour (config persistence — verified 2026-12-31)

`scripts/prepare-openwrt-test-disk.py` captures the previous installation's
configuration across a flash: it tars the OpenWrt keep list (`/etc/config/`,
`/etc/dropbear/`, `/etc/shadow`, `/etc/passwd`, `/etc/group`, `/etc/samba`,
uhttpd certs, crontabs, …) out of the newer OpenWrt rootfs partition (3 or 4
— the active slot lives in the SPI U-Boot env, not on the disk) into a
`sysupgrade.tgz` placed at the root of the new rootfs image; preinit's
`80_mount_root` hook restores it on first boot (the standard `sysupgrade -b`
restore path, `/etc/init.d/done` removes the tar). LuCI settings — hostname,
network, firewall, samba shares, system settings — the root password and the
SSH host key thus survive a flash. The board's uci-defaults scripts
(`10-seagate-central`, `11-seagate-dhcp`, `12-seagate-clientid`) are
idempotent, so they do not overwrite restored values; a fresh spare (no old
OpenWrt root) still gets the defaults, dropbear-generated keys and a random
root password.

Verified on the 18:52 flash: installer wrote `sysupgrade.tgz` (12,784 B,
`etc/config/{network,system,firewall,samba4,...}`, dropbear keys, shadow…),
boot restored it — hostname `seagate-central`, old dropbear host keys (mtime
from the previous install) and root password intact, `/sysupgrade.tgz`
consumed — box back at <PRIVATE_LAN_IP>. (The report's
`preserved_ssh_host_keys` was empty because the fallback detector looked for
PEM text; dropbear keys are binary, detector fixed — the tar carried them in
any case.)

A/B install (A/B update model): the installer now writes **both** slots —
the prepared kernel `uImage` into partitions 1 and 2, the same checked rootfs
image into partitions 3 and 4 — instead of only slot 1. Because U-Boot's
`current_kernel` in the SPI environment selects the booted slot and the disk
does not record it, a slot-1-only reinstall could be ignored when the board
was booting slot 2. The install report now carries `config_source_partition`
(3 or 4, explicitly selected by `--config-source` when OpenWrt is present;
`null` on a fresh spare), and all four partition readbacks
are verified in `checks`. Helper functions (slot selection, config backup,
kernel-slot image build) are covered by a synthetic ext2/ext4 host test;
the full installer still needs the NAS bare disk on the host to run
end-to-end (it refuses anything but a `/dev/disk/by-id/usb-*` link).

## Install

| Check | Method | Result |
|---|---|---|
| Independent backup and restoration verified | restore a test file from the USB backup | Partial, 2027-01-01 — a 64 KiB random `Public/restore-test.bin` was backed up, deleted and restored with matching sha256 `02b349c4…`; a full data or disaster-recovery restore has not been tested |
| Bootloader slot mapping verified | captured `bootcmd` loads `uImage` from partition 1; stock GPT preserved | Passed (read-only) |
| Safe installation procedure verified | `prepare-openwrt-test-disk.py` on the spare only; original-disk installation disabled | Earlier installer passed on the spare; the later A/B-aware installer has not been tested end-to-end. Original disk retired and repurposed |

## Boot

| Check | Method | Result |
|---|---|---|
| NAS boots new firmware | power-on, SPI U-Boot autoboot (AHCI timeout patched), spare disk | Passed — fresh install, 3× counted reboot loop and abrupt power-cut all unattended |
| Correct kernel (6.12) | `uname -a` | Passed — `6.12.112` SMP armv6l |
| Full RAM visible | `free` | Passed — 249,484 kB total (~244 MiB of 256 MiB) |
| Data partition mounted at `/srv/data` | `mount` | Passed — `/dev/dm-0` ext4 |
| User data intact | fixture read/write on the 8 GiB test volume | Passed (synthetic fixture; real user data not part of the spare test) |

## Services

| Check | Method | Result |
|---|---|---|
| SSH (dropbear) reachable | `ssh root@<ip>` with injected key | Passed |
| LuCI web UI loads | `http://<PRIVATE_LAN_IP>/`, root login | Passed |
| SMB share visible from client | access to `<PRIVATE_NETWORK_SHARE>` (guest, or user `nas` for Windows 11) | Passed (after samba4 restart once IP settled; share moved to `Public`/`/srv/data/Public` to match stock) |
| Avahi/Bonjour discovery | mDNS responder + advertised service on the NAS; client browse | Passed — on box: `seagate-central.local` answered on 5353; avahi log: `Loading service file /etc/avahi/services/smb.service`, `Service "Seagate Central (seagate-central)" … successfully established`; client `avahi-browse` listed the advertised services (user, 2027-01-01) |
| rsync USB-backup job runs | plug USB with `.seagate-backup-target`, verify backup | Passed 2027-01-01 — USB VBUS is GPIOA18 high (stock `/etc/init.d/usb_on`; `GPIOA18` is the USB port power switch — see new section). After GPIOA18 high, a 3.9 GB FAT32 thumbdrive enumerated on `ehci-platform` (`sd 2:0:0:0: [sdb] 7639040 512-byte logical blocks`, `sdb1 vfat`); with `.seagate-backup-target` on the root, an fstab mount at `/mnt/usbbackup` and a block `add` event, `/etc/hotplug.d/block/40-seagate-backup` logged `USB block device sdb added, scheduling backup` and `/usr/bin/usb-backup.sh` logged `backup to /mnt/usbbackup/backup finished`; rsync exit 0, 492 KiB copied, `Public/fixture.txt` + `mtd0-before.bin` present. Fixed during test: `rsync -a` exited 23 on vfat (`failed to set permissions on …/backup/Public: Operation not permitted`) → fstype-aware options (`-rt --omit-dir-times` for vfat/msdos/exfat/ntfs/ntfs3/fuseblk, `-a` otherwise). Note: hotplug misfire fixed 2027-01-01 (only `DEVTYPE=disk` USB block devices trigger; internal SATA events no longer launch it or log errors). Rebuilt image (kmod-usb-ehci/usb2/ohci, GPIOA18 init script, rsync fix, hotplug fix) flashed 2027-01-01 13:04 UTC; unattended enumeration, mount and backup verified after reboot |

## Resilience

| Check | Method | Result |
|---|---|---|
| Reboot loop (3×) | repeated reboots | Passed 2027-01-01 — three consecutive `sync; reboot` cycles; SSH back after 89.8 s, 89.7 s and 90.1 s; each boot `root=/dev/sda4 rootwait`, env `current_kernel=kernel2 num_boot_tries=0`, bootslot log `booted kernel2 (env: current_kernel=kernel2 num_boot_tries=1) -> current_kernel=kernel2 num_boot_tries=0`, hostname <PRIVATE_NAS_HOSTNAME>, <PRIVATE_LAN_IP>, LED state 1, `/srv/data` mounted (453.4 GiB, read/write sha256 test passed), smbd up (4 procs) |
| U-Boot failover rollback | hide slot 1 `uImage` (renamed `uImage.bak`), set `current_kernel=kernel1`, reboot | Passed 2027-01-01 — 4 failed tries, U-Boot then booted the other slot; `seagate-bootslot` logged `booted kernel2 (env: current_kernel=kernel1 num_boot_tries=4) -> current_kernel=kernel2 num_boot_tries=0`; back over SSH after ~150 s; slot 1 `uImage` restored (sha256 `985167f1…`) |
| Power-cut during normal op | cut power while running, restore, confirm unattended boot | Passed 2027-01-01 — user removed and restored power; unattended boot, env `kernel2`/`0`, bootslot `tries 1 -> 0`; ext4 journal recovered both filesystems (`EXT4-fs (sda4): recovery complete`, `EXT4-fs (dm-0): recovery complete`); `/srv/data` mounted, smbd 4 procs, LED 1, hostname <PRIVATE_NAS_HOSTNAME>, <PRIVATE_LAN_IP>; fresh uptime ~54 s at first SSH check; no fs/ATA errors in dmesg |
| Recovery drill | restore stock system from independent backup | N/A — original disk retired and repurposed as a direct attachment on a server (user decision 2027-01-01); spare is the primary disk |

## Notes / issues

- Historical offline validation of the pre-fix artifacts (now replaced):
  - All five SHA-256 checksums passed. The standalone uImage header and
    payload CRCs passed, and its payload matches the build's zImage.
  - The squashfs contents extracted successfully, excluding the privileged
    `/dev/console` device node. The compressed sysupgrade passed `gzip -t`.
  - The prepared BusyBox and musl ran a SHA-256 smoke test under QEMU's
    `arm11mpcore` CPU. This does not validate the entire userspace or the
    board's kernel/drivers.
  - **Not ready for installation:** the images predate the LVM and safety
    changes. Their APK database lacks `lvm2`; the built kernel lacks
    device-mapper; their first-boot script still selects the largest
    filesystem rather than validating `vg1/lv1`.
  - **Ext4 boot blocker:** the built kernel has `CONFIG_EXT4_FS=m` and
    `CONFIG_INITRAMFS_SOURCE=""`. An ext4 root on sda3 cannot be mounted
    directly without a built-in driver or a verified initramfs that loads it.
  - **Ext4 filesystem check failed:** `e2fsck -fn` returned 4, reporting
    unset inode-bitmap padding. No repairs were made to the image.
  - The built kernel is ARMv6K, SMP, 4 KiB pages; userspace remains targeted
    at `arm1176jz-s`. The CPU smoke test is only limited compatibility evidence.
  - The stock boot-partition uImage uses load/entry `0x02000000`; the prepared
    uImage used `0x20008000` before the confirmed low-RAM handoff finding.
    The revised uImage uses stock-style staging `0x02000000` for load/entry.
    The kernel's machine descriptor
    uses ID 2776 (CNS3420VB) and ATAGS offset `0x100`. The corrected build
    passed offline validation; the complete low-address boot/address/ATAGS
    handoff remains unverified on this unit.
- Corrected rebuild and validation:
  - The MPCore toolchain and kernel compiled. Rootfs assembly found a
    base-files/dnsmasq conflict over `/etc/config/dhcp`; a first-boot UCI
    script now applies the NAS defaults without duplicate ownership.
  - The generated kernel configuration now confirms little-endian mode,
    built-in ext4 and built-in device-mapper. Little-endian selection was
    missing previously, allowing the generic config to select big-endian.
  - Newly compiled BusyBox/musl passed the ARM11 MPCore SHA-256 smoke test.
    The DHCP script passed checks using the new UCI binary under the same
    CPU emulation, including idempotence on a second run.
  - The corrected full build completed successfully. All five artifacts
    were collected into `out/` and passed the offline validator.
  - SHA-256 checksums, uImage header/payload CRCs and current zImage identity,
    gzip integrity, and all five read-only ext4 filesystem passes succeeded.
    The actual kernel ELF is ARM little-endian, soft-float EABI.
  - Extracted squashfs contains `lvm2`, Dropbear, Samba, block-mount and LuCI,
    plus the exact current safe first-boot, DHCP-client board setup and
    DHCP/DNS-disable scripts. Required storage/network drivers are built in.
  - Hardware boot, bootloader/address handoff and stock-system recovery
    remain unverified. The installer remains disabled; no NAS flashing or
    reboot was performed.
- The stock kernel uses 64 KiB pages. A temporary 64 KiB-aligned GNU tar
  executed on the NAS and preserved a test ACL and user extended attribute
  in an ext4 archive round trip. The user subsequently accepted their tested
  data backup and two-file repair. Recovery metadata and six stock-system
  images were captured and verified; a stock-system recovery drill remains
  unverified.
- Installation remains disabled; the boot chain and recovery procedure are
  not yet verified.
- Update 2026-12-31: boot chain now verified on the spare disk (see Physical
  bring-up). Original-disk installation is still disabled; it needs an
  independent restorable backup and a verified recovery procedure.

## Sysupgrade over the A/B slots — verified 2027-01-01

Implemented OpenWrt `sysupgrade` for this board using the stock slot scheme
(`docs/stock-update-mechanism.md`): `lib/upgrade/platform.sh`
(`platform_check_image`, `platform_do_upgrade`, `platform_copy_config`),
`/etc/init.d/seagate-bootslot` (boot-success hook: sets `current_kernel` to
the booted slot and `num_boot_tries` 0), `uboot-envtools` with
`/etc/fw_env.config` (`/dev/mtd1`, `/dev/mtd2`), `lib/preinit/02_sysinfo`
(board name `seagate-central`; no device tree on this board) and
`CONFIG_MTD_SPI_NOR_USE_4K_SECTORS=y` (required for the env partitions to be
writable — with 64 KiB erase blocks the MTD core forces them read-only and
`fw_setenv` fails with `Can't open /dev/mtd1: Permission denied`).

Flow tested on the unit (`sysupgrade -v /tmp/upgrade.img.gz`, image
`seagate-central-ext4-sysupgrade.img.gz`):

- on-device validation (`/usr/libexec/validate_firmware_image`):
  `fwtool_device_match: true`, `valid: true`, `allow_backup: true`
- upgrade from active slot 1 → writes slot 2: fresh ext2 on `/dev/sda2`
  (label `kernel2`) with the `uImage` file; ext4 image streamed to
  `/dev/sda4` and grown to 1.0 GiB with `resize2fs`; `/sysupgrade.tgz`
  placed in the new rootfs; `fw_setenv current_kernel kernel2
  num_boot_tries 0`; reboot
- booted slot 2: `/proc/cmdline` `console=ttyS0,38400 mem=256M
  root=/dev/sda4 rootwait`; log `seagate-bootslot: booted kernel2 (env:
  current_kernel=kernel2 num_boot_tries=1) -> current_kernel=kernel2
  num_boot_tries=0`; root fs 1.0 GiB; `/srv/data` 453.4 GiB mounted; config
  restored (hostname `<PRIVATE_NAS_HOSTNAME>`, IP <PRIVATE_LAN_IP>, `nas` Samba user,
  `[Public]` → `/srv/data/Public`, LED state 1); `/sysupgrade.tgz` consumed
- second upgrade from slot 2 → writes slot 1 (`current_kernel kernel1`);
  reboot: `/proc/cmdline` `root=/dev/sda3 rootwait`, env `current_kernel=
  kernel1 num_boot_tries=0`, `/tmp/sysinfo/board_name` = `seagate-central`
  and `model` = `Seagate Central` (fixed preinit hook), config intact,
  image re-validates `valid: true`

Two bugs from the first (failed) transition were fixed: the kernel/rootfs
split is byte-exact (`head -c` / `tail -c +N`; a sector-rounded skip had
shifted the ext4 image by 168 bytes), and `fw_setenv -l /tmp` is used
because the stage-2 ramfs has no `/run` for the default lock file.  The
first transition also needed the new kernel written to slot 1's `uImage`
file by hand, because the older 64 KiB-sector kernel could not write the
env variables.

The boot-success hook also normalises the previously stuck env state: the
unit had `current_kernel=kernel2` with `num_boot_tries` climbing every boot
(booting OpenWrt only via U-Boot's failover branch); after the first boot
of this firmware `current_kernel=kernel1`, `num_boot_tries=0`.

Also verified via the LuCI "Flash image…" dialog (user upload, 2027-01-01
10:37): the box rebooted into slot 2 (`root=/dev/sda4 rootwait`),
`seagate-bootslot` logged `booted kernel2 (env: current_kernel=kernel2
num_boot_tries=1) -> current_kernel=kernel2 num_boot_tries=0`, config
restored (hostname `<PRIVATE_NAS_HOSTNAME>`, IP <PRIVATE_LAN_IP>, Samba `nas` user +
`[Public]` → `/srv/data/Public`, `/srv/data` 453.4 GiB, root 1.0 GiB, LED 1),
`/tmp/sysinfo/board_name` = `seagate-central`, `/sysupgrade.tgz` consumed,
smbd listening on 139/445.  Both slots now carry the final build
(`4496613e…` ext4 sysupgrade).

Failover rollback tested (2027-01-01): slot 1 `uImage` renamed to
`uImage.bak`, env set to `current_kernel=kernel1 num_boot_tries=0`, reboot.
U-Boot attempted slot 1 four times (tries 1→4), then booted the opposite
slot (slot 2) per its `num_boot_tries > 3` rule; `seagate-bootslot` logged
`booted kernel2 (env: current_kernel=kernel1 num_boot_tries=4) ->
current_kernel=kernel2 num_boot_tries=0` and committed the flip. SSH was
back after ~150 s; slot 1 `uImage` restored (`985167f1…`); a normal reboot
then booted slot 2 directly (tries 1→0, log line as above with
`current_kernel=kernel2`).

## Counted reboot loop, abrupt power-cut and USB-backup hotplug fix (2027-01-01)

- Three consecutive `sync; reboot` cycles: SSH back after 89.8 s, 89.7 s and
  90.1 s. Every boot: `root=/dev/sda4 rootwait`, `current_kernel=kernel2`,
  `num_boot_tries=0` (bootslot log `num_boot_tries=1 -> 0`), hostname
  `<PRIVATE_NAS_HOSTNAME>`, <PRIVATE_LAN_IP>, LED state 1, `/srv/data` mounted (453.4 GiB,
  512 KiB random write + sha256 verified), smbd 4 procs, no fs/ATA errors.
- Abrupt power cut while running (user pulled and restored power): unattended
  boot; `EXT4-fs (sda4): recovery complete` and `EXT4-fs (dm-0): recovery
  complete`; env `kernel2`/`0`; data mounted, smbd up, LED 1, <PRIVATE_LAN_IP>;
  fresh uptime ~54 s at first SSH check.
- Bug found during these tests: `/etc/hotplug.d/block/40-seagate-backup`
  triggered on every internal SATA block event at boot (`sda`, `sda1`…`sda8`),
  logging `could not acquire backup lock` and waiting 30 s for a USB target
  (`timed out waiting for a uniquely marked USB backup destination`).
  Fixed in `openwrt/files/etc/uci-defaults/10-seagate-central`: only
  `DEVTYPE=disk` add events whose sysfs path has a `*/usb*` ancestor trigger
  the backup; `usb-backup.sh` does `mkdir -p /var/lock` first and exits quietly
  (log: `backup already running`) when the lock directory already exists.
  Updated files deployed on the running box; simulated internal `sda` add
  event produced no log line and no launch. Needs to be included in the next
  image build.

## USB VBUS power and rsync USB backup verified (2027-01-01)

The USB thumbdrive did not enumerate and its LED stayed off (no power). Root
cause: on this board **GPIOA18 (sysfs gpio 18, GPIOA chip) enables the USB port
VBUS power switch**. The stock GPL source confirms it in
`sources/GPL/initscripts/usb_on`:

```sh
echo 18 > /sys/class/gpio/export
echo out > /sys/class/gpio/gpio18/direction
echo 1 > /sys/class/gpio/gpio18/value
```

The stock sdhci init even warns that switching the SD pinmux (`GPIOA` bits 2 +
16–28) "stops USB working" because it takes GPIOA18 away from USB. Attempts
with the OTG core's DRVVBUS pin (MISC `0x14` bit 3, MISC `0x808` otgdisable
bit 10, HPRT0 PrtPwr) and plain GPIOA2/GPIOA3 toggles did nothing; GPIOA18
high powered the port immediately.

Two host-controller module gaps had to be fixed first (earlier in the day):

- `ehci-hcd` / `ehci-platform` / `ohci-hcd` / `ohci-platform` compiled into the
  image but were not packaged: nothing selected them in `packages.txt`, so
  OpenWrt's kmod override forced `CONFIG_USB_EHCI_HCD`, `USB_EHCI_HCD_PLATFORM`,
  `USB_OHCI_HCD` and `USB_OHCI_HCD_PLATFORM` to "not set" despite the kernel
  fragment's `=y`. Fixed by adding `kmod-usb-ehci`, `kmod-usb2`,
  `kmod-usb-ohci` to `openwrt/config/packages.txt` and removing the stale
  `=y` USB HCD/storage lines from `openwrt/config/kernel-cns3xxx.cfg`
  (leaving `CONFIG_USB_SUPPORT=y`). Manual `insmod` proof: `ehci-platform.0:
  USB 2.0 started, EHCI 1.00 ... irq 64, io mem 0x82000000` and
  `ohci-platform.0: Generic Platform OHCI controller ... irq 91, io mem
  0x88000000`.
- VBUS is now enabled at boot by `openwrt/files/etc/init.d/seagate-usbpower`
  (`S12seagate-usbpower`), exporting gpio 18, direction out, value 1.

Verification on the running box (2027-01-01):

1. After `echo 18 > export; out; 1`, the drive enumerated:
   `usb 1-1: new high-speed USB device number 2 using ehci-platform`,
   `scsi 2:0:0:0: Direct-Access Generic Flash Disk 1.68`,
   `sd 2:0:0:0: [sdb] 7639040 512-byte logical blocks: (3.91 GB/3.64 GiB)`,
   `sdb: sdb1`; `block info` shows `sdb1: UUID="<PRIVATE_USB_VOLUME_ID>" VERSION="FAT32"`.
2. Created `.seagate-backup-target` at the USB root, added a `fstab` mount
   stanza (`uuid <PRIVATE_USB_VOLUME_ID>`, target `/mnt/usbbackup`, enabled 1), `block mount`
   mounted it (`vfat rw`), and a simulated block `add` for `sdb` invoked
   `/etc/hotplug.d/block/40-seagate-backup`:
   `seagate-backup: USB block device sdb added, scheduling backup` →
   `seagate-backup: backup to /mnt/usbbackup/backup finished`.
3. Bug found and fixed: `rsync -a` failed on the vfat destination with exit 23
   (`rsync: [generator] failed to set permissions on
   "/mnt/usbbackup/backup/Public": Operation not permitted (1)`). `usb-backup.sh`
   now reads the destination filesystem from `/proc/mounts` and uses
   `-rt --omit-dir-times` for `vfat|msdos|exfat|ntfs|ntfs3|fuseblk`, `-a`
   otherwise. Re-run: RC 0, `backup/` holds 492 KiB including
   `Public/fixture.txt` and `mtd0-before.bin`; log line confirmed.
4. The test left the empty `.seagate-backup-target` marker and `backup/`
   directory on the user's thumbdrive; `fstab` has the `/mnt/usbbackup` entry.

At that stage the rebuilt image (kmods + `seagate-usbpower` + rsync fix +
hotplug fix) still needed flashing; `openwrt/files/etc/init.d/seagate-usbpower` covers
VBUS at boot and the kmod packages cover the HCDs.

Verified after flash (2027-01-01 13:04-13:05 UTC, LuCI "Flash image" →
`out/seagate-central-ext4-sysupgrade.img.gz` sha256 `221b10c5…75a6`):
booted the inactive slot (`root=/dev/sda3 rootwait`, env `current_kernel=kernel1
num_boot_tries=0`); `seagate-usbpower: USB VBUS enabled (GPIOA18 high)`;
`ehci-platform.0` (irq 64) and `ohci-platform.0` (irq 91) registered at 4.5-4.6 s;
`usb 1-1: new high-speed USB device number 2 using ehci-platform` at 47.2 s,
`sdb` 7639040 blocks, `sdb1`; fstab auto-mounted `/dev/sdb1` on `/mnt/usbbackup`
(vfat rw); hotplug logged `USB block device sdb added, scheduling backup` →
`backup to /mnt/usbbackup/backup finished` at 13:05:07, fully unattended.

## SMART, swap and backup restore (2027-01-01 afternoon)

- **SMART at this earlier test:** the drive shipped with SMART disabled
  (`smartctl -s on /dev/sda` → `SMART Enabled.`). Health PASSED, temperature
  31 °C. Attributes: 0
  reallocated sectors, 0 pending, 0 offline uncorrectable, 0 raw read errors,
  4 UDMA CRC errors, 1 multi-zone error, 6 G-sense errors, 107,857 load cycles
  (expected for a laptop-class disk), 624 power cycles, 743 start/stops.
  `smartctl` 7.5 and `hdparm` were in that image; `smartd` was not yet
  installed. The later update below includes and runs `smartd`.
- **Swap:** the stock swap partition `/dev/sda6` (1 GiB, UUID
  `<PRIVATE_FILESYSTEM_UUID>`) was present but disabled. Enabled
  with `uci set fstab.@swap[0].enabled=1` + `swapon`; `/sbin/block mount`
  (the boot-time fstab service) activates it, verified after `swapoff`.
  The updated first-boot setup detects the UUID of swap on `/dev/sda6` and
  creates or enables its fstab entry on fresh setups. Host tests passed; the
  change has not been verified on a fresh physical installation.
- **Restore test:** wrote 64 KiB random `Public/restore-test.bin`, ran
  `usb-backup.sh`, confirmed the copy in `/mnt/usbbackup/backup/Public/`
  (sha256 `02b349c4…`), deleted the file from `/srv/data/Public/`, copied it
  back from the backup and confirmed the same sha256. Restore verified.
- The file `restore-test.bin` is left in `/srv/data/Public` and in the backup.

## Installer selection, swap defaults and SMART monitoring update

The revised installer requires an explicit OpenWrt root partition and rejects
unreadable slot filesystems. Fresh-install swap is detected from `/dev/sda6`;
existing fstab configurations are preserved. `smartd` monitors `/dev/sda` and
logs locally after first boot. Nine host tests passed, including synthetic
ext4 slot/config extraction, swap cases and SMART default preservation.

The OpenWrt build and offline image validator passed. The ext4 sysupgrade image
contains the verified kernel, rootfs, first-boot scripts and `smartd`; its
SHA-256 is `f3438c6ab5a46643feb388fae1c441c87a8b5f62423b0546d167d9e188d9d4fe`.
The user flashed this image. Read-only SSH inspection found slot 1 booted
(`/dev/sda3`, `current_kernel=kernel1`, `num_boot_tries=0`); `smartd` was
enabled, running and monitoring `/dev/sda`, and SMART health reported PASSED.
Swap was active, `/srv/data` was mounted read-write, Samba, Avahi, LuCI and
Dropbear were running, and USB backup completion was logged. SSH, HTTP(S)
and SMB were reachable and LuCI HTTPS returned 200. No SMART alert was
generated or tested. This does not test a fresh install or the revised
reinstaller end-to-end.

On this first post-flash boot, the log reported early uninitialized-random
reads and jitterentropy initialization failures; `crng init done` appeared
at about 23 seconds. `rng_available` reported `none`. The seed service logged
that `/etc/urandom.seed` was missing at boot, then saved it later; inspection
found the file present with mode `0600`. `urandom_seed` and `urngd` were
enabled and `urngd` was running. The NAS was not rebooted during inspection,
so persistence and warnings on the next boot have not been verified. Later
initialization does not establish whether any earlier security-sensitive
values were affected.
## Disk SMART readout in LuCI: overview panel and temperature graph (2027-01-01)

The CNS3420 1-bay board has no readable temperature sensor for the CPU (no
hwmon device; the ADT7473 at I2C 0x2e does not answer even when bit-banged),
so disk temperature is the only thermal signal available.

- **Sampler:** `/usr/bin/seagate-smart-sampler` (procd service
  `/etc/init.d/seagate-smart`, `S90seagate-smart`, respawn 5 s) runs
  `smartctl -n standby -H -A /dev/sda` every `SEAGATE_SMART_INTERVAL` (20 s)
  and atomically writes `/tmp/seagate-smart.json`. Fields: `time`, `device`,
  `exit`, `standby`, `health`, `temp`, `reallocated`, `pending`,
  `uncorrectable`, `crc`, `power_on_hours`, `history` (list of
  `[epoch, temp]`, ring trimmed to `SEAGATE_SMART_MAX_POINTS`, default 120
  = 40 min). `-n standby` keeps a sleeping disk asleep; such a sample has
  `standby: true`, `temp: null` and carries health/counters over from the
  previous snapshot. `--once` takes a single sample.
- **Verification on the running NAS (2027-01-01):** sampler deployed to
  `/usr/bin` and started by `/etc/init.d/seagate-smart`; first sample
  `{"health":"PASSED","temp":28,"reallocated":0,"pending":0,"uncorrectable":0,"crc":4,"power_on_hours":2}`;
  a second sample 22 s later showed `history:[[…,28],[…,29]]`; `ubus call file
  read /tmp/seagate-smart.json` returned the snapshot (ACL works).
  A stub-`smartctl` standby sample kept `health: PASSED`, `power_on_hours: 2`,
  `crc: 4` with `temp: null`; a 4-sample run with `SEAGATE_SMART_MAX_POINTS=3`
  left exactly 3 history points (`33,29,35`) in both JSON and the
  `.history` ring file. Busybox `awk` on the device is the target shell —
  a C-style `/* */` comment inside the awk program made busybox `awk` fail
  with `awk: bad regex` and was replaced by `#`.
- **LuCI:** overview panel
  `/www/luci-static/resources/view/status/include/26_smart.js` (auto-discovered
  from the include directory by `status/index.js`; title "Disk (SMART)":
  drive + health colour, temperature, power-on hours, reallocated/pending/
  uncorrectable, UDMA CRC) and realtime graph view
  `/www/luci-static/resources/view/status/smart.js` (menu entry
  `admin/status/realtime/smart`, "Disk Temperature", order 5, ACLs
  `luci-mod-status-realtime` + `seagate-smart`, ACL file
  `/usr/share/rpcd/acl.d/seagate.json` allowing `read` on
  `/tmp/seagate-smart.json`, polling every 5 s, 120-point SVG graph).
  No LuCI package files were modified. Both JS files pass `node --check`.
  Files were copied to the running box and rpcd was reloaded; the page was
  **not yet rendered in a browser** — the browser-visible result is verified
  after the next flash.
- **Host tests:** `scripts/test-firmware-host.py` gained
  `SmartSamplerTests` (live parse, standby carry-over, ring trimming);
  12 tests pass. `validate-images.py` now checks the sampler, init script,
  menu/ACL JSON and the two JS views byte-for-byte in both squashfs and ext4
  rootfs; `build.sh` requires them in the source tree.
- **Build selection bug found while validating this image:** the first
  rebuild after the previous flash produced a rootfs without the `smartd`
  package — the kept `build/openwrt/.config` had `# CONFIG_PACKAGE_smartd is
  not set` (the image profile still lists it in `DEFAULT_PACKAGES` as
  `CONFIG_DEFAULT_smartd=y`), so even with `--keep-config` the package was
  silently dropped (validation failed with `Missing rootfs package: smartd`).
  `scripts/build.sh` now re-enables every `packages.txt` entry that the kept
  `.config` disabled or made a module, re-runs `make defconfig` when it
  changed anything, and fails the build if a listed package is still not
  selected (a profile default `CONFIG_DEFAULT_<name>=y` counts as selected).
  The sync loop was checked against a synthetic `.config` (disabled → `=y`,
  default-only → untouched, absent → appended, `=m` → `=y`).
- **Rebuilt and validated image (2027-01-01 16:31 UTC):** ext4 sysupgrade
  `b0014e22c60601cf2a07cac50e1635e48c714bb0fc810df93996632452ab1e7f`,
  kernel `c8e8a4717bd615ae5c5a9327af5f0881b579317473b0da9f89fc4e20ffd02fe5`,
  rootfs-ext4 `49f99af2fd9583f782913b96c9f71939ba700f18b2aa98558deee6bf9ca973e0`,
  rootfs-squashfs `b32c9ee916c6ba7fa944c9301083c02cb3bf12a7391b9aed3324b7cd98ce056e`,
  squashfs-sysupgrade `b555ee122ce98903ebfd6cbcf0233161b87b668ce498ee94cdd21f71c8fbf574`.
  `validate-images.py` passed, including the new byte-for-byte checks for the
  sampler, init script, menu/ACL JSON and both LuCI JS files.
- **First flash and blank-graph fix (2027-01-01 16:52 UTC):** the flashed
  image showed the overview **Disk (SMART)** panel correctly (PASSED,
  31 °C, 3 h, 0/0/0, CRC 4) and the realtime graph tab with a populated
  legend (Current 31 °C, Min 30, Max 31, Avg 30.9, Health PASSED, Samples 9,
  Window 3 min) — but the graph area was blank white. Cause: the view created
  its root with LuCI's `E('svg', …)`, which is `document.createElement('svg')`,
  an HTMLUnknownElement in the XHTML namespace; SVG children appended to it
  never render. Fixed in `smart.js`: the root is created with
  `document.createElementNS('http://www.w3.org/2000/svg', 'svg')`, and a
  `requestAnimationFrame` redraw runs after the view is attached so the first
  viewBox uses the real `clientWidth` instead of the 600 px detached fallback.
  The fixed file was copied to the running box and is served (md5
  `b930347a13749210737cb3e00e7baa08`); visual confirmation in the browser
  after a hard refresh is pending.
- **Regression test:** `scripts/test-luci-views.js` (node, no dependencies)
  runs the real `smart.js` against a small DOM stub and asserts: the svg root
  is in the SVG namespace, grid lines + a polyline with one point per sample
  are drawn, the °C label and legend values are set, the poll interval is
  5 s, `update()` redraws with more samples, an empty history shows
  "No temperature samples yet", and `26_smart.js` renders the overview table.
  It fails on the old `E('svg')` code (`svg root must be created in the SVG
  namespace`) and passes on the fix. It is invoked from
  `scripts/test-firmware-host.py` (`LuCIViewTests`, skipped when `node` is
  absent) → 13 host tests pass.
- **Rebuilt image with the graph fix (2027-01-01 17:10 UTC):** ext4 sysupgrade
  `bcf641da0b2cb98f2cff16d9ffbc18b9e7e6b0451703b71203295a55936f64b3`,
  kernel `aa8d594e23b8bc91b89f1e1e371d04d0ba79303e0d4697eb4ce0a65d6afccf04`,
  rootfs-ext4 `4fd1e4330f33f1d761b65ed2233a788ea23a2421256f547e61952c17c7db0368`,
  rootfs-squashfs `cb5e0cd12462623c00a134174fb6800e3baff9df6aa2acdcedc86eff91224489`.
  `validate-images.py` passed (new `smart.js` embedded in both rootfs images).
- **Graph colours follow the LuCI theme (2027-01-01):** the plot had a hard-coded
  white background with `#333` text, which looked wrong in the dark theme.
  The SVG root is now `background:transparent` (the shell background shows
  through) with `var(--border-color-medium, …)` for its border; grid, plot
  border and labels use the bootstrap theme's CSS variables
  (`--text-color-high`, `--text-color-medium`, `--border-color-medium`,
  `--border-color-high`) with light-theme fallbacks, so both light and dark
  schemes render legibly. `test-luci-views.js` asserts the transparent
  background, no hard-coded `#fff`/`#000` and variable-driven text colour.
- **Rebuilt image with theme-matching graph colours (2027-01-01 17:32 UTC):**
  ext4 sysupgrade `e1360b7ff1646f32c87d53b23232f6e4253dcc9fbde7a3c04323ea22d3b9ec5b`,
  kernel `4294d2f6d7f169964fe45fed302b89beb766afffbccd7be8a378dd71ef1b2893`,
  rootfs-ext4 `a509df74264c9633aed9b8319d5d30cf04ebbd8722da810ff4b05e1bd14212ea`,
  rootfs-squashfs `2a90c3db94ef55c57f9a1df5f439fcffb4615280c6750d4bff75854f11ee51b4`.
  `validate-images.py` passed.
