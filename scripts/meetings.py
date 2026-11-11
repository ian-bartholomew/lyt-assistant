"""Meeting layout and frontmatter helpers. Stdlib only; never import config.py."""

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

ID_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})-([a-z0-9][a-z0-9-]*)$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")

TRANSCRIPT_SUFFIX = ".transcript.md"
_PLAIN_RE = re.compile(r"^[A-Za-z][A-Za-z0-9./@+-]*$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_YAML_WORDS = {"y", "n", "yes", "no", "true", "false", "on", "off", "null", "none"}
_KEY_LINE_RE = re.compile(r"^([A-Za-z0-9_-]+):(?: (.*))?$")
_NESTED_MAP_RE = re.compile(r"^\s+([A-Za-z0-9_-]+): (.*)$")
_NESTED_ITEM_RE = re.compile(r"^\s*- (.*)$")
_FRONTMATTER_RE = re.compile(r"\A---\n(?:(.*?)\n)??---[ \t]*(?:\n|\Z)", re.DOTALL)
_LEGACY_DIR_RE = re.compile(r"^\d{4}-\d{2}-\d{2}-[a-z0-9-]+$")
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


def list_meetings(meetings_dir: Path, since: Optional[str] = None) -> list[Meeting]:
    legacy = find_legacy_dirs(meetings_dir)
    if legacy:
        raise LegacyLayoutError(
            f"Legacy meeting folder found: {legacy[0]}. "
            "Run the meetings migration (scripts/migrate-meetings-layout.py)."
        )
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
