# Test Report — Seagate Central (CNS3420) Firmware

On-device verification results. Installation is currently disabled; do not
flash until a safe installation and recovery procedure has been verified.
Record actual results, not just intentions.

## Build & image

| Check | Command / method | Result |
|---|---|---|
| OpenWrt build completes | `scripts/build.sh` | ☐ |
| Kernel (CNS3XXX) compiles | build log, no errors | ☐ |
| Images produced | `scripts/make-images.sh` → `out/` | ☐ |
| Checksums recorded | `out/SHA256SUMS` | ☐ |

## Install

| Check | Method | Result |
|---|---|---|
| Independent backup and restoration verified | procedure to be established | ☐ |
| Bootloader slot mapping verified | procedure to be established | ☐ |
| Safe installation procedure verified | procedure to be established | ☐ |

## Boot

| Check | Method | Result |
|---|---|---|
| NAS boots new firmware | reboot, SSH in | ☐ |
| Correct kernel (6.12) | `uname -a` | ☐ |
| Full RAM visible | `free` | ☐ |
| Data partition mounted at `/srv/data` | `mount` | ☐ |
| User data intact | spot-check files | ☐ |

## Services

| Check | Method | Result |
|---|---|---|
| SSH (dropbear) reachable | `ssh admin@NAS` | ☐ |
| LuCI web UI loads | `http://NAS/` | ☐ |
| SMB share visible from client | client browse / `smbclient -L` | ☐ |
| Avahi/Bonjour discovery | client sees NAS via mDNS | ☐ |
| rsync USB-backup job runs | plug USB, verify backup | ☐ |

## Resilience

| Check | Method | Result |
|---|---|---|
| Reboot loop (3×) | repeated reboots | ☐ |
| Power-cut during normal op | cut power, confirm boot | ☐ |
| Recovery drill | restore stock system from independent backup | ☐ |

## Notes / issues

- The stock kernel uses 64 KiB pages. A temporary 64 KiB-aligned GNU tar
  executed on the NAS and preserved a test ACL and user extended attribute
  in an ext4 archive round trip. A full backup and restore remain unverified.
- Installation remains disabled; the boot chain and recovery procedure are
  not yet verified.