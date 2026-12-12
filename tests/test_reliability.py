import os
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import league_linux as app


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.manager = app.Manager(self.home)

    def test_preview_expiry_quota_and_lock(self):
        audit = self.home / "audit"
        audit.mkdir()
        old = audit / "telemetry-20260101-120000.jsonl"
        recent = audit / "telemetry-20260101-120001-10.pcap"
        newest = audit / "telemetry-20260101-120002-11.connections.tsv"
        link = audit / "telemetry-20260101-120003.pcap"
        other = audit / "other.jsonl"
        for path in (old, recent, newest, other):
            path.write_bytes(b"x" * 600000)
        link.symlink_to(other)
        os.utime(old, (1, 1))
        os.utime(recent, (time.time()-30,)*2)
        with patch("builtins.print"):
            self.manager.clean_audits(14, 1)
            self.assertTrue(old.exists() and recent.exists())
            with self.manager.audit_lock(), self.assertRaises(app.Error):
                self.manager.clean_audits(14, 1, True)
            self.manager.clean_audits(14, 1, True)
        self.assertFalse(old.exists() or recent.exists())
        self.assertTrue(link.is_symlink() and other.exists() and newest.exists())

    def test_concurrent_start_rejected_before_publication(self):
        with self.manager.lock("start.lock", "busy"), self.assertRaisesRegex(app.Error, "in progress"):
            app.Manager(self.home).start()
        with self.manager.audit_lock(), self.assertRaisesRegex(app.Error, "audit"):
            app.Manager(self.home).start()
        self.assertFalse((self.home / "session.env").exists())

    def test_invalid_config(self):
        for config in ({"jobs": True}, *({"backend": x} for x in (None, False, [], "bad", "/bad\x00"))):
            self.manager.config_file.write_text(json.dumps(config))
            with self.assertRaises(app.Error):
                app.Manager(self.home)
        with self.assertRaises(app.Error):
            self.manager.configure(jobs=True)

    def test_gpu_probe_and_config_updates(self):
        for name in ("card1", "card1-HDMI-A-1"):
            device = self.home / name / "device"
            device.mkdir(parents=True)
            (device / "vendor").write_text("0x8086")
            (device / "device").write_text("0x1234")
        devices = app.drm_devices(self.home)
        self.assertEqual(devices, {"card1": "8086:1234"})
        stale = app.Manager(self.home)
        self.manager.configure(gpu="intel")
        stale.configure(jobs=3)
        loaded = app.Manager(self.home)
        self.assertEqual((loaded.gpu, loaded.jobs), ("intel", 3))
        with patch.object(app, "drm_devices", return_value=devices):
            self.assertEqual(loaded.environment()["MESA_VK_DEVICE_SELECT"], "8086:1234!")
        with patch.object(app, "drm_devices", return_value={}), self.assertRaisesRegex(app.Error, "Intel"):
            loaded.start()
