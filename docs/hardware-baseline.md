# Hardware Baseline — Seagate Central (CNS3420)

Target device: **Seagate Central 1-bay NAS**, serial **<PRIVATE_DEVICE_SERIAL>**.

This document records the hardware facts the firmware is built against. Items
marked *(verify)* must be confirmed on the actual unit by running
`tools/discover-stock.sh` over SSH before flashing.

## SoC and CPU

| Property | Value |
|---|---|
| SoC | Cavium ECONA **CNS3420** |
| CPU | Dual-core **ARM1176** (ARMv6K), SMP |
| Clock | up to ~700 MHz |
| Memory | 256–512 MB RAM *(verify)* |

Stock u-boot forces `mem=256M` in the kernel command line, so the firmware is
sized for a 256 MB ceiling even on 512 MB variants. Keep the package set lean
(no Docker/heavy UIs).

## Storage and I/O

| Property | Value |
|---|---|
| SATA | Integrated SATA II, 1 bay *(verify)* |
| USB | USB 2.0 host *(verify)* |
| Ethernet | Gigabit MAC + integrated switch *(verify)* |

## Boot chain (stock)

- Bootloader: **u-boot** (ancient stock build).
- Boot flow: u-boot loads a **uImage** kernel from a boot slot on the disk.
- **A/B slots**: two firmware copies on disk; the `current_kernel` u-boot env
  var selects which one boots. The stock slot is kept as a rollback target.
- Boot args: **ATAGS** (not device tree); u-boot forces `mem=256M`.
- Kernel load/entry address: **`0x20008000`** *(verify against stock)*.
- Stock rootfs uses **overlayfs** (e.g. `/run/overlay/overlayfs`).

## Stock firmware

- Linux **2.6.25** (very old); this project replaces it with OpenWrt 25.12
  (kernel 6.12) via the `generic` target plus a CNS3XXX board port.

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