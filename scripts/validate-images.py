#!/usr/bin/env python3
"""Validate prepared images offline; this does not prove on-device boot."""

import gzip
import hashlib
import os
import pathlib
import pwd
import struct
import subprocess
import sys
import tempfile
import zlib


def require(condition, message):
    if not condition:
        raise ValueError(message)


def config(path):
    return dict(line.split("=", 1) for line in path.read_text().splitlines()
                if line.startswith("CONFIG_") and "=" in line)


def resolve_build(root):
    """Locate the OpenWrt build tree on the container or the host.

    The repo's build/openwrt symlink is written for one environment (e.g.
    <PRIVATE_LOCAL_PATH> inside the container), so it may dangle where the script
    is invoked (e.g. on the host with the tree at ~/Development/hermes/...).
    """
    candidates = [root / "build/openwrt"]
    override = os.environ.get("SEAGATE_BUILD_DIR")
    if override:
        candidates.append(pathlib.Path(override))
    candidates.append(pathlib.Path.home() / "Development/hermes/seagate-build/openwrt")
    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user:
        try:
            candidates.append(pathlib.Path(pwd.getpwnam(sudo_user).pw_dir) /
                              "Development/hermes/seagate-build/openwrt")
        except KeyError:
            pass
    candidates.append(pathlib.Path("<PRIVATE_LOCAL_PATH>"))
    for candidate in candidates:
        try:
            if ((candidate / ".config").is_file() and
                    (candidate / "staging_dir/host/bin/unsquashfs4").exists()):
                return candidate
        except OSError:
            pass
    raise ValueError("OpenWrt build tree not found; looked for a configured "
                     "tree in: " + ", ".join(str(c) for c in candidates))


def main():
    root = pathlib.Path(__file__).resolve().parent.parent
    build = resolve_build(root)
    output = root / "out"
    target_config = config(build / ".config")
    require(target_config.get("CONFIG_CPU_TYPE") == '"mpcore"',
            "Build is not configured for ARM11 MPCore")
    require(target_config.get("CONFIG_PACKAGE_lvm2") == "y",
            "LVM userspace is not selected")
    kernel = build / "build_dir/target-arm_mpcore_musl_eabi/linux-generic_generic"
    configs = list(kernel.glob("linux-*/.config"))
    require(len(configs) == 1, "Expected one current kernel configuration")
    settings = config(configs[0])
    for name in ("ARCH_CNS3XXX", "MACH_SEAGATE_CENTRAL", "CPU_V6K",
                 "CPU_LITTLE_ENDIAN", "SMP",
                 "ATAGS", "EFI_PARTITION", "EXT4_FS", "BLK_DEV_DM",
                 "SATA_AHCI_PLATFORM", "CNS3XXX_ETH"):
        require(settings.get("CONFIG_" + name) == "y",
                name + " is not built into the kernel")

    checked_names = set()
    for line in (output / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split("  ", 1)
        require(pathlib.Path(name).name == name, "Unexpected checksum path")
        with (output / name).open("rb") as stream:
            actual = hashlib.sha256()
            for data in iter(lambda: stream.read(1024 * 1024), b""):
                actual.update(data)
        require(actual.hexdigest() == digest, "Checksum mismatch: " + name)
        checked_names.add(name)
    require({"seagate-central-kernel.uImage", "seagate-central-rootfs-ext4.img",
             "seagate-central-rootfs-squashfs.img",
             "seagate-central-ext4-sysupgrade.img.gz",
             "seagate-central-squashfs-sysupgrade.img"} <= checked_names,
            "Required artifacts are missing from SHA256SUMS")
    image = (output / "seagate-central-kernel.uImage").read_bytes()
    require(len(image) >= 64, "Truncated uImage")
    header = struct.unpack(">7I4B32s", image[:64])
    checked_header = image[:4] + bytes(4) + image[8:64]
    require(header[0] == 0x27051956, "Invalid uImage magic")
    require(zlib.crc32(checked_header) & 0xffffffff == header[1],
            "uImage header CRC mismatch")
    require(len(image) == 64 + header[3], "uImage size mismatch")
    require(zlib.crc32(image[64:]) & 0xffffffff == header[6],
            "uImage payload CRC mismatch")
    require(image[64:] == (kernel / "zImage").read_bytes(),
            "uImage does not contain the current build's kernel")
    require(header[4:6] == (0x02000000, 0x02000000),
            "uImage addresses do not match the current device profile")
    subprocess.run(["e2fsck", "-fn", str(output / "seagate-central-rootfs-ext4.img")],
                   check=True)
    subprocess.run(["gzip", "-t", str(output / "seagate-central-ext4-sysupgrade.img.gz")],
                   check=True)
    with gzip.open(output / "seagate-central-ext4-sysupgrade.img.gz", "rb") as upgrade:
        upgrade_header = upgrade.read(64)
        require(len(upgrade_header) == 64, "Truncated sysupgrade uImage header")
        upgrade_fields = struct.unpack(">7I4B32s", upgrade_header)
        require(upgrade_fields[0] == 0x27051956 and
                upgrade_fields[3] == header[3] and
                upgrade.read(upgrade_fields[3]) == image[64:],
                "Sysupgrade does not contain the current kernel")
        with (output / "seagate-central-rootfs-ext4.img").open("rb") as rootfs:
            for block in iter(lambda: rootfs.read(1024 * 1024), b""):
                require(upgrade.read(len(block)) == block,
                        "Sysupgrade does not contain the current ext4 rootfs")
    with tempfile.TemporaryDirectory(prefix="seagate-image-check-") as temporary:
        extracted = pathlib.Path(temporary) / "root"
        subprocess.run([
            str(build / "staging_dir/host/bin/unsquashfs4"),
            "-no-progress", "-excludes", "-d", str(extracted),
            str(output / "seagate-central-rootfs-squashfs.img"), "dev/console",
        ], check=True)
        packages = (extracted / "lib/apk/db/installed").read_text()
        for name in ("lvm2", "dropbear", "samba4-server", "block-mount", "luci", "smartd"):
            require("\nP:" + name + "\n" in "\n" + packages,
                    "Missing rootfs package: " + name)
        for name in ("usr/sbin/smartd", "etc/init.d/smartd"):
            path = extracted / name
            require(path.is_file() and os.access(path, os.X_OK),
                    "Missing executable: " + name)
            ext4_content = subprocess.run(
                ["debugfs", "-R", "cat /" + name, str(output / "seagate-central-rootfs-ext4.img")],
                check=True, capture_output=True).stdout
            require(ext4_content == path.read_bytes(),
                    "Ext4 rootfs does not contain current executable: " + name)
        for name in ("etc/uci-defaults/09-seagate-fstab-state",
                     "etc/uci-defaults/10-seagate-central",
                     "lib/functions/seagate.sh",
                     "lib/functions/seagate-swap.sh",
                     "etc/uci-defaults/13-seagate-smartd",
                     "etc/board.d/01-seagate-network",
                     "etc/uci-defaults/11-seagate-dhcp"):
            expected = (root / "openwrt/files" / name).read_bytes()
            require((extracted / name).read_bytes() == expected,
                    "Rootfs does not contain current configuration: " + name)
            ext4_content = subprocess.run(
                ["debugfs", "-R", "cat /" + name, str(output / "seagate-central-rootfs-ext4.img")],
                check=True, capture_output=True).stdout
            require(ext4_content == expected,
                    "Ext4 rootfs does not contain current configuration: " + name)
    print("Offline image validation passed. On-device testing of this build is still required.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print("Image validation failed: {}".format(exc), file=sys.stderr)
        sys.exit(1)
