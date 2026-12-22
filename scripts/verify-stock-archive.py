#!/usr/bin/env python3
"""Compare archive contents to a NAS hash manifest; report every discrepancy."""

import argparse
import hashlib
import os
import re
import sys
import tarfile
import time


def fields(stream):
    remaining = b""
    while True:
        chunk = stream.read(65536)
        if not chunk:
            if remaining:
                raise ValueError("truncated manifest field")
            return
        parts = (remaining + chunk).split(b"\0")
        remaining = parts.pop()
        yield from parts


def normalise(path):
    if path in (b".", b"./"):
        return b"."
    if not path.startswith(b"./") or b"/../" in path or path.endswith(b"/.."):
        raise ValueError("unsafe or unexpected archive path: " + repr(path))
    return path.rstrip(b"/")


def read_manifest(path):
    expected = {}
    issues = []
    source_errors = set()
    complete = False
    try:
        with open(path, "rb") as stream:
            items = iter(fields(stream))
            version = next(items, None)
            if version not in (b"seagate-file-manifest-v1",
                               b"seagate-file-manifest-v2"):
                raise ValueError("invalid manifest header")
            while True:
                kind = next(items, None)
                if kind is None:
                    issues.append(("INCOMPLETE SCAN", "manifest has no END marker"))
                    break
                if kind == b"END":
                    complete = True
                    if any(True for _ in items):
                        issues.append(("MANIFEST ERROR", "data follows END marker"))
                    break
                if kind not in (b"F", b"D", b"L", b"E", b"W"):
                    issues.append(("MANIFEST ERROR", "invalid record type " + repr(kind)))
                    break
                name, value = next(items, None), next(items, None)
                if name is None or value is None:
                    issues.append(("INCOMPLETE SCAN", "truncated manifest record"))
                    break
                try:
                    name = normalise(name)
                except ValueError as exc:
                    issues.append(("MANIFEST ERROR", str(exc)))
                    continue
                if kind in (b"E", b"W"):
                    label = "SOURCE SCAN ERROR" if kind == b"E" else "SOURCE CHANGED"
                    if kind == b"E":
                        source_errors.add(repr(name))
                    issues.append((label, "{}: {}".format(repr(name), value.decode(
                        "ascii", "backslashreplace"))))
                    continue
                if name in expected:
                    issues.append(("MANIFEST ERROR", "duplicate source path " + repr(name)))
                    continue
                if kind == b"F" and not re.fullmatch(b"[0-9a-f]{64}", value):
                    issues.append(("MANIFEST ERROR", "invalid source hash for " + repr(name)))
                    continue
                if kind == b"D" and value:
                    issues.append(("MANIFEST ERROR", "invalid directory entry " + repr(name)))
                    continue
                expected[name] = (kind, value)
    except (OSError, EOFError, ValueError) as exc:
        issues.append(("MANIFEST ERROR", str(exc)))
    return expected, issues, complete, source_errors


def as_bytes(value):
    return value.encode("utf-8", "surrogateescape")


class Progress:
    def __init__(self, total):
        self.total = total
        self.started = time.monotonic()
        self.last_time = self.started
        self.last_position = 0
        self.rate = 0.0
        self.is_tty = sys.stderr.isatty()
        self.finished = False

    def update(self, stream, entries):
        now = time.monotonic()
        if now - self.last_time < 2:
            return
        position = min(stream.tell(), self.total)
        elapsed = now - self.last_time
        if position >= self.last_position:
            sample = (position - self.last_position) / elapsed
            self.rate = sample if not self.rate else 0.25 * sample + 0.75 * self.rate
        self.last_time = now
        self.last_position = position
        percent = 100.0 * position / self.total if self.total else 100.0
        remaining = max(0, self.total - position)
        eta = remaining / self.rate if self.rate > 0 else None
        eta_text = "{}".format(format_duration(eta)) if eta is not None else "estimating"
        line = "Progress: {:.1f}% ({:.1f}/{:.1f} GiB), {:.1f} MiB/s, ETA {}, {:,} entries".format(
            percent, position / 1073741824.0, self.total / 1073741824.0,
            self.rate / 1048576.0, eta_text, entries)
        sys.stderr.write(("\r" if self.is_tty else "") + line + ("\n" if not self.is_tty else ""))
        sys.stderr.flush()

    def finish(self, stream, entries):
        if self.finished:
            return
        position = min(stream.tell(), self.total)
        percent = 100.0 * position / self.total if self.total else 100.0
        line = "Progress: {:.1f}% ({:.1f}/{:.1f} GiB), {:,} entries".format(
            percent, position / 1073741824.0, self.total / 1073741824.0, entries)
        sys.stderr.write(("\r" if self.is_tty else "") + line + "\n")
        sys.stderr.flush()
        self.finished = True


def format_duration(seconds):
    seconds = int(seconds)
    if seconds < 3600:
        return "{}m".format(max(1, seconds // 60))
    hours, remainder = divmod(seconds, 3600)
    return "{}h{}m".format(hours, remainder // 60)


def compare_archive(archive_path, expected, issues, source_errors):
    seen = set()
    archive_records = {}
    archive_count = 0
    try:
        with open(archive_path, "rb") as raw:
            before = os.fstat(raw.fileno())
            raw.seek(0, 2)
            size = raw.tell()
            if size < 1024 or size % 512:
                issues.append(("ARCHIVE ERROR", "archive size is invalid"))
            else:
                raw.seek(-1024, 2)
                if raw.read(1024) != b"\0" * 1024:
                    issues.append(("ARCHIVE WARNING", "missing end-of-archive blocks"))
            raw.seek(0)
            progress = Progress(size)
            try:
                with tarfile.open(fileobj=raw, mode="r|", encoding="utf-8",
                                  errors="surrogateescape") as archive:
                    for entry in archive:
                        archive_count += 1
                        try:
                            name = normalise(as_bytes(entry.name))
                            if name in seen:
                                issues.append(("ARCHIVE ERROR",
                                               "duplicate archive path " + repr(name)))
                                if entry.isfile():
                                    archive.extractfile(entry).read()
                                continue
                            seen.add(name)
                            if entry.isfile():
                                content = archive.extractfile(entry)
                                if content is None:
                                    raise ValueError("cannot read file content")
                                digest = hashlib.sha256()
                                while True:
                                    data = content.read(1024 * 1024)
                                    if not data:
                                        break
                                    digest.update(data)
                                    progress.update(raw, archive_count)
                                record = (b"F", digest.hexdigest().encode("ascii"))
                            elif entry.isdir():
                                record = (b"D", b"")
                            elif entry.issym():
                                record = (b"L", as_bytes(entry.linkname))
                            elif entry.islnk():
                                target = normalise(as_bytes(entry.linkname))
                                record = archive_records.get(target)
                                if record is None or record[0] == b"D":
                                    raise ValueError("unresolved hard link target " + repr(target))
                            else:
                                raise ValueError("unsupported archive entry type")
                            source = expected.pop(name, None)
                            if source is None:
                                if repr(name) not in source_errors:
                                    issues.append(("ARCHIVE ONLY", repr(name)))
                            elif source != record:
                                issues.append(("CONTENT MISMATCH", repr(name)))
                            archive_records[name] = record
                        except (OSError, EOFError, ValueError, tarfile.TarError) as exc:
                            issues.append(("ARCHIVE ENTRY ERROR",
                                           "{}: {}".format(repr(getattr(entry, "name", "?")),
                                                           str(exc))))
                        progress.update(raw, archive_count)
            except (OSError, EOFError, ValueError, tarfile.TarError) as exc:
                issues.append(("ARCHIVE ERROR", str(exc)))
            finally:
                progress.finish(raw, archive_count)
            after = os.fstat(raw.fileno())
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                issues.append(("ARCHIVE ERROR", "archive changed during verification"))
    except (OSError, EOFError, ValueError) as exc:
        issues.append(("ARCHIVE ERROR", str(exc)))

    for name in sorted(expected):
        issues.append(("MISSING FROM ARCHIVE", repr(name)))
    return archive_count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", help="NAS source manifest (complete or partial)")
    parser.add_argument("archive", help="PAX tar archive to compare")
    parser.add_argument("--report", help="report path (default: ARCHIVE.verification.txt)")
    args = parser.parse_args()
    report_path = args.report or args.archive + ".verification.txt"

    expected, issues, complete, source_errors = read_manifest(args.manifest)
    source_count = len(expected)
    if not complete and not any(label == "INCOMPLETE SCAN" for label, _ in issues):
        issues.append(("INCOMPLETE SCAN", "manifest has no END marker"))
    archive_count = compare_archive(args.archive, expected, issues, source_errors)

    try:
        with open(report_path, "x", encoding="utf-8", errors="backslashreplace") as report:
            report.write("Source entries in manifest: {}\n".format(source_count))
            report.write("Archive entries read: {}\n".format(archive_count))
            report.write("Manifest complete: {}\n".format("yes" if complete else "no"))
            report.write("Discrepancies and warnings: {}\n\n".format(len(issues)))
            for label, detail in issues:
                report.write("{}: {}\n".format(label, detail))
    except OSError as exc:
        print("Could not write report {}: {}".format(report_path, exc), file=sys.stderr)
        return 2

    print("Archive entries read: {}".format(archive_count))
    print("Manifest complete: {}".format("yes" if complete else "no"))
    print("Discrepancies and warnings: {}".format(len(issues)))
    print("Full report: {}".format(report_path))
    return 0 if complete and not issues else 1


if __name__ == "__main__":
    sys.exit(main())
