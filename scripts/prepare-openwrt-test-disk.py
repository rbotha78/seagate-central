#!/usr/bin/env python3
"""Prepare OpenWrt boot/root images for an explicitly authorized USB spare."""

import argparse
import importlib.util
import json
import os
import pathlib
import pwd
import secrets
import shutil
import struct
import subprocess
import sys


sys.dont_write_bytecode = True


def helpers(filename):
    path = pathlib.Path(__file__).resolve().parent / filename
    spec = importlib.util.spec_from_file_location(path.stem.replace("-", "_"), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", type=pathlib.Path, required=True)
    parser.add_argument("--expected-bytes", type=int, required=True)
    parser.add_argument("--stock-report", type=pathlib.Path, required=True)
    parser.add_argument("--ssh-public-key", type=pathlib.Path, required=True)
    parser.add_argument("--workspace", type=pathlib.Path, required=True)
    parser.add_argument("--write", help="Exact authorized USB by-id basename")
    parser.add_argument("--locked", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    root = pathlib.Path(__file__).resolve().parent.parent
    workspace = args.workspace.resolve()
    owner = int(os.environ.get("SUDO_UID", str(os.getuid())))
    home = pathlib.Path(pwd.getpwuid(owner).pw_dir).resolve()
    if (workspace == home or not workspace.is_relative_to(home) or
            workspace.is_relative_to(root)):
        parser.error("Use a private workspace under your home, outside the repository")
    for name in ("boot-test.ext2.img", "root-test.ext4.img", "kernel-readback.uImage",
                 "shadow", "preflight.json", "report.json"):
        if (workspace / name).is_symlink():
            parser.error("Refusing a symlinked workspace output: " + name)
    if args.device.parent != pathlib.Path("/dev/disk/by-id") or not args.device.name.startswith("usb-"):
        parser.error("Use an explicit USB /dev/disk/by-id link")
    if args.write and args.write != args.device.name:
        parser.error("--write must exactly match the authorized device ID")
    if os.geteuid() != 0:
        parser.error("Run through sudo -A")
    stock = helpers("prepare-stock-test-disk.py")
    virtual = helpers("test-virtual-firmware.py")
    if args.write and not args.locked:
        target = stock.Target(args.device, args.expected_bytes, initial=False)
        stock.deactivate_test_volume(target)
        stock.run(["udevadm", "lock", "--timeout=30", "--device=" + str(args.device), "--",
                   sys.executable, str(pathlib.Path(__file__).resolve()), *sys.argv[1:], "--locked"])
        report_path = workspace / "report.json"
        report = json.loads(report_path.read_text())
        report["result"] = "cleanup_pending"
        report_path.write_text(json.dumps(report, indent=2) + "\n")
        stock.deactivate_test_volume(target)
        stock.run(["blockdev", "--flushbufs", str(args.device)])
        report["result"] = "passed"
        report["host_test_volume_inactive"] = True
        report_path.write_text(json.dumps(report, indent=2) + "\n")
        print("OpenWrt spare prepared, readback-verified, unmounted and inactive. No NAS reboot performed.")
        return

    target = stock.Target(args.device, args.expected_bytes, initial=False)
    stock_report = json.loads(args.stock_report.read_text())
    if (stock_report["result"] != "passed" or stock_report["device"] != str(args.device) or
            stock_report["bytes"] != args.expected_bytes):
        raise ValueError("Stock preparation report does not match this spare")
    sectors = args.expected_bytes // 512
    with args.device.open("rb") as disk:
        header, entries = stock.verified_gpt(disk, sectors)
    stride = struct.unpack_from("<I", header, 84)[0]
    for part in stock_report["partitions"]:
        entry = entries[(part["number"] - 1) * stride:part["number"] * stride]
        if struct.unpack_from("<QQ", entry, 32) != (part["start"], part["end"]):
            raise ValueError("Spare partition boundaries changed")
    parts = {part["number"]: part for part in stock_report["partitions"]}
    if set(parts) != set(range(1, 9)):
        raise ValueError("Spare must have the prepared eight-partition layout")
    stock.run(["ssh-keygen", "-lf", str(args.ssh_public_key)], capture_output=True, text=True)
    stock.run([sys.executable, str(root / "scripts/validate-images.py")])
    kernel = root / "out/seagate-central-kernel.uImage"
    original_root = root / "out/seagate-central-rootfs-ext4.img"
    original_hash = virtual.digest(original_root)
    kernel_hash = virtual.digest(kernel)
    workspace.mkdir(parents=True, exist_ok=True)
    boot_image = workspace / "boot-test.ext2.img"
    root_image = workspace / "root-test.ext4.img"
    report = {"result": "preflight", "device": str(args.device), "bytes": args.expected_bytes,
              "source_root_sha256": original_hash, "kernel_sha256": kernel_hash,
              "ssh_public_key": str(args.ssh_public_key), "checks": []}
    try:
        boot_size = (parts[1]["end"] - parts[1]["start"] + 1) * 512
        with args.device.open("rb") as disk, boot_image.open("wb") as output:
            disk.seek(parts[1]["start"] * 512)
            remaining = boot_size
            while remaining:
                data = disk.read(min(stock.BLOCK, remaining))
                if not data:
                    raise ValueError("Short spare boot-partition read")
                output.write(data)
                remaining -= len(data)
        boot_image.chmod(0o600)
        stock.run(["e2fsck", "-fn", str(boot_image)], capture_output=True, text=True)
        virtual.debugfs(boot_image, "rm /uImage")
        virtual.debugfs(boot_image, 'write "{}" /uImage'.format(kernel))
        stock.run(["e2fsck", "-fn", str(boot_image)], capture_output=True, text=True)
        exported = workspace / "kernel-readback.uImage"
        virtual.debugfs(boot_image, 'dump /uImage "{}"'.format(exported))
        if virtual.digest(exported) != kernel_hash:
            raise ValueError("Boot filesystem does not contain the prepared kernel")

        shutil.copyfile(original_root, root_image)
        root_image.chmod(0o600)
        root_size = (parts[3]["end"] - parts[3]["start"] + 1) * 512
        if root_image.stat().st_size > root_size:
            raise ValueError("Firmware rootfs is larger than spare partition 3")
        with root_image.open("r+b") as stream:
            stream.truncate(root_size)
        stock.run(["resize2fs", str(root_image)], capture_output=True, text=True)
        repair = subprocess.run(["e2fsck", "-fy", str(root_image)],
                                capture_output=True, text=True)
        if repair.returncode not in (0, 1):
            raise subprocess.CalledProcessError(repair.returncode, repair.args,
                                                output=repair.stdout, stderr=repair.stderr)
        stock.run(["e2fsck", "-fn", str(root_image)], capture_output=True, text=True)
        virtual.debugfs(root_image, 'write "{}" /etc/dropbear/authorized_keys'.format(args.ssh_public_key))
        virtual.debugfs(root_image, "set_inode_field /etc/dropbear/authorized_keys mode 0100600")
        shadow = stock.run(["debugfs", "-R", "cat /etc/shadow", str(root_image)],
                           capture_output=True, text=True).stdout.splitlines()
        accounts = [line.split(":") for line in shadow]
        roots = [account for account in accounts if account[0] == "root"]
        password_hash = stock.run(["openssl", "passwd", "-6", "-stdin"],
                                  input=secrets.token_urlsafe(48) + "\n",
                                  capture_output=True, text=True).stdout.strip()
        if len(roots) != 1 or len(roots[0]) != 9 or not password_hash.startswith("$6$"):
            raise ValueError("Could not protect the test root password")
        roots[0][1] = password_hash
        shadow_path = workspace / "shadow"
        descriptor = os.open(shadow_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "w") as stream:
            stream.write("\n".join(":".join(account) for account in accounts) + "\n")
        virtual.debugfs(root_image, "rm /etc/shadow")
        virtual.debugfs(root_image, 'write "{}" /etc/shadow'.format(shadow_path))
        virtual.debugfs(root_image, "set_inode_field /etc/shadow mode 0100600")
        stock.run(["e2fsck", "-fn", str(root_image)], capture_output=True, text=True)
        print("Boot/root test images prepared; SSH key access configured.", flush=True)
        if not args.write:
            (workspace / "preflight.json").write_text(json.dumps(report, indent=2) + "\n")
            print("No disk writes performed.")
            return
        for number, path in ((1, boot_image), (3, root_image)):
            expected = virtual.digest(path)
            print("Writing and verifying spare partition", number, flush=True)
            stock.restore_image(target, path, parts[number]["start"] * 512,
                                path.stat().st_size, expected)
            report["checks"].append({"partition": number, "result": "passed", "sha256": expected})
            print("PASS: spare partition", number, flush=True)
        with args.device.open("rb") as disk:
            final_header, final_entries = stock.verified_gpt(disk, sectors)
        if header != final_header or entries != final_entries:
            raise ValueError("Spare GPT changed during firmware preparation")
        report["result"] = "passed"
    finally:
        if virtual.digest(original_root) != original_hash or virtual.digest(kernel) != kernel_hash:
            raise ValueError("Original firmware artifacts changed")
        if args.write:
            if report["result"] != "passed":
                report["result"] = "failed"
            (workspace / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print("OpenWrt boot/root writes verified; awaiting post-lock cleanup.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print("OpenWrt spare preparation failed: {}".format(exc), file=sys.stderr)
        if isinstance(exc, subprocess.CalledProcessError):
            if exc.stdout:
                print(exc.stdout, file=sys.stderr)
            if exc.stderr:
                print(exc.stderr, file=sys.stderr)
        sys.exit(1)
