"""Synthetic legacy vault for the meetings migration tests. No real meeting content."""

import hashlib
import importlib.util
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

KICKOFF = "2026-04-06-kickoff"
TWO = "2026-04-08-two-transcripts"
NO_SUMMARY = "2026-04-10-no-summary"
STANDUP = "2026-04-14-standup"
RECORDED = "2026-04-15-recorded"

KICKOFF_DEFAULT = """---
meeting: Project Kickoff
date: 2026-04-06
template: default
provider: lmstudio
source: zoom
---
# Project Kickoff

## Notes

Scope agreed. ^blk1

## Action Items

- [ ] Ian: draft the plan
"""

KICKOFF_PROJECT = """---
meeting: Project Kickoff
date: 2026-04-06
template: project_kickoff
---
## Notes

Goals listed.

## Risks

Timeline is tight.
"""

TWO_DEFAULT = """---
meeting: Two Transcripts
date: 2026-04-08
template: default
---
## Summary

See meetings/2026-04-14-standup/ for context.

## Action Items

- [ ] Ian: review [[2026-04-14-standup]] before Friday
"""

TWO_WHISPER = "Speaker 1: old link meetings/2026-04-06-kickoff/summary-default.md here.\n"
TWO_MEDIUM = "Speaker 1: medium model text.\n"

STANDUP_SUMMARY = """---
meeting: Platform Standup
date: 2026-04-14
template: standup
---
## Notes

Nothing blocked.
"""

RECORDED_DEFAULT = """---
meeting: Recorded
date: 2026-04-15
template: default
---
## Summary

Short meeting.
"""

A_MD = """---
title: A
compiled_from:
  - "meetings/2026-04-06-kickoff/summary-default.md"
  - "meetings/2026-04-06-kickoff/summary-project_kickoff.md"
  - "raw/daily/2026-05-11.md"
---
# A

Risks: [[meetings/2026-04-06-kickoff/summary-project_kickoff#Risks|r]].
Notes: [[meetings/2026-04-06-kickoff/summary-project_kickoff#notes]].
Block: [[2026-04-06-kickoff#^blk1|b]] and [[2026-04-06-kickoff]].
"""

DAILY = """# 2026-05-11

- Read the [kickoff notes](meetings/2026-04-06-kickoff/summary-default.md).
- Standup: [[2026-04-14-standup#Notes|n]]
- Mentioned in passing (2026-04-14-standup
- Transcript: [[meetings/2026-04-08-two-transcripts/transcript-medium|t]]
- Format contract pinned to the `2026-04-14-standup/` reference output
"""

LOG = """# Log

- dangling meetings/2026-01-01-gone/summary-default.md
- glob meetings/2026-04-*/
- recording meetings/2026-04-15-recorded/recording.flac
- Source: meetings/2026-04-14-standup/summary-*.md
"""

WORKSPACE = json.dumps(
    {
        "main": {"state": {"file": "meetings/2026-04-06-kickoff/summary-default.md"}},
        "lastOpenFiles": [
            "meetings/2026-04-14-standup/summary-standup.md",
            "meetings/2026-04-08-two-transcripts/_metadata.json",
        ],
    },
    indent=2,
) + "\n"


def _metadata(meeting_id: str, topic: str, uuid: str) -> dict:
    return {
        "meeting_uuid": uuid,
        "topic": topic,
        "date": meeting_id[:10],
        "start_time": f"{meeting_id[:10]}T15:00:00Z",
        "duration": 30,
        "participants": ["Alice", "Bob"],
    }


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))


def _short(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def _legacy_hash(folder: Path) -> str:
    return _short(b"".join(p.read_bytes() for p in sorted(folder.glob("summary-*.md"))))


def _action_items_module():
    path = ROOT / "skills" / "meeting-action-items" / "meeting_action_items.py"
    spec = importlib.util.spec_from_file_location("meeting_action_items_fixture", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _git(vault: Path, *args: str) -> None:
    subprocess.run(
        [
            "git",
            "-c", "user.name=Fixture",
            "-c", "user.email=fixture@example.com",
            "-c", "commit.gpgsign=false",
            "-c", "core.hooksPath=/dev/null",
            "-c", "init.defaultBranch=main",
            "-C", str(vault),
            *args,
        ],
        check=True,
        capture_output=True,
    )


def build_vault(root: Path, git: bool = True) -> tuple:
    vault = root / "vault"
    state_dir = root / "state"
    m = vault / "meetings"

    _write(m / KICKOFF / "_metadata.json", json.dumps(_metadata(KICKOFF, "Project Kickoff", "aaaa1111-0000-0000-0000-000000000001")))
    _write(m / KICKOFF / "summary-default.md", KICKOFF_DEFAULT)
    _write(m / KICKOFF / "summary-project_kickoff.md", KICKOFF_PROJECT)
    _write(m / KICKOFF / "transcript-openai_whisper-large-v3-turbo.md", "Speaker 1: kickoff.\n")

    _write(m / TWO / "_metadata.json", json.dumps(_metadata(TWO, "Two Transcripts", "bbbb2222-0000-0000-0000-000000000002")))
    _write(m / TWO / "summary-default.md", TWO_DEFAULT)
    _write(m / TWO / "transcript-openai_whisper-large-v3-turbo.md", TWO_WHISPER)
    _write(m / TWO / "transcript-medium.md", TWO_MEDIUM)

    _write(m / NO_SUMMARY / "_metadata.json", json.dumps(_metadata(NO_SUMMARY, "No Summary", "cccc3333-0000-0000-0000-000000000003")))
    _write(m / NO_SUMMARY / "transcript-openai_whisper-large-v3-turbo.md", "Speaker 1: no summary.\n")

    _write(m / STANDUP / "_metadata.json", json.dumps(_metadata(STANDUP, "Platform Standup", "dddd4444-0000-0000-0000-000000000004")))
    _write(m / STANDUP / "summary-standup.md", STANDUP_SUMMARY)

    _write(m / RECORDED / "_metadata.json", json.dumps(_metadata(RECORDED, "Recorded", "eeee5555-0000-0000-0000-000000000005")))
    _write(m / RECORDED / "summary-default.md", RECORDED_DEFAULT)
    _write(m / RECORDED / "transcript-openai_whisper-large-v3-turbo.md", "Speaker 1: recorded.\n")
    _write(m / RECORDED / "recording.flac", b"\x00fake-audio\x00")
    _write(m / RECORDED / "memos.md", "A memo.\n")

    _write(vault / "wiki" / "concepts" / "a.md", A_MD)
    _write(vault / "wiki" / "_log.md", LOG)
    _write(vault / ".obsidian" / "workspace.json", WORKSPACE)

    ai = _action_items_module()
    items = {}
    for meeting_id, line in (
        (KICKOFF, "- [ ] Ian: draft the plan"),
        (TWO, "- [ ] Ian: review [[2026-04-14-standup]] before Friday"),
    ):
        items[ai.key_for(meeting_id, ai.normalize(line))] = {
            "meeting_dir": meeting_id,
            "text": line,
            "status": "dismissed",
            "todoist_url": None,
            "decided_at": "2026-05-01T09:00:00+00:00",
        }
    _write(
        vault / ".lyt-assistant" / "_action-item-state.json",
        json.dumps({"version": 1, "last_run": None, "items": items}, indent=2) + "\n",
    )

    if git:
        _git(vault, "init", "-q")
        _git(vault, "add", "-A")
        _git(vault, "commit", "-q", "-m", "fixture")
    _write(vault / "raw" / "daily" / "2026-05-11.md", DAILY)

    state = {
        "ingested": {"2026-05-11.md": {"hash": _short(DAILY.encode("utf-8"))}},
        "meetings_ingested": {
            KICKOFF: {"hash": _legacy_hash(m / KICKOFF)},
            TWO: {"hash": _legacy_hash(m / TWO)},
            STANDUP: {"hash": "0000000000000000"},
        },
        "query_count": 0,
        "total_cost": 0.0,
    }
    _write(state_dir / "state.json", json.dumps(state, indent=2) + "\n")
    return vault, state_dir
