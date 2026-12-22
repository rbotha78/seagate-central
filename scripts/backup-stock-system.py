#!/usr/bin/env python3
"""Copy read-only stock system partitions to an independent backup directory."""

import argparse
import hashlib
import os
import pathlib
import subprocess
import sys


REMOTE = r"""
import hashlib,os,sys
number = NUMBER
device = '/dev/sda%d' % number
def check():
    if os.getuid() != 0:
        raise ValueError('Root SSH required')
    for line in open('/proc/self/mountinfo'):
        parts=line.split()
        if parts[2] == '8:%d' % number:
            separator=parts.index('-')
            if 'ro' not in parts[5].split(',') or 'ro' not in parts[separator+3].split(','):
                raise ValueError('System partition is mounted writable: '+device)
check()
size=int(open('/sys/class/block/sda%d/size' % number).read())*512
sys.stdout.write('%d\n' % size)
sys.stdout.flush()
digest=hashlib.sha256()
with open(device,'rb') as source:
    remaining=size
    while remaining:
        data=source.read(min(1048576,remaining))
        if not data:
            raise ValueError('Short source read: '+device)
        digest.update(data)
        sys.stdout.write(data)
        remaining-=len(data)
check()
sys.stdout.write(digest.hexdigest())
sys.stdout.flush()
"""


def copy_partition(host, directory, number):
    final = directory / ("sda{}.img".format(number))
    partial = directory / ("sda{}.img.partial".format(number))
    checksum = directory / ("sda{}.img.sha256".format(number))
    for path in (final, partial, checksum):
        if os.path.lexists(path):
            raise ValueError("Refusing to overwrite: " + str(path))
    process = subprocess.Popen(
        ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
         "--", host, "python -"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        process.stdin.write(REMOTE.replace("NUMBER", str(number)).encode("ascii"))
        process.stdin.close()
        line = process.stdout.readline(32)
        if not line.endswith(b"\n") or not line.strip().isdigit():
            raise ValueError("Invalid source size for sda{}".format(number))
        size = int(line)
        if not 0 < size <= 1024 * 1024 * 1024:
            raise ValueError("Unexpected system partition size: " + str(size))
        digest = hashlib.sha256()
        remaining = size
        print("Copying sda{}: {:.0f} MiB".format(number, size / 1048576), flush=True)
        with partial.open("xb") as output:
            while remaining:
                data = process.stdout.read(min(1048576, remaining))
                if not data:
                    raise ValueError("Source stream interrupted; partial image retained")
                output.write(data)
                digest.update(data)
                remaining -= len(data)
            output.flush()
            os.fsync(output.fileno())
        source_hash = process.stdout.read()
        if process.wait() != 0:
            raise ValueError("Source capture or read-only check failed")
        if source_hash != digest.hexdigest().encode("ascii"):
            raise ValueError("Stream checksum mismatch")
        persisted = hashlib.sha256()
        with partial.open("rb") as stream:
            while True:
                data = stream.read(1048576)
                if not data:
                    break
                persisted.update(data)
        if persisted.digest() != digest.digest():
            raise ValueError("Persisted image checksum mismatch")
        subprocess.run(["mv", "-n", "--", str(partial), str(final)], check=True)
        if partial.exists():
            raise ValueError("Could not finalize without overwriting")
        with checksum.open("x") as output:
            output.write(digest.hexdigest() + "  " + final.name + "\n")
        print("Verified image: " + str(final), flush=True)
    finally:
        if process.poll() is None:
            process.terminate()
        process.wait()
        process.stdout.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, help="root SSH host or alias")
    parser.add_argument("--directory", required=True,
                        help="existing independent backup directory")
    args = parser.parse_args()
    directory = pathlib.Path(args.directory)
    if not directory.is_dir():
        parser.error("backup directory must already exist")
    if args.host.startswith("-"):
        parser.error("invalid SSH host")
    for number in (1, 2, 3, 4, 5, 7):
        copy_partition(args.host, directory, number)
    print("All six system images captured and checksum-verified.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print("System backup failed: {}".format(exc), file=sys.stderr)
        sys.exit(1)
