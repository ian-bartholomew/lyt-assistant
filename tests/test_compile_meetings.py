import json
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(TESTS.parent / "scripts"))

import meetings  # noqa: E402
import test_migration_lock as tml  # noqa: E402

BODY = "## Summary\n\nWe talked.\n"


class CompileMeetingsTest(tml.SubprocessTestBase):
    def setUp(self):
        super().setUp()
        self.meetings_dir = self.vault / "meetings"

    def make(self, slug, body, date="2026-11-09"):
        return meetings.write_meeting(
            self.meetings_dir, date, slug, {"meeting_name": slug, "date": date}, body, None
        )

    def set_state(self, hashes):
        state = {"meetings_ingested": {k: {"hash": v} for k, v in hashes.items()}}
        (self.state / "state.json").write_text(json.dumps(state))

    def test_dry_run_lists_uncompiled_non_stub_meetings(self):
        self.make("a", BODY)
        self.make("b", "")
        c = self.make("c", BODY)
        self.set_state({"2026-11-09-c": meetings.summary_hash(c)})
        r = self.run_py(["compile-meetings.py", "--dry-run"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("- 2026-11-09-a", r.stdout)
        self.assertNotIn("2026-11-09-b", r.stdout)
        self.assertNotIn("2026-11-09-c", r.stdout)

    def test_dry_run_detects_changed_summary(self):
        self.make("c", BODY)
        self.set_state({"2026-11-09-c": "0000000000000000"})
        r = self.run_py(["compile-meetings.py", "--dry-run"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("- 2026-11-09-c", r.stdout)

    def test_meeting_flag_errors(self):
        self.make("b", "")
        r = self.run_py(["compile-meetings.py", "--meeting", "2026-11-09-missing"])
        self.assertEqual(r.returncode, 1)
        self.assertIn("no meeting with id '2026-11-09-missing'", r.stdout + r.stderr)
        r = self.run_py(["compile-meetings.py", "--meeting", "2026-11-09-b"])
        self.assertEqual(r.returncode, 1)
        self.assertIn("meeting '2026-11-09-b' has no summary (stub)", r.stdout + r.stderr)

    def test_legacy_folder_exits_2(self):
        (self.meetings_dir / "2026-11-09-old").mkdir(parents=True)
        r = self.run_py(["compile-meetings.py", "--dry-run"])
        self.assertEqual(r.returncode, 2)
        self.assertIn("migrat", r.stderr)

    def test_prompt_uses_new_summary_path(self):
        self.make("a", BODY)
        code = (
            "import importlib.util, meetings\n"
            "from config import MEETINGS_DIR\n"
            "spec = importlib.util.spec_from_file_location('cm', 'compile-meetings.py')\n"
            "cm = importlib.util.module_from_spec(spec); spec.loader.exec_module(cm)\n"
            "m = meetings.list_meetings(MEETINGS_DIR)[0]\n"
            "print(cm._build_meeting_prompt('schema', 'index', '', m, 'content', {}))\n"
        )
        r = self.run_py([], code=code)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('  - "meetings/2026/11/09/a.md"', r.stdout)
        self.assertIn("**Source file:** meetings/2026/11/09/a.md", r.stdout)
        self.assertIn("- Source: meetings/2026/11/09/a.md", r.stdout)
        self.assertNotIn("Source directory", r.stdout)


if __name__ == "__main__":
    unittest.main()
