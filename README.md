# Seagate Central NAS — Modern OpenWrt Firmware

Modern firmware for the **Seagate Central 1-bay NAS** (serial <PRIVATE_DEVICE_SERIAL>), built on
the **Cavium ECONA CNS3420** SoC (dual-core ARM11 MPCore, ARMv6 SMP). It aims
to replace the stock Linux 5.14 firmware with **OpenWrt 25.12** (kernel 6.12) on
the `generic` target plus a community-style CNS3XXX board port.

## Intended features

- **SMB/CIFS** file sharing (`samba4-server`)
- **SSH** access (`dropbear`)
- **LuCI** web UI (with `luci-ssl`)
- **Avahi/Bonjour** discovery (`avahi-daemon`, `avahi-autoipd`, `avahi-utils`)
- **rsync** USB backup (`rsync`, `block-mount`, USB/storage kmods)
- Drive monitoring (`smartmontools`, `hdparm`, `usbutils`)
- Filesystem support: ext4, vfat, ntfs3, exfat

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
│   ├── patches/kernel/          # CNS3XXX kernel port (3 patches)
│   ├── files/                   # base-files (first-boot uci-defaults)
│   └── overlay/target/linux/generic/   # target profile + image device
├── scripts/
│   ├── build.sh                 # reproducible OpenWrt build
│   ├── make-images.sh           # collect images into out/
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

## Collect build artifacts

```sh
scripts/make-images.sh           # gather kernel uImage + rootfs into out/
```

Artifacts land in `out/` with `SHA256SUMS` for verification. The existing
artifacts predate the latest LVM and first-boot safety changes.

## Installation status

**Installation is disabled. Do not flash the existing images.** The observed
stock root filesystem is live, and bootloader selection and recovery
have not been verified. A kernel-slot switch alone cannot restore an
overwritten root filesystem. The captured boot command loads a `uImage` file
from partition 1, rather than a raw kernel image.

An eventual SSH installer needs a verified boot procedure and an independent,
restorable backup. If the NAS does not boot, recovery may require removing its
drive and connecting it to a computer with a powered USB-to-SATA adapter.
The NAS USB port is for external drives, not connection to a computer.

See `docs/storage-layout.md` for the observed partition map and safeguards.
On-device functionality remains unverified; see `docs/test-report.md`.