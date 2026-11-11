import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import migration_lock as ml  # noqa: E402

STALE_PID = "999999999"


class LockModuleTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)

    def test_acquire_writes_pid_and_refuses_second(self):
        p = ml.acquire(self.d)
        self.assertEqual(p.read_text(), str(os.getpid()))
        with self.assertRaises(FileExistsError):
            ml.acquire(self.d)

    def test_lock_status_live_stale_none(self):
        self.assertEqual(ml.lock_status(self.d), "none")
        ml.acquire(self.d)
        self.assertEqual(ml.lock_status(self.d), "live")
        ml.lock_path(self.d).write_text(STALE_PID)
        self.assertEqual(ml.lock_status(self.d), "stale")
        ml.lock_path(self.d).write_text("garbage")
        self.assertEqual(ml.lock_status(self.d), "stale")

    def test_release_is_idempotent(self):
        ml.acquire(self.d)
        ml.release(self.d)
        ml.release(self.d)
        self.assertEqual(ml.lock_status(self.d), "none")

    def test_exit_if_locked(self):
        ml.exit_if_locked(self.d, "x.py")
        ml.acquire(self.d)
        with self.assertRaises(SystemExit) as cm:
            ml.exit_if_locked(self.d, "x.py")
        self.assertEqual(cm.exception.code, 3)


class SubprocessTestBase(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.state = root / "state"
        self.vault = root / "vault"
        stub = root / "stub" / "claude_agent_sdk"
        self.state.mkdir()
        self.vault.mkdir()
        stub.mkdir(parents=True)
        (stub / "__init__.py").write_text('raise RuntimeError("SDK called in test")\n')
        self.env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_INVOKED_BY", "PYTHONPATH")}
        self.env["LYT_STATE_DIR"] = str(self.state)
        self.env["MEMORY_VAULT_DIR"] = str(self.vault)
        self.env["PYTHONPATH"] = str(root / "stub")

    def run_py(self, args, code=None):
        cmd = [sys.executable] + (["-c", code] if code else []) + args
        return subprocess.run(
            cmd, env=self.env, cwd=str(SCRIPTS), capture_output=True, text=True, timeout=60
        )

    def lock(self, content=None):
        ml.lock_path(self.state).write_text(content if content is not None else str(os.getpid()))


class EntryPointsTest(SubprocessTestBase):
    def test_entry_points_exit_3_while_locked(self):
        self.lock()
        cases = [
            ["compile.py", "--dry-run"],
            ["compile-meetings.py", "--dry-run"],
            ["lint.py", "--structural-only"],
            ["query.py", "q"],
        ]
        for args in cases:
            with self.subTest(script=args[0]):
                r = self.run_py(args)
                self.assertEqual(r.returncode, 3, r.stderr)
                self.assertIn("migration lock", r.stderr)

    def test_compile_dry_run_unlocked_not_blocked(self):
        r = self.run_py(["compile.py", "--dry-run"])
        self.assertNotEqual(r.returncode, 3, r.stderr)

    def test_save_state_refuses_while_locked(self):
        self.lock()
        code = (
            "import utils, migration_lock\n"
            "try:\n"
            "    utils.save_state({})\n"
            "except migration_lock.MigrationLockedError:\n"
            "    print('refused')\n"
        )
        r = self.run_py([], code=code)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("refused", r.stdout)
        self.assertFalse((self.state / "state.json").exists())

    def test_save_state_writes_when_unlocked(self):
        r = self.run_py([], code="import utils; utils.save_state({'a': 1})")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.state / "state.json").exists())

    def test_flush_keeps_context_file_and_logs_stale_lock(self):
        self.lock(STALE_PID)
        ctx = self.state / "ctx.md"
        ctx.write_text("some context")
        r = self.run_py(["flush.py", str(ctx), "sess1"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(ctx.exists())
        log = (self.state / "flush.log").read_text()
        self.assertIn("ERROR", log)
        self.assertIn(str(ml.lock_path(self.state)), log)
        self.assertIn(str(ctx), log)

    def test_flush_keeps_context_file_on_live_lock(self):
        self.lock()
        ctx = self.state / "ctx.md"
        ctx.write_text("some context")
        r = self.run_py(["flush.py", str(ctx), "sess2"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(ctx.exists())
        log = (self.state / "flush.log").read_text()
        self.assertIn("INFO", log)
        self.assertNotIn("ERROR", log)

    def session_start_context(self):
        r = self.run_py(["session-start.py"])
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]

    def test_session_start_warns_when_locked(self):
        self.lock()
        ctx = self.session_start_context()
        self.assertTrue(ctx.startswith("WARNING: meetings migration lock"), ctx[:80])
        self.assertIn(str(ml.lock_path(self.state)), ctx)
        self.assertIn("(live)", ctx)

    def test_session_start_no_warning_when_unlocked(self):
        self.assertNotIn("migration lock", self.session_start_context())


if __name__ == "__main__":
    unittest.main()
