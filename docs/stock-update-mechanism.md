# Stock firmware update mechanism (A/B slots) — decoded from the stock artifacts

Investigated 2026-12-31 from the stock partitions still on the spare
(`/dev/sda4` stock root, `/dev/sda5` Config, `/dev/sda7` Update, mounted
read-only) and from the SPI U-Boot binary (`seagate-meta/spi/mtd0.bin`,
sha256 `37fa0b75…`).

## Partitions and the A/B slots (Seagate Central, model `whitney_1bay` /
`cirrus_v1`)

| slot | kernel partition | rootfs partition |
|------|------------------|------------------|
| 1 ("kernel1") | `/dev/sda1`, ext2, label `kernel1`, holds a `uImage` **file** | `/dev/sda3`, ext4, label `Root_File_System_1` |
| 2 ("kernel2") | `/dev/sda2`, ext2, label `kernel2` | `/dev/sda4`, ext4, label `Root_File_System_2` |

State is in the U-Boot environment (SPI, dual copies): `/dev/mtd1` and
`/dev/mtd2`, 32 KiB each (`/etc/fw_env.config`: offset 0, env size 0x8000,
sector 0x1000). Relevant vars on this unit:

```
current_kernel=kernel1|kernel2
num_boot_tries=<n>
whitney_state=saved (factory default; "initiation" on first boot)
bootcmd=scsi init;ext2load scsi 0:1 0x4000000 uImage;bootm   (factory text)
bootargs=console=ttyS0,38400 mem=256M root=/dev/sda3 rw     (factory text)
netboot=0, netboot_cmd=…, model_name=cirrus_v1, …
```

Tools in stock rootfs: `/sbin/fw_printenv`, `/sbin/fw_setenv`
(u-boot env tools, config `/etc/fw_env.config`).

## U-Boot boot flow (Cirrus SENTINEL, U-Boot 2008.10-mpcore)

Disassembly of mtd0 (file offset == link address, literals in the 0x11a98
pool) shows the autoboot function (entry ≈ `0x117a8`, called from
`0x9e8`):

1. reads `bootdelay`, `whitney_state`, `netboot`, `netboot_cmd`, `bootcmd`;
   `whitney_state=initiation` is rewritten to `saved` (+ saveenv);
2. counts down `bootdelay` ("Hit any key to stop autoboot…"); any key →
   interactive prompt;
3. **increments `num_boot_tries` (+1), `setenv` + `saveenv`** — i.e. every
   boot writes the SPI environment once;
4. reads `current_kernel`, then **overrides `bootcmd`/`bootargs` in RAM**
   (not saved) with built-in strings:

   | current_kernel | bootcmd | bootargs |
   |---|---|---|
   | `kernel1` | `scsi init;ext2load scsi 0:1 0x8000000 uImage;bootm` | `console=ttyS0,38400 mem=256M root=/dev/sda3 rootwait` |
   | `kernel2` | `scsi init;ext2load scsi 0:2 0x8000000 uImage;bootm` | `console=ttyS0,38400 mem=256M root=/dev/sda4 rootwait` |

5. **failover**: if the new `num_boot_tries > 3`, the slot chosen in step 4
   is inverted (boots the slot *opposite* to `current_kernel`);
6. runs the resulting `bootcmd`; if it returns (failed boot), runs `reset`.

Notes:
- The factory `bootcmd`/`bootargs` text in flash (`0x4000000`, `rw`) is
  **never used** — step 4 replaces it in RAM on every boot. Evidence on the
  live OpenWrt box: `/proc/cmdline` is
  `console=ttyS0,38400 mem=256M root=/dev/sda3 rootwait` (the generated
  kernel1 bootargs), while the flash env still says `root=/dev/sda3 rw`.
- strings for the errors "current_kernel var got currupted too bad.." and
  "netboot env got corrupt ...handling now" exist; corrupt/absent
  `current_kernel` → falls through to `bootcmd`/reset path.

## Userspace boot-success script (`/etc/init.d/ba-bootup-success`)

```sh
max_boot_tries=3
if test $num_boot_tries -gt $max_boot_tries; then
   if test kernel2 = "$primary_kernel"; then fw_setenv current_kernel kernel1
   else                                       fw_setenv current_kernel kernel2
   fi
fi
echo "Letting uboot know initramfs kernel was successful"
fw_setenv num_boot_tries 0
```

So a successful boot (a) **commits the failover**: if U-Boot had flipped to
the other slot because `num_boot_tries > 3`, the flip is written to
`current_kernel`; and (b) resets `num_boot_tries` to 0. A slot that never
reaches userspace is abandoned after 3 tries because U-Boot starts booting
the other slot, and the old slot's boot-success script then persists the
switch back.

## Stock updater (`/usr/bin/firmware_updater` → `firmware/firmware.py`)

`firmware_updater` is a small Python script (`firmware.firmware.Firmware`,
`firmware.firmware_package.FirmwarePackage`); the web UI calls
`/usr/bin/firmware-update.sh <image>` which runs
`firmware_updater -v <img>`. Package is a gzip tar with `uImage`,
`rfs.squashfs`, `config.ser` (an old staged one is still in `/Update/local`
on `/dev/sda7`).

`Firmware._perform_upgrade()` for `cirrus_v1` / `whitney_1bay`:

1. reads `current_kernel` from `fw_printenv`;
2. picks the **inactive** slot:
   - `current_kernel == kernel2` → new = `kernel1` / `Root_File_System_1`,
     kernel device `sda1`, rfs `sda3`;
   - otherwise → `kernel2` / `Root_File_System_2`, `sda2`, `sda4`;
3. `mkfs.ext4 -O uninit_bg,flex_bg,dir_index,extent -F -q -L <label> /dev/sda{4|3}`
   and `mkfs.ext2 -q -L kernel{1|2} /dev/sda{1|2}` (wipes the target slot);
4. mounts both, copies the update's `uImage` into the kernel partition,
   mounts `rfs.squashfs` via loop and `cp -a` its contents into the new
   ext4 rootfs, also copies the `rfs.squashfs` file there;
5. `update-rc.d -f -r /mnt/<rootfs> setup-ba-nas remove`;
   `update-rc.d -r /mnt/<rootfs> ba-finish-update start 99 S .`;
6. **`fw_setenv current_kernel <new kernel>`** (flip);
7. runs `<new rootfs>/usr/sbin/ba-upgrade-finish` (if present);
8. stops services, `nohup reboot`.

Optional flash-side update: if the package carries a newer U-Boot
(`uboot_date` in config.ser vs `od -j60 -N4 /dev/mtd0`), it runs
`flashcp <uboot_file> /dev/mtd0` — i.e. the stock updater can also rewrite
SPI U-Boot.

Config/data are outside the slots: `/usr/config` config partition `/dev/sda5`,
LVM data `/dev/sda8` (`vg1/lv1` → `/Data`), plus `/Update` `/dev/sda7`;
the slots are rebuilt from the squashfs on every update. A "wipe" package
can additionally drop vg1, remove partition 8 (`parted rm 8`), or delete
private/public data.

`ba-finish-update` (added to new rootfs's rc, runs after the new slot's
first boot) does `dd if=/rfs.squashfs …` for the 2-bay (mmcblk) models and
removes itself + server DB dirs.

## What this means for OpenWrt sysupgrade

Feasible and matches the stock design:

- **slot 1** = current install (`/dev/sda1` uImage file + `/dev/sda3` ext4 root);
  **slot 2** (`/dev/sda2` ext2 + `/dev/sda4` ext4) is currently free stock
  leftovers and could be the update target (or wipe them and use as B slot).
- A custom `/lib/upgrade/platform.sh` + `fw_printenv/fw_setenv`
  (`uboot-envtools` package, `/etc/fw_env.config` = mtd1/mtd2 0x8000/0x1000)
  would implement:
  - `platform_check_image`: our sysupgrade image (uImage + squashfs),
  - `platform_do_upgrade`: write to the **inactive** slot (mkfs.ext2 kernel
    partition, mkfs.ext4 rootfs partition, populate from squashfs), inject
    `/sysupgrade.tgz` into the new rootfs for first-boot config restore,
    `fw_setenv current_kernel <new>` + `fw_setenv num_boot_tries 0`, reboot,
  - an OpenWrt boot-success hook equivalent to `ba-bootup-success`:
    `fw_setenv num_boot_tries 0` (and commit the slot actually booted).
- Bootargs come from U-Boot (`root=/dev/sda3` or `/dev/sda4`, `rootwait`) —
  both match the slot choice, and the OpenWrt kernel handles `rootwait`.

## Live-unit caveat found while investigating

The OpenWrt box is currently booting through U-Boot's **failover** branch:

```
# on the box (via cat /dev/mtd1|strings | grep)
current_kernel=kernel2
num_boot_tries=12          (increments every boot: OpenWrt has no boot-success script)
# /proc/cmdline
console=ttyS0,38400 mem=256M root=/dev/sda3 rootwait
```

`current_kernel=kernel2` + `num_boot_tries > 3` → U-Boot inverts to kernel1 →
boots `/dev/sda1` uImage with `root=/dev/sda3 rootwait` (OpenWrt) — which is
why it boots. This is fragile: it depends on `current_kernel` staying
`kernel2` in flash and on the counter always being > 3 (it also writes the
SPI env on every boot). If a boot ever happens with `num_boot_tries <= 3`
(e.g. becomes 0 through wraparound or an `fw_setenv num_boot_tries 0`),
U-Boot would boot the kernel2 slot = `/dev/sda2` stock uImage +
`root=/dev/sda4` (stock leftover root), not OpenWrt.

Until the OpenWrt boot-success hook exists, do **not** reset
`num_boot_tries` while `current_kernel=kernel2`. To normalise state one
should: `fw_setenv current_kernel kernel1` **and** `fw_setenv num_boot_tries 0`
(both in the same env write), so U-Boot boots slot 1 by the normal branch.

## Implemented in OpenWrt (2027-01-01)

- `lib/upgrade/platform.sh`: image check (gzip uImage + ext4 rootfs) and
  `platform_do_upgrade` to the inactive slot, byte-exact uImage/rootfs
  split, plus `platform_copy_config` putting `sysupgrade.tgz` in the new
  rootfs.
- `/etc/init.d/seagate-bootslot` = `ba-bootup-success`: records the booted
  slot and clears `num_boot_tries` (single `fw_setenv -s -` transaction).
- `uboot-envtools` + `/etc/fw_env.config` (mtd1/mtd2, 0x8000 env, 0x1000
  sector); `lib/preinit/02_sysinfo` supplies board name `seagate-central`.
- Kernel: `CONFIG_MTD_SPI_NOR_USE_4K_SECTORS=y` is required — with the
  default 64 KiB erase blocks the MTD core forces the 32 KiB env partitions
  read-only ("doesn't end on an erase/write block -- force read-only") and
  `fw_setenv` fails with `Can't open /dev/mtd1: Permission denied`.
- `fw_setenv`'s default lock dir is `/run`, which does not exist in the
  stage-2 ramfs: pass `-l /tmp`.

The stuck live state described in the caveat above (`current_kernel=kernel2`,
`num_boot_tries` growing) was normalised by the first boot of this firmware:
`current_kernel=kernel1`, `num_boot_tries=0`.  The two-hop upgrade test
(slot 1 → slot 2 → slot 1) is recorded in `docs/test-report.md`.
