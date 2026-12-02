import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock
from pathlib import Path
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]


def load_script(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(module)
    return module


m = load_script("meetings", "meetings.py")


class MeetingsLayoutTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.stub = self.root / "stub.md"
        self.full = self.root / "full.md"

    def make_day(self, y, mo, d, *names):
        day = self.root / y / mo / d
        day.mkdir(parents=True, exist_ok=True)
        for n in names:
            (day / n).write_text("x\n")
        return day

    def test_summary_and_transcript_paths(self):
        s = m.summary_path_for(self.root, "2026-11-09", "platform-standup")
        self.assertEqual(s, self.root / "2026/11/09/platform-standup.md")
        self.assertEqual(
            m.transcript_path_for(s), self.root / "2026/11/09/platform-standup.transcript.md"
        )

    def test_list_meetings_derives_ids_and_skips_noise(self):
        self.make_day(
            "2026", "11", "09",
            "platform-standup.md", "platform-standup.transcript.md",
            "solo.transcript.md", "Untitled.md", ".DS_Store", "notes 2.md",
        )
        ms = m.list_meetings(self.root)
        self.assertEqual([x.id for x in ms], ["2026-11-09-platform-standup"])
        self.assertEqual(
            ms[0].transcript, self.root / "2026/11/09/platform-standup.transcript.md"
        )

    def test_list_meetings_since_is_inclusive(self):
        self.make_day("2026", "11", "08", "a.md")
        self.make_day("2026", "11", "09", "b.md")
        self.assertEqual(
            [x.date for x in m.list_meetings(self.root, since="2026-11-09")], ["2026-11-09"]
        )

    def test_find_legacy_dirs_uses_loose_pattern(self):
        (self.root / "2026-11-09--x").mkdir()
        (self.root / "2026").mkdir()
        self.assertEqual(m.find_legacy_dirs(self.root), [self.root / "2026-11-09--x"])

    def test_list_meetings_raises_on_legacy_folder(self):
        (self.root / "2026-11-09-platform-standup").mkdir()
        with self.assertRaises(m.LegacyLayoutError) as cm:
            m.list_meetings(self.root)
        self.assertIn("2026-11-09-platform-standup", str(cm.exception))
        self.assertIn("migrat", str(cm.exception))

    def test_meeting_from_path_rejects_bad_paths(self):
        self.assertIsNone(m.meeting_from_path(self.root, self.root / "2026/11/09/Bad Name.md"))
        self.assertIsNone(m.meeting_from_path(self.root, self.root / "2026/11/a.md"))
        ok = m.meeting_from_path(self.root, self.root / "2026/11/09/x.md")
        self.assertEqual((ok.id, ok.slug, ok.transcript), ("2026-11-09-x", "x", None))

    def test_validators_reject_a_trailing_newline(self):
        self.assertIsNone(m.SLUG_RE.match("standup\n"))
        self.assertIsNone(m.ID_RE.match("2026-11-09-standup\n"))
        self.assertIsNone(m._LEGACY_DIR_RE.match("2026-11-09-standup\n"))
        self.assertEqual(m.render_value("zoom\n"), '"zoom\\n"')
        self.assertEqual(m.render_value("2026-11-09\n"), '"2026-11-09\\n"')
        with self.assertRaises(ValueError):
            m.write_meeting(self.root, "2026-11-09", "standup\n", {}, "x", None)
        with self.assertRaises(ValueError):
            m.write_meeting(self.root, "2026-11-09\n", "standup", {}, "x", None)

    def test_render_value_round_trips(self):
        for v in ["pitbull-planning", "2026-11-06", "https://docs.zoom.us/doc/x", "45m 2s",
                  "123", "true", "null", "", 89019896228, None, ["Ian B", "Kareem S"],
                  {"SPEAKER_00": "Ian"}]:
            text = m.render_frontmatter({"k": v}) + "body\n"
            self.assertEqual(m.parse_frontmatter(text)["k"], v)
        self.assertEqual(m.render_value("2026-11-06"), "2026-11-06")
        self.assertEqual(m.render_value("123"), '"123"')
        for s in ["No", "yes", "OFF", "None", "Null", "~", "012", "1_000", "10:30", "1e3", "45m 2s"]:
            self.assertTrue(m.render_value(s).startswith('"'), s)

    def test_parse_frontmatter_accepts_obsidian_block_lists(self):
        text = "---\nmeeting_uuid: FB85-AE\nattendees:\n  - Ian B\n  - Kareem S\ndate: 2026-11-06\n---\nbody\n"
        fm = m.parse_frontmatter(text)
        self.assertEqual(fm["meeting_uuid"], "FB85-AE")
        self.assertEqual(fm["attendees"], ["Ian B", "Kareem S"])
        self.assertEqual(fm["date"], "2026-11-06")

    def test_parse_frontmatter_no_block_returns_empty(self):
        self.assertEqual(m.parse_frontmatter("# just a body\n"), {})

    def test_parse_frontmatter_obsidian_forms(self):
        text = "---\nmeeting: 'Ian''s sync'\nspeaker_map:\n  SPEAKER_00: Ian\n  SPEAKER_01: Kareem\nmeeting_uuid: AB\n---\n"
        fm = m.parse_frontmatter(text)
        self.assertEqual(fm["meeting"], "Ian's sync")
        self.assertEqual(fm["speaker_map"], {"SPEAKER_00": "Ian", "SPEAKER_01": "Kareem"})
        self.assertEqual(fm["meeting_uuid"], "AB")

    def test_split_frontmatter(self):
        self.assertEqual(m.split_frontmatter("---\na: b\n---\nbody\n"), ("a: b", "body\n"))
        self.assertEqual(m.split_frontmatter("no fm\n"), (None, "no fm\n"))

    def test_is_simple_frontmatter(self):
        ok = [
            "meeting: Platform Standup",
            "attendees:\n  - Ian B\n  - Kareem S",
            "speaker_map:\n  SPEAKER_00: Ian",
            'speaker_map: {"SPEAKER_00": "Ian"}',
            "duration: 45m 2s",
        ]
        bad = ["notes: >\n  folded", "title: A: B", "x: y # c", "x: *alias", "x: 'q'",
               "a:\n  b: c\n    d: e", "a:\n  b: c\n d: e", "a:\n  y:", "a:\n  b:\n    c: d",
               "a:\n  - x\n  k: v", "a:\nx",
               "x: %a", "x: @a", "x: `a", "x: - a", "x: ? a"]
        for b in ok:
            self.assertTrue(m.is_simple_frontmatter(b), b)
        for b in bad:
            self.assertFalse(m.is_simple_frontmatter(b), b)

    def test_is_stub_and_summary_hash(self):
        self.stub.write_text(m.render_frontmatter({"date": "2026-11-09"}))
        self.assertTrue(m.is_stub(self.stub))
        self.full.write_bytes(b"---\na: b\n---\n# Summary\n")
        self.assertFalse(m.is_stub(self.full))
        self.assertEqual(
            m.summary_hash(self.full),
            hashlib.sha256(b"---\na: b\n---\n# Summary\n").hexdigest()[:16],
        )


class WriteMeetingTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_write_meeting_writes_summary_and_transcript(self):
        root = self.root
        p = m.write_meeting(root, "2026-11-09", "standup", {"meeting_uuid": "AB-CD", "date": "2026-11-09"}, "# S\n", "T\n")
        self.assertEqual(p, root / "2026/11/09/standup.md")
        self.assertEqual(m.parse_frontmatter(p.read_text())["meeting_uuid"], "AB-CD")
        self.assertEqual(m.split_frontmatter(p.read_text())[1], "# S\n")
        self.assertEqual((root / "2026/11/09/standup.transcript.md").read_text(), "T\n")

    def test_write_meeting_collision_uses_uuid_suffix(self):
        root = self.root
        m.write_meeting(root, "2026-11-09", "standup", {"meeting_uuid": "FB8546AE-E13C"}, "a\n", None)
        p = m.write_meeting(root, "2026-11-09", "standup", {"meeting_uuid": "12345678-9ABC"}, "b\n", None)
        self.assertEqual(p.name, "standup-12345678.md")

    def test_write_meeting_same_uuid_raises_and_writes_nothing(self):
        root = self.root
        fields = {"meeting_uuid": "FB8546AE-E13C"}
        m.write_meeting(root, "2026-11-09", "standup", fields, "a\n", "t\n")
        before = sorted(root.rglob("*"))
        with self.assertRaises(m.MeetingExistsError):
            m.write_meeting(root, "2026-11-09", "standup", fields, "z\n", "z\n")
        self.assertEqual(sorted(root.rglob("*")), before)
        self.assertEqual((root / "2026/11/09/standup.transcript.md").read_text(), "t\n")

    def test_write_meeting_third_distinct_collision_raises(self):
        root = self.root
        m.write_meeting(root, "2026-11-09", "standup", {"meeting_uuid": "AAAAAAAA-0000"}, "a\n", None)
        m.write_meeting(root, "2026-11-09", "standup", {"meeting_uuid": "BBBBBBBB-1111"}, "b\n", None)
        with self.assertRaises(m.CollisionExhaustedError):
            m.write_meeting(root, "2026-11-09", "standup", {"meeting_uuid": "BBBBBBBB-2222"}, "c\n", None)

    def test_write_meeting_collision_without_uuid_raises(self):
        root = self.root
        m.write_meeting(root, "2026-11-09", "standup", {}, "a\n", None)
        with self.assertRaises(m.CollisionExhaustedError):
            m.write_meeting(root, "2026-11-09", "standup", {}, "b\n", None)

    def test_write_meeting_concurrent_same_slug(self):
        root = self.root
        barrier = threading.Barrier(2)
        results, errors = {}, []

        def work(uuid, text):
            try:
                barrier.wait(timeout=10)
                results[uuid] = m.write_meeting(root, "2026-11-09", "standup", {"meeting_uuid": uuid}, text + "\n", "T-" + text + "\n")
            except Exception as exc:
                errors.append(exc)

        real_temp = m._write_temp

        def slow_temp(directory, text):
            time.sleep(0.3)
            return real_temp(directory, text)

        patcher = mock.patch.object(m, "_write_temp", slow_temp)
        patcher.start()
        self.addCleanup(patcher.stop)
        threads = [
            threading.Thread(target=work, args=("AAAAAAAA-0000", "a")),
            threading.Thread(target=work, args=("BBBBBBBB-1111", "b")),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        self.assertEqual(errors, [])
        names = sorted(p.name for p in results.values())
        self.assertEqual(len(names), 2)
        self.assertIn("standup.md", names)
        for uuid, path in results.items():
            self.assertEqual(m.parse_frontmatter(path.read_text())["meeting_uuid"], uuid)
            text = "a" if uuid.startswith("A") else "b"
            self.assertEqual(m.transcript_path_for(path).read_text(), "T-" + text + "\n")
        self.assertEqual(len(list((root / "2026/11/09").glob("*.md"))), 4)

    def test_write_meeting_unsluggable_uuid_ok_without_collision(self):
        p = m.write_meeting(self.root, "2026-11-09", "standup", {"meeting_uuid": "ab+/cd=="}, "a\n", None)
        self.assertEqual(p, self.root / "2026/11/09/standup.md")

    def test_write_meeting_unsluggable_uuid_collision_exhausted(self):
        m.write_meeting(self.root, "2026-11-09", "standup", {"meeting_uuid": "AAAAAAAA-0000"}, "a\n", None)
        with self.assertRaises(m.CollisionExhaustedError):
            m.write_meeting(self.root, "2026-11-09", "standup", {"meeting_uuid": "ab+/cd=="}, "b\n", None)

    def test_write_meeting_retry_after_suffix_is_skip(self):
        root = self.root
        m.write_meeting(root, "2026-11-09", "standup", {"meeting_uuid": "AAAAAAAA-0000"}, "a\n", None)
        m.write_meeting(root, "2026-11-09", "standup", {"meeting_uuid": "BBBBBBBB-1111"}, "b\n", None)
        with self.assertRaises(m.MeetingExistsError) as ctx:
            m.write_meeting(root, "2026-11-09", "standup", {"meeting_uuid": "BBBBBBBB-1111"}, "b\n", None)
        self.assertNotIsInstance(ctx.exception, m.CollisionExhaustedError)

    def test_write_meeting_failed_transcript_leaves_no_summary(self):
        root = self.root
        with mock.patch.object(m.os, "replace", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                m.write_meeting(root, "2026-11-09", "standup", {"meeting_uuid": "A"}, "a\n", "t\n")
        day = root / "2026/11/09"
        self.assertEqual(list(day.iterdir()), [])

    def test_write_meeting_failed_summary_removes_placed_transcript(self):
        root = self.root
        real = os.replace
        calls = []

        def flaky(src, dst):
            calls.append(dst)
            if len(calls) == 2:
                raise OSError("boom")
            return real(src, dst)

        with mock.patch.object(m.os, "replace", side_effect=flaky):
            with self.assertRaises(OSError):
                m.write_meeting(root, "2026-11-09", "standup", {"meeting_uuid": "A"}, "a\n", "t\n")
        self.assertEqual(list((root / "2026/11/09").iterdir()), [])

    def test_write_meeting_keeps_orphan_transcript(self):
        root = self.root
        day = root / "2026/11/09"
        day.mkdir(parents=True)
        (day / "standup.transcript.md").write_text("old\n")
        p = m.write_meeting(root, "2026-11-09", "standup", {"meeting_uuid": "ABCD-1234"}, "a\n", "new\n")
        self.assertEqual(p, day / "standup-abcd1234.md")
        self.assertEqual((day / "standup.transcript.md").read_text(), "old\n")
        self.assertEqual((day / "standup-abcd1234.transcript.md").read_text(), "new\n")

    def test_write_meeting_orphan_transcript_without_uuid_raises(self):
        day = self.root / "2026/11/09"
        day.mkdir(parents=True)
        (day / "standup.transcript.md").write_text("old\n")
        with self.assertRaises(m.CollisionExhaustedError):
            m.write_meeting(self.root, "2026-11-09", "standup", {}, "a\n", "new\n")
        self.assertEqual((day / "standup.transcript.md").read_text(), "old\n")
        self.assertFalse((day / "standup.md").exists())

    def test_write_meeting_refuses_legacy_layout(self):
        legacy = self.root / "2026-11-08-old-meeting"
        legacy.mkdir()
        with self.assertRaises(m.LegacyLayoutError):
            m.write_meeting(self.root, "2026-11-09", "standup", {"meeting_uuid": "A"}, "a\n", "t\n")
        self.assertFalse((self.root / "2026").exists())

    def test_write_meeting_stub_has_only_frontmatter(self):
        p = m.write_meeting(self.root, "2026-11-09", "solo", {"date": "2026-11-09"}, None, "T\n")
        self.assertTrue(m.is_stub(p))

    def test_write_meeting_rejects_bad_slug_and_date(self):
        root = self.root
        for slug in ["", "Caf\u00e9-sync", "-lead", "a/b"]:
            with self.assertRaises(ValueError):
                m.write_meeting(root, "2026-11-09", slug, {}, "x", None)
        for date in ["2026-13-40", "2026-W45-1", "20261109"]:
            with self.assertRaises(ValueError):
                m.write_meeting(root, date, "ok", {}, "x", None)
        self.assertEqual(list(root.rglob("*")), [])

    def test_find_meeting_by_uuid_is_case_insensitive(self):
        root = self.root
        p = m.write_meeting(root, "2026-11-09", "s", {"meeting_uuid": "FB8546AE-E13C"}, "x\n", None)
        self.assertEqual(m.find_meeting_by_uuid(root, " fb8546ae-e13c "), p)
        self.assertIsNone(m.find_meeting_by_uuid(root, "nope"))


class MeetingsCliTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.vault = self.tmp / "vault"
        self.vault.mkdir()
        self.state = self.tmp / "state"
        self.state.mkdir()
        (self.tmp / "summary.md").write_text("# S\n", encoding="utf-8")
        (self.tmp / "transcript.md").write_text("T\n", encoding="utf-8")

    def meta(self, name, data):
        path = self.tmp / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return str(path)

    def run_cli(self, *args):
        env = dict(os.environ, LYT_STATE_DIR=str(self.state))
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "meetings.py"), *args],
            capture_output=True, text=True, env=env, timeout=60,
        )

    def write(self, uuid, meta_name=None):
        meta = self.meta(meta_name or "meta-%s.json" % uuid, {"meeting_uuid": uuid, "date": "2026-11-09"})
        return self.run_cli(
            "write", "--vault", str(self.vault), "--date", "2026-11-09", "--slug", "standup",
            "--meta-file", meta, "--summary-file", str(self.tmp / "summary.md"),
            "--transcript-file", str(self.tmp / "transcript.md"),
        )

    def test_cli_write_and_find_uuid(self):
        first = self.write("AAAAAAAA-0000")
        self.assertEqual(first.returncode, 0, first.stderr)
        expected = self.vault / "meetings/2026/11/09/standup.md"
        self.assertEqual(first.stdout.strip(), str(expected))
        self.assertEqual((expected.parent / "standup.transcript.md").read_text(), "T\n")

        self.assertEqual(self.write("AAAAAAAA-0000").returncode, 2)
        self.assertEqual(self.write("BBBBBBBB-1111").returncode, 0)
        self.assertEqual(self.write("BBBBBBBB-2222").returncode, 4)

        found = self.run_cli("find-uuid", "--vault", str(self.vault), "aaaaaaaa-0000")
        self.assertEqual((found.returncode, found.stdout.strip()), (0, str(expected)))
        missing = self.run_cli("find-uuid", "--vault", str(self.vault), "nope")
        self.assertEqual((missing.returncode, missing.stdout), (0, ""))

    def test_cli_write_without_uuid_fails(self):
        meta = self.meta("nouuid.json", {"date": "2026-11-09"})
        r = self.run_cli("write", "--vault", str(self.vault), "--date", "2026-11-09", "--slug", "x", "--meta-file", meta)
        self.assertEqual(r.returncode, 1)
        self.assertFalse((self.vault / "meetings/2026").exists())

    def test_cli_write_blocked_by_migration_lock(self):
        (self.state / "migration.lock").write_text(str(os.getpid()), encoding="ascii")
        r = self.write("AAAAAAAA-0000")
        self.assertEqual(r.returncode, 3)
        self.assertFalse((self.vault / "meetings").exists())

    def test_cli_write_on_legacy_vault_fails(self):
        (self.vault / "meetings/2026-11-08-old-meeting").mkdir(parents=True)
        r = self.write("AAAAAAAA-0000")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Legacy meeting folder found", r.stderr)
        self.assertIn("migration", r.stderr)
        self.assertFalse((self.vault / "meetings/2026").exists())

    def test_cli_write_lock_check_expands_state_dir_like_config(self):
        (self.state / "migration.lock").write_text(str(os.getpid()), encoding="ascii")
        meta = self.meta("meta.json", {"meeting_uuid": "A", "date": "2026-11-09"})
        env = dict(os.environ, HOME=str(self.tmp), LYT_STATE_DIR=" ~/state \n")
        r = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "meetings.py"), "write", "--vault", str(self.vault),
             "--date", "2026-11-09", "--slug", "standup", "--meta-file", meta],
            capture_output=True, text=True, env=env, timeout=60,
        )
        self.assertEqual(r.returncode, 3, r.stderr)

    def test_cli_find_uuid_on_legacy_vault_fails(self):
        (self.vault / "meetings/2026-11-09-old-meeting").mkdir(parents=True)
        r = self.run_cli("find-uuid", "--vault", str(self.vault), "x")
        self.assertEqual(r.returncode, 1)


if __name__ == "__main__":
    unittest.main()
