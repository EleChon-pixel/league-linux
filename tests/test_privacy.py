"""Offline regression tests. No real network, guest, user manager or account."""
import base64
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import signal
import runpy
from types import SimpleNamespace
import time
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import league_linux as app
import audit_scrub as scrub


class PrivacyTests(unittest.TestCase):
    def test_canaries_never_reach_log(self):
        marker = "FAKE-PRIVATE-CANARY"
        url = f"https://user:{marker}@example.invalid/account/{marker}?token={marker}#{marker}"
        values = [scrub.safe_url(url), scrub.header("X-Api-Key", marker),
                  scrub.header("Authorization", marker), scrub.scrub(url),
                  scrub.header("x-riot-clientplatform", "%%%"+marker)]
        for raw in [f"password={marker}", json.dumps({"auth": {"value": marker}}),
                    json.dumps({"tokens": [marker]}), json.dumps({"os": marker}),
                    '{"password":"' + marker + '",' + ' ' * scrub.MAX_BODY,
                    marker.encode()+b"\x80"]:
            values.append(scrub.body_of(raw))
        self.assertNotIn(marker, json.dumps(values))
        self.assertEqual(values[0], "https://example.invalid")
        self.assertEqual(scrub.safe_url("https://[bad"), scrub.REDACTED)
        value = base64.b64encode(json.dumps({"platformOS": "macOS", "login": marker}).encode()).decode()
        self.assertEqual(scrub.header("x-riot-clientplatform", value), {"decoded": {"platformos": "macOS"}})

    def test_proxy_writer_excludes_secrets_from_success_and_error_records(self):
        obj = SimpleNamespace
        fake = obj(dns=obj(DNSFlow=obj), http=obj(HTTPFlow=obj), tcp=obj(TCPFlow=obj),
                   tls=obj(ClientHelloData=obj, TlsData=obj))
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "fixture.jsonl"
            with patch.dict(os.environ, LEAGUE_AUDIT_LOG=str(log)), \
                    patch.dict(sys.modules, mitmproxy=fake):
                addon = runpy.run_path(str(ROOT / "scripts/telemetry_audit_addon.py"))["addons"][0]
            request = obj(timestamp_start=0, method="POST", pretty_url="https://example.invalid/?key=CANARY",
                          headers={"Authorization": "CANARY", "X-Api-Key": "CANARY"},
                          raw_content=b'{"platform":"macOS","token":["CANARY"]}')
            flow = obj(request=request, response=obj(status_code=200, raw_content=b"",
                       headers={"content-type": "CANARY"}), error="CANARY")
            with addon.log:
                addon.response(flow)
                addon.error(flow)
            data = log.read_text()
            self.assertNotIn("CANARY", data)
            self.assertEqual(len(data.splitlines()), 2)
            self.assertEqual(json.loads(data.splitlines()[0])["request_body"], {"platform": "macOS"})
            self.assertEqual(log.stat().st_mode & 0o777, 0o600)

    def test_offline_writer_uses_same_privacy_contract(self):
        spec = importlib.util.spec_from_file_location("offline", ROOT / "scripts/telemetry-audit-decrypt.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        record = module.record(0, "POST", "https://example.invalid/?password=CANARY",
                               {"X-Api-Key": "CANARY"}, b"secret=CANARY")
        self.assertNotIn("CANARY", json.dumps(record))

    def test_private_session_environment_removed_even_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            m = app.Manager(tmp)
            unit = Path(tmp) / "systemd/user" / app.UNIT
            unit.parent.mkdir(parents=True)
            unit.touch()
            envfile = m.home / "session.env"
            def run(args, **kw):
                self.assertIn('http_proxy="private"', envfile.read_text())
                self.assertNotIn("UNRELATED", envfile.read_text())
                self.assertEqual(envfile.stat().st_mode & 0o777, 0o600)
                if "start" in args:
                    raise app.Error("start failed")
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp, "UNRELATED": "private"}), \
                    patch.object(m, "package_ready", return_value=True), \
                    patch.object(m, "client_installed", return_value=True), patch.object(m, "run", run):
                with self.assertRaisesRegex(app.Error, "Unsupported"):
                    m.start(["PATH=bad"])
                with self.assertRaisesRegex(app.Error, "start failed"):
                    m.start(["http_proxy=private"])
                self.assertFalse(envfile.exists())


class FakeAudit(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.audit = self.home / "audit"
        self.shared = self.home / "prefix/Users/Shared"
        self.shared.mkdir(parents=True)
        (self.home / "runtime-data/darling-lol").mkdir(parents=True)
        ca = self.audit / "mitmproxy/mitmproxy-ca-cert.pem"
        ca.parent.mkdir(parents=True)
        ca.write_text("-----BEGIN CERTIFICATE-----\nZmFrZQ==\n-----END CERTIFICATE-----\n")
        backend = self.home / "fake"
        backend.write_text("""#!/bin/sh
echo "$*" >> "$LEAGUE_LINUX_HOME/events"
case "$*" in
  *'.league-audit-ca.sh'*) sleep "${FAKE_DELAY:-0}"; exit 7;;
  *delete-certificate*) exit "${FAIL_DELETE:-0}";;
esac
exit 0
""")
        backend.chmod(0o700)
        (self.home / "config.json").write_text(json.dumps({"backend": str(backend)}))
        self.env = dict(os.environ, LEAGUE_LINUX_HOME=str(self.home), LEAGUE_LINUX_BIN="/bin/true",
                        LEAGUE_AUDIT_MODE="proxy", MITMDUMP="/bin/false", FAIL_DELETE="0")
        self.script = ROOT / "scripts/telemetry-audit.sh"

    def test_partial_trust_failure_runs_cleanup(self):
        for fail in ("0", "1"):
            with self.subTest(fail=fail):
                result = subprocess.run([self.script], env=dict(self.env, FAIL_DELETE=fail),
                                        text=True, capture_output=True, timeout=10)
                self.assertNotEqual(result.returncode, 0)
                events = (self.home / "events").read_text()
                self.assertIn("remove-trusted-cert", events)
                self.assertIn("delete-certificate", events)
                self.assertEqual((self.shared / ".league-audit-ca.pem").exists(), fail == "1")
                self.assertEqual("could not be verified" in result.stderr, fail == "1")
                self.assertFalse((self.shared / ".league-audit-ca.sh").exists())

    def test_interruption_and_overlapping_audit(self):
        with subprocess.Popen([self.script], env=dict(self.env, FAKE_DELAY="1"),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            events = self.home / "events"
            for _ in range(100):
                if events.exists() and ".league-audit-ca.sh" in events.read_text():
                    break
                time.sleep(.025)
            other = subprocess.run([self.script], env=self.env, capture_output=True, timeout=5)
            self.assertIn(b"Another audit", other.stderr)
            process.send_signal(signal.SIGTERM)
            process.communicate(timeout=10)
            self.assertEqual(process.returncode, 130)
            self.assertIn("delete-certificate", events.read_text())
            self.assertFalse((self.shared / ".league-audit-ca.pem").exists())

    def test_budget_refuses_large_directory_before_launch(self):
        (self.audit / "unrelated").write_bytes(b"x" * 1024**2)
        result = subprocess.run([self.script], env=dict(self.env, LEAGUE_AUDIT_MAX_MIB="1"),
                                capture_output=True, timeout=5)
        self.assertIn(b"budget reached", result.stderr)
        self.assertFalse((self.home / "events").exists())
