#!/usr/bin/env python
"""Run as root on the stock NAS; stream recovery metadata as a tar archive."""

import hashlib
import io
import json
import os
import struct
import subprocess
import sys
import tarfile
import tempfile
import zlib


def read_exact(stream, offset, size):
    stream.seek(offset)
    data = stream.read(size)
    if len(data) != size:
        raise ValueError("short device read")
    return data


def gpt_regions(disk, lba, sectors):
    header = read_exact(disk, lba * 512, 512)
    if header[:8] != b"EFI PART":
        raise ValueError("GPT signature missing")
    size, crc = struct.unpack_from("<II", header, 12)
    if not 92 <= size <= 512:
        raise ValueError("invalid GPT header size")
    checked = header[:16] + b"\0" * 4 + header[20:size]
    if zlib.crc32(checked) & 0xffffffff != crc:
        raise ValueError("GPT header CRC mismatch")
    current, alternate = struct.unpack_from("<QQ", header, 24)
    entries_lba, count, stride, entries_crc = struct.unpack_from("<QIII", header, 72)
    length = count * stride
    if (current != lba or alternate >= sectors or not length or
            length > 16 * 1024 * 1024 or stride < 128 or
            entries_lba * 512 + length > sectors * 512):
        raise ValueError("invalid GPT geometry")
    entries = read_exact(disk, entries_lba * 512, length)
    if zlib.crc32(entries) & 0xffffffff != entries_crc:
        raise ValueError("GPT entry CRC mismatch")
    return alternate, header, entries_lba, entries


def collect():
    if os.getuid() != 0:
        raise ValueError("root required")
    with open("/sys/class/block/sda/queue/logical_block_size") as stream:
        if int(stream.read()) != 512:
            raise ValueError("expected 512-byte logical sectors")
    with open("/sys/class/block/sda/size") as stream:
        sectors = int(stream.read())
    result = {}
    geometry = {"logical_sector_bytes": 512, "disk_sectors": sectors,
                "regions": {}, "system_partition_images_included": False}
    with open("/dev/sda", "rb") as disk:
        result["gpt/protective-mbr.bin"] = read_exact(disk, 0, 512)
        geometry["regions"]["gpt/protective-mbr.bin"] = 0
        backup, primary, entries_lba, entries = gpt_regions(disk, 1, sectors)
        alternate, secondary, secondary_lba, secondary_entries = gpt_regions(
            disk, backup, sectors)
        if alternate != 1 or backup != sectors - 1 or entries != secondary_entries:
            raise ValueError("primary and backup GPT disagree")
        for name, data, offset in (
                ("primary-header", primary, 512),
                ("primary-entries", entries, entries_lba * 512),
                ("backup-header", secondary, backup * 512),
                ("backup-entries", secondary_entries, secondary_lba * 512)):
            path = "gpt/" + name + ".bin"
            result[path] = data
            geometry["regions"][path] = offset
    for number in range(4):
        with open("/sys/class/mtd/mtd%d/size" % number) as stream:
            size = int(stream.read())
        with open("/dev/mtd%d" % number, "rb") as stream:
            data = stream.read(size)
        if len(data) != size:
            raise ValueError("short SPI flash read")
        result["spi/mtd%d.bin" % number] = data
    for source in ("/proc/partitions", "/proc/mounts", "/proc/mtd",
                   "/proc/cmdline", "/etc/fw_env.config", "/etc/lvm/backup/vg1"):
        with open(source, "rb") as stream:
            result["captured" + source] = stream.read()
    fd, path = tempfile.mkstemp(prefix="seagate-vgcfgbackup-", dir="/tmp")
    os.close(fd)
    try:
        process = subprocess.Popen(
            ["/sbin/vgcfgbackup", "-f", path, "vg1"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        status, errors = process.communicate()
        with open(path, "rb") as stream:
            data = stream.read()
        if process.returncode or b"physical_volumes" not in data or b"logical_volumes" not in data:
            raise ValueError("LVM metadata export failed: %r %r" % (status, errors))
    finally:
        os.unlink(path)
    result["lvm/vg1-current.txt"] = data
    result["lvm/vgcfgbackup-stderr.txt"] = errors
    result["geometry.json"] = json.dumps(geometry, sort_keys=True, indent=2).encode("ascii")
    result["README.txt"] = (
        b"Metadata capture only, not a complete recovery backup.\n"
        b"GPT CRCs validated; offsets are recorded in geometry.json.\n"
        b"SPI capture must not be written back without a verified procedure.\n"
        b"Mounted stock system partitions still require consistent images.\n")
    result["SHA256SUMS"] = b"".join(
        (hashlib.sha256(data).hexdigest() + "  " + name + "\n").encode("ascii")
        for name, data in sorted(result.items()))
    return result


def main():
    captured = collect()
    output = getattr(sys.stdout, "buffer", sys.stdout)
    archive = tarfile.open(fileobj=output, mode="w|")
    try:
        for name, data in sorted(captured.items()):
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            entry.mode = 0o600
            archive.addfile(entry, io.BytesIO(data))
    finally:
        archive.close()


if __name__ == "__main__":
    try:
        main()
    except (OSError, IOError, ValueError, tarfile.TarError) as exc:
        sys.stderr.write("Recovery metadata capture failed: %r\n" % exc)
        sys.exit(1)
