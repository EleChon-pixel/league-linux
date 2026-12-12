import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import league_linux as app


class UsabilityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, HOME=tmp.name, XDG_CONFIG_HOME=tmp.name + "/config", XDG_DATA_HOME=tmp.name + "/data",
                         LEAGUE_LINUX_HOME=tmp.name + "/league")
        env.start()
        self.addCleanup(env.stop)
        self.m = app.Manager()

    def test_uninstall_preserves_data_and_refuses_modified_files(self):
        with patch.object(self.m, "run"), patch("builtins.print"), \
                patch.object(self.m, "status", return_value={"service": {"ActiveState": "inactive"}}):
            app.install(self.m)
            files = app.integration_files(self.m)
            self.m.prefix.mkdir()
            save = self.m.prefix / "save"
            save.write_text("test")
            wrapper = self.root / ".local/bin/league-linux"
            wrapper.write_text("custom")
            with self.assertRaisesRegex(app.Error, "Modified"):
                app.uninstall(self.m)
            self.assertTrue(all(path.exists() for path in files))
            wrapper.write_text(files[wrapper][0])
            app.uninstall(self.m)
            self.assertFalse(any(path.exists() for path in files))
            self.assertEqual(save.read_text(), "test")

    def test_progress_tail_and_error(self):
        calls = []
        message = app.build_with_progress([sys.executable, "-c",
            "import time; print('building', flush=True); time.sleep(.8); raise SystemExit(4)"], calls.append)
        self.assertIn("building", "".join(calls))
        self.assertIn("exit 4", message)
        message = app.build_with_progress([sys.executable, "-c", "print('x'*20000+'done')"], calls.append)
        self.assertIn("done", message)
        self.assertLess(len(message), 8500)

    def test_rollback_retries_failed_validation_and_uses_saved_package(self):
        self.m.ensure_home()
        previous = self.m.home / "package-previous"
        with self.assertRaisesRegex(app.Error, "No saved runtime"):
            self.m.rollback()
        previous.symlink_to(self.root)
        with patch.object(self.m, "pin_package") as pin, patch.object(self.m, "run"), \
                patch.object(self.m, "backend", return_value="fake"), patch.object(self.m, "provision_identity"), \
                patch.object(self.m, "package_ready", side_effect=[False, True]), patch("builtins.print"):
            with self.assertRaisesRegex(app.Error, "validation failed"):
                self.m.rollback()
            self.assertTrue(previous.is_symlink())
            self.m.rollback()
            pin.assert_called_with("package", previous)
            self.assertFalse(previous.is_symlink())

    def test_prepare_preserves_validated_package_before_activation(self):
        self.m.ensure_home()
        current = self.m.home / "package"
        current.symlink_to(self.root)
        candidate = self.m.home / "package-candidate"
        (self.root / "source/.git").mkdir(parents=True)
        (self.root / "upstream.lock.json").write_text('{"directory":"source","revision":"pinned"}')
        def run(args, **kw):
            if "rev-parse" in args:
                return subprocess.CompletedProcess(args, 0, "pinned")
            if "build" in args:
                candidate.symlink_to(self.root / "source")
            return subprocess.CompletedProcess(args, 0, "")
        with patch.object(app, "ROOT", self.root), patch.object(self.m, "run", run), \
                patch.object(self.m, "dependency_checks", return_value=[]), patch.object(self.m, "nix"), \
                patch.object(self.m, "package_ready", return_value=True), patch.object(self.m, "update_runtime"), \
                patch.object(self.m, "pin_package") as pin, patch("builtins.print"):
            self.m.prepare()
            self.assertEqual([x.args for x in pin.call_args_list],
                             [("package-previous", current), ("package", candidate)])
