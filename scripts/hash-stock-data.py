#!/usr/bin/env python
"""Generate a byte-safe, NUL-delimited stock data manifest on the NAS."""

import hashlib
import os
import stat
import sys


def check_source():
    if os.getuid() != 0:
        raise ValueError("NAS user must be root")
    expected = b"/dev/mapper/vg1-lv1"
    if not stat.S_ISBLK(os.stat(expected).st_mode):
        raise ValueError("stock data LV unavailable")
    with open("/proc/mounts", "rb") as stream:
        mounts = [line.split()[0] for line in stream if line.split()[1] == b"/Data"]
    if len(mounts) != 1 or os.path.realpath(mounts[0]) != os.path.realpath(expected):
        raise ValueError("/Data is not the expected stock LV")
    roots = 0
    with open("/proc/self/mountinfo", "rb") as stream:
        for line in stream:
            parts = line.split()
            if parts[4] == b"/Data":
                roots += 1
                if parts[3] != b"/":
                    raise ValueError("/Data is not mounted from its filesystem root")
            elif parts[4].startswith(b"/Data/"):
                raise ValueError("nested mount under /Data")
    if roots != 1:
        raise ValueError("expected exactly one /Data mount")


def signature(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size,
            info.st_mtime, info.st_ctime)


def message(error):
    return repr(error).encode("ascii", "backslashreplace")


def entries(root, issue):
    os.chdir(root)
    root_device = os.lstat(b".").st_dev
    directories = {}

    def walk_error(error):
        issue(b"E", getattr(error, "filename", b"."), message(error))

    for current, dirs, files in os.walk(b".", topdown=True, onerror=walk_error,
                                        followlinks=False):
        try:
            current_stat = os.lstat(current)
            if not stat.S_ISDIR(current_stat.st_mode) or current_stat.st_dev != root_device:
                raise ValueError("unexpected source directory")
        except (OSError, IOError, ValueError) as exc:
            issue(b"E", current, message(exc))
            dirs[:] = []
            continue
        directories[current] = signature(current_stat)
        yield (b"D", current, b"")
        for name in dirs[:]:
            path = os.path.join(current, name)
            try:
                info = os.lstat(path)
                if info.st_dev != root_device:
                    raise ValueError("unexpected filesystem boundary")
                if stat.S_ISLNK(info.st_mode):
                    dirs.remove(name)
                    yield (b"L", path, os.readlink(path))
                elif not stat.S_ISDIR(info.st_mode):
                    raise ValueError("source directory changed")
            except (OSError, IOError, ValueError) as exc:
                dirs.remove(name)
                issue(b"E", path, message(exc))
        for name in files:
            path = os.path.join(current, name)
            try:
                before = os.lstat(path)
                if before.st_dev != root_device:
                    raise ValueError("unexpected filesystem boundary")
                if stat.S_ISLNK(before.st_mode):
                    yield (b"L", path, os.readlink(path))
                    continue
                if not stat.S_ISREG(before.st_mode):
                    raise ValueError("unsupported source entry")
                digest = hashlib.sha256()
                with open(path, "rb") as stream:
                    if signature(os.fstat(stream.fileno())) != signature(before):
                        raise ValueError("source changed before hashing")
                    while True:
                        data = stream.read(1024 * 1024)
                        if not data:
                            break
                        digest.update(data)
                    if signature(os.fstat(stream.fileno())) != signature(before):
                        raise ValueError("source changed while hashing")
                if signature(os.lstat(path)) != signature(before):
                    raise ValueError("source changed after hashing")
                yield (b"F", path, digest.hexdigest().encode("ascii"))
            except (OSError, IOError, ValueError) as exc:
                issue(b"E", path, message(exc))
    for path, before in directories.items():
        try:
            if signature(os.lstat(path)) != before:
                issue(b"W", path, b"directory changed during scan; compare path sets")
        except (OSError, IOError, ValueError) as exc:
            issue(b"E", path, message(exc))


def main():
    output = getattr(sys.stdout, "buffer", sys.stdout)

    def emit(kind, path, value):
        output.write(kind + b"\0" + path + b"\0" + value + b"\0")

    output.write(b"seagate-file-manifest-v2\0")
    output.flush()
    try:
        check_source()
    except (OSError, IOError, ValueError) as exc:
        emit(b"E", b".", message(exc))
    else:
        for kind, path, value in entries(b"/Data", emit):
            emit(kind, path, value)
        try:
            check_source()
        except (OSError, IOError, ValueError) as exc:
            emit(b"W", b".", message(exc))
    emit(b"END", b"", b"")


if __name__ == "__main__":
    try:
        main()
    except (OSError, IOError, ValueError) as exc:
        sys.stderr.write("Manifest output failed: %r\n" % exc)
        sys.exit(1)
