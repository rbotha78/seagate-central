#!/usr/bin/env python3
"""Prepare OpenWrt boot/root images for an explicitly authorized USB spare."""

import argparse
import hashlib
import importlib.util
import json
import os
import pathlib
import pwd
import re
import secrets
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile


sys.dont_write_bytecode = True


def helpers(filename):
    path = pathlib.Path(__file__).resolve().parent / filename
    spec = importlib.util.spec_from_file_location(path.stem.replace("-", "_"), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_device_file(device, partition, path):
    """Read a file from an existing ext4 root partition (read-only), or None."""
    real = device.resolve()
    node = real.parent / (real.name + str(partition))
    if not node.exists():
        raise ValueError("Root partition is unavailable: {}".format(node))
    result = subprocess.run(["debugfs", "-R", "cat " + path, str(node)],
                            capture_output=True)
    errors = [line for line in result.stderr.decode("utf-8", "replace").splitlines()
              if not re.match(r"^debugfs \d", line)]
    if result.returncode != 0:
        raise ValueError("Could not read {} from {}".format(path, node))
    if errors and not (len(errors) == 1 and
                       "File not found by ext2_lookup" in errors[0]):
        raise ValueError("Could not read {} from {}: {}".format(path, node, "; ".join(errors)))
    if errors or not result.stdout:
        return None
    return result.stdout


# OpenWrt A/B slots: (kernel partition, rootfs partition). The U-Boot env
# (current_kernel / num_boot_tries on the SPI flash, not visible from this
# host-side script) decides which slot boots; therefore both slots are
# installed with the same firmware.
SLOTS = ((1, 3), (2, 4))


def pick_old_root(device, parts, requested=None):
    """Require an explicit root partition whenever an OpenWrt slot exists."""
    roots = [part for _, part in SLOTS if part in parts and
             read_device_file(device, part, "/etc/openwrt_release")]
    if requested is not None:
        if requested not in roots:
            raise ValueError("Selected config source is not an OpenWrt root partition")
        return requested
    if roots:
        raise ValueError("OpenWrt root found; specify --config-source 3 or 4 "
                         "using the active NAS root partition")
    return None


def password_hash_field(value):
    """True for a crypt(3)-style hash ($id$salt$hash...), not empty/locked."""
    fields = value.split("$")
    return (len(fields) >= 4 and fields[1].isalnum() and len(value) >= 13 and
            not any(ord(c) < 0x20 or c == ":" for c in value))


# Files OpenWrt's sysupgrade keeps (base-files-essential + keep.d fragments);
# missing entries in the old rootfs are skipped.
KEEP_PATHS = (
    "etc/config", "etc/dropbear", "etc/shadow", "etc/passwd", "etc/group",
    "etc/hosts", "etc/inittab", "etc/profile", "etc/shells", "etc/shinit",
    "etc/sysctl.conf", "etc/rc.local", "etc/crontabs", "etc/nftables.d",
    "etc/dnsmasq.d", "etc/samba", "etc/uhttpd.crt", "etc/uhttpd.key",
    "etc/luci-uploads", "etc/udhcpc.user.d", "etc/odhcp6c.user.d", "etc/smartd.conf",
    "etc/xattr.conf", "etc/ppp/ip-up", "etc/ppp/ip-down",
    "etc/ppp/ipv6-up", "etc/ppp/ipv6-down",
)


def build_config_backup(device, workspace, partition=3):
    """Tar the config keep-list out of the selected rootfs (sysupgrade -b).

    The result is written into the new rootfs image as /sysupgrade.tgz; the
    preinit hook 80_mount_root extracts it right after mounting root, so all
    LuCI configuration (network, system, firewall, samba, dropbear, ...)
    survives a reinstall.  Returns the tar path, or None for a spare without
    an OpenWrt rootfs.
    """
    real = device.resolve()
    node = real.parent / (real.name + str(partition))
    if not node.exists():
        return None
    workspace.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=workspace) as tmp:
        dest = pathlib.Path(tmp) / "extract"
        dest.mkdir()
        result = subprocess.run(["debugfs", "-R", "rdump /etc " + str(dest), str(node)],
                                capture_output=True)
        etc = next((candidate for candidate in (dest / "etc", dest)
                    if (candidate / "config").is_dir() or (candidate / "shadow").exists()), None)
        if result.returncode != 0 or etc is None:
            return None
        output = workspace / "sysupgrade.tgz"
        with tarfile.open(output, "w:gz") as archive:
            for path in KEEP_PATHS:
                source = etc / path[len("etc/"):]
                if source.exists() or source.is_symlink():
                    archive.add(source, arcname=path, recursive=True)
        if output.stat().st_size == 0:
            return None
        return output


def _debugfs_write(image, command):
    """Run a write-mode debugfs request, raising on the usual error messages."""
    result = subprocess.run(["debugfs", "-w", "-R", command, str(image)],
                            capture_output=True, text=True)
    output = result.stdout + result.stderr
    if re.search(r"File not found|File exists|not a directory|Could not|"
                 r"Command not found|Usage:|No space left|Ext2 inode is not", output):
        raise RuntimeError("debugfs {}: {}".format(command, output.strip()))
    return output


def build_kernel_image(device, part, workspace, image_name, exported_name,
                       kernel, kernel_hash):
    """Build the ext2 image for a slot kernel partition with the new uImage."""
    image = workspace / image_name
    size = (part["end"] - part["start"] + 1) * 512
    with device.open("rb") as disk, image.open("wb") as output:
        disk.seek(part["start"] * 512)
        remaining = size
        while remaining:
            data = disk.read(min(1048576, remaining))
            if not data:
                raise ValueError("Short spare boot-partition read")
            output.write(data)
            remaining -= len(data)
    image.chmod(0o600)
    subprocess.run(["e2fsck", "-fn", str(image)], capture_output=True, text=True)
    present = subprocess.run(["debugfs", "-R", "stat /uImage", str(image)],
                             capture_output=True, text=True).stdout
    if "Inode:" in present:
        _debugfs_write(image, "rm /uImage")
    _debugfs_write(image, 'write "{}" /uImage'.format(kernel))
    subprocess.run(["e2fsck", "-fn", str(image)], capture_output=True, text=True)
    exported = workspace / exported_name
    _debugfs_write(image, 'dump /uImage "{}"'.format(exported))
    if hashlib.sha256(exported.read_bytes()).hexdigest() != kernel_hash:
        raise ValueError("Boot filesystem does not contain the prepared kernel")
    return image


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", type=pathlib.Path, required=True)
    parser.add_argument("--expected-bytes", type=int, required=True)
    parser.add_argument("--stock-report", type=pathlib.Path, required=True)
    parser.add_argument("--ssh-public-key", type=pathlib.Path, required=True)
    parser.add_argument("--workspace", type=pathlib.Path, required=True)
    parser.add_argument("--config-source", type=int, choices=(3, 4),
                        help="Active OpenWrt root partition, required for reinstalls")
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
    for name in ("boot-test.ext2.img", "boot-test2.ext2.img", "root-test.ext4.img",
                 "kernel-readback.uImage", "kernel-readback2.uImage",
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
    # Preserve account state across reinstalls: SSH host keys, config and
    # the root password hash are read from the existing OpenWrt root before
    # anything is written, so clients do not see a new host key and `passwd`
    # does not have to be re-run on every flash.  The active slot is not
    # recorded on the disk (the U-Boot env on SPI decides), so require the
    # user to select the active root partition (3 or 4). A fresh spare has
    # neither, and falls back to dropbear key generation + a random password.
    old_root = pick_old_root(args.device, parts, args.config_source)
    print("Existing OpenWrt root source: partition {}".format(
        old_root if old_root else "none (fresh spare)"), flush=True)
    preserved_keys = {}
    for key_name in ("dropbear_ed25519_host_key", "dropbear_rsa_host_key",
                     "dropbear_ecdsa_host_key"):
        blob = read_device_file(args.device, old_root, "/etc/dropbear/" + key_name) if old_root else None
        # dropbear host keys are in its own (binary) format, not PEM text.
        if blob and len(blob) > 16:
            preserved_keys[key_name] = blob
    preserved_hash = None
    old_shadow = read_device_file(args.device, old_root, "/etc/shadow") if old_root else None
    if old_shadow:
        for line in old_shadow.decode("utf-8", "replace").splitlines():
            fields = line.split(":")
            if len(fields) >= 2 and fields[0] == "root" and password_hash_field(fields[1]):
                preserved_hash = fields[1]
                break
    preserved_hostname = None
    old_system = read_device_file(args.device, old_root, "/etc/config/system") if old_root else None
    if old_system:
        for match in re.finditer(r"^\s*option\s+hostname\s+['\"]?([A-Za-z0-9-]{1,63})['\"]?\s*$",
                                 old_system.decode("utf-8", "replace"), re.M):
            preserved_hostname = match.group(1)
    print("Reinstall on existing OpenWrt root: {} SSH host key(s){}{}".format(
        len(preserved_keys),
        ", root password hash" if preserved_hash else "",
        ", hostname " + preserved_hostname if preserved_hostname else ""),
        flush=True)
    config_backup = build_config_backup(args.device, workspace, old_root) if old_root else None
    if old_root and not config_backup:
        raise ValueError("Could not back up configuration from selected root partition")
    if config_backup:
        print("Config backup for first-boot restore: {} ({} bytes)".format(
            config_backup.name, config_backup.stat().st_size), flush=True)
    else:
        print("Config backup for first-boot restore: none (fresh spare)", flush=True)
    stock.run(["ssh-keygen", "-lf", str(args.ssh_public_key)], capture_output=True, text=True)
    stock.run([sys.executable, str(root / "scripts/validate-images.py")])
    kernel = root / "out/seagate-central-kernel.uImage"
    original_root = root / "out/seagate-central-rootfs-ext4.img"
    original_hash = virtual.digest(original_root)
    kernel_hash = virtual.digest(kernel)
    workspace.mkdir(parents=True, exist_ok=True)
    root_image = workspace / "root-test.ext4.img"
    report = {"result": "preflight", "device": str(args.device), "bytes": args.expected_bytes,
              "source_root_sha256": original_hash, "kernel_sha256": kernel_hash,
              "ssh_public_key": str(args.ssh_public_key),
              "config_source_partition": old_root,
              "preserved_ssh_host_keys": sorted(preserved_keys),
              "preserved_root_password": bool(preserved_hash),
              "preserved_hostname": preserved_hostname,
              "config_backup_bytes": config_backup.stat().st_size if config_backup else 0,
              "checks": []}
    try:
        # Both A/B slots get the new kernel and rootfs: the U-Boot env on
        # SPI selects which slot boots (current_kernel), independent of the
        # disk, so a single-slot install could boot the untouched slot.
        boot1 = build_kernel_image(args.device, parts[1], workspace, "boot-test.ext2.img",
                                   "kernel-readback.uImage", kernel, kernel_hash)
        boot2 = build_kernel_image(args.device, parts[2], workspace, "boot-test2.ext2.img",
                                   "kernel-readback2.uImage", kernel, kernel_hash)

        shutil.copyfile(original_root, root_image)
        root_image.chmod(0o600)
        root_size = (parts[3]["end"] - parts[3]["start"] + 1) * 512
        if (parts[4]["end"] - parts[4]["start"] + 1) * 512 != root_size:
            raise ValueError("Slot rootfs partitions differ in size; cannot share the root image")
        if root_image.stat().st_size > root_size:
            raise ValueError("Firmware rootfs is larger than spare partition 3/4")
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
        for key_name, blob in preserved_keys.items():
            key_path = workspace / ("." + key_name + ".tmp")
            descriptor = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(blob)
            try:
                virtual.debugfs(root_image, 'write "{}" /etc/dropbear/{}'.format(key_path, key_name))
                virtual.debugfs(root_image, "set_inode_field /etc/dropbear/{} mode 0100600".format(key_name))
            finally:
                key_path.unlink()
        shadow = stock.run(["debugfs", "-R", "cat /etc/shadow", str(root_image)],
                           capture_output=True, text=True).stdout.splitlines()
        accounts = [line.split(":") for line in shadow]
        roots = [account for account in accounts if account[0] == "root"]
        if preserved_hash:
            password_hash = preserved_hash
        else:
            password_hash = stock.run(["openssl", "passwd", "-6", "-stdin"],
                                      input=secrets.token_urlsafe(48) + "\n",
                                      capture_output=True, text=True).stdout.strip()
            if not password_hash.startswith("$6$"):
                raise ValueError("Could not protect the test root password")
        if len(roots) != 1 or len(roots[0]) != 9 or not password_hash_field(password_hash):
            raise ValueError("Could not protect the test root password")
        roots[0][1] = password_hash
        shadow_path = workspace / "shadow"
        descriptor = os.open(shadow_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "w") as stream:
            stream.write("\n".join(":".join(account) for account in accounts) + "\n")
        virtual.debugfs(root_image, "rm /etc/shadow")
        virtual.debugfs(root_image, 'write "{}" /etc/shadow'.format(shadow_path))
        virtual.debugfs(root_image, "set_inode_field /etc/shadow mode 0100600")
        if config_backup:
            listing = subprocess.run(["debugfs", "-R", "ls /", str(root_image)],
                                     capture_output=True, text=True).stdout
            if "sysupgrade.tgz" in listing:
                virtual.debugfs(root_image, "rm /sysupgrade.tgz")
            virtual.debugfs(root_image, 'write "{}" /sysupgrade.tgz'.format(config_backup))
            virtual.debugfs(root_image, "set_inode_field /sysupgrade.tgz mode 0100600")
        stock.run(["e2fsck", "-fn", str(root_image)], capture_output=True, text=True)
        print("Boot/root test images prepared; SSH key access configured{}.".format(
            ", config restore armed (/sysupgrade.tgz)" if config_backup else ""),
            flush=True)
        if not args.write:
            (workspace / "preflight.json").write_text(json.dumps(report, indent=2) + "\n")
            print("No disk writes performed.")
            return
        for number, path in ((1, boot1), (2, boot2), (3, root_image), (4, root_image)):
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
