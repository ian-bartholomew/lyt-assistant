import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from migration_fixture import (  # noqa: E402
    A_MD,
    DAILY,
    KICKOFF,
    KICKOFF_DEFAULT,
    STANDUP,
    TWO,
    TWO_DEFAULT,
    build_vault,
)


def load_script(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(module)
    return module


mm = load_script("meetings_migration", "meetings_migration.py")
meetings = load_script("meetings_for_migration_tests", "meetings.py")


def undo(rewritten: str, records: list) -> str:
    lines = rewritten.split("\n")
    deletions = sorted((r for r in records if "deleted_line" in r), key=lambda r: r["deleted_line"])
    for r in deletions:
        lines.insert(r["deleted_line"], r["text"])
    deleted = {r["deleted_line"] for r in deletions}
    by_line = {}
    for r in records:
        if "line" in r and r["line"] not in deleted:
            by_line.setdefault(r["line"], []).append(r)
    for index, recs in by_line.items():
        line = lines[index]
        for r in sorted(recs, key=lambda r: r["col"], reverse=True):
            end = r["col"] + len(r["new"])
            assert line[r["col"]:end] == r["new"], (line, r)
            line = line[: r["col"]] + r["old"] + line[end:]
        lines[index] = line
    return "\n".join(lines)


def tree_snapshot(root: Path) -> dict:
    found = {}
    for dirpath, _, filenames in os.walk(root):
        for name in filenames:
            path = Path(dirpath) / name
            stat = path.stat()
            found[str(path)] = (stat.st_mtime_ns, path.read_bytes())
    return found


class PlanTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        cls.vault, cls.state = build_vault(cls.root)
        cls.plan, cls.out = mm.build_plan(cls.vault, cls.state)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_plan_counts(self):
        counts = self.plan["counts"]
        self.assertEqual(counts["meetings"], 5)
        self.assertEqual(counts["stubs"], 1)
        self.assertEqual(counts["summaries_dropped"], 1)
        self.assertEqual(counts["transcripts_dropped"], 1)
        self.assertEqual(counts["summaries_kept"], 4)
        self.assertEqual(counts["transcripts_kept"], 4)
        self.assertEqual(counts["action_item_moves"], 1)

    def test_plan_is_deterministic(self):
        again, out = mm.build_plan(self.vault, self.state)
        self.assertEqual(mm.plan_json(self.plan), mm.plan_json(again))
        self.assertEqual(self.out, out)
        self.assertTrue(mm.plan_json(self.plan).endswith("}\n"))

    def test_build_plan_writes_nothing(self):
        before = tree_snapshot(self.root)
        mm.build_plan(self.vault, self.state)
        self.assertEqual(before, tree_snapshot(self.root))

    def test_rewrites_cover_every_form(self):
        a = self.out["wiki/concepts/a.md"].decode()
        self.assertEqual(a.count('"meetings/2026/04/06/kickoff.md"'), 1)
        self.assertIn("[[meetings/2026/04/06/kickoff|r]]", a)
        self.assertIn("[[meetings/2026/04/06/kickoff#notes]]", a)
        self.assertIn("[[meetings/2026/04/06/kickoff#^blk1|b]]", a)
        self.assertIn("[[meetings/2026/04/06/kickoff]]", a)
        self.assertIn('  - "raw/daily/2026-05-11.md"', a)
        d = self.out["raw/daily/2026-05-11.md"].decode()
        self.assertIn("(meetings/2026/04/06/kickoff.md)", d)
        self.assertIn("[[meetings/2026/04/14/standup#Notes|n]]", d)
        self.assertIn("(2026-04-14-standup", d)
        self.assertIn("[[meetings/2026/04/08/two-transcripts.transcript|t]]", d)
        workspace = self.out[".obsidian/workspace.json"].decode()
        self.assertIn("meetings/2026/04/06/kickoff.md", workspace)
        self.assertIn("meetings/2026/04/14/standup.md", workspace)
        two = self.out["meetings/2026/04/08/two-transcripts.md"].decode()
        self.assertIn("See meetings/2026/04/14/standup.md for context.", two)
        self.assertIn("[[meetings/2026/04/14/standup]] before Friday", two)
        self.assertNotIn("wiki/_log.md", self.out)

    def test_no_old_references_left(self):
        ids = set(self.plan_ids())
        for rel, data in self.out.items():
            if rel.endswith(".transcript.md"):
                continue
            self.assertEqual(mm.find_old_references(data.decode(), ids), [], rel)
        self.assertEqual(len(mm.find_old_references(A_MD, ids)), 6)

    def plan_ids(self):
        return [m["id"] for m in self.plan["meetings"]]

    def test_ignored_and_transcripts_untouched(self):
        reasons = {i["reason"] for i in self.plan["ignored"]}
        self.assertTrue({"unknown-id", "transcript", "prose", "unmatched"} <= reasons)
        self.assertEqual(
            self.out["meetings/2026/04/08/two-transcripts.transcript.md"],
            (self.vault / "meetings" / TWO / "transcript-openai_whisper-large-v3-turbo.md").read_bytes(),
        )
        texts = {(i["file"], i["text"]) for i in self.plan["ignored"]}
        self.assertIn(("wiki/_log.md", "meetings/2026-01-01-gone/summary-default.md"), texts)
        self.assertIn(("wiki/_log.md", "meetings/2026-04-*/"), texts)
        self.assertIn(("raw/daily/2026-05-11.md", "2026-04-14-standup"), texts)
        self.assertIn(
            {
                "file": "wiki/_log.md",
                "line": 4,
                "text": "meetings/2026-04-15-recorded/recording.flac",
                "reason": "dropped-file",
            },
            self.plan["ignored"],
        )

    def test_markdown_link_anchor_dropped_in_plan(self):
        with TemporaryDirectory() as tmp:
            vault, state = build_vault(Path(tmp), git=False)
            (vault / "wiki" / "c.md").write_text(
                f"[r](meetings/{KICKOFF}/summary-project_kickoff.md#Risks).\n"
            )
            plan, out = mm.build_plan(vault, state)
        self.assertEqual(out["wiki/c.md"].decode(), "[r](meetings/2026/04/06/kickoff.md).\n")
        files = [e["file"] for e in plan["anchors_dropped"]["entries"]]
        self.assertEqual(plan["anchors_dropped"]["count"], 2)
        self.assertIn("wiki/c.md", files)

    def test_undecodable_is_ignored(self):
        with TemporaryDirectory() as tmp:
            vault, state = build_vault(Path(tmp), git=False)
            (vault / "wiki" / "bin.md").write_bytes(b"\xff\xfe meetings/2026-04-06-kickoff/")
            plan, out = mm.build_plan(vault, state)
        self.assertIn(
            {"file": "wiki/bin.md", "line": None, "text": "", "reason": "undecodable"}, plan["ignored"]
        )
        self.assertNotIn("wiki/bin.md", out)

    def test_summary_frontmatter_merges_metadata(self):
        fm = meetings.parse_frontmatter(self.out["meetings/2026/04/06/kickoff.md"].decode())
        old = meetings.parse_frontmatter(KICKOFF_DEFAULT)
        meta = json.loads((self.vault / "meetings" / KICKOFF / "_metadata.json").read_text())
        for key, value in list(old.items()) + list(meta.items()):
            self.assertEqual(fm[key], value, key)
        self.assertEqual(list(fm)[: len(old)], list(old))
        _, body = meetings.split_frontmatter(KICKOFF_DEFAULT)
        self.assertTrue(self.out["meetings/2026/04/06/kickoff.md"].decode().endswith(body))

    def test_stub_is_metadata_only(self):
        meta = json.loads((self.vault / "meetings" / "2026-04-10-no-summary" / "_metadata.json").read_text())
        self.assertEqual(
            self.out["meetings/2026/04/10/no-summary.md"], meetings.render_frontmatter(meta).encode()
        )
        entry = next(m for m in self.plan["meetings"] if m["id"] == "2026-04-10-no-summary")
        self.assertTrue(entry["stub"])
        self.assertIsNone(entry["summary_source"])
        self.assertEqual(entry["new_transcript"], "meetings/2026/04/10/no-summary.transcript.md")

    def test_meeting_entries(self):
        by_id = {m["id"]: m for m in self.plan["meetings"]}
        self.assertEqual(self.plan_ids(), sorted(self.plan_ids()))
        kickoff = by_id[KICKOFF]
        self.assertEqual(kickoff["summary_source"], f"meetings/{KICKOFF}/summary-default.md")
        self.assertEqual(kickoff["new_summary"], "meetings/2026/04/06/kickoff.md")
        self.assertEqual(kickoff["deleted"], [f"meetings/{KICKOFF}/summary-project_kickoff.md"])
        self.assertEqual(
            by_id[TWO]["transcript_source"], f"meetings/{TWO}/transcript-openai_whisper-large-v3-turbo.md"
        )
        self.assertEqual(by_id[TWO]["deleted"], [f"meetings/{TWO}/transcript-medium.md"])
        self.assertIsNone(by_id[STANDUP]["new_transcript"])
        self.assertEqual(
            by_id["2026-04-15-recorded"]["deleted"],
            ["meetings/2026-04-15-recorded/memos.md", "meetings/2026-04-15-recorded/recording.flac"],
        )

    def test_action_item_key_move(self):
        moves = self.plan["action_item_moves"]
        self.assertEqual(len(moves), 1)
        items = json.loads((self.vault / ".lyt-assistant" / "_action-item-state.json").read_text())["items"]
        self.assertIn(moves[0]["old_key"], items)
        self.assertTrue(moves[0]["new_key"].startswith(f"{TWO}::"))
        self.assertNotEqual(moves[0]["old_key"], moves[0]["new_key"])

    def test_hash_refresh_rule(self):
        entries = {(h["state_key"], h["entry"]): h for h in self.plan["hash_refresh"]}
        self.assertIn(("ingested", "2026-05-11.md"), entries)
        self.assertEqual(len(self.plan["hash_unchanged_mismatch"]), 1)
        self.assertEqual(self.plan["hash_unchanged_mismatch"][0]["entry"], STANDUP)
        self.assertEqual(self.plan["frozen_hash_check"], {"matched": 2, "total": 3})
        kickoff = entries[("meetings_ingested", KICKOFF)]
        self.assertEqual(kickoff["after"], mm._short(self.out["meetings/2026/04/06/kickoff.md"]))
        daily = entries[("ingested", "2026-05-11.md")]
        self.assertEqual(daily["before"], mm._short(DAILY.encode()))
        self.assertEqual(daily["after"], mm._short(self.out["raw/daily/2026-05-11.md"]))
        self.assertEqual(self.plan["counts"]["hashes_refreshed"], 3)

    def test_legacy_hash_is_frozen(self):
        folder = self.vault / "meetings" / KICKOFF
        combined = (folder / "summary-default.md").read_bytes() + (folder / "summary-project_kickoff.md").read_bytes()
        self.assertEqual(mm.legacy_meeting_hash(folder), mm._short(combined))
        self.assertEqual(mm.legacy_meeting_hash(self.vault / "meetings" / "2026-04-10-no-summary"), "")
        self.assertEqual(mm.legacy_read_metadata(folder)["topic"], "Project Kickoff")
        self.assertEqual(mm.legacy_read_metadata(self.vault), {})

    def test_dirty_files_listed(self):
        self.assertEqual(self.plan["dirty_files"], ["raw/daily/2026-05-11.md"])

    def test_dirty_files_empty_without_git(self):
        with TemporaryDirectory() as tmp:
            vault, state = build_vault(Path(tmp), git=False)
            self.assertEqual(mm.build_plan(vault, state)[0]["dirty_files"], [])

    def test_source_hashes(self):
        sha = self.plan["source_sha256"]
        self.assertIn("wiki/concepts/a.md", sha)
        self.assertIn(f"meetings/{KICKOFF}/summary-project_kickoff.md", sha)
        self.assertIn(".lyt-assistant/_action-item-state.json", sha)
        self.assertIn(mm.STATE_SHA_KEY, sha)
        self.assertNotIn("meetings/2026-04-15-recorded/recording.flac", sha)

    def test_dedup_is_recorded(self):
        records = self.plan["rewrites"]["wiki/concepts/a.md"]
        deleted = [r for r in records if "deleted_line" in r]
        self.assertEqual(len(deleted), 1)
        self.assertEqual(deleted[0]["text"], '  - "meetings/2026-04-06-kickoff/summary-project_kickoff.md"')

    def test_anchors_dropped(self):
        dropped = self.plan["anchors_dropped"]
        self.assertEqual(dropped["count"], 1)
        self.assertEqual(dropped["entries"][0]["file"], "wiki/concepts/a.md")

    def test_rewrite_round_trip(self):
        a = self.out["wiki/concepts/a.md"].decode()
        self.assertEqual(undo(a, self.plan["rewrites"]["wiki/concepts/a.md"]), A_MD)
        d = self.out["raw/daily/2026-05-11.md"].decode()
        self.assertEqual(undo(d, self.plan["rewrites"]["raw/daily/2026-05-11.md"]), DAILY)
        summary = "meetings/2026/04/08/two-transcripts.md"
        _, new_body = meetings.split_frontmatter(self.out[summary].decode())
        _, old_body = meetings.split_frontmatter(TWO_DEFAULT)
        self.assertEqual(undo(new_body, self.plan["rewrites"][summary]), old_body)
        for entry in self.plan["meetings"]:
            if entry["summary_source"] is None:
                continue
            _, old = meetings.split_frontmatter((self.vault / entry["summary_source"]).read_text())
            _, new = meetings.split_frontmatter(self.out[entry["new_summary"]].decode())
            self.assertEqual(undo(new, self.plan["rewrites"].get(entry["new_summary"], [])), old)


class RewriteLinksTest(unittest.TestCase):
    def setUp(self):
        self.ids = {
            KICKOFF: mm.Target(
                summary="meetings/2026/04/06/kickoff",
                transcript="meetings/2026/04/06/kickoff.transcript",
                dropped_summaries=frozenset({"summary-project_kickoff"}),
                dropped_transcripts=frozenset({"transcript-medium"}),
                summary_anchors=frozenset({"notes", "^blk1"}),
                transcript_anchors=frozenset(),
            ),
            STANDUP: mm.Target(
                summary="meetings/2026/04/14/standup",
                transcript=None,
                dropped_summaries=frozenset(),
                dropped_transcripts=frozenset(),
                summary_anchors=frozenset(),
                transcript_anchors=frozenset(),
            ),
        }

    def rewrite(self, text):
        return mm.rewrite_links(text, self.ids)[0]

    def test_link_name_stops_at_delimiters(self):
        cases = {
            f"[[meetings/{KICKOFF}/summary-default#Risks|r]]": "[[meetings/2026/04/06/kickoff#Risks|r]]",
            f"(meetings/{KICKOFF}/summary-default.md)": "(meetings/2026/04/06/kickoff.md)",
            f'"meetings/{KICKOFF}/summary-default.md"': '"meetings/2026/04/06/kickoff.md"',
            f"'meetings/{KICKOFF}/summary-default.md'": "'meetings/2026/04/06/kickoff.md'",
            f"meetings/{KICKOFF}/summary-default.md end": "meetings/2026/04/06/kickoff.md end",
            f"[[meetings/{KICKOFF}/summary-default]]": "[[meetings/2026/04/06/kickoff]]",
            f"[[meetings/{KICKOFF}/summary-default.md]]": "[[meetings/2026/04/06/kickoff.md]]",
            f"(meetings/{KICKOFF}/summary-default)": "(meetings/2026/04/06/kickoff.md)",
            f"[[meetings/{KICKOFF}/summary-v1.2.md|x]]": "[[meetings/2026/04/06/kickoff.md|x]]",
        }
        for old, new in cases.items():
            with self.subTest(old=old):
                self.assertEqual(self.rewrite(old), new)

    def test_folder_and_transcript_forms(self):
        cases = {
            f"meetings/{KICKOFF}/ and": "meetings/2026/04/06/kickoff.md and",
            f"[[meetings/{KICKOFF}]]": "[[meetings/2026/04/06/kickoff]]",
            f"[[meetings/{KICKOFF}/|k]]": "[[meetings/2026/04/06/kickoff|k]]",
            f"meetings/{KICKOFF}/recording.flac": f"meetings/{KICKOFF}/recording.flac",
            f"meetings/{KICKOFF}-extra/": f"meetings/{KICKOFF}-extra/",
            f"xmeetings/{KICKOFF}/": f"xmeetings/{KICKOFF}/",
            f"/Users/x/Work/meetings/{KICKOFF}/summary-default.md": "/Users/x/Work/meetings/2026/04/06/kickoff.md",
            f"[[meetings/{KICKOFF}/transcript-medium#Intro]]": "[[meetings/2026/04/06/kickoff.transcript]]",
            f"(meetings/{KICKOFF}/transcript-openai_whisper-large-v3-turbo.md)": "(meetings/2026/04/06/kickoff.transcript.md)",
            f"[[meetings/{STANDUP}/transcript-x]]": "[[meetings/2026/04/14/standup]]",
            f"[[{STANDUP}#Notes|n]]": "[[meetings/2026/04/14/standup#Notes|n]]",
            f"[[{STANDUP}|n]]": "[[meetings/2026/04/14/standup|n]]",
            f"[[{KICKOFF}#^blk1]]": "[[meetings/2026/04/06/kickoff#^blk1]]",
            f"({STANDUP}": f"({STANDUP}",
            "[[2026-01-01-gone]]": "[[2026-01-01-gone]]",
        }
        for old, new in cases.items():
            with self.subTest(old=old):
                self.assertEqual(self.rewrite(old), new)

    def check(self, cases):
        for old, new in cases.items():
            with self.subTest(old=old):
                text, records = mm.rewrite_links(old, self.ids)
                self.assertEqual(text, new)
                self.assertEqual(undo(text, records), old)

    def test_sentence_ending_period(self):
        self.check(
            {
                f"Ingested meetings/{KICKOFF}/summary-default.md.": "Ingested meetings/2026/04/06/kickoff.md.",
                f"meetings/{KICKOFF}/summary-default.md. Next": "meetings/2026/04/06/kickoff.md. Next",
                f"meetings/{KICKOFF}/summary-default.": "meetings/2026/04/06/kickoff.md.",
                f"meetings/{KICKOFF}/summary-v1.2.md.": "meetings/2026/04/06/kickoff.md.",
                f"meetings/{KICKOFF}/summary-project_kickoff.md#Risks.": "meetings/2026/04/06/kickoff.md.",
            }
        )

    def test_widened_delimiters(self):
        path = f"meetings/{KICKOFF}/summary-default.md"
        new = "meetings/2026/04/06/kickoff.md"
        self.check(
            {
                f"`{path}`": f"`{new}`",
                f"{path}, next": f"{new}, next",
                f"{path}; next": f"{new}; next",
                f"{path}: notes": f"{new}: notes",
                f"**{path}**": f"**{new}**",
                f"[x](<{path}>)": f"[x](<{new}>)",
                f"see {path}!": f"see {new}!",
                f"see {path}?": f"see {new}?",
                f"see meetings/{KICKOFF}/.": f"see {new}.",
                f"see meetings/{KICKOFF}.": f"see {new}.",
                f"see meetings/{KICKOFF}/, then": f"see {new}, then",
                f"`meetings/{KICKOFF}/`": f"`{new}`",
            }
        )

    def test_path_form_anchors(self):
        text, records = mm.rewrite_links(
            f"[r](meetings/{KICKOFF}/summary-project_kickoff.md#Risks) "
            f"[n](meetings/{KICKOFF}/summary-project_kickoff.md#notes) "
            f"[d](meetings/{KICKOFF}/summary-default.md#Risks)",
            self.ids,
        )
        self.assertEqual(
            text,
            "[r](meetings/2026/04/06/kickoff.md) [n](meetings/2026/04/06/kickoff.md#notes) "
            "[d](meetings/2026/04/06/kickoff.md#Risks)",
        )
        self.assertEqual([r["anchor_dropped"] for r in records], [True, False, False])

    def test_anchor_from_dropped_file(self):
        text, records = mm.rewrite_links(
            f"[[meetings/{KICKOFF}/summary-project_kickoff#Risks]] [[meetings/{KICKOFF}/summary-project_kickoff#NOTES]]",
            self.ids,
        )
        self.assertEqual(text, "[[meetings/2026/04/06/kickoff]] [[meetings/2026/04/06/kickoff#NOTES]]")
        self.assertEqual([r["anchor_dropped"] for r in records], [True, False])
        self.assertEqual(records[1]["col"], text.index("meetings/2026/04/06/kickoff#NOTES"))

    def test_record_shape(self):
        line = f"x [[{STANDUP}]] y meetings/{KICKOFF}/summary-default.md"
        text, records = mm.rewrite_links("first\n" + line, self.ids)
        self.assertEqual(
            records,
            [
                {"old": STANDUP, "new": "meetings/2026/04/14/standup", "line": 1, "col": 4, "anchor_dropped": False},
                {
                    "old": f"meetings/{KICKOFF}/summary-default.md",
                    "new": "meetings/2026/04/06/kickoff.md",
                    "line": 1,
                    "col": text.split("\n")[1].index("meetings/2026/04/06"),
                    "anchor_dropped": False,
                },
            ],
        )
        self.assertEqual(undo(text, records), "first\n" + line)

    def test_find_old_references(self):
        text = f"[[{STANDUP}]] meetings/{KICKOFF}/ meetings/2026-01-01-gone/ meetings/{KICKOFF}/recording.flac"
        self.assertEqual(
            mm.find_old_references(text, {STANDUP, KICKOFF}), [f"[[{STANDUP}", f"meetings/{KICKOFF}/"]
        )

    def test_find_old_references_uses_the_net(self):
        text = f"../{KICKOFF}/summary-default.md and meetings/{KICKOFF}/notes.txt\n`meetings/{STANDUP}/`"
        self.assertEqual(
            mm.find_old_references(text, {STANDUP, KICKOFF}),
            [f"{KICKOFF}/summary-default.md", f"meetings/{KICKOFF}/notes.txt", f"meetings/{STANDUP}/"],
        )

    def test_action_item_moves_are_deduped(self):
        old = f"## Action Items\n\n- [ ] see [[{STANDUP}]]\n- [ ] see [[{STANDUP}]]\n"
        new = mm.rewrite_links(old, self.ids)[0]
        key = mm._ai.key_for(TWO, mm._ai.normalize(f"- [ ] see [[{STANDUP}]]"))
        self.assertEqual(len(mm._action_item_moves(TWO, old, new, {key: {}})), 1)


class RefusalTest(unittest.TestCase):
    def refuse(self, mutate, *needles):
        with TemporaryDirectory() as tmp:
            vault, state = build_vault(Path(tmp), git=False)
            mutate(vault, state)
            with self.assertRaises(mm.Refusal) as ctx:
                mm.build_plan(vault, state)
        for needle in needles:
            self.assertIn(needle, str(ctx.exception))

    def edit_summary(self, vault, meeting_id, name, old, new):
        path = vault / "meetings" / meeting_id / name
        path.write_text(path.read_text().replace(old, new))

    def edit_json(self, path, change):
        data = json.loads(path.read_text())
        change(data)
        path.write_text(json.dumps(data))

    def test_refusals(self):
        def bad_folder(v, s):
            (v / "meetings" / "notes").mkdir()

        def unknown_file(v, s):
            (v / "meetings" / KICKOFF / "notes.txt").write_text("x")

        def subfolder(v, s):
            (v / "meetings" / KICKOFF / "summary-sub.md").mkdir()

        def conflict(v, s):
            self.edit_json(v / "meetings" / KICKOFF / "_metadata.json", lambda d: d.update(date="2026-04-07"))

        def bad_metadata(v, s):
            (v / "meetings" / KICKOFF / "_metadata.json").write_text("{not json")

        def new_layout(v, s):
            (v / "meetings" / "2026" / "04").mkdir(parents=True)

        def two_summaries(v, s):
            (v / "meetings" / STANDUP / "summary-brainstorming.md").write_text("x\n")

        def three_transcripts(v, s):
            (v / "meetings" / TWO / "transcript-small.md").write_text("x\n")

        def folded(v, s):
            self.edit_summary(v, STANDUP, "summary-standup.md", "template: standup", "notes: >\n  folded")

        def colon(v, s):
            self.edit_summary(v, STANDUP, "summary-standup.md", "template: standup", "title: A: B")

        def shortest(v, s):
            (v / "wiki" / "concepts" / "b.md").write_text("see [[summary-default]]\n")

        def shortest_in_summary(v, s):
            self.edit_summary(v, TWO, "summary-default.md", "## Summary", "## Summary\n\n[[transcript-medium]]")

        def frontmatter_link(v, s):
            self.edit_summary(v, STANDUP, "summary-standup.md", "template: standup", 'related: "[[2026-04-06-kickoff]]"')

        def uncovered(v, s):
            (v / "wiki" / "concepts" / "b.md").write_text(f"ok\nsee meetings/{KICKOFF}/notes.txt\n")

        def relative(v, s):
            (v / "wiki" / "concepts" / "b.md").write_text(f"see ../{KICKOFF}/summary-default.md\n")

        def uncovered_in_summary(v, s):
            self.edit_summary(v, TWO, "summary-default.md", "## Summary", f"## Summary\n\nmeetings/{KICKOFF}/x.txt")

        def relative_md(v, s):
            (v / "wiki" / "concepts" / "b.md").write_text("see [s](summary-default.md)\n")

        def relative_md_dot(v, s):
            (v / "wiki" / "concepts" / "b.md").write_text("see [t](./transcript-medium.md)\n")

        def bom_metadata(v, s):
            path = v / "meetings" / KICKOFF / "_metadata.json"
            path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())

        def stale_state(v, s):
            self.edit_json(s / "state.json", lambda d: d["meetings_ingested"].update({"2026-03-01-gone": {"hash": "x"}}))

        def stale_action_item(v, s):
            path = v / ".lyt-assistant" / "_action-item-state.json"
            self.edit_json(path, lambda d: d["items"].update({"k::1": {"meeting_dir": "2026-03-02-gone"}}))

        cases = [
            (bad_folder, ["meetings/notes"]),
            (unknown_file, [f"meetings/{KICKOFF}/notes.txt"]),
            (subfolder, [f"meetings/{KICKOFF}/summary-sub.md"]),
            (conflict, [f"meetings/{KICKOFF}/summary-default.md", "date"]),
            (bad_metadata, [f"meetings/{KICKOFF}/_metadata.json"]),
            (new_layout, ["meetings/2026"]),
            (two_summaries, [f"meetings/{STANDUP}"]),
            (three_transcripts, [f"meetings/{TWO}"]),
            (folded, [f"meetings/{STANDUP}/summary-standup.md", "line 4"]),
            (colon, [f"meetings/{STANDUP}/summary-standup.md", "line 4"]),
            (shortest, ["wiki/concepts/b.md", "line 1"]),
            (shortest_in_summary, [f"meetings/{TWO}/summary-default.md"]),
            (uncovered, ["wiki/concepts/b.md", "line 2", f"meetings/{KICKOFF}/notes.txt"]),
            (relative, ["wiki/concepts/b.md", "line 1"]),
            (uncovered_in_summary, [f"meetings/{TWO}/summary-default.md", "line 8"]),
            (relative_md, ["wiki/concepts/b.md", "line 1"]),
            (relative_md_dot, ["wiki/concepts/b.md", "line 1"]),
            (bom_metadata, [f"meetings/{KICKOFF}/_metadata.json"]),
            (frontmatter_link, [f"meetings/{STANDUP}/summary-standup.md", "frontmatter"]),
            (stale_state, ["2026-03-01-gone"]),
            (stale_action_item, ["k::1", "2026-03-02-gone"]),
        ]
        for mutate, needles in cases:
            with self.subTest(mutate.__name__):
                self.refuse(mutate, *needles)

    def test_git_failure_other_than_not_a_repo_refuses(self):
        failed = mock.Mock(returncode=128, stdout="", stderr="fatal: detected dubious ownership in repository")
        with mock.patch.object(mm.subprocess, "run", return_value=failed):
            self.refuse(lambda v, s: None, "dubious ownership")

    def test_duplicate_destination(self):
        with mock.patch.object(mm.meetings, "transcript_path_for", lambda summary: summary):
            self.refuse(lambda v, s: None, "meetings/2026/04/06/kickoff.md")

    def test_unroundtrippable_metadata_key(self):
        self.refuse(
            lambda v, s: self.edit_json(
                v / "meetings" / STANDUP / "_metadata.json", lambda d: d.update({"start time": "x"})
            ),
            f"meetings/{STANDUP}",
        )

    def test_simple_frontmatter_does_not_refuse(self):
        with TemporaryDirectory() as tmp:
            vault, state = build_vault(Path(tmp), git=False)
            text = (vault / "meetings" / STANDUP / "summary-standup.md").read_text()
            self.assertIn("meeting: Platform Standup", text)
            mm.build_plan(vault, state)

    def test_ds_store_allowed(self):
        with TemporaryDirectory() as tmp:
            vault, state = build_vault(Path(tmp), git=False)
            (vault / "meetings" / KICKOFF / ".DS_Store").write_bytes(b"\x00\x01")
            plan, _ = mm.build_plan(vault, state)
        entry = next(m for m in plan["meetings"] if m["id"] == KICKOFF)
        self.assertIn(f"meetings/{KICKOFF}/.DS_Store", entry["deleted"])


def hash_tree(root: Path) -> dict:
    return {
        str(p.relative_to(root)): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and ".git" not in p.relative_to(root).parts
    }


class CliTest(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.vault, self.state = build_vault(self.root, git=False)
        self.log = self.root / "logs"
        self.out = io.StringIO()

    def run_cli(self, extra=(), environ=None, process_check=lambda: [], vault=None, state=None, log=True):
        argv = ["--vault", str(self.vault if vault is None else vault),
                "--state-dir", str(self.state if state is None else state)]
        if log:
            argv += ["--log-dir", str(self.log)]
        with contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.out):
            return mm.run_cli(argv + list(extra), environ=environ or {}, process_check=process_check)

    def test_dry_run_writes_plan_and_log(self):
        before = (hash_tree(self.vault), hash_tree(self.state))
        self.assertEqual(self.run_cli(), 0)
        plan, _ = mm.build_plan(self.vault, self.state)
        self.assertEqual((self.log / "plan.json").read_text(), mm.plan_json(plan))
        self.assertIn("dry-run counts=", (self.log / "migration.log").read_text())
        self.assertEqual(before, (hash_tree(self.vault), hash_tree(self.state)))
        self.assertTrue(self.out.getvalue().startswith("counts"))

    def test_log_appends_one_line_per_run(self):
        self.run_cli()
        self.run_cli()
        self.assertEqual(len((self.log / "migration.log").read_text().splitlines()), 2)

    def test_env_mismatch_refuses(self):
        self.assertEqual(self.run_cli(environ={"MEMORY_VAULT_DIR": "/elsewhere"}), 1)
        self.assertEqual(self.run_cli(environ={"LYT_STATE_DIR": "/elsewhere"}), 1)
        self.assertFalse(self.log.exists())

    def test_env_match_passes(self):
        env = {"MEMORY_VAULT_DIR": str(self.vault), "LYT_STATE_DIR": str(self.state)}
        self.assertEqual(self.run_cli(environ=env), 0)

    def test_bad_paths_refuse(self):
        inside = self.vault / "state"
        inside.mkdir()
        cases = [
            dict(vault=""),
            dict(vault="vault"),
            dict(vault=self.root / "missing"),
            dict(state=inside),
            dict(state=self.root),
        ]
        for case in cases:
            self.assertEqual(self.run_cli(**case), 1, case)
        self.assertFalse(self.log.exists())

    def test_log_dir_inside_vault_or_state_refuses(self):
        for target in (self.vault, self.state):
            self.log = target / "logs"
            self.assertEqual(self.run_cli(), 1)
            self.assertFalse(self.log.exists())

    def test_log_dir_string_prefix_sibling_is_allowed(self):
        self.log = Path(str(self.vault) + "-logs")
        self.addCleanup(lambda: shutil.rmtree(self.log, ignore_errors=True))
        self.assertEqual(self.run_cli(), 0)

    def test_check_preconditions_only_reports(self):
        rc = self.run_cli(["--check-preconditions"], process_check=lambda: ["claude (pid 1)"])
        self.assertEqual(rc, 1)
        self.assertIn("claude (pid 1)", self.out.getvalue())
        self.assertFalse(self.log.exists())
        self.assertFalse((self.state / "migration.lock").exists())
        self.assertEqual(self.run_cli(["--check-preconditions"]), 0)
        self.assertFalse(self.log.exists())

    def test_apply_not_implemented(self):
        self.assertEqual(self.run_cli(["--apply"]), 1)
        self.assertIn("not implemented", self.out.getvalue())

    def test_refusal_exits_1(self):
        (self.vault / "meetings" / KICKOFF / "extra.bin").write_bytes(b"x")
        self.assertEqual(self.run_cli(), 1)

    def test_rehearsal_refuses_real_paths(self):
        home = self.root / "home"
        cfg = home / ".local" / "share" / "lyt-assistant"
        cfg.mkdir(parents=True)
        (cfg / "vault-config.json").write_text(json.dumps({"vault_dir": str(self.vault)}))
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            self.assertEqual(self.run_cli(["--rehearsal"]), 1)
            self.assertEqual(self.run_cli(["--rehearsal"], state=cfg), 1)
        self.assertFalse(self.log.exists())

    def test_rehearsal_refuses_default_real_vault(self):
        home = self.root / "home"
        (home / "Documents" / "Work").mkdir(parents=True)
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            self.assertEqual(self.run_cli(["--rehearsal"], vault=home / "Documents" / "Work"), 1)

    def test_rehearsal_allows_other_paths(self):
        home = self.root / "home"
        home.mkdir()
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            self.assertEqual(self.run_cli(["--rehearsal"]), 0)

    def test_process_check_parses_ps(self):
        comm = ("  1 /Applications/Obsidian.app/Contents/MacOS/Obsidian\n"
                "  2 /Applications/Obsidian.app/Contents/Frameworks/Obsidian Helper (Renderer).app/Contents/MacOS/Obsidian Helper (Renderer)\n"
                f" {os.getppid()} claude\n 7 /usr/bin/python3\n 8 node\n 9 /Users/x/.codex/bin/codex\n"
                f" {os.getpid()} python3\n")
        args = ("  1 Obsidian\n  2 Obsidian Helper (Renderer) --type=renderer\n"
                f" {os.getppid()} claude --resume\n 7 python3 compile.py\n 8 /usr/local/bin/claude\n 9 codex app-server\n"
                f" {os.getpid()} python3 migrate-meetings-layout.py\n")
        reasons = mm.default_process_check((comm, args))
        self.assertEqual(len(reasons), 6)
        self.assertFalse(any(f"(pid {os.getpid()})" in r for r in reasons))

    def test_process_check_fails_closed(self):
        def runner(result):
            def run(cmd, **kw):
                if isinstance(result, Exception):
                    raise result
                return result
            return run
        done = subprocess.CompletedProcess
        cases = [
            FileNotFoundError("ps"),
            PermissionError("denied"),
            done([], 1, stdout="  1 x\n", stderr="boom"),
            done([], 0, stdout="", stderr=""),
        ]
        for case in cases:
            reasons = mm.default_process_check(run=runner(case))
            self.assertEqual(len(reasons), 1, case)
            self.assertIn("could not list processes", reasons[0])

    def test_process_check_uses_runner_output(self):
        def run(cmd, **kw):
            text = "  7 /usr/bin/python3\n" if "comm=" in cmd[-1] else "  7 python3 compile.py\n"
            return subprocess.CompletedProcess(cmd, 0, stdout=text, stderr="")
        self.assertEqual(mm.default_process_check(run=run), ["python3 (pid 7)"])

    def test_unwritable_log_dir_refuses_cleanly(self):
        blocker = self.root / "blocker"
        blocker.write_text("x")
        self.log = blocker / "logs"
        self.assertEqual(self.run_cli(), 1)
        self.assertIn("refused:", self.out.getvalue())

    def test_rehearsal_expands_tilde_in_config(self):
        home = self.root / "home"
        cfg = home / ".local" / "share" / "lyt-assistant"
        cfg.mkdir(parents=True)
        real = home / "realvault"
        real.mkdir()
        (cfg / "vault-config.json").write_text(json.dumps({"vault_dir": "~/realvault"}))
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            self.assertEqual(self.run_cli(["--rehearsal"], vault=real), 1)

    def test_process_check_clean(self):
        self.assertEqual(mm.default_process_check(("  7 /usr/bin/python3\n", "  7 python3 foo.py\n")), [])


if __name__ == "__main__":
    unittest.main()
