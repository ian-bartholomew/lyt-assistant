import contextlib
import importlib.util
import io
import json
import os
import shlex
import shutil
import signal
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
    NO_SUMMARY,
    RECORDED,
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
        self.assertIn("pinned to the `meetings/2026/04/14/standup.md` reference output", d)
        workspace = self.out[".obsidian/workspace.json"].decode()
        self.assertIn("meetings/2026/04/06/kickoff.md", workspace)
        self.assertIn("meetings/2026/04/14/standup.md", workspace)
        two = self.out["meetings/2026/04/08/two-transcripts.md"].decode()
        self.assertIn("See meetings/2026/04/14/standup.md for context.", two)
        self.assertIn("[[meetings/2026/04/14/standup]] before Friday", two)
        self.assertIn('"meetings/2026/04/08/two-transcripts.md"', workspace)
        log = self.out["wiki/_log.md"].decode()
        self.assertIn("- Source: meetings/2026/04/14/standup.md\n", log)
        self.assertIn("- glob meetings/2026-04-*/\n", log)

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

    def test_metadata_and_summary_glob_forms(self):
        self.check(
            {
                f'"meetings/{KICKOFF}/_metadata.json",': '"meetings/2026/04/06/kickoff.md",',
                f"[[meetings/{KICKOFF}/_metadata.json]]": "[[meetings/2026/04/06/kickoff.md]]",
                f"see meetings/{KICKOFF}/_metadata.json.": "see meetings/2026/04/06/kickoff.md.",
                f"- Source: meetings/{KICKOFF}/summary-*.md": "- Source: meetings/2026/04/06/kickoff.md",
                f"- Source: meetings/{STANDUP}/summary-*.md, x": "- Source: meetings/2026/04/14/standup.md, x",
            }
        )
        ids = set(self.ids)
        old = f"meetings/{KICKOFF}/_metadata.json and meetings/{KICKOFF}/summary-*.md"
        self.assertEqual(
            mm.find_old_references(old, ids), [f"meetings/{KICKOFF}/_metadata.json", f"meetings/{KICKOFF}/summary-*.md"]
        )
        self.assertEqual(mm.find_old_references(self.rewrite(old), ids), [])

    def test_emphasis_around_folder_forms(self):
        new = "meetings/2026/04/06/kickoff.md"
        self.check(
            {
                f"**meetings/{KICKOFF}/**": f"**{new}**",
                f"*meetings/{KICKOFF}*": f"*{new}*",
                f"see meetings/{KICKOFF}?": f"see {new}?",
                f"see meetings/{KICKOFF}/? yes": f"see {new}? yes",
            }
        )

    def test_glob_and_brace_forms_are_not_rewritten(self):
        for text in (
            f"ls meetings/{KICKOFF}/*",
            f"ls meetings/{KICKOFF}/*.md",
            f"ls meetings/{KICKOFF}*",
            f"meetings/{KICKOFF}/{{summary-default.md,_metadata.json}}",
            f"meetings/{KICKOFF}/?ummary-default.md",
            f"meetings/{KICKOFF}/[st]*.md",
            f"meetings/{KICKOFF}/summary-def*.md",
            f"meetings/{KICKOFF}/transcript-*.md",
        ):
            with self.subTest(text=text):
                self.assertEqual(self.rewrite(text), text)
                with self.assertRaises(mm.Refusal):
                    mm._ignored_refs(text, set(self.ids), False, "x.md")

    def test_standalone_bare_id_folder(self):
        new = "meetings/2026/04/14/standup.md"
        self.check(
            {
                f"pinned to the `{STANDUP}/` reference output": f"pinned to the `{new}` reference output",
                f"{STANDUP}/ at line start": f"{new} at line start",
                f"see ({STANDUP}/)": f"see ({new})",
                f'see "{STANDUP}/"': f'see "{new}"',
                f"see [{STANDUP}/]": f"see [{new}]",
                f"see {STANDUP}/.": f"see {new}.",
                f"see {STANDUP}/, then": f"see {new}, then",
                f"see '{STANDUP}/'": f"see '{new}'",
            }
        )

    def test_bare_id_with_more_path_still_refuses(self):
        for text in (
            f"see {STANDUP}/summary-default.md",
            f"see ../{STANDUP}/x",
            f"see raw/{STANDUP}/",
            f"see {STANDUP}/#Notes",
            f"see {STANDUP}/.hidden",
        ):
            with self.subTest(text=text):
                self.assertEqual(self.rewrite(text), text)
                with self.assertRaises(mm.Refusal):
                    mm._ignored_refs(text, set(self.ids), False, "x.md")
        self.assertEqual(self.rewrite(f"see x{STANDUP}/"), f"see x{STANDUP}/")

    def test_star_after_partial_name_refuses(self):
        for text in (
            f"*meetings/{KICKOFF}/summary-def*.md",
            f"**meetings/{KICKOFF}/summary-def**.md",
            f"ls meetings/{KICKOFF}/summary-default.md*",
        ):
            with self.subTest(text=text):
                self.assertEqual(self.rewrite(text), text)
                with self.assertRaises(mm.Refusal):
                    mm._ignored_refs(text, set(self.ids), False, "x.md")

    def test_bold_closer_and_question_mark_after_full_path(self):
        path = f"meetings/{KICKOFF}/summary-default.md"
        new = "meetings/2026/04/06/kickoff.md"
        self.check(
            {
                f"**see {path}**": f"**see {new}**",
                f"**see {path}**.": f"**see {new}**.",
                f"(is it {path}?)": f"(is it {new}?)",
                f"is it {path}? yes": f"is it {new}? yes",
            }
        )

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

    def test_path_anchor_stops_at_colon_and_keeps_inner_dots(self):
        dropped = f"meetings/{KICKOFF}/summary-project_kickoff.md"
        kept = f"meetings/{KICKOFF}/summary-default.md"
        new = "meetings/2026/04/06/kickoff.md"
        self.check(
            {
                f"[r]({dropped}#Gone.)": f"[r]({new})",
                f"see {dropped}#Gone: it says": f"see {new}: it says",
                f"see {kept}#Risks: it says": f"see {new}#Risks: it says",
                f"[k]({kept}#Risks.)": f"[k]({new}#Risks.)",
                f"see {kept}#Risks. Next": f"see {new}#Risks. Next",
                f"see {dropped}#Gone.": f"see {new}.",
            }
        )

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

        def bom_summary(v, s):
            path = v / "meetings" / STANDUP / "summary-standup.md"
            path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())

        def blank_line_summary(v, s):
            path = v / "meetings" / STANDUP / "summary-standup.md"
            path.write_text("\n" + path.read_text())

        def spaced_line_summary(v, s):
            path = v / "meetings" / STANDUP / "summary-standup.md"
            path.write_text("  \n\n" + path.read_text())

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
            (bom_summary, [f"meetings/{STANDUP}/summary-standup.md", "byte order mark"]),
            (blank_line_summary, [f"meetings/{STANDUP}/summary-standup.md", "before what looks like frontmatter"]),
            (spaced_line_summary, [f"meetings/{STANDUP}/summary-standup.md", "before what looks like frontmatter"]),
            (stale_state, ["2026-03-01-gone"]),
            (stale_action_item, ["k::1", "2026-03-02-gone"]),
        ]
        for mutate, needles in cases:
            with self.subTest(mutate.__name__):
                self.refuse(mutate, *needles)

    def add_action_item(self, vault, meeting_id, line):
        key = mm._ai.key_for(meeting_id, mm._ai.normalize(line))
        self.edit_json(
            vault / ".lyt-assistant" / "_action-item-state.json",
            lambda d: d["items"].update({key: {"meeting_dir": meeting_id, "text": line, "status": "dismissed"}}),
        )
        return key

    def test_action_item_move_onto_an_existing_key_refuses(self):
        line = "- [ ] Ian: review [[meetings/2026/04/14/standup]] before Friday"

        def existing(v, s):
            self.edit_summary(v, TWO, "summary-default.md", "## Action Items\n", f"## Action Items\n\n{line}\n")
            self.add_action_item(v, TWO, line)

        self.refuse(existing, "action item", "already exists")

    def test_two_action_item_moves_onto_one_key_refuse(self):
        line = f"- [ ] Ian: review [[meetings/{STANDUP}]] before Friday"

        def both(v, s):
            self.edit_summary(v, TWO, "summary-default.md", "## Action Items\n", f"## Action Items\n\n{line}\n")
            self.add_action_item(v, TWO, line)

        self.refuse(both, "action item", "same new key")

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

    def test_symlinked_vault_or_state_refuses(self):
        vault_link, state_link = self.root / "vault-link", self.root / "state-link"
        vault_link.symlink_to(self.vault)
        state_link.symlink_to(self.state)
        self.assertEqual(self.run_cli(vault=vault_link), 1)
        self.assertIn("symlink", self.out.getvalue())
        self.assertEqual(self.run_cli(state=state_link), 1)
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

    def test_apply_via_cli(self):
        self.assertEqual(self.run_cli(), 0)
        self.assertEqual(self.run_cli(["--apply"]), 0, self.out.getvalue())
        self.assertEqual(meetings.find_legacy_dirs(self.vault / "meetings"), [])
        self.assertFalse((self.state / "migration.lock").exists())

    def test_apply_via_cli_runs_process_check(self):
        self.assertEqual(self.run_cli(), 0)
        self.assertEqual(self.run_cli(["--apply"], process_check=lambda: ["claude (pid 1)"]), 1)
        self.assertIn("claude (pid 1)", self.out.getvalue())
        self.assertNotEqual(meetings.find_legacy_dirs(self.vault / "meetings"), [])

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


TS = "20260101-120000"
CORE_PLUGINS = json.dumps({"file-explorer": True, "sync": True}, indent=2)
LOCK = "migration.lock"


class ApplyTest(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.fresh()

    def fresh(self, git=False):
        self.root = Path(self._tmp.name) / f"run{len(list(Path(self._tmp.name).iterdir()))}"
        self.root.mkdir()
        self.vault, self.state = build_vault(self.root, git=git)
        (self.vault / ".obsidian" / "core-plugins.json").write_text(CORE_PLUGINS)
        self.log = self.root / "logs"
        self.out = io.StringIO()

    def dry_run(self):
        argv = ["--vault", str(self.vault), "--state-dir", str(self.state), "--log-dir", str(self.log)]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(mm.run_cli(argv, environ={}, process_check=lambda: []), 0)

    def apply(self, process_check=lambda: [], **kw):
        with contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.out):
            return mm.apply(
                self.vault, self.state, log_dir=self.log, process_check=process_check, ts_fn=lambda: TS, **kw
            )

    def snapshot(self):
        return hash_tree(self.vault), hash_tree(self.state)

    def clone(self, base):
        return Path(f"{base}.pre-meetings-{TS}")

    def legacy_present(self):
        return bool(meetings.find_legacy_dirs(self.vault / "meetings"))

    def restore_commands(self):
        return mm.restore_commands(self.vault, self.state, TS, {"clone-vault", "clone-state"})

    def assert_aborted(self, before):
        self.assertFalse((self.state / LOCK).exists())
        self.assertEqual(before, self.snapshot())
        self.assertEqual(list(self.root.glob("*.pre-meetings-*")), [])
        self.assertIn("MIGRATION ABORTED", self.out.getvalue())
        self.assertIn("nothing changed", self.out.getvalue())

    def assert_failed_kept(self, step):
        printed = self.out.getvalue()
        self.assertIn(f"MIGRATION FAILED at {step}", printed)
        self.assertTrue((self.state / LOCK).exists())
        for command in self.restore_commands():
            self.assertIn(command, printed)

    def test_apply_end_to_end(self):
        self.fresh(git=True)
        self.dry_run()
        plan = json.loads((self.log / "plan.json").read_text())
        ai_before = json.loads((self.vault / mm.ACTION_STATE_REL).read_text())["items"]
        self.assertEqual(self.apply(), 0, self.out.getvalue())
        self.assertEqual(meetings.find_legacy_dirs(self.vault / "meetings"), [])
        self.assertEqual(len(meetings.list_meetings(self.vault / "meetings")), 5)
        self.assertFalse((self.state / LOCK).exists())
        self.assertTrue(self.clone(self.vault).is_dir())
        self.assertTrue(self.clone(self.state).is_dir())
        self.assertTrue((self.clone(self.vault) / "meetings" / KICKOFF / "summary-default.md").is_file())

        state = json.loads((self.state / "state.json").read_text())
        for entry in plan["hash_refresh"]:
            self.assertEqual(state[entry["state_key"]][entry["entry"]]["hash"], entry["after"], entry)
        self.assertEqual(state["meetings_ingested"][STANDUP]["hash"], "0000000000000000")

        items = json.loads((self.vault / mm.ACTION_STATE_REL).read_text())["items"]
        move = plan["action_item_moves"][0]
        self.assertNotIn(move["old_key"], items)
        self.assertEqual(items[move["new_key"]]["status"], ai_before[move["old_key"]]["status"])
        self.assertEqual(len(items), len(ai_before))

        summary = (self.vault / "meetings/2026/04/08/two-transcripts.md").read_text()
        self.assertIn("[[meetings/2026/04/14/standup]] before Friday", summary)
        self.assertFalse((self.vault / "meetings" / RECORDED).exists())
        self.assertIn("MIGRATION COMPLETE", self.out.getvalue())

    def test_written_file_mode_is_kept(self):
        path = self.vault / "wiki" / "concepts" / "a.md"
        path.chmod(0o640)
        self.dry_run()
        self.assertEqual(self.apply(), 0, self.out.getvalue())
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)
        self.assertEqual(list(self.vault.rglob("*.tmp")), [])

    def test_apply_refuses_changed_plan_and_changed_source(self):
        self.dry_run()
        daily = self.vault / "raw" / "daily" / "2026-05-11.md"
        daily.write_text(DAILY + "edited\n")
        before = self.snapshot()
        self.assertEqual(self.apply(), 1)
        self.assert_aborted(before)
        self.assertIn("plan.json", self.out.getvalue())

        self.fresh()
        self.dry_run()
        (self.log / "plan.json").unlink()
        before = self.snapshot()
        self.assertEqual(self.apply(), 1)
        self.assert_aborted(before)

    def test_apply_refuses_without_dry_run(self):
        before = self.snapshot()
        self.assertEqual(self.apply(), 1)
        self.assert_aborted(before)

    def test_apply_refuses_on_process_check(self):
        self.dry_run()
        before = self.snapshot()
        self.assertEqual(self.apply(process_check=lambda: ["Obsidian (pid 1)"]), 1)
        self.assert_aborted(before)
        self.assertIn("Obsidian (pid 1)", self.out.getvalue())

    def test_rehearsal_skips_process_check(self):
        self.dry_run()
        self.assertEqual(self.apply(process_check=lambda: ["Obsidian (pid 1)"], rehearsal=True), 0)

    def test_apply_refuses_existing_lock(self):
        self.dry_run()
        (self.state / LOCK).write_text("12345")
        before = self.snapshot()
        self.assertEqual(self.apply(), 1)
        self.assertEqual((self.state / LOCK).read_text(), "12345")
        self.assertEqual(before, self.snapshot())
        self.assertEqual(list(self.root.glob("*.pre-meetings-*")), [])

    def test_apply_refuses_existing_clone_destination(self):
        self.dry_run()
        for base in (self.vault, self.state):
            with self.subTest(base=base.name):
                self.out = io.StringIO()
                self.clone(base).mkdir()
                (self.clone(base) / "keep.txt").write_text("mine")
                before = self.snapshot()
                self.assertEqual(self.apply(), 1)
                self.assertFalse((self.state / LOCK).exists())
                self.assertEqual(before, self.snapshot())
                self.assertEqual((self.clone(base) / "keep.txt").read_text(), "mine")
                shutil.rmtree(self.clone(base))

    def test_apply_refuses_when_no_legacy_folders(self):
        self.dry_run()
        self.assertEqual(self.apply(), 0, self.out.getvalue())
        shutil.rmtree(self.clone(self.vault))
        shutil.rmtree(self.clone(self.state))
        before = self.snapshot()
        self.out = io.StringIO()
        self.assertEqual(self.apply(), 1)
        self.assert_aborted(before)

    def test_failure_during_clone_releases_lock_and_cleans_up(self):
        self.dry_run()
        before = self.snapshot()
        self.assertEqual(self.apply(fail_at="clone-state"), 1)
        self.assert_aborted(before)
        self.assertIn("clone-state", self.out.getvalue())
        for command in self.restore_commands():
            self.assertNotIn(command, self.out.getvalue())

    def test_cp_failure_aborts_and_removes_partial_clone(self):
        self.dry_run()
        before = self.snapshot()
        partial = ("sh", "-c", 'mkdir -p "$2" && echo half > "$2/half"; exit 1', "sh")
        with mock.patch.object(mm, "_CP", partial):
            self.assertEqual(self.apply(), 1)
        self.assert_aborted(before)
        self.assertIn("clone-vault", self.out.getvalue())

    def test_clone_that_is_a_symlink_aborts(self):
        self.dry_run()
        before = self.snapshot()
        with mock.patch.object(mm, "_CP", ("ln", "-s")):
            self.assertEqual(self.apply(), 1)
        self.assert_aborted(before)
        self.assertIn("not a separate copy", self.out.getvalue())
        self.assertFalse(os.path.lexists(self.clone(self.vault)))

    def test_verify_catches_a_bad_rewrite(self):
        original = mm.rewrite_links

        def sloppy(text, id_map):
            new, records = original(text, id_map)
            return new.replace("Nothing blocked.", "Nothing blocked!"), records

        with mock.patch.object(mm, "rewrite_links", sloppy):
            self.dry_run()
            self.assertEqual(self.apply(), 1)
        self.assert_failed_kept("verify")
        self.assertTrue(self.legacy_present())

    def test_verify_catches_a_missing_link_target(self):
        self.dry_run()
        real_write = mm._write_outputs

        def write_then_lose(vault, outputs):
            real_write(vault, outputs)
            (vault / "meetings/2026/04/14/standup.md").unlink()

        with mock.patch.object(mm, "_write_outputs", write_then_lose):
            self.assertEqual(self.apply(), 1)
        self.assert_failed_kept("verify")
        self.assertTrue(self.legacy_present())

    def test_verify_catches_a_changed_transcript(self):
        self.dry_run()
        real_write = mm._write_outputs

        def write_then_edit(vault, outputs):
            real_write(vault, outputs)
            (vault / "meetings/2026/04/06/kickoff.transcript.md").write_text("changed\n")

        with mock.patch.object(mm, "_write_outputs", write_then_edit):
            self.assertEqual(self.apply(), 1)
        self.assert_failed_kept("verify")

    def test_clones_have_sync_off(self):
        self.dry_run()
        self.assertEqual(self.apply(), 0, self.out.getvalue())
        clone_plugins = json.loads((self.clone(self.vault) / ".obsidian" / "core-plugins.json").read_text())
        self.assertIs(clone_plugins["sync"], False)
        self.assertIs(clone_plugins["file-explorer"], True)
        self.assertEqual((self.vault / ".obsidian" / "core-plugins.json").read_text(), CORE_PLUGINS)

    def test_state_clone_is_left_alone(self):
        (self.state / ".obsidian").mkdir()
        (self.state / ".obsidian" / "core-plugins.json").write_text(CORE_PLUGINS)
        self.dry_run()
        self.assertEqual(self.apply(), 0, self.out.getvalue())
        self.assertEqual((self.clone(self.state) / ".obsidian" / "core-plugins.json").read_text(), CORE_PLUGINS)

    def test_success_logs_restore_commands(self):
        self.dry_run()
        self.assertEqual(self.apply(), 0, self.out.getvalue())
        log = (self.log / "migration.log").read_text()
        for command in self.restore_commands():
            self.assertIn(command, log)
        self.assertIn(str(self.clone(self.vault)), log)
        self.assertIn(str(self.clone(self.state)), log)

    def test_success_reports_kept_flush_context_files(self):
        (self.state / "session-flush-abc-1.md").write_text("ctx")
        self.dry_run()
        self.assertEqual(self.apply(), 0, self.out.getvalue())
        self.assertIn("session-flush-abc-1.md", (self.log / "migration.log").read_text())

    def test_restore_commands_logged_before_write(self):
        self.dry_run()
        self.assertEqual(self.apply(fail_at="write"), 1)
        log = (self.log / "migration.log").read_text()
        for command in self.restore_commands():
            self.assertIn(command, log)
        self.assertIn("step=write", log)
        self.assertLess(log.index(self.restore_commands()[0]), log.index("step=write"))

    def test_closed_terminal_still_logs(self):
        class Closed(io.StringIO):
            def write(self, text):
                raise BrokenPipeError("terminal closed")

        self.dry_run()
        with contextlib.redirect_stdout(Closed()):
            rc = mm.apply(self.vault, self.state, log_dir=self.log, process_check=lambda: [],
                          ts_fn=lambda: TS, fail_at="write")
        self.assertEqual(rc, 1)
        log = (self.log / "migration.log").read_text()
        self.assertIn("MIGRATION FAILED at write", log)
        for command in self.restore_commands():
            self.assertIn(command, log)

        self.fresh()
        self.dry_run()
        with contextlib.redirect_stdout(Closed()):
            rc = mm.apply(self.vault, self.state, log_dir=self.log, process_check=lambda: [], ts_fn=lambda: TS)
        self.assertEqual(rc, 0)
        self.assertFalse((self.state / LOCK).exists())

    def test_verify_round_trips_deleted_and_rewritten_lines(self):
        (self.vault / "wiki" / "concepts" / "b.md").write_text(
            "---\ncompiled_from:\n"
            f'  - "meetings/{KICKOFF}/summary-default.md"\n'
            f'  - "meetings/{KICKOFF}/summary-project_kickoff.md"\n'
            "---\n"
            f"Two: [[{KICKOFF}]] and meetings/{STANDUP}/summary-standup.md here.\n"
            f"Below: [[{STANDUP}#Notes|n]]\n"
        )
        self.dry_run()
        plan = json.loads((self.log / "plan.json").read_text())
        self.assertTrue(any("deleted_line" in r for r in plan["rewrites"]["wiki/concepts/b.md"]))
        self.assertEqual(self.apply(), 0, self.out.getvalue())

    def test_restore_commands_quote_paths(self):
        cmds = mm.restore_commands(Path("/tmp/a b"), Path("/tmp/s"), "T", {"clone-vault", "clone-state"})
        self.assertIn("'/tmp/a b'", cmds[0])
        self.assertEqual(cmds[0], "mv '/tmp/a b' '/tmp/a b.failed-T'")
        self.assertEqual(cmds[-1], "rm -f /tmp/s/migration.lock")
        self.assertEqual(mm.restore_commands(Path("/v"), Path("/s"), "T", set()), [])

    def test_restore_commands_order(self):
        cmds = self.restore_commands()
        v, s = str(self.vault), str(self.state)
        self.assertEqual(
            cmds,
            [
                shlex.join(["mv", v, f"{v}.failed-{TS}"]),
                shlex.join(["mv", f"{v}.pre-meetings-{TS}", v]),
                shlex.join(["mv", s, f"{s}.failed-{TS}"]),
                shlex.join(["mv", f"{s}.pre-meetings-{TS}", s]),
                shlex.join(["cp", f"{v}.failed-{TS}/.obsidian/core-plugins.json", f"{v}/.obsidian/core-plugins.json"]),
                shlex.join(["rm", "-f", f"{s}/migration.lock"]),
            ],
        )
        (self.vault / ".obsidian" / "core-plugins.json").unlink()
        self.assertFalse(any(c.startswith("cp ") for c in self.restore_commands()))

    def test_restore_commands_skip_missing_clones(self):
        cmds = mm.restore_commands(self.vault, self.state, TS, {"clone-vault"})
        self.assertFalse(any(str(self.state) + ".pre-meetings" in c for c in cmds))
        self.assertTrue(any(str(self.vault) + ".pre-meetings" in c for c in cmds))

    def test_failure_before_delete_keeps_lock_and_legacy(self):
        for step in ("write", "verify", "delete"):
            with self.subTest(step=step):
                self.fresh()
                self.dry_run()
                self.assertEqual(self.apply(fail_at=step), 1)
                self.assert_failed_kept(step)
                self.assertTrue(self.legacy_present())
                self.assertIn(f"MIGRATION FAILED at {step}", (self.log / "migration.log").read_text())

    def test_meeting_count_checked_after_delete(self):
        self.dry_run()
        with mock.patch.object(mm.meetings, "list_meetings", return_value=[]):
            self.assertEqual(self.apply(), 1)
        self.assert_failed_kept("delete")
        self.assertIn("5", self.out.getvalue())

    def test_failure_after_delete_keeps_lock(self):
        self.dry_run()
        state_before = (self.state / "state.json").read_text()
        self.assertEqual(self.apply(fail_at="refresh"), 1)
        self.assert_failed_kept("refresh")
        self.assertFalse(self.legacy_present())
        self.assertEqual((self.state / "state.json").read_text(), state_before)

    def test_keyboard_interrupt_is_a_failure(self):
        def interrupt(vault, outputs):
            raise KeyboardInterrupt

        def terminate(vault, outputs):
            signal.raise_signal(signal.SIGTERM)

        previous = signal.getsignal(signal.SIGTERM)
        for name, step in (("interrupt", interrupt), ("sigterm", terminate)):
            with self.subTest(name):
                self.fresh()
                self.dry_run()
                with mock.patch.object(mm, "_write_outputs", step):
                    self.assertEqual(self.apply(), 1)
                self.assert_failed_kept("write")
                self.assertTrue(self.legacy_present())
                self.assertEqual(signal.getsignal(signal.SIGTERM), previous)

    def test_restore_commands_restore_the_vault(self):
        self.dry_run()
        before = self.snapshot()
        self.assertEqual(self.apply(fail_at="verify"), 1)
        printed = self.out.getvalue().splitlines()
        start = printed.index("restore commands:") + 1
        commands = [line.strip() for line in printed[start:] if line.startswith("  ")]
        self.assertEqual(commands, self.restore_commands())
        for command in commands:
            subprocess.run(shlex.split(command), check=True)
        self.assertEqual(before, self.snapshot())
        self.assertFalse((self.state / LOCK).exists())
        plugins = json.loads((self.vault / ".obsidian" / "core-plugins.json").read_text())
        self.assertIs(plugins["sync"], True)


if __name__ == "__main__":
    unittest.main()
