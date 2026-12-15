# Hardware Baseline — Seagate Central (CNS3420)

Target device: **Seagate Central 1-bay NAS**, serial **<PRIVATE_DEVICE_SERIAL>**.

This document records the hardware facts the firmware is built against. The
*(confirmed)* notes come from `tools/discover-stock.sh` output captured on the
actual unit (serial <PRIVATE_DEVICE_SERIAL>); the raw log is kept out of git (see `.gitignore`).

## SoC and CPU

| Property | Value | Confirmed |
|---|---|---|
| SoC | Cavium ECONA **CNS3420** | ✓ dmesg `Machine: Seagate CNS3420 NAS` |
| CPU | Dual-core **ARM1176JZF-S** (ARMv6, rev 4), SMP | ✓ cpuinfo `CPU part 0xb02` |
| Memory | **256 MB** RAM | ✓ `MemTotal: 242624 kB`, `mem=256M` |

Stock u-boot forces `mem=256M` in the kernel command line, so the firmware is
sized for a 256 MB ceiling. Keep the package set lean (no Docker/heavy UIs).

## Storage and I/O

| Property | Value | Confirmed |
|---|---|---|
| SATA | AHCI controller, 2 ports; 1 bay populated — 2 TB Seagate Video **ST2000VM003** (4K physical sectors) | ✓ dmesg `ahci.0` |
| SPI NOR | MXIC **mx25l4005a**, 512 KB (u-boot + dual env + fs) | ✓ dmesg `spi-nor` |
| Ethernet | CNS3XXX MAC (`eth0`); MAC address stored in SPI flash | ✓ dmesg `MAC addr flash` |
| Serial console | `ttyS0` @ **38400** baud | ✓ `/proc/cmdline` |
| USB | USB host (usbcore registered) | ✓ dmesg |

## Boot chain (stock)

- Bootloader: **u-boot** on SPI flash. SPI MTD map: `SPI-UBoot` (192 KB),
  `SPI-UBootEnv1` + `SPI-UBootEnv2` (**dual** env, 32 KB each),
  `SPI-FileSystem` (256 KB).
- Boot flow: u-boot loads a **uImage** kernel from a boot slot on the disk.
- **A/B slots**: `current_kernel` = `kernel1`/`kernel2` selects the boot slot
  (see `/etc/init.d/ba-bootup-success`); the inactive slot is the rollback
  target. Env tooling: `/etc/fw_env.config` present (`fw_printenv`/`fw_setenv`).
- Boot args (observed): `console=ttyS0,38400 mem=256M root=/dev/sda3 rootwait`
  — **ATAGS** (not device tree); `mem=256M` forced.
- Kernel load/entry address: **`0x20008000`** (CNS3XXX_HIGH_PHYS_OFFSET).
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

Send `/tmp/seagate-discovery.log` back and fold the results into this file and
`docs/storage-layout.md` before flashing. Key things to confirm:

- `current_kernel` value and its meaning (which slot is A vs B).
- Partition map (`fdisk -l`, `blkid`) and which partition is user data.
- u-boot load/entry addresses and `bootargs`.
- RAM size (`free`, `/proc/meminfo`).