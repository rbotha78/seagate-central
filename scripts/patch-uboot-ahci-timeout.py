#!/usr/bin/env python3
"""Patch the stock U-Boot's AHCI command-issue timeout.

The stock Seagate Central U-Boot (2008.10-mpcore, SPI mtd0) polls the AHCI
PxCI busy bit for at most 300 ms after issuing a command (function at
0x220c8, caller at 0x22210: instruction `mov r1, #300` at file offset
0x2221c, ARM little-endian 0xe3a01f4b).  The spare test disk (Samsung
HM500JI) needs much longer for the first command after a controller
reinit, so the stock timeout makes `scsi init` fail ("timeout exit!") and
the disk is classified as DOS; booting only worked after the volatile
RAM patch `nm 0x2221c = e3a01c4b` (mov r1, #0x4b00 = 19200 ms) at the
Whitney prompt.

This script produces a flashable replacement for the SPI-UBoot partition
(mtd0, 192 KiB) with that timeout raised permanently.  It verifies the
input image is the known stock U-Boot, patches exactly one instruction,
and reports the SHA-256 of the result.

The stock image used as input is `spi/mtd0.bin` inside the captured
recovery-metadata archive (sha256
37fa0b75e63b2532b28d80227af401b1d86e309402619673fc62fc2f61c53d52).  The
same bytes can be read from the device: `dd if=/dev/mtd0 of=mtd0.bin
bs=4096`.
"""

import argparse
import hashlib
import struct
import sys

STOCK_SHA256 = "37fa0b75e63b2532b28d80227af401b1d86e309402619673fc62fc2f61c53d52"
STOCK_SIZE = 0x30000
INSN_OFFSET = 0x2221C
STOCK_INSN = 0xE3A01F4B  # mov r1, #300      (timeout in ms)
PATCHED_INSN = 0xE3A01C4B  # mov r1, #0x4b00  (19200 ms)
DEFAULT_TIMEOUT_MS = 0x4B00


def arm_mov_r1_imm(value: int) -> int:
    """Encode `mov r1, #value` (ARMv4 rotated 8-bit immediate).

    Encoding: 0xE3A01000 | rot<<8 | imm8 with value == ROR(imm8, 2*rot).
    """
    for rot in range(16):
        shift = 2 * rot
        ror = ((value << shift) | (value >> (32 - shift))) & 0xFFFFFFFF if shift else value
        if ror <= 0xFF:
            return 0xE3A01000 | (rot << 8) | ror
    raise ValueError(f"{value} is not encodable as an ARM rotated immediate")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help="stock U-Boot image (mtd0, 192 KiB)")
    ap.add_argument("output", help="patched image to write to SPI-UBoot")
    ap.add_argument("--timeout-ms", type=int, default=DEFAULT_TIMEOUT_MS,
                    help="AHCI command wait in ms (default 19200, the value "
                         "that booted the spare)")
    args = ap.parse_args()

    data = bytearray(open(args.input, "rb").read())
    if len(data) != STOCK_SIZE:
        sys.exit(f"input size {len(data)} != expected {STOCK_SIZE} (0x30000)")
    digest = hashlib.sha256(data).hexdigest()
    if digest != STOCK_SHA256:
        sys.exit(f"input sha256 {digest} != stock {STOCK_SHA256}")

    cur = struct.unpack_from("<I", data, INSN_OFFSET)[0]
    if cur != STOCK_INSN:
        sys.exit(f"unexpected instruction at 0x{INSN_OFFSET:x}: {cur:#010x}")

    new = arm_mov_r1_imm(args.timeout_ms)
    struct.pack_into("<I", data, INSN_OFFSET, new)

    # Sanity: exactly one word differs.
    orig = open(args.input, "rb").read()
    diff = [i for i in range(0, len(data), 4) if data[i:i+4] != orig[i:i+4]]
    assert diff == [INSN_OFFSET], diff

    open(args.output, "wb").write(data)
    print(f"patched 0x{INSN_OFFSET:x}: {cur:#010x} -> {new:#010x} "
          f"(mov r1, #{args.timeout_ms})")
    print(f"output : {args.output}")
    print(f"size   : {len(data)}")
    print(f"sha256 : {hashlib.sha256(data).hexdigest()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
