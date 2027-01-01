#!/usr/bin/env python3
"""Focused host-side checks complementing the virtual firmware test."""

import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from unittest import mock


ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "installer", ROOT / "scripts/prepare-openwrt-test-disk.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class InstallerSelectionTests(unittest.TestCase):
    def test_explicit_selection_and_fresh_disk(self):
        parts = {3: {}, 4: {}}
        with mock.patch.object(installer, "read_device_file",
                               side_effect=lambda device, part, path: b"OpenWrt"):
            with self.assertRaisesRegex(ValueError, "--config-source"):
                installer.pick_old_root(None, parts)
            self.assertEqual(installer.pick_old_root(None, parts, 4), 4)
        with mock.patch.object(installer, "read_device_file", return_value=None):
            self.assertIsNone(installer.pick_old_root(None, parts))
            with self.assertRaisesRegex(ValueError, "not an OpenWrt"):
                installer.pick_old_root(None, parts, 3)

    def test_rejects_an_unavailable_selected_slot(self):
        with mock.patch.object(installer, "read_device_file",
                               side_effect=lambda device, part, path:
                               b"OpenWrt" if part == 3 else None):
            with self.assertRaisesRegex(ValueError, "not an OpenWrt"):
                installer.pick_old_root(None, {3: {}, 4: {}}, 4)
            self.assertEqual(installer.pick_old_root(None, {3: {}, 4: {}}, 3), 3)

    @unittest.skipUnless(shutil.which("mke2fs") and shutil.which("debugfs"),
                         "requires mke2fs and debugfs")
    def test_selected_slot_config_is_archived(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp)
            device = path / "disk"
            device.touch()
            for part in (3, 4):
                source = path / ("source" + str(part))
                (source / "etc/config").mkdir(parents=True)
                (source / "etc/openwrt_release").write_text("OpenWrt\n")
                (source / "etc/config/system").write_text("slot{}\n".format(part))
                (source / "etc/smartd.conf").write_text("custom-slot{}\n".format(part))
                image = path / ("disk" + str(part))
                with image.open("wb") as stream:
                    stream.truncate(16 * 1024 * 1024)
                subprocess.run(["mke2fs", "-q", "-F", "-t", "ext4", "-d",
                                str(source), str(image)], check=True)
            self.assertEqual(installer.pick_old_root(device, {3: {}, 4: {}}, 4), 4)
            archive = installer.build_config_backup(device, path / "work", 4)
            with tarfile.open(archive, "r:gz") as backup:
                self.assertEqual(backup.extractfile("etc/config/system").read(), b"slot4\n")
                self.assertEqual(backup.extractfile("etc/smartd.conf").read(), b"custom-slot4\n")
            (path / "disk4").write_bytes(b"corrupt")
            with self.assertRaisesRegex(ValueError, "Could not read"):
                installer.pick_old_root(device, {3: {}, 4: {}}, 3)


UCI_STUB = r'''#!/usr/bin/python3
import json, os, re, sys
p = os.environ["UCI_STATE"]
with open(p) as f:
    data = json.load(f)
args = sys.argv[1:]
if args[0] == "-q":
    args.pop(0)
op, key = args[0], args[1]
if op == "set":
    key, value = key.split("=", 1)
match = re.match(r"fstab\.@swap\[(\d+)\](.*)$", key)
if match:
    sections = [k for k, v in data.items() if "." not in k[6:] and v == "swap"]
    index = int(match.group(1))
    if index >= len(sections):
        sys.exit(1)
    key = sections[index] + match.group(2)
if op == "get":
    if key not in data:
        sys.exit(1)
    print(data[key])
elif op == "set":
    data[key] = value
elif op == "delete":
    if key not in data:
        sys.exit(1)
    del data[key]
if op != "get":
    with open(p, "w") as f:
        json.dump(data, f)
'''


class SwapTests(unittest.TestCase):
    def run_swap(self, state, info):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp)
            (path / "uci").write_text(UCI_STUB)
            (path / "block").write_text('#!/bin/sh\nprintf "%s\\n" "$BLOCK_INFO"\n')
            (path / "logger").write_text("#!/bin/sh\nexit 0\n")
            for name in ("uci", "block", "logger"):
                (path / name).chmod(0o755)
            state_path = path / "state.json"
            state_path.write_text(json.dumps(state))
            env = dict(os.environ, PATH=str(path) + ":" + os.environ["PATH"],
                       UCI_STATE=str(state_path), BLOCK_INFO=info)
            result = subprocess.run(
                ["sh", "-c", '. "$1"; seagate_configure_stock_swap', "test",
                 str(ROOT / "openwrt/files/lib/functions/seagate-swap.sh")],
                env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(state_path.read_text())

    def test_discovers_uuid_not_partuuid_and_creates_entry(self):
        info = '/dev/sda6: UUID="a123-b456" TYPE="swap" PARTUUID="ffff-eeee"'
        result = self.run_swap({}, info)
        self.assertEqual(result["fstab.seagate_swap.uuid"], "a123-b456")
        self.assertEqual(result["fstab.seagate_swap.enabled"], "1")
        self.assertEqual(self.run_swap(result, info), result)

    def test_enables_detected_entry_beyond_eight(self):
        state = {}
        for i in range(10):
            state["fstab.swap" + str(i)] = "swap"
            state["fstab.swap" + str(i) + ".uuid"] = "aaaa-" + str(i)
            state["fstab.swap" + str(i) + ".enabled"] = "0"
        result = self.run_swap(state, '/dev/sda6: UUID="aaaa-9" TYPE="swap"')
        self.assertEqual(result["fstab.swap9.enabled"], "1")
        self.assertEqual(result["fstab.swap0.enabled"], "0")

    def test_replaces_device_reference_and_rejects_non_swap(self):
        state = {"fstab.old": "swap", "fstab.old.device": "/dev/sda6",
                 "fstab.old.enabled": "0"}
        result = self.run_swap(state, '/dev/sda6: UUID="abcd-1234" TYPE="swap"')
        self.assertNotIn("fstab.old.device", result)
        self.assertEqual(result["fstab.old.uuid"], "abcd-1234")
        self.assertEqual(self.run_swap(state, '/dev/sda6: UUID="abcd-1234" TYPE="ext4"'), state)
        self.assertEqual(self.run_swap(state, '/dev/sda6: UUID="bad!" TYPE="swap"'), state)


class SmartDefaultsTests(unittest.TestCase):
    def run_defaults(self, initial):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp)
            conf, init, enabled = path / "smartd.conf", path / "smartd", path / "enabled"
            if initial is not None:
                conf.write_text(initial)
            init.write_text('#!/bin/sh\nprintf "%s\\n" "$1" >> "$ENABLED"\n')
            init.chmod(0o755)
            source = (ROOT / "openwrt/files/etc/uci-defaults/13-seagate-smartd").read_text()
            source = source.replace("/etc/init.d/smartd", str(init)).replace("/etc/smartd.conf", str(conf))
            env = dict(os.environ, ENABLED=str(enabled))
            subprocess.run(["sh", "-c", source], env=env, check=True)
            return conf.read_text(), enabled.read_text() if enabled.exists() else ""

    def test_package_default_and_missing_config(self):
        for initial in (None, "/dev/hdb -H\n", "/dev/sda -a -n standby,q\n"):
            conf, enabled = self.run_defaults(initial)
            self.assertEqual(conf, "/dev/sda -a -n standby,q\n")
            self.assertEqual(enabled, "enable\n")

    def test_preserves_custom_configuration(self):
        conf, enabled = self.run_defaults("/dev/sdb -a\n")
        self.assertEqual(conf, "/dev/sdb -a\n")
        self.assertEqual(enabled, "")


class FstabStateTests(unittest.TestCase):
    def test_only_marks_missing_fstab(self):
        source = (ROOT / "openwrt/files/etc/uci-defaults/09-seagate-fstab-state").read_text()
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp)
            fstab, marker = path / "fstab", path / "fresh"
            source = source.replace("/etc/config/fstab", str(fstab))
            source = source.replace("/etc/.seagate-fresh-fstab", str(marker))
            fstab.write_text("custom configuration")
            subprocess.run(["sh", "-c", source], check=True)
            self.assertFalse(marker.exists())
            fstab.unlink()
            subprocess.run(["sh", "-c", source], check=True)
            self.assertTrue(marker.exists())


if __name__ == "__main__":
    unittest.main()
