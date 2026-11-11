"""Meetings layout migration: pre-scan, refusals and the deterministic plan.

Builds the plan and the final bytes of every file in memory. Reads the vault and
state only; writing is done elsewhere. Stdlib only; never import config.py.
"""

import argparse
import datetime
import fnmatch
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))
import meetings  # noqa: E402


def _load_action_items():
    path = _SCRIPTS.parent / "skills" / "meeting-action-items" / "meeting_action_items.py"
    spec = importlib.util.spec_from_file_location("meeting_action_items", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_ai = _load_action_items()

ACTION_STATE_REL = ".lyt-assistant/_action-item-state.json"
STATE_SHA_KEY = "$STATE_DIR/state.json"
WORKSPACE_REL = ".obsidian/workspace.json"

_ID = r"\d{4}-\d{2}-\d{2}-[a-z0-9-]+"
_NAME = r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*?"
# A "." only ends a path when it ends the sentence, so "summary-v1.2.md" keeps its dots.
_STOP_DOT = r"\.(?=\s|$)"
_LINK_RE = re.compile(
    rf"(?<![\w.-])meetings/(?P<pid>{_ID})/(?P<kind>summary|transcript)-(?P<name>{_NAME})(?P<ext>\.md)?"
    rf"(?=[#|\])\"'\s`,;:*>!?]|{_STOP_DOT}|$)"
    rf"|(?<![\w.-])meetings/(?P<fid>{_ID})(?:/(?![\w-]|\.(?!\s|$))|(?![\w/-]|\.(?!\s|$)))"
    rf"|\[\[(?P<bid>{_ID})(?P<banchor>#[^|\]]*)?(?=\||\]\])"
)
# Any snapshot ID used as a path; a hit no link rewrite covers is refused.
_NET_RE = re.compile(rf"(?<![\w.-])meetings/(?P<a>{_ID})(?![A-Za-z0-9_])(?P<slash>/)?|(?<![\w-])(?P<b>{_ID})/")
_NET_TAIL_RE = re.compile(r"[^\s)\]|\"'`>*,;:!?#]*")
_WIKI_ANCHOR_RE = re.compile(r"#[^|\]]*")
_PATH_ANCHOR_RE = re.compile(r"#[^\s)\]|\"'`>*,;!?]*")
_SHORTEST_RE = re.compile(r"\[\[\s*(?:summary|transcript)-|\]\(\s*<?(?:\./)?(?:summary|transcript)-")
_LOOSE_RE = re.compile(r"(?<![\w.-])meetings/\d{4}-\d{2}-[^\s)\]|\"'`]*")
_PROSE_RE = re.compile(rf"(?<![\w./-])({_ID})(?!\w)")
_HEADING_RE = re.compile(r"^#{1,6}[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$")
_BLOCK_RE = re.compile(r"(?:^|\s)\^([A-Za-z0-9-]+)\s*$")
_COMPILED_FROM_RE = re.compile(r"^compiled_from:\s*$")
_LIST_ITEM_RE = re.compile(r"^\s*-\s+(.*?)\s*$")
_YEAR_RE = re.compile(r"\d{4}")

_ALLOWED = ("_metadata.json", "summary-*.md", "transcript-*.md", "recording.*", "memos.md", ".DS_Store")
_UNHASHED = ("recording.*", ".DS_Store")
_PREFERRED_TRANSCRIPT = "transcript-openai_whisper-large-v3-*"
_RAW_STATE_KEYS = {
    "raw/daily": "ingested",
    "raw/clippings": "clippings_ingested",
    "raw/support_learnings": "support_learnings_ingested",
    "raw/internal_learnings": "internal_learnings_ingested",
    "raw/docs": "docs_ingested",
}


class Refusal(Exception):
    pass


@dataclass(frozen=True)
class Target:
    summary: str
    transcript: Optional[str]
    dropped_summaries: frozenset[str]
    dropped_transcripts: frozenset[str]
    summary_anchors: frozenset[str]
    transcript_anchors: frozenset[str]


@dataclass
class _Legacy:
    id: str
    rel_dir: str
    target: Target
    fields: dict
    body: Optional[str]
    summary_source: Optional[str]
    transcript_source: Optional[str]
    deleted: list
    hashed: list
    body_line: int


# Frozen copies of the 2.18.2 utils.read_meeting_metadata / utils.meeting_hash.
def legacy_read_metadata(legacy_dir: Path) -> dict:
    meta_file = legacy_dir / "_metadata.json"
    if not meta_file.exists():
        return {}
    try:
        return json.loads(meta_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def legacy_meeting_hash(legacy_dir: Path) -> str:
    summaries = sorted(legacy_dir.glob("summary-*.md"))
    if not summaries:
        return ""
    combined = b"".join(s.read_bytes() for s in summaries)
    return hashlib.sha256(combined).hexdigest()[:16]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _short(data: bytes) -> str:
    return _sha(data)[:16]


def _matches(name: str, patterns) -> bool:
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns)


# ── Links ────────────────────────────────────────────────────────────


def _ident(match) -> str:
    return match.group("pid") or match.group("fid") or match.group("bid")


def _inside_wikilink(line: str, pos: int) -> bool:
    opened = line.rfind("[[", 0, pos)
    return opened != -1 and line.rfind("]]", 0, pos) < opened


def _anchors(text: str) -> frozenset:
    found = set()
    for line in text.split("\n"):
        heading = _HEADING_RE.match(line)
        if heading:
            found.add(heading.group(1).strip().lower())
        block = _BLOCK_RE.search(line)
        if block:
            found.add("^" + block.group(1).lower())
    return frozenset(found)


def _has_anchor(anchors: frozenset, anchor: str) -> bool:
    ref = urllib.parse.unquote(anchor[1:])
    key = ref.lower() if ref.startswith("^") else ref.split("#")[-1].strip().lower()
    return key in anchors


def _replacement(target: Target, kind: str, stem: Optional[str], add_md: bool, anchor: str) -> tuple:
    if kind == "transcript" and target.transcript is not None:
        base, anchors = target.transcript, target.transcript_anchors
        from_dropped = stem in target.dropped_transcripts
    else:
        base, anchors = target.summary, target.summary_anchors
        from_dropped = kind == "summary" and stem in target.dropped_summaries
    drop = bool(anchor) and from_dropped and not _has_anchor(anchors, anchor)
    return base + (".md" if add_md else "") + ("" if drop else anchor), drop


def _rewrite_line(line: str, id_map: dict) -> tuple:
    parts, edits, pos, length = [], [], 0, 0
    for match in _LINK_RE.finditer(line):
        target = id_map.get(_ident(match))
        if target is None or match.start() < pos:
            continue
        if match.group("bid"):
            start, end, inside = match.start("bid"), match.end(), True
            kind, stem, had_md, anchor = "bare", None, False, match.group("banchor") or ""
        else:
            start, end = match.start(), match.end()
            inside = _inside_wikilink(line, start)
            kind = match.group("kind") or "folder"
            stem = f"{kind}-{match.group('name')}" if match.group("kind") else None
            had_md, anchor = bool(match.group("ext")), ""
            tail = (_WIKI_ANCHOR_RE if inside else _PATH_ANCHOR_RE).match(line, end)
            if tail and len(tail.group(0).rstrip(".")) > 1:
                anchor = tail.group(0) if inside else tail.group(0).rstrip(".")
                end += len(anchor)
        new, dropped = _replacement(target, kind, stem, had_md or not inside, anchor)
        parts.append(line[pos:start])
        length += start - pos
        edits.append({"old": line[start:end], "new": new, "col": length, "anchor_dropped": dropped})
        parts.append(new)
        length += len(new)
        pos = end
    parts.append(line[pos:])
    return "".join(parts), edits


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def _compiled_from_duplicates(lines: list, changed: set) -> set:
    deleted, i = set(), 0
    while i < len(lines):
        if not _COMPILED_FROM_RE.match(lines[i]):
            i += 1
            continue
        seen = set()
        i += 1
        while i < len(lines):
            item = _LIST_ITEM_RE.match(lines[i])
            if not item:
                break
            value = _unquote(item.group(1))
            if value in seen and i in changed:
                deleted.add(i)
            seen.add(value)
            i += 1
    return deleted


def _record_key(record: dict) -> tuple:
    if "deleted_line" in record:
        return (record["deleted_line"], 1, 0)
    return (record["line"], 0, record["col"])


def rewrite_links(text: str, id_map: dict) -> tuple:
    lines = text.split("\n")
    new_lines, records, changed = [], [], set()
    for index, line in enumerate(lines):
        new, edits = _rewrite_line(line, id_map)
        new_lines.append(new)
        if edits:
            changed.add(index)
        records.extend(dict(edit, line=index) for edit in edits)
    deleted = _compiled_from_duplicates(new_lines, changed)
    records.extend({"deleted_line": index, "text": lines[index]} for index in deleted)
    kept = [line for index, line in enumerate(new_lines) if index not in deleted]
    return "\n".join(kept), sorted(records, key=_record_key)


def _covered(pos: int, spans: list) -> bool:
    return any(start <= pos < end for start, end in spans)


def _net_hits(line: str, ids: set, spans: list) -> list:
    """Snapshot-ID paths outside `spans`, as (start, end, text, into_deleted_file)."""
    hits = []
    for match in _NET_RE.finditer(line):
        if (match.group("a") or match.group("b")) not in ids or _covered(match.start(), spans):
            continue
        tail = ""
        if match.group("b") or match.group("slash"):
            tail = _NET_TAIL_RE.match(line, match.end()).group(0).rstrip(".")
        end = match.end() + len(tail)
        into_deleted = tail.startswith("recording.") or tail in ("memos.md", "memos")
        hits.append((match.start(), end, line[match.start():end], into_deleted))
    return hits


def find_old_references(text: str, ids: set) -> list:
    found = []
    for line in text.split("\n"):
        links = [(m.start(), m.end(), m.group(0)) for m in _LINK_RE.finditer(line) if _ident(m) in ids]
        hits = [h[:3] for h in _net_hits(line, ids, [link[:2] for link in links]) if not h[3]]
        found += [ref[2] for ref in sorted(links + hits)]
    return found


def _ignored_refs(text: str, ids: set, transcript: bool, label: str = "", first_line: int = 1) -> list:
    found = []
    for index, line in enumerate(text.split("\n")):
        spans, known_spans = [], []
        for match in _LINK_RE.finditer(line):
            spans.append(match.span())
            known = _ident(match) in ids
            if known:
                known_spans.append(match.span())
            if transcript and known:
                found.append((index, match.group(0), "transcript"))
            elif not transcript and not known:
                found.append((index, match.group(0), "unknown-id"))
        if transcript:
            continue
        for start, end, ref, into_deleted in _net_hits(line, ids, known_spans):
            if not into_deleted:
                raise Refusal(
                    f"{label}: line {index + first_line}: {ref!r} names a legacy meeting "
                    "in a form the migration can't rewrite"
                )
            found.append((index, ref, "dropped-file"))
            spans.append((start, end))
        for match in _LOOSE_RE.finditer(line):
            if not _covered(match.start(), spans):
                found.append((index, match.group(0), "unmatched"))
        for match in _PROSE_RE.finditer(line):
            if match.group(1) in ids and not _covered(match.start(), spans):
                found.append((index, match.group(0), "prose"))
    return found


def _check_shortest_links(rel: str, text: str, first_line: int = 1) -> None:
    for index, line in enumerate(text.split("\n")):
        if _SHORTEST_RE.search(line):
            raise Refusal(
                f"{rel}: line {index + first_line}: shortest-path or relative link to a "
                "summary-/transcript- file would break after the move"
            )


# ── Snapshot ─────────────────────────────────────────────────────────


def _choose_summary(rel_dir: str, names: list) -> Optional[str]:
    if "summary-default.md" in names:
        return "summary-default.md"
    if len(names) > 1:
        raise Refusal(f"{rel_dir}: {len(names)} summaries and no summary-default.md")
    return names[0] if names else None


def _choose_transcript(rel_dir: str, names: list) -> Optional[str]:
    if len(names) <= 1:
        return names[0] if names else None
    preferred = [n for n in names if fnmatch.fnmatchcase(n, _PREFERRED_TRANSCRIPT)]
    if len(names) == 2 and len(preferred) == 1:
        return preferred[0]
    raise Refusal(f"{rel_dir}: can't choose one of {len(names)} transcripts: {', '.join(names)}")


def _read_metadata(path: Path, rel_dir: str) -> dict:
    meta_file = path / "_metadata.json"
    if meta_file.exists():
        try:
            parsed = json.loads(meta_file.read_bytes())
        except ValueError:
            parsed = None
        if not isinstance(parsed, dict):
            raise Refusal(f"{rel_dir}/_metadata.json: not a JSON object")
        if legacy_read_metadata(path) != parsed:
            raise Refusal(f"{rel_dir}/_metadata.json: the 2.18.2 reader can't read it (BOM or encoding?)")
    return legacy_read_metadata(path)


def _first_bad_frontmatter_line(block: str) -> Optional[int]:
    lines = block.split("\n")
    for count in range(1, len(lines) + 1):
        if not meetings.is_simple_frontmatter("\n".join(lines[:count])):
            return count + 1
    return None


def _summary_fields(rel: str, text: str, meta: dict) -> tuple:
    block, body = meetings.split_frontmatter(text)
    front = {}
    if block is None and text.startswith("---"):
        raise Refusal(f"{rel}: line 1: frontmatter could not be parsed")
    if block is not None:
        bad = _first_bad_frontmatter_line(block)
        if bad is not None:
            raise Refusal(f"{rel}: line {bad}: frontmatter is too complex to migrate exactly")
        front = meetings.parse_frontmatter(text)
    for key, value in meta.items():
        if key in front and front[key] != value:
            raise Refusal(f"{rel}: {key!r} differs between _metadata.json and the summary frontmatter")
    fields = dict(front)
    for key, value in meta.items():
        fields.setdefault(key, value)
    return fields, body


def _check_round_trip(rel: str, fields: dict) -> None:
    if meetings.parse_frontmatter(meetings.render_frontmatter(fields)) != fields:
        raise Refusal(f"{rel}: merged frontmatter would not read back with the same keys and values")


def _load_meeting(path: Path) -> _Legacy:
    rel_dir = f"meetings/{path.name}"
    match = meetings.ID_RE.fullmatch(path.name)
    try:
        if not match:
            raise ValueError
        datetime.date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        raise Refusal(f"{rel_dir}: folder name is not YYYY-MM-DD-<slug>") from None
    names = sorted(os.listdir(path))
    for name in names:
        entry = path / name
        if entry.is_symlink() or not entry.is_file() or not _matches(name, _ALLOWED):
            raise Refusal(f"{rel_dir}/{name}: unexpected entry in a legacy meeting folder")
    summaries = [n for n in names if fnmatch.fnmatchcase(n, "summary-*.md")]
    transcripts = [n for n in names if fnmatch.fnmatchcase(n, "transcript-*.md")]
    summary = _choose_summary(rel_dir, summaries)
    transcript = _choose_transcript(rel_dir, transcripts)
    meta = _read_metadata(path, rel_dir)

    fields, body, summary_anchors, body_line = dict(meta), None, frozenset(), 1
    if summary:
        rel = f"{rel_dir}/{summary}"
        try:
            text = (path / summary).read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            raise Refusal(f"{rel}: not UTF-8") from None
        fields, body = _summary_fields(rel, text, meta)
        body_line = text[: len(text) - len(body)].count("\n") + 1
        summary_anchors = _anchors(body)
    _check_round_trip(f"{rel_dir}/{summary or '_metadata.json'}", fields)
    transcript_anchors = frozenset()
    if transcript:
        transcript_anchors = _anchors((path / transcript).read_bytes().decode("utf-8", "replace"))

    date = path.name[:10]
    new_summary = meetings.summary_path_for(Path("meetings"), date, path.name[11:])
    new_transcript = meetings.transcript_path_for(new_summary) if transcript else None
    kept = {summary, transcript, "_metadata.json"}
    target = Target(
        summary=new_summary.as_posix()[: -len(".md")],
        transcript=new_transcript.as_posix()[: -len(".md")] if new_transcript else None,
        dropped_summaries=frozenset(n[: -len(".md")] for n in summaries if n != summary),
        dropped_transcripts=frozenset(n[: -len(".md")] for n in transcripts if n != transcript),
        summary_anchors=summary_anchors,
        transcript_anchors=transcript_anchors,
    )
    return _Legacy(
        id=path.name,
        rel_dir=rel_dir,
        target=target,
        fields=fields,
        body=body,
        summary_source=f"{rel_dir}/{summary}" if summary else None,
        transcript_source=f"{rel_dir}/{transcript}" if transcript else None,
        deleted=[f"{rel_dir}/{n}" for n in names if n not in kept],
        hashed=[f"{rel_dir}/{n}" for n in names if not _matches(n, _UNHASHED)],
        body_line=body_line,
    )


def _snapshot(vault: Path) -> list:
    meetings_dir = vault / "meetings"
    if not meetings_dir.is_dir():
        return []
    folders = sorted(p for p in meetings_dir.iterdir() if p.is_dir() and not p.name.startswith("."))
    for folder in folders:
        if _YEAR_RE.fullmatch(folder.name):
            raise Refusal(f"meetings/{folder.name}/: a new-layout year folder already exists")
    legacy = [_load_meeting(folder) for folder in folders]
    seen = {}
    for meeting in legacy:
        for dest in (meeting.target.summary, meeting.target.transcript):
            if dest is None:
                continue
            if dest.lower() in seen:
                raise Refusal(f"duplicate destination {dest}.md for {seen[dest.lower()]} and {meeting.id}")
            seen[dest.lower()] = meeting.id
    return legacy


# ── Vault scope, state and git ───────────────────────────────────────


def _scope_files(vault: Path, skip_dirs: set) -> list:
    found = []
    for dirpath, dirnames, filenames in os.walk(vault, followlinks=False):
        rel_dir = Path(dirpath).relative_to(vault)
        dirnames[:] = sorted(
            d for d in dirnames if not d.startswith(".") and (rel_dir / d).as_posix() not in skip_dirs
        )
        for name in filenames:
            if name.endswith(".md") and not name.startswith("."):
                found.append((rel_dir / name).as_posix())
    if (vault / WORKSPACE_REL).is_file():
        found.append(WORKSPACE_REL)
    return sorted(found)


def _read_json(path: Path, label: str) -> tuple:
    if not path.exists():
        return {}, None
    data = path.read_bytes()
    try:
        parsed = json.loads(data)
    except ValueError:
        parsed = None
    if not isinstance(parsed, dict):
        raise Refusal(f"{label}: not a JSON object")
    return parsed, data


def _check_stale_state(state: dict, action_items: dict, ids: set) -> None:
    for key in sorted(state.get("meetings_ingested") or {}):
        if key not in ids:
            raise Refusal(f"state.json: meetings_ingested key {key!r} is not a legacy meeting folder")
    for key, item in sorted((action_items.get("items") or {}).items()):
        meeting_dir = item.get("meeting_dir") if isinstance(item, dict) else None
        if meeting_dir not in ids:
            raise Refusal(
                f"{ACTION_STATE_REL}: item {key!r} has meeting_dir {meeting_dir!r}, "
                "which is not a legacy meeting folder"
            )


def _action_item_moves(meeting_id: str, old_body: str, new_body: str, items: dict) -> list:
    moves = []
    old_items = _ai.extract_action_items_text(old_body)
    new_items = _ai.extract_action_items_text(new_body)
    for old, new in zip(old_items, new_items):
        old_norm, new_norm = _ai.normalize(old), _ai.normalize(new)
        if old_norm == new_norm:
            continue
        old_key = _ai.key_for(meeting_id, old_norm)
        move = {"old_key": old_key, "new_key": _ai.key_for(meeting_id, new_norm)}
        if old_key in items and move not in moves:
            moves.append(move)
    return moves


def _raw_state_key(rel: str) -> Optional[str]:
    if rel.startswith("raw/daily_notes/"):
        return "daily_notes_ingested"
    parent, _, _ = rel.rpartition("/")
    return _RAW_STATE_KEYS.get(parent)


def _stored_hash(entry) -> Optional[str]:
    return entry.get("hash") if isinstance(entry, dict) else None


def _hash_refresh(vault: Path, legacy: list, state: dict, out: dict, rewritten: dict) -> tuple:
    refresh, mismatch, checks = [], [], []
    ingested = state.get("meetings_ingested") or {}
    by_id = {m.id: m for m in legacy}
    for key in sorted(ingested):
        meeting = by_id[key]
        before = legacy_meeting_hash(vault / meeting.rel_dir)
        after = _short(out[meeting.target.summary + ".md"])
        checks.append(("meetings_ingested", key, _stored_hash(ingested[key]), before, after))
    for rel in sorted(rewritten):
        state_key = _raw_state_key(rel)
        entry = rel.rpartition("/")[2]
        entries = (state.get(state_key) or {}) if state_key else {}
        if entry in entries:
            old, new = rewritten[rel]
            checks.append((state_key, entry, _stored_hash(entries[entry]), _short(old), _short(new)))
    for state_key, entry, stored, before, after in checks:
        if stored == before:
            refresh.append({"state_key": state_key, "entry": entry, "before": before, "after": after})
        else:
            mismatch.append({"state_key": state_key, "entry": entry, "stored": stored, "before": before})
    matched = sum(1 for c in checks if c[0] == "meetings_ingested" and c[2] == c[3])
    return refresh, mismatch, {"matched": matched, "total": len(ingested)}


def _git_dirty(vault: Path) -> set:
    base = ["git", "--no-optional-locks", "-C", str(vault)]
    try:
        top = subprocess.run(base + ["rev-parse", "--show-toplevel"], capture_output=True, text=True)
        if top.returncode != 0:
            if "not a git repository" in top.stderr.lower():
                return set()
            raise Refusal(f"git rev-parse failed in {vault}: {top.stderr.strip()}")
        status = subprocess.run(
            base + ["status", "--porcelain", "-z", "--untracked-files=all"], capture_output=True
        )
    except OSError as exc:
        raise Refusal(f"can't run git to check for uncommitted changes: {exc}") from None
    if status.returncode != 0:
        raise Refusal(f"git status failed in {vault}: {status.stderr.decode('utf-8', 'replace').strip()}")
    root, resolved = Path(top.stdout.strip()).resolve(), vault.resolve()
    entries = status.stdout.decode("utf-8", "surrogateescape").split("\0")
    dirty, i = set(), 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        if entry[0] in "RC" or entry[1] in "RC":
            i += 1
        try:
            dirty.add((root / entry[3:]).relative_to(resolved).as_posix())
        except ValueError:
            pass
    return dirty


# ── Plan ─────────────────────────────────────────────────────────────


def _ignored_entry(rel: str, line: Optional[int], text: str, reason: str) -> dict:
    return {"file": rel, "line": line, "text": text, "reason": reason}


def _ignored_key(entry: dict) -> tuple:
    return (entry["file"], -1 if entry["line"] is None else entry["line"], entry["text"], entry["reason"])


def build_plan(vault: Path, state_dir: Path) -> tuple:
    vault, state_dir = Path(vault), Path(state_dir)
    legacy = _snapshot(vault)
    id_map = {m.id: m.target for m in legacy}
    ids = set(id_map)
    state, state_bytes = _read_json(state_dir / "state.json", "state.json")
    action_state, action_bytes = _read_json(vault / ACTION_STATE_REL, ACTION_STATE_REL)
    _check_stale_state(state, action_state, ids)
    action_items = action_state.get("items") or {}

    out, rewrites, ignored, sources, moves = {}, {}, [], {}, []
    if state_bytes is not None:
        sources[STATE_SHA_KEY] = _sha(state_bytes)
    if action_bytes is not None:
        sources[ACTION_STATE_REL] = _sha(action_bytes)

    for meeting in legacy:
        for rel in meeting.hashed:
            sources[rel] = _sha((vault / rel).read_bytes())
        summary_rel = meeting.target.summary + ".md"
        body = ""
        if meeting.body is not None:
            _check_shortest_links(meeting.summary_source, meeting.body, meeting.body_line)
            body, records = rewrite_links(meeting.body, id_map)
            if records:
                rewrites[summary_rel] = records
            refs = _ignored_refs(meeting.body, ids, False, meeting.summary_source, meeting.body_line)
            ignored += [_ignored_entry(summary_rel, *ref) for ref in refs]
            moves += _action_item_moves(meeting.id, meeting.body, body, action_items)
        front = meetings.render_frontmatter(meeting.fields)
        if find_old_references(front, ids):
            raise Refusal(
                f"{meeting.summary_source or meeting.rel_dir}: frontmatter names an old meeting path, "
                "and frontmatter is re-rendered, not rewritten"
            )
        out[summary_rel] = (front + body).encode("utf-8")
        if meeting.transcript_source:
            data = (vault / meeting.transcript_source).read_bytes()
            out[meeting.target.transcript + ".md"] = data
            refs = _ignored_refs(data.decode("utf-8", "replace"), ids, True)
            ignored += [_ignored_entry(meeting.transcript_source, *ref) for ref in refs]

    rewritten = {}
    for rel in _scope_files(vault, {m.rel_dir for m in legacy}):
        path = vault / rel
        if path.is_symlink():
            ignored.append(_ignored_entry(rel, None, "", "symlink"))
            continue
        data = path.read_bytes()
        sources[rel] = _sha(data)
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            ignored.append(_ignored_entry(rel, None, "", "undecodable"))
            continue
        _check_shortest_links(rel, text)
        ignored += [_ignored_entry(rel, *ref) for ref in _ignored_refs(text, ids, False, rel)]
        new_text, records = rewrite_links(text, id_map)
        if records:
            rewrites[rel] = records
            out[rel] = new_text.encode("utf-8")
            rewritten[rel] = (data, out[rel])

    refresh, mismatch, frozen_check = _hash_refresh(vault, legacy, state, out, rewritten)
    legacy_prefixes = tuple(m.rel_dir + "/" for m in legacy)
    dirty = sorted(p for p in _git_dirty(vault) if p in rewritten or p.startswith(legacy_prefixes))
    links = [
        dict(file=rel, line=r["line"], old=r["old"], new=r["new"])
        for rel, records in rewrites.items()
        for r in records
        if r.get("anchor_dropped")
    ]
    ignored.sort(key=_ignored_key)
    moves.sort(key=lambda m: (m["old_key"], m["new_key"]))
    plan = {
        "meetings": [
            {
                "id": m.id,
                "new_summary": m.target.summary + ".md",
                "new_transcript": m.target.transcript + ".md" if m.target.transcript else None,
                "summary_source": m.summary_source,
                "transcript_source": m.transcript_source,
                "stub": m.body is None,
                "deleted": sorted(m.deleted),
            }
            for m in legacy
        ],
        "rewrites": rewrites,
        "ignored": ignored,
        "anchors_dropped": {"count": len(links), "entries": sorted(links, key=lambda e: (e["file"], e["line"], e["old"]))},
        "action_item_moves": moves,
        "hash_refresh": sorted(refresh, key=lambda h: (h["state_key"], h["entry"])),
        "hash_unchanged_mismatch": sorted(mismatch, key=lambda h: (h["state_key"], h["entry"])),
        "frozen_hash_check": frozen_check,
        "dirty_files": dirty,
        "source_sha256": sources,
        "counts": {
            "meetings": len(legacy),
            "summaries_kept": sum(1 for m in legacy if m.summary_source),
            "summaries_dropped": sum(len(m.target.dropped_summaries) for m in legacy),
            "transcripts_kept": sum(1 for m in legacy if m.transcript_source),
            "transcripts_dropped": sum(len(m.target.dropped_transcripts) for m in legacy),
            "stubs": sum(1 for m in legacy if m.body is None),
            "files_rewritten": len(rewrites),
            "links_rewritten": sum(1 for records in rewrites.values() for r in records if "old" in r),
            "ignored": len(ignored),
            "action_item_moves": len(moves),
            "hashes_refreshed": len(refresh),
        },
    }
    return plan, out


def plan_json(plan: dict) -> str:
    return json.dumps(plan, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


_REFUSE_COMM = ("claude", "codex", "obsidian")
_REFUSE_COMM_PREFIX = ("obsidian helper", "claude helper")
_REFUSE_ARGS = ("flush.py", "compile.py", "compile-meetings.py", "meeting_action_items.py", "meetings.py write")


def _ps_table(output: str) -> dict:
    table = {}
    for line in output.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[0].isdigit():
            table[int(parts[0])] = parts[1]
    return table


def _run_ps(run, column: str) -> str:
    result = run(["ps", "-axww", "-o", f"pid=,{column}="], capture_output=True, text=True)
    if result.returncode != 0 or not result.stdout.strip():
        detail = (result.stderr or "").strip() or f"exit {result.returncode}"
        raise OSError(f"ps {column}: {detail}")
    return result.stdout


def default_process_check(ps_output: Optional[tuple] = None, run=subprocess.run) -> list:
    if ps_output is None:
        try:
            ps_output = (_run_ps(run, "comm"), _run_ps(run, "args"))
        except OSError as error:
            return [f"could not list processes: {error}"]
    comms, args = _ps_table(ps_output[0]), _ps_table(ps_output[1])
    own = os.getpid()
    reasons = []
    for pid in sorted(comms):
        if pid == own:
            continue
        name = os.path.basename(comms[pid])
        lowered = name.lower()
        argline = args.get(pid, "")
        words = argline.split()
        first = os.path.basename(words[0]).lower() if words else ""
        if (
            lowered in _REFUSE_COMM
            or lowered.startswith(_REFUSE_COMM_PREFIX)
            or first in ("claude", "codex")
            or any(marker in argline for marker in _REFUSE_ARGS)
        ):
            reasons.append(f"{name} (pid {pid})")
    return reasons


def _valid_dir(label: str, value: str) -> Path:
    if not value:
        raise Refusal(f"{label} is empty")
    path = Path(value)
    if not path.is_absolute():
        raise Refusal(f"{label} must be an absolute path: {value}")
    if not path.is_dir():
        raise Refusal(f"{label} is not an existing directory: {value}")
    return path


def _overlaps(a: Path, b: Path) -> bool:
    return a.is_relative_to(b) or b.is_relative_to(a)


def _real_vault() -> Path:
    home = Path.home()
    config = home / ".local" / "share" / "lyt-assistant" / "vault-config.json"
    try:
        configured = os.path.expanduser(json.loads(config.read_text()).get("vault_dir") or "")
    except (OSError, ValueError, AttributeError):
        configured = None
    return Path(configured if configured else home / "Documents" / "Work").resolve()


def _check_env(environ: dict, vault: Path, state_dir: Path) -> None:
    for name, flag in (("MEMORY_VAULT_DIR", vault), ("LYT_STATE_DIR", state_dir)):
        value = environ.get(name)
        if value and Path(value).resolve() != flag.resolve():
            raise Refusal(f"{name}={value} does not match the flag ({flag})")


def _print_report(plan: dict) -> None:
    print("counts " + json.dumps(plan["counts"], sort_keys=True))
    sections = (
        ("rewrites", [dict(file=f, **r) for f, rs in plan["rewrites"].items() for r in rs]),
        ("ignored references", plan["ignored"]),
        ("anchors dropped", plan["anchors_dropped"]["entries"]),
        ("action-item moves", plan["action_item_moves"]),
        ("hash refreshes", plan["hash_refresh"]),
        ("hash mismatches", plan["hash_unchanged_mismatch"]),
        ("frozen_hash_check", [plan["frozen_hash_check"]]),
        ("dirty_files", plan["dirty_files"]),
    )
    for title, entries in sections:
        print(f"{title} ({len(entries)})")
        for entry in entries:
            print("  " + json.dumps(entry, sort_keys=True, ensure_ascii=False))


def run_cli(argv: list, *, environ: dict, process_check) -> int:
    parser = argparse.ArgumentParser(prog="migrate-meetings-layout")
    parser.add_argument("--vault", required=True)
    parser.add_argument("--state-dir", required=True)
    parser.add_argument("--log-dir")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--rehearsal", action="store_true")
    parser.add_argument("--check-preconditions", action="store_true")
    try:
        opts = parser.parse_args(argv)
    except SystemExit as exit_:
        return exit_.code if isinstance(exit_.code, int) else 1

    try:
        vault = _valid_dir("--vault", opts.vault)
        state_dir = _valid_dir("--state-dir", opts.state_dir)
        if _overlaps(vault.resolve(), state_dir.resolve()):
            raise Refusal("--vault and --state-dir must not overlap")
        _check_env(environ, vault, state_dir)
        log_dir = Path(opts.log_dir) if opts.log_dir else Path.home() / ".local" / "share" / "lyt-assistant-migration"
        if not log_dir.is_absolute():
            raise Refusal(f"--log-dir must be an absolute path: {log_dir}")
        for label, root in (("vault", vault), ("state dir", state_dir)):
            if log_dir.resolve().is_relative_to(root.resolve()):
                raise Refusal(f"--log-dir must not be inside the {label}: {log_dir}")
        if opts.rehearsal:
            real_state = (Path.home() / ".local" / "share" / "lyt-assistant").resolve()
            if vault.resolve() == _real_vault():
                raise Refusal("--rehearsal refuses the real vault")
            if state_dir.resolve() == real_state:
                raise Refusal("--rehearsal refuses the real state dir")

        if opts.check_preconditions:
            reasons = process_check()
            for reason in reasons:
                print(reason)
            return 1 if reasons else 0
        if opts.apply:
            raise Refusal("--apply is not implemented")

        plan, _ = build_plan(vault, state_dir)
    except Refusal as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return 1

    _print_report(plan)
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / "plan.json").write_text(plan_json(plan), encoding="utf-8")
        stamp = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        with open(log_dir / "migration.log", "a", encoding="utf-8") as log:
            log.write(f"{stamp} dry-run counts={json.dumps(plan['counts'], sort_keys=True)}\n")
    except OSError as error:
        print(f"refused: could not write the log dir: {error}", file=sys.stderr)
        return 1
    return 0
