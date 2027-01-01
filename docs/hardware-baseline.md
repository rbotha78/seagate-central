# Hardware Baseline — Seagate Central (CNS3420)

Target device: **Seagate Central 1-bay NAS**, serial **<PRIVATE_DEVICE_SERIAL>**.

This document records the hardware facts the firmware is built against. The
*(confirmed)* notes come from `tools/discover-stock.sh` output captured on the
actual unit (serial <PRIVATE_DEVICE_SERIAL>); the raw log is kept out of git (see `.gitignore`).

## SoC and CPU

| Property | Value | Confirmed |
|---|---|---|
| SoC | Cavium ECONA **CNS3420** | ✓ dmesg `Machine: Seagate CNS3420 NAS` |
| CPU | Dual-core **ARM11 MPCore** (ARMv6, rev 4), SMP | ✓ cpuinfo `CPU part 0xb02` |
| Memory | **256 MB** RAM | ✓ `MemTotal: 242624 kB`, `mem=256M` |
| Stock kernel page size | **64 KiB** | ✓ `getconf PAGESIZE`, `/proc/self/smaps` |

Stock u-boot forces `mem=256M` in the kernel command line, so the firmware is
sized for a 256 MB ceiling. Keep the package set lean (no Docker/heavy UIs).
The CPU part `0xb02` identifies ARM11 MPCore, not ARM1176
([util-linux CPU table](https://kernel.googlesource.com/pub/scm/utils/util-linux/util-linux/+/01480c61e139bc37ee5df348309c2c6e9b0f63d1/sys-utils/lscpu-arm.c)).
The current userspace targets MPCore and has passed ARM11 emulation checks;
this does not validate the NAS kernel or drivers on hardware.
The proposed OpenWrt kernel configuration uses 4 KiB pages. Binaries built for
that configuration are not necessarily executable on the 64 KiB-page stock
kernel; temporary stock-side tools must be linked for 64 KiB pages.

## Storage and I/O

| Property | Value | Confirmed |
|---|---|---|
| SATA | AHCI controller, 2 ports; 1 bay populated — 2 TB Seagate Video **ST2000VM003** (4K physical sectors) | ✓ dmesg `ahci.0` |
| SPI NOR | MXIC **mx25l4005a**, 512 KB (u-boot + dual env + fs) | ✓ dmesg `spi-nor` |
| Ethernet | CNS3XXX MAC (`eth0`); MAC address stored in SPI flash | ✓ dmesg `MAC addr flash` |
| Serial console | `ttyS0` @ **38400** baud | ✓ `/proc/cmdline` |
| USB | EHCI + OHCI host controllers (platform devices); VBUS power switch enable on GPIOA18 (sysfs gpio 18, stock `/etc/init.d/usb_on`) | ✓ `ehci-platform.0` irq 64 @ 0x82000000, `ohci-platform.0` irq 91 @ 0x88000000; with GPIOA18 high a 4 GB USB thumbdrive enumerates (`usb 1-1: new high-speed USB device`, `sdb`/`sdb1` vfat) |

## Boot chain (stock)

- Bootloader: **u-boot** on SPI flash. SPI MTD map: `SPI-UBoot` (192 KB),
  `SPI-UBootEnv1` + `SPI-UBootEnv2` (**dual** env, 32 KB each),
  `SPI-FileSystem` (256 KB).
- Read-only audit of captured SPI: `mtd0` is U-Boot 2008.10-mpcore
  (Cirrus SENTINEL v1.3; SHA-256
  `37fa0b75e63b2532b28d80227af401b1d86e309402619673fc62fc2f61c53d52`).
  Disassembly at image offset `0x15048` sets board-info `arch_number=0xAD8`
  and `boot_params=0x20000100` (literal at `0x150EC`). This matches the
  observed `R1`/`R2`; `boot_params` is compiled into U-Boot, not an
  environment variable. Both saved environment copies have valid CRCs and
  contain the observed `bootcmd`/`bootargs`; they differ in redundancy state
  and `num_boot_tries`.
- Current serial `bdinfo` reports DRAM start `0x00000000`, size
  `0x10000000`, while `boot_params` is `0x20000100`, outside that reported
  bank. `md.l 0x100 0x20` returned ARM instruction words, not an ATAG list.
  **Resolved:** `0x20000000` is a hardware RAM alias of `0x00000000`. On the
  live box `md.l 0x04000000 4` and `md.l 0x24000000 4` both returned the
  uImage magic `56190527 c18fda1f bb50346b 38483100` at the same offset, so
  the high window mirrors low RAM and `r2=0x20000100` is a valid ATAGS
  pointer. Do not redirect `R2` to `0x100`.
- The captured environment's `bootcmd` is
  `scsi init;ext2load scsi 0:1 0x4000000 uImage;bootm`. It loads a `uImage`
  **file** from partition 1 into `0x04000000`; it does not reference
  `current_kernel`. Whether the firmware overrides this command is unverified.
- Both `/dev/sda1` and `/dev/sda2` are ext2 filesystems. The stock
  boot-success script refers to an initramfs kernel; the complete boot chain
  and how it uses those filesystems are not yet understood.
- **Kernel selection**: `/etc/init.d/ba-bootup-success` references
  `current_kernel` and values `kernel1`/`kernel2`. The captured value is
  `kernel1`, but its effect and mapping to disk partitions are unverified.
  `/etc/fw_env.config` exists, and `/sbin/fw_printenv` and `/sbin/fw_setenv`
  are present but were not on PATH.
- Boot args (observed): `console=ttyS0,38400 mem=256M root=/dev/sda3 rootwait`
  with `mem=256M` forced.
- The captured environment's `bootargs` instead ends in `root=/dev/sda3 rw`;
  the reason for the difference from the running kernel command line is unknown.
- The corrected kernel uImage staging address is **`0x02000000`**,
  with entry **`0x02000000`**, following the stock low-RAM staging convention.
  `CNS3XXX_HIGH_PHYS_OFFSET=n`; compatibility with the actual boot flow is
  unverified. `CNS3XXX_HIGH_PHYS_OFFSET` is disabled because the confirmed
  unit maps its 256 MiB RAM from `0x00000000`; this differs from the boot
  command's image staging address.
- The stock uImage load/entry is `0x02000000`. A later read-only audit found
  stock System RAM at `0x00000000-0x0fffffff`, with kernel code beginning at
  `0x00008000`. The restored CNS3XXX source describes a high-address RAM
  mirror. The live U-Boot reports `boot_params=0x20000100`, outside its
  reported DRAM bank; the high mirror and the proposed kernel's ATAGS/register
  handoff have not been independently verified on this unit. `/proc/atags` was
  not readable. Do not infer boot compatibility from userspace VM testing.
- The stock boot-success script can reset `num_boot_tries` and toggle
  `current_kernel` after excessive attempts. It was read, not executed;
  the captured boot command still does not establish automatic fallback.
- Stock rootfs: plain **ext4** on `/dev/sda3` (`/run/overlay` was empty on this
  unit — not overlayfs).

## Stock firmware

- Observed baseline: Linux **5.14.0-sc** (arm-sc-linux-gnueabi, GCC 11.2.0,
  built Feb 2022) — a Seagate/custom build, far newer than the original 2.6.x
  era. This project replaces it with OpenWrt 25.12 (kernel 6.12) via the
  `generic` target plus a CNS3XXX board port.
- dmesg confirms the CNS3XXX feature set this port targets: *"GPIO, LEDs, Dual
  uboot env, Ethernet, MAC addr flash, RTC, RTC log flash, SPI."*

## Discovery

Run the inventory script on the stock system to capture the exact layout:

```sh
scp tools/discover-stock.sh admin@NAS-IP:/tmp/
ssh admin@NAS-IP
sh /tmp/discover-stock.sh          # writes /tmp/seagate-discovery.log
```

Keep `/tmp/seagate-discovery.log` private; it can contain device, network, and
boot-environment details. Captures placed in `docs/*.log` are gitignored.
Before flashing, confirm:

- How `current_kernel`, the boot command, and the initramfs select a kernel.
- The kernel load/entry address and why the observed boot arguments differ
  from the stored environment.
- A safe installation and recovery procedure.