# Test Report — Seagate Central (CNS3420) Firmware

On-device verification results. Complete this after flashing via
`scripts/install-on-device.sh`. Record actual results, not just intentions.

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
| Disk backup taken | `install-on-device.sh` step 1 | ☐ |
| New firmware written to inactive slot | step 4–5 | ☐ |
| `current_kernel` switched | step 6 | ☐ |
| Stock slot preserved for rollback | verified | ☐ |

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
| Rollback drill | switch `current_kernel` back, confirm stock boots | ☐ |

## Notes / issues

_Record any deviations, workarounds, or follow-ups here._