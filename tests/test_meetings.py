import hashlib
import importlib.util
import unittest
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


if __name__ == "__main__":
    unittest.main()
