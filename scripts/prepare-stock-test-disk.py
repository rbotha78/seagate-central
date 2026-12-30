#!/usr/bin/env python3
"""Restore stock system images to an explicitly authorized, unmounted USB spare."""

import argparse
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import stat
import struct
import subprocess
import sys
import tarfile
import uuid


SYSTEM_PARTITIONS = (1, 2, 3, 4, 5, 7)
BLOCK = 1024 * 1024


def run(command, **kwargs):
    return subprocess.run(command, check=True, **kwargs)


def digest(stream, length=None):
    result = hashlib.sha256()
    while length is None or length:
        data = stream.read(BLOCK if length is None else min(BLOCK, length))
        if not data:
            if length:
                raise ValueError("Short read while verifying an image")
            break
        result.update(data)
        if length is not None:
            length -= len(data)
    return result.hexdigest()


def expected_hash(path, filename):
    text = path.read_text().strip()
    match = re.fullmatch(r"([0-9a-f]{64})\s+\*?" + re.escape(filename), text)
    if not match:
        raise ValueError("Invalid checksum file: " + str(path))
    return match[1]


def verified_gpt(disk, sectors):
    helper = pathlib.Path(__file__).resolve().parent.parent / "tools/capture-recovery-metadata.py"
    spec = importlib.util.spec_from_file_location("seagate_recovery_metadata", helper)
    module = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(module)
    backup, header, _, entries = module.gpt_regions(disk, 1, sectors)
    alternate, _, _, secondary = module.gpt_regions(disk, backup, sectors)
    if backup != sectors - 1 or alternate != 1 or entries != secondary:
        raise ValueError("Primary and backup GPT disagree")
    return header, entries


def read_metadata(path):
    expected = expected_hash(path.with_name(path.name + ".sha256"), path.name)
    with path.open("rb") as stream:
        if digest(stream) != expected:
            raise ValueError("Recovery metadata archive checksum mismatch")
    with tarfile.open(path) as archive:
        members = archive.getmembers()
        if any(not member.isfile() or member.size > 16 * BLOCK for member in members):
            raise ValueError("Unexpected recovery archive member")
        if len({member.name for member in members}) != len(members):
            raise ValueError("Duplicate recovery archive members")
        files = {member.name: archive.extractfile(member).read() for member in members}
    manifest = {}
    for line in files["SHA256SUMS"].decode("ascii").splitlines():
        checksum, name = line.split("  ", 1)
        if name in manifest or not re.fullmatch("[0-9a-f]{64}", checksum):
            raise ValueError("Invalid recovery metadata manifest")
        manifest[name] = checksum
    if set(manifest) != set(files) - {"SHA256SUMS"}:
        raise ValueError("Incomplete recovery metadata manifest")
    for name, checksum in manifest.items():
        if hashlib.sha256(files[name]).hexdigest() != checksum:
            raise ValueError("Recovery member checksum mismatch: " + name)
    geometry = json.loads(files["geometry.json"])
    if geometry["logical_sector_bytes"] != 512:
        raise ValueError("Only captured 512-byte sector layouts are supported")
    mbr = files["gpt/protective-mbr.bin"]
    if (len(mbr) != 512 or mbr[510:] != b"\x55\xaa" or mbr[450] != 0xee or
            any(mbr[:440]) or any(mbr[462:510]) or
            struct.unpack_from("<I", mbr, 454)[0] != 1):
        raise ValueError("Unsupported stock boot-code or hybrid MBR layout")

    # Reuse the collector's CRC and bounds checks without reconstructing a 2 TB disk.
    class CapturedDisk:
        position = 0

        def seek(self, offset):
            self.position = offset

        def read(self, size):
            for name, offset in geometry["regions"].items():
                data = files[name]
                start = self.position - offset
                if 0 <= start and start + size <= len(data):
                    self.position += size
                    return data[start:start + size]
            raise ValueError("Missing captured GPT region")

    sectors = geometry["disk_sectors"]
    header, entries = verified_gpt(CapturedDisk(), sectors)
    count, stride = struct.unpack_from("<II", header, 80)
    partitions = []
    for index in range(count):
        entry = entries[index * stride:(index + 1) * stride]
        if entry[:16] == bytes(16):
            continue
        start, end, attributes = struct.unpack_from("<QQQ", entry, 32)
        if start > end or attributes:
            raise ValueError("Unsupported captured partition geometry or attributes")
        partitions.append({
            "number": index + 1, "start": start, "end": end,
            "type": str(uuid.UUID(bytes_le=entry[:16])),
            "uuid": str(uuid.UUID(bytes_le=entry[16:32])),
            "name": entry[56:128].decode("utf-16-le").rstrip("\0"),
        })
    if [part["number"] for part in partitions] != list(range(1, 9)):
        raise ValueError("Expected exactly the eight stock partitions")
    return str(uuid.UUID(bytes_le=header[56:72])), partitions


def nodes(node):
    yield node
    for child in node.get("children", []):
        yield from nodes(child)


class Target:
    def __init__(self, path, size, initial=True):
        self.path = path
        self.size = size
        self.real = path.resolve(strict=True)
        self.rdev = path.stat().st_rdev
        self.sysfs = pathlib.Path("/sys/class/block") / self.real.name
        self.sequence = (self.sysfs / "diskseq").read_text().strip()
        self.check(initial=initial)

    def check(self, initial=False):
        if (not stat.S_ISBLK(self.path.stat().st_mode) or
                self.path.resolve(strict=True) != self.real or
                self.path.stat().st_rdev != self.rdev or
                (self.sysfs / "diskseq").read_text().strip() != self.sequence):
            raise ValueError("USB target changed or was disconnected")
        result = run(["lsblk", "--json", "--tree", "--bytes", "-o",
                      "PATH,TYPE,TRAN,SIZE,RO,MOUNTPOINTS", str(self.path)],
                     capture_output=True, text=True)
        disks = json.loads(result.stdout)["blockdevices"]
        if len(disks) != 1:
            raise ValueError("Ambiguous USB target")
        disk = disks[0]
        # The USB bridge oscillates between two whole-disk enumerations 48
        # sectors apart (see the stock report bytes_note). The authorization
        # pins the smaller enumeration; accept a disk that reports up to 48
        # sectors more, but never less (images must fit the authorized size).
        size_ok = self.size <= disk["size"] <= self.size + 48 * 512
        if disk["type"] != "disk" or disk["tran"] != "usb" or not size_ok:
            raise ValueError("USB target identity/size does not match the authorization")
        if int((self.sysfs / "queue/logical_block_size").read_text()) != 512:
            raise ValueError("USB target must expose 512-byte logical sectors")
        for node in nodes(disk):
            if node["ro"] or any(node.get("mountpoints") or []):
                raise ValueError("Target is read-only, mounted or used as swap")
            if initial and node["type"] not in ("disk", "part"):
                raise ValueError("Target has active storage holders")

    def partition(self, number):
        path = self.real.with_name(self.real.name + str(number))
        if not path.is_block_device():
            raise ValueError("Missing spare partition: " + str(path))
        sysfs = pathlib.Path("/sys/class/block") / path.name
        if sysfs.resolve().parent != self.sysfs.resolve():
            raise ValueError("Partition does not belong to the authorized spare")
        return path


def lvm_options(partition):
    return ["--devices", str(partition), "--config",
            "backup { backup=0 archive=0 } devices { use_devicesfile=0 }"]


def restore_image(target, path, offset, length, expected):
    target.check(initial=True)
    if (offset < 0 or length <= 0 or offset + length > target.size or
            path.stat().st_size != length):
        raise ValueError("Image does not fit the authorized disk region")
    with target.path.open("r+b", buffering=0) as disk, path.open("rb") as source:
        disk.seek(offset)
        for data in iter(lambda: source.read(BLOCK), b""):
            if disk.write(data) != len(data):
                raise ValueError("Short disk write")
        os.fsync(disk.fileno())
        run(["blockdev", "--flushbufs", str(target.path)])
        disk.seek(offset)
        if digest(disk, length) != expected:
            raise ValueError("Spare image readback mismatch: " + path.name)


def deactivate_test_volume(target):
    target.check()
    run(["udevadm", "settle", "--timeout=30"])
    options = lvm_options(target.partition(8))
    volumes = run(["lvs", *options, "--noheadings", "-o", "vg_name,lv_name"],
                  capture_output=True, text=True).stdout.split()
    if volumes != ["vg1", "lv1"]:
        raise ValueError("Spare does not contain only the expected vg1/lv1 test volume")
    run(["vgchange", *options, "-an", "vg1"])
    run(["udevadm", "settle", "--timeout=30"])
    target.check(initial=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", type=pathlib.Path, required=True)
    parser.add_argument("--expected-bytes", type=int, required=True)
    parser.add_argument("--source", type=pathlib.Path, required=True)
    parser.add_argument("--metadata", type=pathlib.Path, required=True)
    parser.add_argument("--workspace", type=pathlib.Path, required=True)
    parser.add_argument("--erase-spare", help="Exact USB by-id basename; authorizes destruction")
    parser.add_argument("--locked", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.device.parent != pathlib.Path("/dev/disk/by-id") or not args.device.name.startswith("usb-"):
        parser.error("The target must be an explicit USB /dev/disk/by-id link")
    if args.erase_spare and args.erase_spare != args.device.name:
        parser.error("--erase-spare must exactly match the authorized device ID")
    if os.geteuid() != 0:
        parser.error("Run through sudo -A")
    if args.erase_spare and not args.locked:
        target = Target(args.device, args.expected_bytes)
        run(["udevadm", "lock", "--timeout=30", "--device=" + str(args.device), "--",
             sys.executable, str(pathlib.Path(__file__).resolve()), *sys.argv[1:], "--locked"])
        report_path = args.workspace / "report.json"
        report = json.loads(report_path.read_text())
        report["result"] = "cleanup_pending"
        report_path.write_text(json.dumps(report, indent=2) + "\n")
        # Hotplug activation can occur when the outer device lock is released.
        deactivate_test_volume(target)
        report["result"] = "passed"
        report["host_test_volume_inactive"] = True
        report_path.write_text(json.dumps(report, indent=2) + "\n")
        print("Spare stock disk prepared and verified; test volume inactive. No NAS reboot performed.")
        return
    target = Target(args.device, args.expected_bytes)
    disk_uuid, partitions = read_metadata(args.metadata)
    sectors = args.expected_bytes // 512
    partitions[-1]["end"] = sectors - 34
    if (args.expected_bytes % 512 or
            partitions[-1]["end"] - partitions[-1]["start"] < 20 * 1024 * 1024):
        raise ValueError("Spare is too small for the stock system and 8 GiB fixture")
    for left, right in zip(partitions, partitions[1:]):
        if left["end"] >= right["start"]:
            raise ValueError("Overlapping stock partition layout")
    sources = {}
    for number in SYSTEM_PARTITIONS:
        path = args.source / "sda{}.img".format(number)
        length = (partitions[number - 1]["end"] - partitions[number - 1]["start"] + 1) * 512
        expected = expected_hash(path.with_name(path.name + ".sha256"), path.name)
        if path.stat().st_size != length:
            raise ValueError("Stock image size does not match its partition: " + str(path))
        with path.open("rb") as stream:
            if digest(stream) != expected:
                raise ValueError("Stock source checksum mismatch: " + str(path))
        run(["e2fsck", "-fn", str(path)], capture_output=True, text=True)
        sources[number] = (path, length, expected)
        print("Verified stock source:", path.name, flush=True)
    groups = run(["vgs", "--readonly", "--noheadings", "-o", "vg_name"],
                 capture_output=True, text=True).stdout.split()
    if "vg1" in groups:
        raise ValueError("The host already has vg1; refusing an LVM name collision")
    report = {"result": "preflight", "device": str(args.device), "bytes": args.expected_bytes,
              "disk_uuid": disk_uuid, "partitions": partitions, "checks": []}
    args.workspace.mkdir(parents=True, exist_ok=True)
    if not args.erase_spare:
        (args.workspace / "preflight.json").write_text(json.dumps(report, indent=2) + "\n")
        print("Preflight passed; no disk writes performed.")
        return

    created_group = False
    options = None
    try:
        target.check(initial=True)
        run(["sgdisk", "--zap-all", str(args.device)])
        command = ["sgdisk", "--clear", "--disk-guid=" + disk_uuid]
        for part in partitions:
            number = str(part["number"])
            command += [
                "--new={}:{}:{}".format(number, part["start"], part["end"]),
                "--typecode={}:{}".format(number, part["type"]),
                "--partition-guid={}:{}".format(number, part["uuid"]),
                "--change-name={}:{}".format(number, part["name"]),
            ]
        run(command + [str(args.device)])
        run(["blockdev", "--rereadpt", str(args.device)])
        for number in range(1, 9):
            target.partition(number)
        for number, (path, length, expected) in sources.items():
            print("Restoring spare partition", number, flush=True)
            restore_image(target, path, partitions[number - 1]["start"] * 512, length, expected)
            report["checks"].append({"partition": number, "sha256": expected, "result": "passed"})
            print("Readback verified:", path.name, flush=True)
        target.check()
        run(["mkswap", str(target.partition(6))])
        data_partition = target.partition(8)
        options = lvm_options(data_partition)
        run(["wipefs", "--all", str(data_partition)])
        run(["pvcreate", *options, str(data_partition)])
        run(["vgcreate", *options, "vg1", str(data_partition)])
        created_group = True
        run(["lvcreate", *options, "-L", "8G", "-n", "lv1", "vg1"])
        target.check()
        seed = args.workspace / "seed"
        (seed / "Public").mkdir(parents=True, exist_ok=True)
        (seed / "anonftp/Public").mkdir(parents=True, exist_ok=True)
        (seed / "Public").chmod(0o777)
        fixture = "Disposable Seagate stock boot test data; not the original NAS files.\n"
        (seed / "Public/fixture.txt").write_text(fixture)
        features = ("none,has_journal,ext_attr,resize_inode,dir_index,filetype,extent,"
                    "flex_bg,sparse_super,large_file,huge_file,uninit_bg,dir_nlink,extra_isize")
        run(["mke2fs", "-q", "-t", "ext4", "-b", "4096", "-O", features,
             "-E", "lazy_itable_init=0,lazy_journal_init=0,nodiscard",
             "-d", str(seed), "/dev/vg1/lv1"])
        run(["debugfs", "-w", "-R", "set_inode_field / mode 040777", "/dev/vg1/lv1"],
            capture_output=True, text=True)
        run(["blockdev", "--flushbufs", "/dev/vg1/lv1"])
        run(["e2fsck", "-fn", "/dev/vg1/lv1"], capture_output=True, text=True)
        output = run(["debugfs", "-R", "cat /Public/fixture.txt", "/dev/vg1/lv1"],
                     capture_output=True, text=True).stdout
        if output != fixture:
            raise ValueError("Synthetic data fixture did not persist")
        run(["sgdisk", "--verify", str(args.device)])
        with args.device.open("rb") as disk:
            verified_gpt(disk, sectors)
        layout = json.loads(run(["sfdisk", "--json", str(args.device)],
                                capture_output=True, text=True).stdout)["partitiontable"]
        if layout["id"].lower() != disk_uuid or len(layout["partitions"]) != 8:
            raise ValueError("Restored GPT identity/count mismatch")
        for expected, actual in zip(partitions, layout["partitions"]):
            if (actual["start"] != expected["start"] or
                    actual["size"] != expected["end"] - expected["start"] + 1 or
                    actual["type"].lower() != expected["type"] or
                    actual["uuid"].lower() != expected["uuid"] or
                    actual["name"] != expected["name"]):
                raise ValueError("Restored GPT partition mismatch")
        run(["blockdev", "--flushbufs", str(args.device)])
        report["result"] = "passed"
    finally:
        if created_group:
            run(["vgchange", *options, "-an", "vg1"])
        if report["result"] != "passed":
            report["result"] = "failed"
        (args.workspace / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print("Stock images and fixture verified; awaiting post-lock volume cleanup.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, tarfile.TarError) as exc:
        print("Spare preparation failed: {}".format(exc), file=sys.stderr)
        if isinstance(exc, subprocess.CalledProcessError):
            if exc.stdout:
                print(exc.stdout, file=sys.stderr)
            if exc.stderr:
                print(exc.stderr, file=sys.stderr)
        sys.exit(1)
