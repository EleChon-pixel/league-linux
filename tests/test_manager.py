import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import league_linux as app


class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "state"
        self.manager = app.Manager(self.home)

    def test_unbuilt_runtime_never_starts_service_or_installer(self):
        with patch.object(self.manager, "run") as run:
            with self.assertRaisesRegex(app.Error, "not built"):
                self.manager.start()
            run.assert_not_called()
        with patch("sys.stdin.isatty", return_value=True), patch.object(self.manager, "run") as run:
            with self.assertRaisesRegex(app.Error, "not built"):
                self.manager.install_client()
            run.assert_not_called()

    def test_lock_serializes_build_install_and_session(self):
        other = app.Manager(self.home)
        self.assertFalse(other.operation_active())
        self.assertFalse(self.home.exists())
        with self.manager.operation():
            self.assertTrue(other.operation_active())
            with self.assertRaisesRegex(app.Error, "Another"):
                with other.operation():
                    self.fail("second operation acquired the lock")
        with other.operation():
            pass
        self.assertFalse(other.operation_active())

    def test_settings_roundtrip_and_invalid_configuration(self):
        self.manager.configure("euw", "nvidia", 3)
        loaded = app.Manager(self.home)
        self.assertEqual((loaded.region, loaded.gpu, loaded.jobs), ("euw", "nvidia", 3))
        self.assertEqual(self.manager.config_file.stat().st_mode & 0o777, 0o600)
        self.manager.config_file.write_text('{"jobs": 0}')
        with self.assertRaisesRegex(app.Error, "jobs"):
            app.Manager(self.home)

    def test_dedicated_workspace_and_gpu_environment(self):
        self.manager.configure(gpu="nvidia")
        with patch.dict(os.environ, {"DYLD_INSERT_LIBRARIES": "unexpected.dylib"}):
            env = app.Manager(self.home).environment()
        self.assertEqual(env["DPREFIX"], str(self.home / "prefix"))
        self.assertEqual(env["XDG_DATA_HOME"], str(self.home / "runtime-data"))
        self.assertEqual(env["__NV_PRIME_RENDER_OFFLOAD"], "1")
        self.assertNotIn("DYLD_INSERT_LIBRARIES", env)

    def test_systemd_argument_escaping(self):
        self.assertEqual(app.systemd_quote('/tmp/a b%$"c'), '"/tmp/a b%%$$\\"c"')
        with self.assertRaises(app.Error):
            app.systemd_quote("/tmp/bad\nExecStart=anything")
        unit = app.unit_text(self.manager)
        self.assertIn("KillMode=control-group", unit)
        self.assertIn("Restart=no", unit)
        self.assertNotIn("[Install]", unit)
        self.assertNotIn("pkill", unit)

    def test_build_stops_at_missing_prerequisites(self):
        with patch.object(self.manager, "dependency_checks", return_value=[
                {"name": "nix", "ok": False, "detail": "missing"}]), \
                patch.object(self.manager, "run") as run:
            with self.assertRaisesRegex(app.Error, "nix: missing"):
                self.manager.prepare()
            run.assert_not_called()

    def test_identity_uses_the_fixed_mac_profile(self):
        tool = self.manager.workspace / "tools/configure-darling-platform.py"
        with patch.object(self.manager, "run") as run:
            with self.assertRaisesRegex(app.Error, "identity tool missing"):
                self.manager.provision_identity()
            tool.parent.mkdir(parents=True)
            tool.write_text("")
            self.manager.provision_identity()
        command = [str(x) for x in run.call_args.args[0]]
        self.assertEqual(command[1:], [str(tool), "--prefix", str(self.manager.prefix), "--provision",
                                       "--hardware-profile", "macmini8,1",
                                       "--os-profile", "sonoma-14.7-23H124", "--write"])

    def test_build_umask_creates_launchctl_compatible_directories(self):
        directory = Path(self.tmp.name) / "LaunchDaemons"
        previous = os.umask(0o002)
        try:
            self.manager.run([sys.executable, "-c",
                              "import os, sys; os.mkdir(sys.argv[1])", str(directory)],
                             umask=0o022)
            inherited = os.umask(previous)
        finally:
            os.umask(previous)
        self.assertEqual(directory.stat().st_mode & 0o777, 0o755)
        self.assertEqual(inherited, 0o002)

    def test_start_writes_only_selected_environment(self):
        config = Path(self.tmp.name) / "config"
        unit = config / "systemd/user" / app.UNIT
        unit.parent.mkdir(parents=True)
        unit.write_text("test unit")
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(config), "DISPLAY": ":123",
                                      "UNRELATED_SECRET": "should-not-be-copied"}), \
                patch.object(self.manager, "package_ready", return_value=True), \
                patch.object(self.manager, "client_installed", return_value=True), \
                patch.object(self.manager, "run") as run:
            self.manager.start()
            self.assertEqual(run.call_args.args[0], ["systemctl", "--user", "start", app.UNIT])
        text = (self.home / "session.env").read_text()
        self.assertIn('DISPLAY=":123"', text)
        self.assertNotIn("UNRELATED_SECRET", text)

    def test_failed_upstream_validation_is_not_ready(self):
        backend = self.home / "package/bin/darling-lol"
        backend.parent.mkdir(parents=True)
        backend.write_text("#!/bin/sh\nexit 0\n")
        backend.chmod(0o755)
        script = self.manager.workspace / "scripts/nix-state.py"
        script.parent.mkdir(parents=True)
        script.write_text("raise SystemExit(1)\n")
        self.assertFalse(self.manager.package_ready())
        script.write_text("raise SystemExit(0)\n")
        self.assertTrue(self.manager.package_ready())

    def test_commands_preserve_literal_metacharacters_without_shell(self):
        text = 'value; $(touch /tmp/league-should-not-exist) `id`'
        result = self.manager.run([sys.executable, "-c", "import sys; print(sys.argv[1])", text], capture=True)
        self.assertEqual(result.stdout.strip(), text)

    def test_service_error_is_not_reported_as_inactive(self):
        bad = subprocess.CompletedProcess([], 1, "", "Failed to connect to bus")
        with patch.object(self.manager, "run", return_value=bad):
            with self.assertRaisesRegex(app.Error, "unavailable"):
                self.manager.status()

    def test_install_renders_portable_files_and_working_cli(self):
        home = Path(self.tmp.name) / "user with spaces"
        config, data = home / "config", home / "data"
        with patch.dict(os.environ, {"HOME": str(home), "XDG_CONFIG_HOME": str(config),
                                     "XDG_DATA_HOME": str(data)}), \
                patch.object(self.manager, "run") as run, patch("builtins.print"):
            app.install(self.manager)
            run.assert_called_once_with(["systemctl", "--user", "daemon-reload"], capture=True)
            binary = home / ".local/bin/league-linux"
            result = subprocess.run([binary, "--help"], check=True, capture_output=True, text=True)
            self.assertIn("install-client", result.stdout)
            unit = (config / "systemd/user" / app.UNIT).read_text()
            self.assertIn(f'EnvironmentFile=-{self.home}/session.env', unit)
            self.assertIn(f'"{app.ROOT}/league_linux.py" _session', unit)
            for suffix, action in (("", "gui"), ("-play", "play"), ("-quit", "quit")):
                entry = data / f"applications/league-linux{suffix}.desktop"
                self.assertIn(f'Exec="{binary}" {action}\n', entry.read_text())

    def test_play_entry_starts_session_and_offers_stop_and_manager(self):
        entries = app.desktop_entries(Path('/home/u/my "bin"/league%linux'))
        play = entries["play"]
        self.assertIn('Exec="/home/u/my \\"bin\\"/league%%linux" play\n', play)
        self.assertIn('Actions=stop;manager;', play)
        self.assertIn('[Desktop Action stop]\nName=Stop session\nExec="/home/u/my \\"bin\\"/league%%linux" stop', play)
        self.assertIn('Exec="/home/u/my \\"bin\\"/league%%linux" gui', entries["manager"])
        self.assertIn('Name=Quit League\nComment=', entries["quit"])
        self.assertIn('Exec="/home/u/my \\"bin\\"/league%%linux" quit\n', entries["quit"])

    def test_quit_stops_the_session_and_notifies(self):
        with patch.object(app.Manager, "stop") as stop, patch.object(app, "notify") as notify:
            self.assertEqual(app.main(["quit"]), 0)
        stop.assert_called_once_with()
        self.assertEqual(notify.call_args.args[0], "League closed")
        with patch.object(app.Manager, "stop", side_effect=app.Error("systemctl timed out")), \
                patch.object(app, "notify") as notify, patch("sys.stderr"):
            self.assertEqual(app.main(["quit"]), 1)
        notify.assert_called_once_with("League could not be closed", "systemctl timed out")

    def test_play_reports_failures_as_notifications(self):
        stopped = {"service": {"ActiveState": "inactive"}}
        with patch.object(app.Manager, "status", return_value=stopped), \
                patch.object(app.Manager, "start", side_effect=app.Error("Runtime is not built")), \
                patch.object(app, "notify") as notify, patch("sys.stderr"):
            self.assertEqual(app.main(["play"]), 1)
        notify.assert_called_once_with("League could not start", "Runtime is not built")
        with patch.object(app.Manager, "status", return_value=stopped), \
                patch.object(app.Manager, "start"), patch.object(app, "notify") as notify:
            self.assertEqual(app.main(["play"]), 0)
        self.assertEqual(notify.call_args.args[0], "Starting League")

    def test_play_raises_the_running_client_instead_of_starting_again(self):
        running = {"service": {"ActiveState": "active"}}
        with patch.object(app.Manager, "status", return_value=running), \
                patch.object(app.Manager, "start") as start, \
                patch.object(app, "raise_client_windows", return_value=True) as raise_windows, \
                patch.object(app, "notify") as notify:
            self.assertEqual(app.main(["play"]), 0)
        start.assert_not_called()
        raise_windows.assert_called_once_with()
        notify.assert_not_called()
        # No visible window (closed into the background): restart the session.
        with patch.object(app.Manager, "status", return_value=running), \
                patch.object(app.Manager, "audit_active", return_value=False), \
                patch.object(app.Manager, "session_age", return_value=600.0), \
                patch.object(app, "session_activity", return_value=False), \
                patch.object(app.Manager, "stop") as stop, \
                patch.object(app.Manager, "start") as start, \
                patch.object(app, "raise_client_windows", return_value=False), \
                patch.object(app, "notify") as notify:
            self.assertEqual(app.main(["play"]), 0)
        stop.assert_called_once_with()
        start.assert_called_once_with()
        self.assertEqual([c.args[0] for c in notify.call_args_list],
                         ["Restarting League", "Starting League"])

    def test_play_requires_confirmed_inactivity_before_restart(self):
        for age, activity in ((600, True), (600, None), (None, False)):
            with self.subTest(age=age, activity=activity), \
                    patch.object(app.Manager, "status", return_value={"service": {"ActiveState": "active"}}), \
                    patch.object(app.Manager, "audit_active", return_value=False), \
                    patch.object(app.Manager, "session_age", return_value=age), \
                    patch.object(app.Manager, "stop") as stop, patch.object(app.Manager, "start") as start, \
                    patch.object(app, "raise_client_windows", return_value=False), \
                    patch.object(app, "session_activity", return_value=activity), patch.object(app, "notify"):
                self.assertEqual(app.main(["play"]), 0)
                stop.assert_not_called()
                start.assert_not_called()

    def test_session_activity_during_match_load_and_probe_errors(self):
        with patch.object(app, "client_windows_present", return_value=False), \
                patch("shutil.which", return_value="/usr/bin/pgrep"), patch("subprocess.run") as run:
            for status, expected in ((0, True), (1, False), (2, None)):
                run.return_value = subprocess.CompletedProcess([], status, "", "")
                self.assertIs(app.session_activity(":1"), expected)
        with patch("shutil.which", return_value=None):
            self.assertIsNone(app.session_activity(":1"))
        with patch("shutil.which", return_value="/usr/bin/xdotool"), patch("subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 1, "", "Cannot open display")
            self.assertIsNone(app.session_activity(":1"))

    def test_play_leaves_audited_or_starting_sessions_running(self):
        running = {"service": {"ActiveState": "active"}}
        for audited, age, title in ((True, 600.0, "League is being audited"),
                                    (False, 5.0, "League is starting")):
            with patch.object(app.Manager, "status", return_value=running), \
                    patch.object(app.Manager, "audit_active", return_value=audited), \
                    patch.object(app.Manager, "session_age", return_value=age), \
                    patch.object(app.Manager, "stop") as stop, \
                    patch.object(app.Manager, "start") as start, \
                    patch.object(app, "raise_client_windows", return_value=False), \
                    patch.object(app, "notify") as notify:
                self.assertEqual(app.main(["play"]), 0)
            stop.assert_not_called()
            start.assert_not_called()
            self.assertEqual([c.args[0] for c in notify.call_args_list], [title])

    def test_audit_marker_needs_a_live_process(self):
        marker = self.home / "audit/.active"
        self.assertFalse(self.manager.audit_active())
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(str(os.getpid()))
        self.assertTrue(self.manager.audit_active())
        marker.write_text("999999999")
        self.assertFalse(self.manager.audit_active())

    def test_client_windows_present_needs_xdotool(self):
        with patch("shutil.which", return_value=None):
            self.assertIsNone(app.client_windows_present(":1"))
        self.assertIsNone(app.client_windows_present(""))

    def test_client_windows_present_reports_mapped_windows(self):
        def which(name):
            return "/usr/bin/" + name if name in ("xdotool", "xwininfo") else None
        def run(cmd, **kw):
            if cmd[0] == "xdotool":
                out = "123\n" if cmd[-1] == "Riot Client" else ""
                return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="Map State: IsViewable\n", stderr="")
        with patch("shutil.which", side_effect=which), patch("subprocess.run", side_effect=run):
            self.assertTrue(app.client_windows_present(":1"))
        def run_unmapped(cmd, **kw):
            if cmd[0] == "xdotool":
                return subprocess.CompletedProcess(cmd, 0, stdout="123\n", stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="Map State: IsUnMapped\n", stderr="")
        with patch("shutil.which", side_effect=which), patch("subprocess.run", side_effect=run_unmapped):
            self.assertFalse(app.client_windows_present(":1"))

    def test_stop_backend_tells_the_session_before_stopping(self):
        import signal
        calls = []
        with patch.dict(os.environ, {"MAINPID": "4242"}), \
             patch.object(app.os, "kill", side_effect=lambda *a: calls.append(("kill", *a))), \
             patch.object(app.Manager, "backend", return_value="backend"), \
             patch.object(app.Manager, "run", side_effect=lambda *a, **k: calls.append(("run", a[0]))):
            self.manager.stop_backend()
        self.assertEqual(calls, [("kill", 4242, signal.SIGTERM), ("run", ["backend", "--stop"])])

    def test_unit_treats_backend_shutdown_exit_as_success(self):
        text = app.unit_text(self.manager)
        self.assertIn("SuccessExitStatus=1", text)

    def test_cosmic_terminal_action_uses_argument_separator(self):
        with patch("shutil.which", side_effect=lambda name: "/usr/bin/cosmic-term" if name == "cosmic-term" else None), \
                patch("subprocess.Popen") as launch:
            app.terminal("prepare")
        command = launch.call_args.args[0]
        self.assertEqual(command[:2], ["cosmic-term", "--"])
        self.assertEqual(command[-1], "prepare")
        self.assertTrue(command[-2].endswith("scripts/terminal-action.py"))


if __name__ == "__main__":
    unittest.main()
