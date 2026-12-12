"""Offline checks for the pinned source fetcher."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


def git(directory, *args):
    return subprocess.check_output(["git", "-C", directory, *args], text=True).strip()


class FetchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.root = base / "launcher"
        self.root.mkdir()
        git(self.root, "init", "-q")
        (self.root / "scripts").mkdir()
        self.script = self.root / "scripts/fetch-upstream.sh"
        shutil.copyfile(Path(__file__).resolve().parents[1] / "scripts" / self.script.name, self.script)
        fork = base / "fork"
        fork.mkdir()
        git(fork, "init", "-q")
        (fork / "file").write_text("pinned")
        git(fork, "add", "file")
        git(fork, "-c", "user.name=Test", "-c", "user.email=test@example.org",
            "commit", "-qm", "fixture")
        self.revision = git(fork, "rev-parse", "HEAD")
        self.target = self.root / "upstream/runtime"
        pin = {"repository": fork.as_uri(), "revision": self.revision, "directory": "upstream/runtime"}
        (self.root / "upstream.lock.json").write_text(json.dumps(pin))
        git(self.root, "add", ".")
        git(self.root, "-c", "user.name=Test", "-c", "user.email=test@example.org",
            "commit", "-qm", "launcher")

    def fetch(self):
        return subprocess.run(["sh", self.script], text=True, capture_output=True, cwd=self.root)

    def test_existing_origin_does_not_override_fork_or_lose_edits(self):
        result = self.fetch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(git(self.target, "rev-parse", "HEAD"), self.revision)
        other = (self.root / "unrelated").as_uri()
        git(self.target, "remote", "set-url", "origin", other)
        git(self.target, "switch", "-qc", "development")
        result = self.fetch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(git(self.target, "branch", "--show-current"), "development")
        git(self.target, "-c", "user.name=Test", "-c", "user.email=test@example.org",
            "commit", "--allow-empty", "-qm", "new work")
        result = self.fetch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(git(self.target, "rev-parse", "HEAD"), self.revision)
        self.assertEqual(git(self.target, "remote", "get-url", "origin"), other)
        (self.target / "file").write_text("edited")
        self.assertIn("local changes", self.fetch().stderr)
        self.assertEqual((self.target / "file").read_text(), "edited")

    def test_existing_empty_directory_cannot_select_parent_repository(self):
        self.target.mkdir(parents=True)
        head = git(self.root, "rev-parse", "HEAD")
        result = self.fetch()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("separate Git checkout", result.stderr)
        self.assertEqual(git(self.root, "rev-parse", "HEAD"), head)
