# Seagate Central NAS — Modern OpenWrt Firmware

Modern firmware for the **Seagate Central 1-bay NAS** (serial <PRIVATE_DEVICE_SERIAL>), built on
the **Cavium ECONA CNS3420** SoC (dual-core ARM1176JZF-S, ARMv6 SMP). It
replaces the stock Linux 5.14 firmware with **OpenWrt 25.12** (kernel 6.12) on
the `generic` target plus a community-style CNS3XXX board port.

## Features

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
│   └── install-on-device.sh     # in-band installer (slot swap + rollback)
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

## Produce installable images

```sh
scripts/make-images.sh           # gather kernel uImage + rootfs into out/
```

Artifacts land in `out/` with `SHA256SUMS` for verification.

## Install (in-band, no serial console)

The installer writes to the **inactive** A/B boot slot over SSH, keeping the
stock slot as a rollback. It takes a full-disk `dd` backup first and never
reformats the data partition.

```sh
# 1. Inventory the stock firmware (run on the NAS) and confirm the layout:
scp tools/discover-stock.sh admin@NAS-IP:/tmp/
ssh admin@NAS-IP sh /tmp/discover-stock.sh

# 2. Flash (adjust -d / layout vars if discovery shows a different map):
scripts/install-on-device.sh -H admin@NAS-IP -d /dev/sda

# 3. Reboot to boot the new firmware:
ssh admin@NAS-IP reboot
```

## Rollback

- **Soft:** reboot, interrupt u-boot, set `current_kernel` back to the previous
  slot.
- **Hard:** restore the full-disk `dd` backup taken by the installer, or re-image
  via a USB-SATA adapter.

See `docs/storage-layout.md` for the partition map and data-preservation details,
and `docs/test-report.md` for the on-device verification checklist.