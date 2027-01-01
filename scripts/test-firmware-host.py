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


class SmartSamplerTests(unittest.TestCase):
    """Exercise usr/bin/seagate-smart-sampler with a stub smartctl."""

    def run_sampler(self, workdir, smartctl_body, env_extra=None, previous=None):
        bin_dir = workdir / "bin"
        bin_dir.mkdir(exist_ok=True)
        stub = bin_dir / "smartctl"
        stub.write_text("#!/bin/sh\n" + smartctl_body)
        stub.chmod(0o755)
        state = workdir / "state.json"
        if previous is not None:
            state.write_text(previous)
        env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}",
                   SEAGATE_SMART_STATE=str(state), **(env_extra or {}))
        subprocess.run(["sh", str(ROOT / "openwrt/files/usr/bin/seagate-smart-sampler"),
                        "--once"], env=env, check=True)
        return json.loads(state.read_text()), state

    @staticmethod
    def _smart_output(temp):
        return (
            'cat <<EOF\n'
            'SMART overall-health self-assessment test result: PASSED\n'
            'ID# ATTRIBUTE_NAME FLAG VALUE WORST THRESH TYPE UPDATED WHEN_FAILED RAW_VALUE\n'
            '  5 Reallocated_Sector_Ct 0x0033 252 252 010 Pre-fail Always - 0\n'
            '  9 Power_On_Hours 0x0032 100 100 000 Old_age Always - 1234h+30m\n'
            '194 Temperature_Celsius 0x0002 064 064 000 Old_age Always - %s (Min/Max 19/31)\n'
            '197 Current_Pending_Sector 0x0032 100 100 000 Old_age Always - 0\n'
            '198 Offline_Uncorrectable 0x0032 100 100 000 Old_age Always - 0\n'
            '199 UDMA_CRC_Error_Count 0x0036 100 100 000 Old_age Always - 4\n'
            'EOF\n' % temp
        )

    def test_live_sample_parses_fields_and_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            data, state = self.run_sampler(pathlib.Path(tmp), self._smart_output(28))
            self.assertEqual(data["health"], "PASSED")
            self.assertEqual(data["temp"], 28)
            self.assertEqual(data["reallocated"], 0)
            self.assertEqual(data["pending"], 0)
            self.assertEqual(data["uncorrectable"], 0)
            self.assertEqual(data["crc"], 4)
            self.assertEqual(data["power_on_hours"], 1234)
            self.assertFalse(data["standby"])
            self.assertEqual(data["history"][-1][1], 28)
            self.assertTrue(pathlib.Path(str(state) + ".history").exists())

    def test_standby_keeps_previous_health_and_counters(self):
        with tempfile.TemporaryDirectory() as tmp:
            workdir = pathlib.Path(tmp)
            live, _ = self.run_sampler(workdir, self._smart_output(30))
            standby_stub = ('echo "Device is in STANDBY mode, exit(2)"\n'
                            'exit 2\n')
            data, state = self.run_sampler(workdir, standby_stub)
            self.assertTrue(data["standby"])
            self.assertIsNone(data["temp"])
            self.assertEqual(data["health"], "PASSED")
            self.assertEqual(data["power_on_hours"], live["power_on_hours"])
            self.assertEqual(data["crc"], live["crc"])
            self.assertEqual(data["history"], live["history"])
            self.assertTrue(data["time"] >= live["time"])

    def test_history_ring_is_trimmed_to_max_points(self):
        with tempfile.TemporaryDirectory() as tmp:
            workdir = pathlib.Path(tmp)
            for temp in (31, 33, 29, 35):
                data, state = self.run_sampler(
                    workdir, self._smart_output(temp),
                    env_extra={"SEAGATE_SMART_MAX_POINTS": "3"})
            temps = [point[1] for point in data["history"]]
            self.assertEqual(temps, [33, 29, 35])
            lines = pathlib.Path(str(state) + ".history").read_text().splitlines()
            self.assertEqual([line.split()[1] for line in lines], ["33", "29", "35"])


class LuCIViewTests(unittest.TestCase):
    def test_smart_views_render(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        subprocess.run([node, str(ROOT / "scripts/test-luci-views.js")], check=True)


if __name__ == "__main__":
    unittest.main()
