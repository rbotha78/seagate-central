#!/usr/bin/env python3
"""Test NAS userspace on RealView ARM11, not the CNS3420 kernel or bootloader."""

import argparse
import hashlib
import http.cookiejar
import json
import os
import pathlib
import re
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import time
import urllib.request
import urllib.parse


FIXTURE = b"Seagate virtual firmware data-volume fixture\n"
BOOTSTRAP = """#!/bin/sh
model=$(tr -d '\\000' < /sys/firmware/devicetree/base/model)
case "$model" in
    'ARM RealView Emulation Baseboard with ARM11MPCore Rev B') ;;
    *) echo "Virtual test: refusing disk setup on another board" >&2; exit 1 ;;
esac
mkdir -p /tmp/lvm || exit 1
[ -b /dev/mmcblk0p2 ] || exit 1
pvcreate /dev/mmcblk0p2 || exit 1
vgcreate vg1 /dev/mmcblk0p2 || exit 1
lvcreate -L 16M -n lv1 vg1 || exit 1
dd if=/virtual-data.ext4 of=/dev/vg1/lv1 bs=1M || exit 1
rm /virtual-data.ext4 || exit 1
exit 0
"""


def run(command, **kwargs):
    return subprocess.run(command, check=True, **kwargs)


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def debugfs(image, command):
    result = run(["debugfs", "-w", "-R", command, str(image)],
                 capture_output=True, text=True)
    output = result.stdout + result.stderr
    if re.search(r"File not found|File exists|not a directory|Could not|"
                 r"Command not found|Usage:|No space left|Ext2 inode is not", output):
        raise RuntimeError("debugfs {}: {}".format(command, output.strip()))
    return output


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def reset_vm(path):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(10)
        sock.connect(str(path))
        with sock.makefile("rwb") as stream:
            if "QMP" not in json.loads(stream.readline()):
                raise RuntimeError("Missing QMP greeting")
            for identifier, command in enumerate(("qmp_capabilities", "system_reset")):
                stream.write(json.dumps({"execute": command, "id": identifier}).encode() + b"\n")
                stream.flush()
                while True:
                    reply = json.loads(stream.readline())
                    if "event" in reply:
                        continue
                    if reply.get("id") != identifier or "return" not in reply:
                        raise RuntimeError("QMP {} failed: {}".format(command, reply))
                    break


def prepare(root, workspace):
    source = root / "out/seagate-central-rootfs-ext4.img"
    original_hash = digest(source)
    root_image = workspace / "root.ext4"
    shutil.copyfile(source, root_image)
    root_image.chmod(0o600)
    with root_image.open("r+b") as stream:
        stream.truncate(128 * 1024 * 1024)
    run(["resize2fs", str(root_image)], capture_output=True, text=True)

    key = workspace / "ssh-key"
    if not key.exists():
        run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)])
    bootstrap = workspace / "09-virtual-data"
    bootstrap.write_text(BOOTSTRAP)
    debugfs(root_image, 'write "{}" /etc/uci-defaults/09-virtual-data'.format(bootstrap))
    debugfs(root_image, 'write "{}" /etc/dropbear/authorized_keys'.format(
        key.with_suffix(".pub")))
    debugfs(root_image, "set_inode_field /etc/dropbear/authorized_keys mode 0100600")
    password = secrets.token_urlsafe(32)
    password_hash = run(["openssl", "passwd", "-6", "-stdin"], input=password + "\n",
                        capture_output=True, text=True).stdout.strip()
    shadow = run(["debugfs", "-R", "cat /etc/shadow", str(root_image)],
                 capture_output=True, text=True).stdout.splitlines()
    accounts = [line.split(":") for line in shadow]
    roots = [account for account in accounts if account[0] == "root"]
    if len(roots) != 1 or not password_hash.startswith("$6$"):
        raise RuntimeError("Could not prepare the VM-only root credential")
    roots[0][1] = password_hash
    shadow_file = workspace / "shadow"
    shadow_file.write_text("\n".join(":".join(account) for account in accounts) + "\n")
    shadow_file.chmod(0o600)
    debugfs(root_image, "rm /etc/shadow")
    debugfs(root_image, 'write "{}" /etc/shadow'.format(shadow_file))
    debugfs(root_image, "set_inode_field /etc/shadow mode 0100600")

    installed = root / "build/openwrt/build_dir/target-arm_mpcore_musl_eabi/root-generic"
    for directory in ("etc/modules.d", "etc/modules-boot.d"):
        for path in sorted((installed / directory).iterdir()):
            debugfs(root_image, "rm /{}/{}".format(directory, path.name))

    fixtures = workspace / "fixtures"
    fixtures.mkdir(exist_ok=True)
    (fixtures / "Public").mkdir(exist_ok=True)
    os.chmod(fixtures / "Public", 0o777)
    (fixtures / "Public" / "fixture.txt").write_bytes(FIXTURE)
    seed = workspace / "data.ext4"
    with seed.open("wb") as stream:
        stream.truncate(16 * 1024 * 1024)
    run(["/usr/sbin/mke2fs", "-q", "-t", "ext4", "-F", "-d", str(fixtures), str(seed)])
    debugfs(seed, "set_inode_field / mode 040777")
    debugfs(root_image, 'write "{}" /virtual-data.ext4'.format(seed))
    run(["e2fsck", "-fn", str(root_image)], capture_output=True, text=True)

    disk = workspace / "sdcard.raw"
    mbr = bytearray(512)
    partitions = [(0x83, 2048, 262144), (0x8e, 264192, 262144)]
    for index, (kind, start, count) in enumerate(partitions):
        mbr[446 + 16 * index:462 + 16 * index] = struct.pack(
            "<B3sB3sII", 0, b"\xfe\xff\xff", kind, b"\xfe\xff\xff", start, count)
    mbr[510:512] = b"\x55\xaa"
    with disk.open("wb") as target:
        target.truncate(512 * 1024 * 1024)
        target.write(mbr)
        target.seek(1024 * 1024)
        with root_image.open("rb") as source_stream:
            shutil.copyfileobj(source_stream, target)
    disk.chmod(0o600)
    return disk, key, source, original_hash, password


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=pathlib.Path)
    parser.add_argument("--smbclient", default=shutil.which("smbclient"))
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args()
    root = pathlib.Path(__file__).resolve().parent.parent
    workspace = args.workspace.resolve()
    build = root / "build/openwrt"
    if workspace == root or workspace.is_relative_to(build) or args.timeout <= 0:
        parser.error("Use an isolated workspace outside the OpenWrt build and a positive timeout")
    if not args.smbclient:
        parser.error("smbclient is required; provide --smbclient PATH if installed locally")
    for tool in ("qemu-system-arm", "debugfs", "resize2fs", "e2fsck", "ssh", "ssh-keygen", "openssl"):
        if shutil.which(tool) is None:
            parser.error("Missing required tool: " + tool)
    kernel = workspace / "kernel/arch/arm/boot/zImage"
    dtb = workspace / "kernel/arch/arm/boot/dts/arm/seagate-virtual.dtb"
    if not kernel.is_file() or not dtb.is_file():
        parser.error("Run scripts/build-virtual-kernel.sh with this workspace first")
    workspace.mkdir(parents=True, exist_ok=True)
    disk, key, source, original_hash, password = prepare(root, workspace)
    ports = {name: free_port() for name in ("ssh", "http", "https", "smb")}
    net = "user,model=smc91c111,restrict=on," + ",".join(
        "hostfwd=tcp:127.0.0.1:{}-:{}".format(ports[name], guest)
        for name, guest in (("ssh", 22), ("http", 80), ("https", 443), ("smb", 445)))
    command = [
        "qemu-system-arm", "-machine", "realview-eb-mpcore", "-cpu", "arm11mpcore",
        "-smp", "1", "-m", "256M", "-display", "none", "-monitor", "none",
        "-chardev", "socket,id=serial0,path={},server=on,wait=off,logfile={}".format(
            workspace / "serial.sock", workspace / "console.log"),
        "-serial", "chardev:serial0", "-audiodev", "driver=none,id=audio0",
        "-qmp", "unix:{},server=on,wait=off".format(workspace / "qmp.sock"),
        "-machine", "audiodev=audio0", "-kernel", str(kernel), "-dtb", str(dtb),
        "-append", "console=ttyAMA0,115200 earlycon=pl011,0x10009000 "
                   "root=/dev/mmcblk0p1 rootfstype=ext4 rootwait rw",
        "-drive", "if=sd,format=raw,file=" + str(disk),
        "-nic", net,
    ]
    ssh = ["ssh", "-i", str(key), "-p", str(ports["ssh"]),
           "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
           "-o", "StrictHostKeyChecking=accept-new",
           "-o", "UserKnownHostsFile=" + str(workspace / "known_hosts"), "root@127.0.0.1"]
    # The isolated image gets a new host key on each fresh preparation.
    known_hosts = workspace / "known_hosts"
    if known_hosts.exists():
        known_hosts.unlink()
    console = workspace / "console.log"
    report = {"result": "running",
              "platform": "RealView ARM11 MPCore, 256 MiB, uniprocessor test kernel",
              "ports": ports, "source_sha256": original_hash, "checks": []}

    with (workspace / "qemu.log").open("wb") as log:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log,
                                   stderr=subprocess.STDOUT)
        try:
            def guest(command):
                return subprocess.check_output(ssh + [command], text=True,
                                               stderr=subprocess.PIPE, timeout=90)

            def wait_ready():
                deadline = time.monotonic() + args.timeout
                last_error = ""
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        raise RuntimeError("QEMU exited; see " + str(console))
                    try:
                        return guest("echo virtual-ssh-ready")
                    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
                        last_error = str(exc)
                        time.sleep(3)
                raise RuntimeError("SSH readiness timed out: {}. See {}".format(last_error, console))

            def check(name, command):
                output = guest("set -e; " + command)
                report["checks"].append({"name": name, "result": "passed", "output": output})
                print("PASS:", name, flush=True)
                return output

            wait_ready()
            check("SSH and completed first-boot setup",
                  "test ! -f /etc/uci-defaults/10-seagate-central; "
                  "test ! -f /etc/uci-defaults/11-seagate-dhcp; uname -a")
            status = json.loads(guest("ubus call network.interface.lan status"))
            if not (status["up"] and status["proto"] == "dhcp" and status["ipv4-address"]):
                raise RuntimeError("LAN did not acquire a DHCP lease: " + json.dumps(status))
            report["checks"].append({"name": "DHCP-client lease", "result": "passed", "status": status})
            print("PASS: DHCP-client lease", flush=True)
            check("DHCP/router serving disabled",
                  "test \"$(uci get dhcp.lan.ignore)\" = 1; "
                  "test \"$(uci get dhcp.lan.dhcpv4)\" = disabled; "
                  "test \"$(uci get dhcp.lan.dhcpv6)\" = disabled; "
                  "test \"$(uci get dhcp.lan.ra)\" = disabled; "
                  "test \"$(uci get dhcp.lan.ndp)\" = disabled; "
                  "test \"$(uci get 'dhcp.@dnsmasq[0].port')\" = 0")
            listeners = guest("cat /proc/net/tcp /proc/net/tcp6 /proc/net/udp /proc/net/udp6")
            for line in listeners.splitlines():
                fields = line.split()
                if len(fields) > 2 and fields[0].endswith(":"):
                    if fields[1].rsplit(":", 1)[-1] in ("0035", "0043", "0223"):
                        raise RuntimeError("Unexpected DNS/DHCP server socket: " + line)
            report["checks"].append({"name": "No DNS/DHCP server sockets", "result": "passed"})
            data = check("LVM data volume mounted",
                         "lvs --noheadings -o vg_name,lv_name /dev/vg1/lv1; "
                         "grep ' /srv/data ' /proc/mounts; cat /srv/data/Public/fixture.txt")
            if FIXTURE.decode().strip() not in data:
                raise RuntimeError("Data fixture did not survive first boot")
            check("Canonical LVM alias lookup",
                  ". /lib/functions/seagate.sh; device=$(seagate_data_device); "
                  "case \"$device\" in /dev/dm-[0-9]*) ;; *) exit 1 ;; esac; "
                  "block info \"$device\" | grep 'TYPE=\"ext4\"'")
            base_url = "http://127.0.0.1:{}".format(ports["http"])
            class LocalRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, request, fp, code, message, headers, url):
                    if urllib.parse.urlsplit(url).netloc != urllib.parse.urlsplit(base_url).netloc:
                        raise RuntimeError("Refusing an HTTP redirect outside the local VM")
                    return super().redirect_request(request, fp, code, message, headers, url)

            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({}),
                urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
                LocalRedirect())
            headers = {"Host": status["ipv4-address"][0]["address"],
                       "Content-Type": "application/x-www-form-urlencoded"}
            request = urllib.request.Request(base_url + "/cgi-bin/luci/admin/status/overview",
                                             headers=headers, data=urllib.parse.urlencode({
                                                 "luci_username": "root",
                                                 "luci_password": password,
                                             }).encode())
            with opener.open(request, timeout=90) as response:
                html = response.read().decode()
            if "LuCI" not in html or "Overview" not in html or '"sessionid": null' in html:
                raise RuntimeError("LuCI HTTP response was not the expected page")
            report["checks"].append({"name": "Authenticated LuCI HTTP page", "result": "passed"})
            print("PASS: Authenticated LuCI HTTP page", flush=True)
            download = workspace / "smb-read.txt"
            upload = workspace / "smb-write.txt"
            upload.write_text("Virtual Samba write fixture\n")
            run([args.smbclient, "//127.0.0.1/Public", "-p", str(ports["smb"]), "-N",
                 "--configfile=/dev/null", "-c",
                 'get fixture.txt "{}"; put "{}" smb-write.txt'.format(download, upload)],
                capture_output=True, text=True, timeout=90)
            if download.read_bytes() != FIXTURE:
                raise RuntimeError("SMB download content mismatch")
            check("Samba read/write round trip",
                  "grep -qx 'Virtual Samba write fixture' /srv/data/Public/smb-write.txt")
            check("Avahi running", "pidof avahi-daemon")
            check("USB backup refuses an unmarked destination",
                  "if /usr/bin/usb-backup.sh > /tmp/virtual-backup-check.log 2>&1; "
                  "then exit 1; fi; "
                  "grep 'timed out waiting for a uniquely marked USB backup destination' "
                  "/tmp/virtual-backup-check.log")
            boots = console.read_bytes().count(b"Booting Linux")
            halts = console.read_bytes().count(b"System halted")
            try:
                guest("sync; halt")
            except subprocess.CalledProcessError as exc:
                if exc.returncode != 255:
                    raise
            deadline = time.monotonic() + args.timeout
            while console.read_bytes().count(b"System halted") <= halts:
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("VM did not complete a clean guest halt")
                time.sleep(2)
            # QEMU's RealView EB ignores RESETCTL writes; reset the halted VM through QMP.
            reset_vm(workspace / "qmp.sock")
            deadline = time.monotonic() + args.timeout
            while console.read_bytes().count(b"Booting Linux") <= boots:
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("VM did not restart after the QMP hardware reset")
                time.sleep(2)
            report["checks"].append({"name": "Clean guest halt and QMP hardware reset",
                                     "result": "passed"})
            print("PASS: Clean guest halt and QMP hardware reset", flush=True)
            wait_ready()
            check("Data and configuration survive VM reset",
                  "test ! -f /etc/uci-defaults/10-seagate-central; "
                  "test \"$(uci get network.lan.proto)\" = dhcp; "
                  "grep ' /srv/data ' /proc/mounts; "
                  "grep -qx 'Virtual Samba write fixture' /srv/data/Public/smb-write.txt")
            report["result"] = "passed"
        finally:
            if report["result"] != "passed":
                report["result"] = "failed"
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            if digest(source) != original_hash:
                raise RuntimeError("Original firmware rootfs changed during virtual testing")
            (workspace / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print("Virtual userspace checks passed; VM stopped. CNS3420 boot/drivers remain unverified.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print("Virtual firmware test failed: {}".format(exc), file=sys.stderr)
        if isinstance(exc, subprocess.CalledProcessError):
            if exc.stdout:
                print(exc.stdout, file=sys.stderr)
            if exc.stderr:
                print(exc.stderr, file=sys.stderr)
        sys.exit(1)
