#!/usr/bin/env bash
#
# The former in-band installer has been disabled because the stock firmware
# has a mounted root filesystem and the bootloader layout is unverified.
set -euo pipefail

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  cat <<'EOF'
Usage: scripts/install-on-device.sh

In-band installation is unavailable until a safe boot and recovery procedure
has been verified on the device. See docs/storage-layout.md.
EOF
  exit 0
fi

cat >&2 <<'EOF'
ERROR: In-band installation is disabled. No changes were made to the NAS.

The stock root filesystem is live; switching kernels alone cannot restore an
overwritten root. Bootloader selection and recovery have not been verified.
See docs/storage-layout.md before attempting installation.
EOF
exit 1
