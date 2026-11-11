"""Meeting layout and frontmatter helpers. Stdlib only; never import config.py."""

import argparse
import datetime
import fcntl
import hashlib
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

ID_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})-([a-z0-9][a-z0-9-]*)\Z")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*\Z")

TRANSCRIPT_SUFFIX = ".transcript.md"
_PLAIN_RE = re.compile(r"^[A-Za-z][A-Za-z0-9./@+-]*\Z")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\Z")
_YAML_WORDS = {"y", "n", "yes", "no", "true", "false", "on", "off", "null", "none"}
_KEY_LINE_RE = re.compile(r"^([A-Za-z0-9_-]+):(?: (.*))?$")
_NESTED_MAP_RE = re.compile(r"^\s+([A-Za-z0-9_-]+): (.*)$")
_NESTED_ITEM_RE = re.compile(r"^\s*- (.*)$")
_FRONTMATTER_RE = re.compile(r"\A---\n(?:(.*?)\n)??---[ \t]*(?:\n|\Z)", re.DOTALL)
_LEGACY_DIR_RE = re.compile(r"^\d{4}-\d{2}-\d{2}-[a-z0-9-]+\Z")
_PLAIN_BAD_START = ">|&*!{['\"%@`"
_PLAIN_BAD_PREFIXES = ("- ", "? ")


class LegacyLayoutError(RuntimeError):
    pass


@dataclass(frozen=True)
class Meeting:
    id: str
    date: str
    slug: str
    summary: Path
    transcript: Optional[Path]


def summary_path_for(meetings_dir: Path, date: str, slug: str) -> Path:
    year, month, day = date.split("-")
    return meetings_dir / year / month / day / f"{slug}.md"


def transcript_path_for(summary: Path) -> Path:
    return summary.with_name(f"{summary.stem}{TRANSCRIPT_SUFFIX}")


def meeting_from_path(meetings_dir: Path, summary: Path) -> Optional[Meeting]:
    try:
        parts = summary.relative_to(meetings_dir).parts
    except ValueError:
        return None
    if len(parts) != 4:
        return None
    year, month, day, name = parts
    if not (
        re.fullmatch(r"\d{4}", year)
        and re.fullmatch(r"\d{2}", month)
        and re.fullmatch(r"\d{2}", day)
    ):
        return None
    if not name.endswith(".md") or name.endswith(TRANSCRIPT_SUFFIX):
        return None
    slug = name[: -len(".md")]
    if not SLUG_RE.match(slug):
        return None
    date = f"{year}-{month}-{day}"
    transcript = transcript_path_for(summary)
    return Meeting(
        id=f"{date}-{slug}",
        date=date,
        slug=slug,
        summary=summary,
        transcript=transcript if transcript.exists() else None,
    )


def find_legacy_dirs(meetings_dir: Path) -> list[Path]:
    if not meetings_dir.is_dir():
        return []
    return sorted(p for p in meetings_dir.iterdir() if p.is_dir() and _LEGACY_DIR_RE.match(p.name))


def _raise_if_legacy(meetings_dir: Path) -> None:
    legacy = find_legacy_dirs(meetings_dir)
    if legacy:
        raise LegacyLayoutError(
            f"Legacy meeting folder found: {legacy[0]}. "
            "Run the meetings migration (scripts/migrate-meetings-layout.py)."
        )


def list_meetings(meetings_dir: Path, since: Optional[str] = None) -> list[Meeting]:
    _raise_if_legacy(meetings_dir)
    if not meetings_dir.is_dir():
        return []
    found = []
    for path in meetings_dir.glob("[0-9][0-9][0-9][0-9]/[0-9][0-9]/[0-9][0-9]/*.md"):
        if path.name.endswith(TRANSCRIPT_SUFFIX):
            continue
        meeting = meeting_from_path(meetings_dir, path)
        if meeting and (since is None or meeting.date >= since):
            found.append(meeting)
    return sorted(found, key=lambda x: x.id)


def split_frontmatter(text: str) -> tuple[Optional[str], str]:
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return None, text
    return match.group(1) or "", text[match.end():]


def _is_valid_json(value: str) -> bool:
    try:
        json.loads(value)
    except ValueError:
        return False
    return True


def render_value(value) -> str:
    if isinstance(value, str):
        if _DATE_RE.match(value):
            return value
        if (
            _PLAIN_RE.match(value)
            and value.lower() not in _YAML_WORDS
            and not _is_valid_json(value)
        ):
            return value
    return json.dumps(value, ensure_ascii=False)


def render_frontmatter(fields: dict) -> str:
    lines = [f"{key}: {render_value(value)}" for key, value in fields.items()]
    return "---\n" + "".join(line + "\n" for line in lines) + "---\n"


def _parse_scalar(raw: str):
    text = raw.strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        inner = text[1:-1]
        return inner.replace("''", "'") if text[0] == "'" else inner
    return text


def parse_frontmatter(text: str) -> dict:
    block, _ = split_frontmatter(text)
    if block is None:
        return {}
    entries: list[tuple[str, str, list[str]]] = []
    for line in block.split("\n"):
        key_match = _KEY_LINE_RE.match(line)
        if key_match:
            entries.append((key_match.group(1), key_match.group(2) or "", []))
        elif entries:
            entries[-1][2].append(line)
    result = {}
    for key, raw, extras in entries:
        result[key] = _resolve_entry(raw, extras)
    return result


def _resolve_entry(raw: str, extras: list[str]):
    extras = [line for line in extras if line.strip()]
    if not extras:
        return _parse_scalar(raw) if raw else ""
    if not raw:
        items = [_NESTED_ITEM_RE.match(line) for line in extras]
        if all(items):
            return [_parse_scalar(item.group(1)) for item in items]
        pairs = [_NESTED_MAP_RE.match(line) for line in extras]
        if all(pairs):
            return {pair.group(1): _parse_scalar(pair.group(2)) for pair in pairs}
    return "\n".join([raw, *extras]) if raw else "\n".join(extras)


def _is_simple_scalar(value: str) -> bool:
    if _is_valid_json(value):
        return True
    return (
        bool(value)
        and value[0] not in _PLAIN_BAD_START
        and not value.startswith(_PLAIN_BAD_PREFIXES)
        and ": " not in value
        and " #" not in value
        and not value.endswith(":")
    )


def is_simple_frontmatter(block: str) -> bool:
    if not block.strip():
        return True
    lines = block.split("\n")
    i = 0
    while i < len(lines):
        key_match = _KEY_LINE_RE.match(lines[i])
        if not key_match:
            return False
        i += 1
        nested = []
        while i < len(lines) and not _KEY_LINE_RE.match(lines[i]):
            nested.append(lines[i])
            i += 1
        value = key_match.group(2)
        if value is not None and value != "":
            if nested or not _is_simple_scalar(value):
                return False
        elif nested:
            indent = len(nested[0]) - len(nested[0].lstrip(" "))
            if indent == 0:
                return False
            pad = " " * indent
            items = [re.match(rf"^{pad}- (\S.*)$", line) for line in nested]
            pairs = [re.match(rf"^{pad}[A-Za-z0-9_-]+: (\S.*)$", line) for line in nested]
            if all(items):
                values = [m.group(1) for m in items]
            elif all(pairs):
                values = [m.group(1) for m in pairs]
            else:
                return False
            if not all(_is_simple_scalar(v) for v in values):
                return False
    return True


def is_stub(summary: Path) -> bool:
    _, body = split_frontmatter(summary.read_text(encoding="utf-8"))
    return not body.strip()


def summary_hash(summary: Path) -> str:
    return hashlib.sha256(summary.read_bytes()).hexdigest()[:16]


class MeetingExistsError(FileExistsError):
    pass


class CollisionExhaustedError(MeetingExistsError):
    pass


LOCK_NAME = ".write.lock"


def _uuid_key(value) -> str:
    return str(value or "").strip().lower()


def _summary_uuid(summary: Path) -> str:
    try:
        return _uuid_key(parse_frontmatter(summary.read_text(encoding="utf-8")).get("meeting_uuid"))
    except OSError:
        return ""


def _write_temp(directory: Path, text: str) -> Path:
    fd, name = tempfile.mkstemp(dir=str(directory), prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        Path(name).unlink()
        raise
    return Path(name)


def _occupied(summary: Path) -> bool:
    return summary.exists() or transcript_path_for(summary).exists()


def _choose_summary_path(meetings_dir: Path, date: str, slug: str, fields: dict) -> Path:
    uuid = _uuid_key(fields.get("meeting_uuid"))
    base = summary_path_for(meetings_dir, date, slug)
    suffixed = None
    suffixed_slug = f"{slug}-{uuid.replace('-', '')[:8]}" if uuid else ""
    if uuid and SLUG_RE.match(suffixed_slug):
        suffixed = summary_path_for(meetings_dir, date, suffixed_slug)
    for candidate in (base, suffixed):
        if candidate is not None and candidate.exists() and uuid and _summary_uuid(candidate) == uuid:
            raise MeetingExistsError(f"meeting {uuid} already ingested at {candidate}")
    if not _occupied(base):
        return base
    if suffixed is None:
        raise CollisionExhaustedError(f"{base} or its transcript exists and meeting_uuid gives no usable suffix")
    if _occupied(suffixed):
        raise CollisionExhaustedError(f"{base} and {suffixed} are both taken by other meetings (summary or transcript)")
    return suffixed


def write_meeting(
    meetings_dir: Path,
    date: str,
    slug: str,
    fields: dict,
    summary_body: Optional[str],
    transcript: Optional[str],
) -> Path:
    if not _DATE_RE.match(date):
        raise ValueError(f"invalid date: {date!r}")
    datetime.date.fromisoformat(date)
    if not SLUG_RE.match(slug):
        raise ValueError(f"invalid slug: {slug!r}")
    meetings_dir = Path(meetings_dir)
    meetings_dir.mkdir(parents=True, exist_ok=True)
    with open(meetings_dir / LOCK_NAME, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _raise_if_legacy(meetings_dir)
        summary = _choose_summary_path(meetings_dir, date, slug, fields)
        summary.parent.mkdir(parents=True, exist_ok=True)
        temps = []
        placed = None
        try:
            summary_tmp = _write_temp(summary.parent, render_frontmatter(fields) + (summary_body or ""))
            temps.append(summary_tmp)
            if transcript is not None:
                transcript_tmp = _write_temp(summary.parent, transcript)
                temps.append(transcript_tmp)
                target = transcript_path_for(summary)
                os.replace(transcript_tmp, target)
                placed = target
            os.replace(summary_tmp, summary)
        except BaseException:
            if placed is not None:
                placed.unlink(missing_ok=True)
            raise
        finally:
            for tmp in temps:
                tmp.unlink(missing_ok=True)
    return summary


def find_meeting_by_uuid(meetings_dir: Path, uuid: str) -> Optional[Path]:
    wanted = _uuid_key(uuid)
    if not wanted:
        return None
    for meeting in list_meetings(Path(meetings_dir)):
        if _summary_uuid(meeting.summary) == wanted:
            return meeting.summary
    return None


def _read_optional(path: Optional[str]) -> Optional[str]:
    if path is None:
        return None
    with open(path, encoding="utf-8", newline="") as handle:
        return handle.read()


def _cmd_write(args) -> int:
    from migration_lock import exit_if_locked

    env_state = os.environ.get("LYT_STATE_DIR", "").strip()
    state_dir = Path(env_state or "~/.local/share/lyt-assistant").expanduser().resolve()
    exit_if_locked(state_dir, "meetings.py")
    try:
        with open(args.meta_file, encoding="utf-8") as handle:
            fields = json.load(handle)
        if not isinstance(fields, dict) or not str(fields.get("meeting_uuid") or "").strip():
            raise ValueError("meta file must be a JSON object with meeting_uuid")
        path = write_meeting(
            Path(args.vault) / "meetings",
            args.date,
            args.slug,
            fields,
            _read_optional(args.summary_file),
            _read_optional(args.transcript_file),
        )
    except CollisionExhaustedError as exc:
        print(f"meetings.py: {exc}", file=sys.stderr)
        return 4
    except MeetingExistsError as exc:
        print(f"meetings.py: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"meetings.py: {exc}", file=sys.stderr)
        return 1
    print(path)
    return 0


def _cmd_find_uuid(args) -> int:
    try:
        found = find_meeting_by_uuid(Path(args.vault) / "meetings", args.uuid)
    except Exception as exc:
        print(f"meetings.py: {exc}", file=sys.stderr)
        return 1
    if found is not None:
        print(found)
    return 0


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(prog="meetings.py")
    sub = parser.add_subparsers(dest="command", required=True)
    write = sub.add_parser("write")
    write.add_argument("--vault", required=True)
    write.add_argument("--date", required=True)
    write.add_argument("--slug", required=True)
    write.add_argument("--meta-file", required=True)
    write.add_argument("--summary-file")
    write.add_argument("--transcript-file")
    write.set_defaults(func=_cmd_write)
    find = sub.add_parser("find-uuid")
    find.add_argument("--vault", required=True)
    find.add_argument("uuid")
    find.set_defaults(func=_cmd_find_uuid)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
