# Meetings Date Hierarchy Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move the vault's meetings from `meetings/YYYY-MM-DD-<slug>/` folders to `meetings/YYYY/MM/DD/<slug>.md` + `<slug>.transcript.md`, switch every reader and writer to the new layout, and ship a one-shot migration script.

**Architecture:** A new stdlib-only module, `scripts/meetings.py`, owns the layout: paths, meeting IDs, frontmatter, listing, writing and UUID lookup, plus a small CLI. Everything else (`utils.py`, `compile-meetings.py`, `meeting_action_items.py`, the meeting-ingest skill, the migration) goes through it. A second stdlib module, `scripts/migration_lock.py`, owns the lock every writer honors. The migration logic lives in `scripts/meetings_migration.py` so it can be unit-tested; `scripts/migrate-meetings-layout.py` is a thin CLI over it.

**Tech Stack:** Python 3.12+ stdlib only for the new modules (no YAML dependency), `unittest`, `uv`, macOS `cp -c` (APFS clones), Markdown skill files.

**Spec:** `docs/superpowers/specs/2026-11-09-meetings-date-hierarchy-design.md`. Read it before starting any task; this plan argues from it and doesn't repeat its reasoning.

## Global Constraints

- Meeting ID is always `YYYY-MM-DD-<slug>`, derived from the path. Slugs match `^[a-z0-9][a-z0-9-]*$`.
- New layout: `meetings/{YYYY}/{MM}/{DD}/{slug}.md` (summary + all metadata in frontmatter) and `meetings/{YYYY}/{MM}/{DD}/{slug}.transcript.md`.
- Collision suffix: `-{meeting_uuid.replace("-", "").lower()[:8]}` appended to the slug.
- Legacy folder pattern: a directory directly under `meetings/` matching `^\d{4}-\d{2}-\d{2}-[a-z0-9-]+$`. Every reader raises or stops on it.
- Lock file: `<state dir>/migration.lock`, content is the PID as ASCII digits.
- `scripts/meetings.py`, `scripts/migration_lock.py` and `scripts/meetings_migration.py` import only the stdlib (and each other). They never import `config.py`, because `config.py` resolves the vault at import time and the migration takes explicit paths.
- Compile hashes: `sha256(bytes).hexdigest()[:16]`, same as `utils.file_hash`.
- Don't use em dashes in any file, commit message or PR text. Conventional Commits, scope matching the repo (`feat(meetings): ...`).
- Commit trailer: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Run the full test suite with: `uv run python -m unittest discover -s tests -v` and `python3 skills/meeting-action-items/test_meeting_action_items.py`.

## Decisions made while planning (not in the spec)

1. **Layout module is `scripts/meetings.py`, not `utils.py`.** `meeting_action_items.py` runs as plain `python3` with an explicit `--vault` and can't import `utils.py` (which imports `config.py`). `utils.py` keeps thin wrappers bound to `MEETINGS_DIR`.
2. **No YAML library.** Frontmatter values are written as plain scalars when that round-trips, otherwise as JSON (JSON is valid YAML flow syntax). The reader also accepts block lists (`key:` then `- item`), which is what Obsidian writes if Ian edits a property.
3. **`meeting_uuid` is optional in `write_meeting()`.** 38 lmstudio meetings have no UUID. It's only required when a collision needs the suffix; `meetings.py write` (the ingest path) still requires it, per the spec.
4. **`--rehearsal` flag on the migration.** The rehearsal runs from a Claude session with Obsidian open, so the process preconditions would always refuse. `--rehearsal` skips only the `pgrep` checks, and refuses outright if `--vault` or `--state-dir` resolves to the real vault or state dir.
5. **Version 3.0.0.** The layout change breaks old vaults, so it's a major bump. The release also carries the unreleased #40.

## Review Focus

1. Ian edits a meeting property in Obsidian, which rewrites the frontmatter in block style (`attendees:` then `- Name`). `parse_frontmatter` must still return `meeting_uuid` and the list. Test in Task 1.
2. A stray file in a day folder (`.DS_Store`, `Untitled.md`, `Notes 2.md`) must not become a meeting or crash listing. Listing takes only `<slug>.md` with a valid slug. Test in Task 1.
3. Ctrl-C during `--apply` after the clone is a failure like any other: the lock stays, legacy folders stay (if not yet deleted), restore commands print. Test in Task 8.
4. `find-uuid` with a lowercase UUID when the stored one is uppercase (Zoom returns uppercase) still finds the meeting. Test in Task 2.
5. `meetings.py write` with a slug that isn't `[a-z0-9-]` (unicode topic, empty slug) exits 1 and writes nothing. Test in Task 2.

---

## PR 1: lyt-assistant (worktree `~/dev/lyt-assistant/.claude/worktrees/meetings-date-hierarchy`, branch `meetings-date-hierarchy`)

### Task 1: Layout core in `scripts/meetings.py`

**Files:**

- Create: `scripts/meetings.py`
- Test: `tests/test_meetings.py`

**Interfaces:**

- Produces (all in `scripts/meetings.py`):
  - `ID_RE: re.Pattern` = `^(\d{4})-(\d{2})-(\d{2})-([a-z0-9][a-z0-9-]*)$`
  - `SLUG_RE: re.Pattern` = `^[a-z0-9][a-z0-9-]*$`
  - `class LegacyLayoutError(RuntimeError)`, message names the first offending folder and says "run the meetings migration (scripts/migrate-meetings-layout.py)".
  - `@dataclass(frozen=True) class Meeting: id: str; date: str; slug: str; summary: Path; transcript: Path | None`
  - `summary_path_for(meetings_dir: Path, date: str, slug: str) -> Path`
  - `transcript_path_for(summary: Path) -> Path` (`<slug>.transcript.md` next to it)
  - `meeting_from_path(meetings_dir: Path, summary: Path) -> Meeting | None` (None if the path isn't `YYYY/MM/DD/<valid slug>.md`)
  - `find_legacy_dirs(meetings_dir: Path) -> list[Path]` (sorted)
  - `list_meetings(meetings_dir: Path, since: str | None = None) -> list[Meeting]` (sorted by id; raises `LegacyLayoutError` first; `since` is an inclusive `YYYY-MM-DD` lower bound)
  - `split_frontmatter(text: str) -> tuple[str | None, str]` (block without the `---` lines, and the body after the closing `---\n`)
  - `parse_frontmatter(text: str) -> dict`
  - `render_value(value) -> str`
  - `render_frontmatter(fields: dict) -> str` (returns `---\n...\n---\n`)
  - `is_stub(summary: Path) -> bool` (body is empty or whitespace)
  - `summary_hash(summary: Path) -> str`

- [ ] **Step 1: Write the failing tests** in `tests/test_meetings.py` (`unittest`, temp dirs, import via `importlib` from `scripts/` like `tests/test_transcript_hooks.py`):

```python
def test_summary_and_transcript_paths(self):
    s = m.summary_path_for(root, "2026-11-09", "platform-standup")
    self.assertEqual(s, root / "2026/11/09/platform-standup.md")
    self.assertEqual(m.transcript_path_for(s), root / "2026/11/09/platform-standup.transcript.md")

def test_list_meetings_derives_ids_and_skips_noise(self):
    # day folder holds: platform-standup.md, platform-standup.transcript.md,
    # solo.transcript.md (no summary), Untitled.md, ".DS_Store", "notes 2.md"
    ms = m.list_meetings(root)
    self.assertEqual([x.id for x in ms], ["2026-11-09-platform-standup"])
    self.assertEqual(ms[0].transcript, root / "2026/11/09/platform-standup.transcript.md")

def test_list_meetings_since_is_inclusive(self):
    # meetings on 2026-11-08 and 2026-11-09
    self.assertEqual([x.date for x in m.list_meetings(root, since="2026-11-09")], ["2026-11-09"])

def test_list_meetings_raises_on_legacy_folder(self):
    (root / "2026-11-09-platform-standup").mkdir()
    with self.assertRaises(m.LegacyLayoutError) as cm:
        m.list_meetings(root)
    self.assertIn("2026-11-09-platform-standup", str(cm.exception))
    self.assertIn("migrat", str(cm.exception))

def test_render_value_round_trips(self):
    for v in ["pitbull-planning", "2026-11-06", "https://docs.zoom.us/doc/x", "45m 2s",
              "123", "true", "null", "", 89019896228, None, ["Ian B", "Kareem S"],
              {"SPEAKER_00": "Ian"}]:
        text = m.render_frontmatter({"k": v}) + "body\n"
        self.assertEqual(m.parse_frontmatter(text)["k"], v)
    self.assertEqual(m.render_value("2026-11-06"), "2026-11-06")   # plain, unquoted
    self.assertEqual(m.render_value("123"), '"123"')               # would parse as int

def test_parse_frontmatter_accepts_obsidian_block_lists(self):
    text = "---\nmeeting_uuid: FB85-AE\nattendees:\n  - Ian B\n  - Kareem S\ndate: 2026-11-06\n---\nbody\n"
    fm = m.parse_frontmatter(text)
    self.assertEqual(fm["meeting_uuid"], "FB85-AE")
    self.assertEqual(fm["attendees"], ["Ian B", "Kareem S"])
    self.assertEqual(fm["date"], "2026-11-06")

def test_parse_frontmatter_no_block_returns_empty(self):
    self.assertEqual(m.parse_frontmatter("# just a body\n"), {})

def test_is_stub_and_summary_hash(self):
    stub.write_text(m.render_frontmatter({"date": "2026-11-09"}))
    self.assertTrue(m.is_stub(stub))
    full.write_bytes(b"---\na: b\n---\n# Summary\n")
    self.assertFalse(m.is_stub(full))
    self.assertEqual(m.summary_hash(full), hashlib.sha256(b"---\na: b\n---\n# Summary\n").hexdigest()[:16])
```

- [ ] **Step 2: Run and confirm failure**

Run: `uv run python -m unittest tests.test_meetings -v`
Expected: FAIL / ERROR, `scripts/meetings.py` doesn't exist.

- [ ] **Step 3: Implement the module.**
  - `render_value`: emit the string plain iff it matches `^[A-Za-z0-9][\w./:@+-]*$` **and** `json.loads` on it raises; everything else is `json.dumps(value, ensure_ascii=False)`.
  - `parse_frontmatter`: per top-level line `key: value`, try `json.loads(value)`, else the stripped string (strip one pair of matching quotes if present). `key:` with an empty value followed by `- item` lines becomes a list of items parsed the same way. Any other line shape attaches its raw text to the previous key as a string; never raise.
  - `list_meetings` walks only `YYYY/MM/DD` directories (four, two, two digits), takes `*.md` files not ending in `.transcript.md`, and keeps those where `meeting_from_path` returns a `Meeting`.

- [ ] **Step 4: Run and confirm pass**

Run: `uv run python -m unittest tests.test_meetings -v`
Expected: all PASS.

- [ ] **Step 5: Commit** `feat(meetings): add year/month/day layout module`

---

### Task 2: Writer, UUID lookup and CLI

**Files:**

- Modify: `scripts/meetings.py`
- Test: `tests/test_meetings.py`

**Interfaces:**

- Consumes: Task 1.
- Produces:
  - `class MeetingExistsError(FileExistsError)`
  - `write_meeting(meetings_dir: Path, date: str, slug: str, fields: dict, summary_body: str | None, transcript: str | None) -> Path`. Writes `render_frontmatter(fields) + (summary_body or "")` to the summary path, and `transcript` byte-for-byte (UTF-8) to the transcript path when not None. If the summary path exists, retries once with the collision suffix from `fields["meeting_uuid"]`; raises `MeetingExistsError` if that path also exists or there's no UUID. Raises `ValueError` for a bad `date` (`datetime.date.fromisoformat`) or a slug failing `SLUG_RE`. Writes nothing on any error. Creates parent dirs.
  - `find_meeting_by_uuid(meetings_dir: Path, uuid: str) -> Path | None` (case-insensitive, whitespace-stripped compare against `parse_frontmatter(summary)["meeting_uuid"]`; uses `list_meetings`, so it raises `LegacyLayoutError` on a legacy vault).
  - `main(argv: list[str] | None = None) -> int`, CLI:
    - `meetings.py write --vault <path>`: JSON object on stdin with `date`, `slug`, `metadata` (object, must contain `meeting_uuid`), `summary_body` (string or null), `transcript` (string or null). `fields` = `metadata`. Prints the summary path. Exit 0 ok, 2 on `MeetingExistsError`, 1 on anything else (message on stderr).
    - `meetings.py find-uuid --vault <path> <uuid>`: prints the path or nothing, exit 0; exit 1 on error (including `LegacyLayoutError`).
  - `meetings_dir` for the CLI is `<vault>/meetings`.

- [ ] **Step 1: Write the failing tests**

```python
def test_write_meeting_writes_summary_and_transcript(self):
    p = m.write_meeting(root, "2026-11-09", "standup", {"meeting_uuid": "AB-CD", "date": "2026-11-09"}, "# S\n", "T\n")
    self.assertEqual(p, root / "2026/11/09/standup.md")
    self.assertEqual(m.parse_frontmatter(p.read_text())["meeting_uuid"], "AB-CD")
    self.assertEqual(m.split_frontmatter(p.read_text())[1], "# S\n")
    self.assertEqual((root / "2026/11/09/standup.transcript.md").read_text(), "T\n")

def test_write_meeting_collision_uses_uuid_suffix(self):
    m.write_meeting(root, "2026-11-09", "standup", {"meeting_uuid": "FB8546AE-E13C"}, "a\n", None)
    p = m.write_meeting(root, "2026-11-09", "standup", {"meeting_uuid": "12345678-9ABC"}, "b\n", None)
    self.assertEqual(p.name, "standup-12345678.md")

def test_write_meeting_second_collision_raises_and_writes_nothing(self): ...
    # same uuid twice -> MeetingExistsError; directory listing unchanged

def test_write_meeting_stub_has_only_frontmatter(self):
    p = m.write_meeting(root, "2026-11-09", "solo", {"date": "2026-11-09"}, None, "T\n")
    self.assertTrue(m.is_stub(p))

def test_write_meeting_rejects_bad_slug_and_date(self):
    for slug in ["", "Café-sync", "-lead", "a/b"]:
        with self.assertRaises(ValueError): m.write_meeting(root, "2026-11-09", slug, {}, "x", None)
    with self.assertRaises(ValueError): m.write_meeting(root, "2026-13-40", "ok", {}, "x", None)
    self.assertEqual(list(root.rglob("*")), [])

def test_find_meeting_by_uuid_is_case_insensitive(self):
    p = m.write_meeting(root, "2026-11-09", "s", {"meeting_uuid": "FB8546AE-E13C"}, "x\n", None)
    self.assertEqual(m.find_meeting_by_uuid(root, " fb8546ae-e13c "), p)
    self.assertIsNone(m.find_meeting_by_uuid(root, "nope"))

def test_cli_write_and_find_uuid(self):
    # subprocess: python3 scripts/meetings.py write --vault <v>, stdin JSON -> exit 0, stdout path
    # same JSON again (same uuid) -> exit 2
    # metadata without meeting_uuid -> exit 1
    # find-uuid on written uuid -> stdout path, exit 0; unknown uuid -> "" and exit 0
    # find-uuid on a vault with a legacy folder -> exit 1
```

- [ ] **Step 2: Run and confirm failure** (`uv run python -m unittest tests.test_meetings -v`, new tests ERROR).
- [ ] **Step 3: Implement** `write_meeting`, `find_meeting_by_uuid`, `main`, and `if __name__ == "__main__": sys.exit(main())`.
- [ ] **Step 4: Run and confirm pass.**
- [ ] **Step 5: Commit** `feat(meetings): add meeting writer, uuid lookup and CLI`

---

### Task 3: Migration lock honored by every writer

**Files:**

- Create: `scripts/migration_lock.py`
- Modify: `scripts/utils.py:35-37` (`save_state`), `scripts/flush.py:193-205`, `scripts/compile.py:503`, `scripts/compile-meetings.py:318`, `scripts/lint.py:260`, `scripts/query.py:158`
- Test: `tests/test_migration_lock.py`

**Interfaces:**

- Produces (in `scripts/migration_lock.py`):
  - `LOCK_NAME = "migration.lock"`
  - `lock_path(state_dir: Path) -> Path`
  - `acquire(state_dir: Path) -> Path`: `os.open(..., O_CREAT | O_EXCL | O_WRONLY)`, writes `str(os.getpid())`. Raises `FileExistsError` if present.
  - `release(state_dir: Path) -> None` (missing is fine)
  - `lock_status(state_dir: Path) -> str`: `"none"`, `"live"` or `"stale"`. Stale = file exists and its PID is unparseable or `os.kill(pid, 0)` raises `ProcessLookupError`. `PermissionError` counts as live.
  - `exit_if_locked(state_dir: Path, script: str) -> None`: if status isn't `"none"`, print `"<script>: meetings migration lock present at <path> (<status>); not running."` to stderr and `sys.exit(3)`.
  - `class MigrationLockedError(RuntimeError)`
- `utils.save_state` raises `MigrationLockedError` when `lock_status(STATE_DIR) != "none"`, before writing.
- `compile.py`, `compile-meetings.py`, `lint.py`, `query.py`: first line of `main()` is `exit_if_locked(STATE_DIR, "<filename>")`.
- `flush.py main()`, right after reading `context_file` and `session_id`: if `lock_status(STATE_DIR) != "none"`, log at INFO (`live`) or ERROR (`stale`, message includes the lock path and the context file path), and `return` **without** unlinking the context file.

- [ ] **Step 1: Write the failing tests**

```python
def test_acquire_writes_pid_and_refuses_second(self):
    p = ml.acquire(d); self.assertEqual(p.read_text(), str(os.getpid()))
    with self.assertRaises(FileExistsError): ml.acquire(d)

def test_lock_status_live_stale_none(self):
    self.assertEqual(ml.lock_status(d), "none")
    ml.acquire(d); self.assertEqual(ml.lock_status(d), "live")
    ml.lock_path(d).write_text("999999999"); self.assertEqual(ml.lock_status(d), "stale")
    ml.lock_path(d).write_text("garbage"); self.assertEqual(ml.lock_status(d), "stale")

def test_entry_points_exit_3_while_locked(self):
    # subprocess each of compile.py --dry-run, compile-meetings.py --dry-run,
    # lint.py --structural-only, query.py "q" with LYT_STATE_DIR=<d>, MEMORY_VAULT_DIR=<empty vault>
    # and a lock present -> returncode 3, "migration lock" in stderr

def test_save_state_refuses_while_locked(self):
    # LYT_STATE_DIR=<d>, lock present; load utils; save_state({}) raises MigrationLockedError;
    # state.json not created

def test_flush_keeps_context_file_and_logs_stale_lock(self):
    # LYT_STATE_DIR=<d>, stale lock; run flush.py <ctx> sess1 -> returns 0,
    # ctx still exists, flush.log contains "ERROR" and the lock path
```

- [ ] **Step 2: Run and confirm failure** (`uv run python -m unittest tests.test_migration_lock -v`).
- [ ] **Step 3: Implement** the module and the seven entry-point edits.
- [ ] **Step 4: Run** `uv run python -m unittest discover -s tests -v`. Expected: all PASS, including `tests/test_transcript_hooks.py`.
- [ ] **Step 5: Commit** `feat(state): add migration lock honored by every state writer`

---

### Task 4: `utils.py` wrappers and `compile-meetings.py` on the new layout

**Files:**

- Modify: `scripts/utils.py:207-246` (replace the four legacy meeting helpers), `scripts/compile-meetings.py` (whole file's meeting handling)
- Test: `tests/test_compile_meetings.py`

**Interfaces:**

- Consumes: Task 1 (`list_meetings`, `Meeting`, `parse_frontmatter`, `is_stub`, `summary_hash`, `LegacyLayoutError`).
- Produces in `utils.py` (bound to `config.MEETINGS_DIR`): `list_meetings(since: str | None = None) -> list[Meeting]`, `read_meeting_metadata(meeting: Meeting) -> dict` (frontmatter dict), `meeting_hash(meeting: Meeting) -> str` (= `summary_hash`). `list_meeting_dirs` and `list_meeting_summaries` are deleted; grep the repo to confirm no other caller.
- `compile-meetings.py`:
  - Candidates are non-stub meetings. State key is `meeting.id`, hash is `meeting_hash(meeting)`.
  - Prompt: `compiled_from_lines` is the single line `- "meetings/YYYY/MM/DD/<slug>.md"` (path relative to the vault); `**Source directory:**` becomes `**Source file:** meetings/YYYY/MM/DD/<slug>.md`; the `_log.md` template's `Source:` line uses the same path. `meeting_name` falls back to the slug, `meeting_date` to `meeting.date`.
  - `--meeting <id>`: exact match on `meeting.id`; exit 1 with `"Error: no meeting with id '<id>'"` if absent, or `"Error: meeting '<id>' has no summary (stub)"` if a stub.
  - `LegacyLayoutError` from listing: print it to stderr and exit 2.
  - Dry-run output lines become `- <meeting.id>`.

- [ ] **Step 1: Write the failing tests** (subprocess runs of `compile-meetings.py --dry-run` with `MEMORY_VAULT_DIR` = temp vault, `LYT_STATE_DIR` = temp state, built with `meetings.write_meeting`):

```python
def test_dry_run_lists_uncompiled_non_stub_meetings(self):
    # a.md (body), b.md (stub), c.md (body, state hash matches)
    out = run("--dry-run")
    self.assertIn("2026-11-09-a", out); self.assertNotIn("2026-11-09-b", out); self.assertNotIn("2026-11-09-c", out)

def test_dry_run_detects_changed_summary(self):
    # c.md state hash is stale -> listed

def test_meeting_flag_errors(self):
    # --meeting 2026-11-09-missing -> exit 1 "no meeting with id"
    # --meeting 2026-11-09-b (stub) -> exit 1 "has no summary"

def test_legacy_folder_exits_2(self):
    # vault/meetings/2026-11-09-old/ exists -> exit 2, "migrat" in stderr

def test_prompt_uses_new_summary_path(self):
    # import compile-meetings via importlib with env set; call _build_meeting_prompt(...)
    # assert '  - "meetings/2026/11/09/a.md"' in prompt and "Source file: meetings/2026/11/09/a.md" in prompt
```

- [ ] **Step 2: Run and confirm failure** (`uv run python -m unittest tests.test_compile_meetings -v`).
- [ ] **Step 3: Implement.** Change `_build_meeting_prompt` and `compile_meeting` to take a `Meeting` instead of `meeting_dir`.
- [ ] **Step 4: Run** the full suite. Expected: all PASS.
- [ ] **Step 5: Commit** `feat(compile-meetings): read meetings from the year/month/day layout`

---

### Task 5: `meeting_action_items.py` on the new layout

**Files:**

- Modify: `skills/meeting-action-items/meeting_action_items.py:246-296` (`cmd_list`), `:397-400` (`cmd_apply` start)
- Move: `skills/meeting-action-items/test-fixtures/vault/meetings/2026-06-01-standup/summary-default.md` → `.../meetings/2026/06/01/standup.md`; `.../2026-06-02-sync/summary-default.md` → `.../meetings/2026/06/02/sync.md` (`git mv`, content unchanged)
- Test: `skills/meeting-action-items/test_meeting_action_items.py`

**Interfaces:**

- Consumes: Task 1, imported with `sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))` then `import meetings`.
- `cmd_list`: iterate `meetings.list_meetings(vault / "meetings", since=start)`, skip stubs, `name = m.id`, read action items from `m.summary`. Everything downstream (keys, `meeting_dir`, description text) is unchanged. On `LegacyLayoutError`: message to stderr, return 2.
- `cmd_apply`: before reading input or touching state, if `meetings.find_legacy_dirs(vault / "meetings")` is non-empty, message to stderr and return 2. `last_run` is therefore never advanced on a legacy vault.

- [ ] **Step 1: Write the failing tests** (add to the existing file; existing tests must keep passing against the moved fixture):

```python
def test_list_legacy_folder_exits_2():
    # copy fixture vault, mkdir meetings/2026-06-03-old -> list exits 2, "migrat" in stderr

def test_apply_legacy_folder_exits_2_and_keeps_last_run():
    # copy fixture vault, mkdir legacy folder, run apply --dry-run with empty payload
    # -> exit 2; state file byte-identical to before (last_run unchanged)

def test_list_keys_unchanged_after_layout_move():
    # key for "Write the quarterly report by Friday" equals key_for("2026-06-01-standup", normalize(raw))
    # (proves IDs derived from the new path match the old folder names)
```

- [ ] **Step 2: Run and confirm failure** (`python3 skills/meeting-action-items/test_meeting_action_items.py`).
- [ ] **Step 3: Implement** and `git mv` the fixtures.
- [ ] **Step 4: Run** `python3 skills/meeting-action-items/test_meeting_action_items.py`. Expected: `N tests passed`.
- [ ] **Step 5: Commit** `feat(meeting-action-items): scan the year/month/day layout`

---

### Task 6: Migration pre-scan and plan

**Files:**

- Create: `scripts/meetings_migration.py`, `tests/migration_fixture.py`
- Test: `tests/test_meetings_migration.py`

**Interfaces:**

- Consumes: Task 1/2 (`render_frontmatter`, `parse_frontmatter`, `split_frontmatter`, `summary_path_for`, `transcript_path_for`, `ID_RE`), and `normalize`, `key_for`, `extract_action_items` from `skills/meeting-action-items/meeting_action_items.py` (loaded via `importlib` from the repo root).
- Produces:
  - `class Refusal(Exception)`
  - `legacy_meeting_hash(legacy_dir: Path) -> str` and `legacy_read_metadata(legacy_dir: Path) -> dict`: frozen copies of the 2.18.2 `utils.meeting_hash` / `read_meeting_metadata` (see `git show 853eadf:scripts/utils.py`, lines 225-246).
  - `@dataclass(frozen=True) class Target: summary: str; transcript: str | None; dropped_summaries: frozenset[str]; dropped_transcripts: frozenset[str]; summary_anchors: frozenset[str]; transcript_anchors: frozenset[str]`. `summary` and `transcript` are vault-relative paths without `.md` (`meetings/2026/04/06/kickoff`, `meetings/2026/04/06/kickoff.transcript`). `dropped_*` are legacy file stems (`summary-project_kickoff`, `transcript-medium`). Anchors are lowercased heading texts plus `^block` ids of the kept file.
  - `rewrite_links(text: str, id_map: dict[str, Target]) -> tuple[str, list[dict]]`. Each returned dict: `{"old", "new", "line", "anchor_dropped": bool}`. The same rendering function (`render_frontmatter`) that `write_meeting` uses builds every migrated summary, so migrated and newly ingested files have the same shape.
  - `find_old_references(text: str, ids: set[str]) -> list[str]` (same patterns, used by verification).
  - `build_plan(vault: Path, state_dir: Path) -> tuple[dict, dict[str, bytes]]`: the JSON-able plan and the final bytes of every file to write, keyed by vault-relative path.
  - `plan_json(plan: dict) -> str`: `json.dumps(plan, sort_keys=True, indent=2, ensure_ascii=False) + "\n"`.
- `tests/migration_fixture.py` produces `build_vault(root: Path) -> tuple[Path, Path]` (vault, state dir), a synthetic vault covering every case below. No real meeting content.

**Plan contents** (keys of the dict, all lists sorted):

- `meetings`: per legacy ID: `id`, `new_summary`, `new_transcript` (or null), `summary_source`, `transcript_source`, `stub`, `deleted` (every legacy file not carried over).
- `rewrites`: `{relpath: [rewrite dicts]}`; `ignored`: `[{file, line, text, reason}]`; `anchors_dropped`: count plus entries.
- `action_item_moves`: `[{old_key, new_key}]`.
- `hash_refresh`: `[{state_key, entry, before, after}]`; `hash_unchanged_mismatch`: entries whose stored hash didn't match the pre-migration bytes; `frozen_hash_check`: `{"matched": n, "total": n}` over `meetings_ingested`.
- `dirty_files`: in-scope files to be rewritten that `git -C <vault> status --porcelain` already reports (empty if not a git repo).
- `source_sha256`: `{relpath: sha256}` for every file read or rewritten.
- `counts`: meetings, summaries kept/dropped, transcripts kept/dropped, stubs, files rewritten, links rewritten, ignored, action-item moves, hashes refreshed.

**Rules the code must implement** (values from the spec):

- Summary choice: `summary-default.md` if present, else the only `summary-*.md`. Two non-default summaries and no default: `Refusal`.
- Transcript choice: the only `transcript-*.md`; with two, the `transcript-openai_whisper-large-v3-*` one. Any other multi-transcript case: `Refusal`.
- Summary fields: parsed summary frontmatter (order kept), then `_metadata.json` keys not already present (order kept). Final summary bytes = `render_frontmatter(fields) + rewrite_links(body)`. Stub = `render_frontmatter(metadata)` only.
- Refusals (spec "Pre-scan refusals"): non-matching folder name; unknown file (allowed: `_metadata.json`, `summary-*.md`, `transcript-*.md`, `recording.*`, `memos.md`); same key in both with different parsed values; any duplicate destination path; any new-layout `meetings/YYYY/` folder already present.
- Link patterns, with `ID = \d{4}-\d{2}-\d{2}-[a-z0-9-]+` and lookbehind `(?<![\w.-])` before `meetings/`:
  - `meetings/<ID>/summary-<name>(.md)?`, `meetings/<ID>/transcript-<name>(.md)?`
  - `meetings/<ID>/` or `meetings/<ID>` followed by a char that isn't `[\w.-]` (so `meetings/<ID>/recording.flac` doesn't match);
  - `[[<ID>(#heading|#^block)?(|label)?]]`.
  - The ID must be in the snapshot, else the match goes to `ignored` (reason `unknown-id`).
- Replacement: summary targets become `meetings/YYYY/MM/DD/<slug>` plus `.md` when the original had `.md` **or** wasn't inside `[[`. Folder links follow the same `.md` rule. Transcript links go to the transcript if the meeting has one, else the summary. Bare `[[<ID>...]]` becomes `[[meetings/YYYY/MM/DD/<slug>...]]`. A `#heading` or `#^block` is kept, except when the link came from a dropped file and the kept file lacks that heading (case-insensitive heading text match) or `^block` id. Then it's removed and counted in `anchors_dropped`. Text before `meetings/` (an absolute path prefix) is left as is.
- `compiled_from` duplicates: in a YAML list under `compiled_from:`, remove later lines whose value equals an earlier one after rewriting.
- Scope: every `*.md` under the vault, walking with `followlinks=False` and skipping any path component starting with `.`; plus `.obsidian/workspace.json`; plus the kept summaries (rewritten inside their new bytes). Transcripts are never rewritten; old references inside them go to `ignored` (reason `transcript`). Files that aren't UTF-8 go to `ignored` (reason `undecodable`).
- Action-item moves: for each kept summary, zip `extract_action_items` over the old and new body; where `normalize` differs, `key_for(id, old)` → `key_for(id, new)`, recorded only if the old key is in `.lyt-assistant/_action-item-state.json`.
- Hash refresh: `meetings_ingested[<id>]`, comparing `legacy_meeting_hash` with the stored hash, after = `sha256(new summary bytes)[:16]`. For rewritten files, map the directory to the state key: `raw/daily` → `ingested`, `raw/daily_notes` (any depth) → `daily_notes_ingested`, `raw/clippings` → `clippings_ingested`, `raw/support_learnings` → `support_learnings_ingested`, `raw/internal_learnings` → `internal_learnings_ingested`, `raw/docs` → `docs_ingested`. Entry name = file basename; only direct children, except `daily_notes`. Refresh only when stored == `sha256(old bytes)[:16]`.

- [ ] **Step 1: Write `tests/migration_fixture.py`** with legacy meetings: `2026-04-06-kickoff` (default + `summary-project_kickoff.md` with a `## Risks` heading the default lacks), `2026-04-08-two-transcripts` (whisper-large-v3 + medium), `2026-04-10-no-summary` (transcript only), `2026-04-14-standup` (only `summary-standup.md`), `2026-04-15-recorded` (recording.flac + memos.md). Linking files:
  - `wiki/concepts/a.md`, with `compiled_from` entries for the default and the kickoff summary of `2026-04-06-kickoff` (they collapse to one), and `[[meetings/2026-04-06-kickoff/summary-project_kickoff#Risks|r]]`;
  - `raw/daily/2026-05-11.md`, with a Markdown link, a bare `[[2026-04-14-standup#Notes|n]]` and a prose `(2026-04-14-standup`;
  - `wiki/_log.md`, with a dangling `meetings/2026-01-01-gone/summary-default.md` and a glob `meetings/2026-04-*/`;
  - `.obsidian/workspace.json`, with a summary path;
  - the default summary of `2026-04-08-two-transcripts`, linking `meetings/2026-04-14-standup/`, an action item containing `[[2026-04-14-standup]]`, and a transcript containing an old link.

  State dir: `state.json` with matching legacy hashes for two meetings, one mismatching, and `ingested["2026-05-11.md"]` matching. Action-item state has the key for that action item. The vault is a `git init` repo with everything committed except `raw/daily/2026-05-11.md`.

- [ ] **Step 2: Write the failing tests**

```python
def test_plan_counts(self):
    plan, _ = mm.build_plan(vault, state)
    self.assertEqual(plan["counts"]["meetings"], 5)
    self.assertEqual(plan["counts"]["stubs"], 1)
    self.assertEqual(plan["counts"]["summaries_dropped"], 1)
    self.assertEqual(plan["counts"]["transcripts_dropped"], 1)

def test_plan_is_deterministic(self):
    self.assertEqual(mm.plan_json(mm.build_plan(vault, state)[0]), mm.plan_json(mm.build_plan(vault, state)[0]))

def test_rewrites_cover_every_form(self):
    _, out = mm.build_plan(vault, state)
    a = out["wiki/concepts/a.md"].decode()
    self.assertEqual(a.count('"meetings/2026/04/06/kickoff.md"'), 1)          # collapsed
    self.assertIn("[[meetings/2026/04/06/kickoff|r]]", a)                     # anchor dropped
    d = out["raw/daily/2026-05-11.md"].decode()
    self.assertIn("[[meetings/2026/04/14/standup#Notes|n]]", d)
    self.assertIn("(2026-04-14-standup", d)                                   # prose untouched
    self.assertIn("meetings/2026/04/06/kickoff.md", out[".obsidian/workspace.json"].decode())

def test_ignored_and_transcripts_untouched(self):
    plan, out = mm.build_plan(vault, state)
    reasons = {i["reason"] for i in plan["ignored"]}
    self.assertTrue({"unknown-id", "transcript"} <= reasons)
    self.assertEqual(out["meetings/2026/04/08/two-transcripts.transcript.md"],
                     (vault / "meetings/2026-04-08-two-transcripts/transcript-openai_whisper-large-v3-turbo.md").read_bytes())

def test_summary_frontmatter_merges_metadata(self):
    _, out = mm.build_plan(vault, state)
    fm = meetings.parse_frontmatter(out["meetings/2026/04/06/kickoff.md"].decode())
    # every summary frontmatter key and every _metadata.json key present with equal value

def test_action_item_key_move(self):
    plan, _ = mm.build_plan(vault, state)
    self.assertEqual(len(plan["action_item_moves"]), 1)

def test_hash_refresh_rule(self):
    plan, _ = mm.build_plan(vault, state)
    entries = {(h["state_key"], h["entry"]) for h in plan["hash_refresh"]}
    self.assertIn(("ingested", "2026-05-11.md"), entries)
    self.assertEqual(len(plan["hash_unchanged_mismatch"]), 1)
    self.assertEqual(plan["frozen_hash_check"], {"matched": 2, "total": 3})

def test_dirty_files_listed(self):
    self.assertIn("raw/daily/2026-05-11.md", mm.build_plan(vault, state)[0]["dirty_files"])

def test_refusals(self):
    # one sub-test per refusal: bad folder name, unknown file (notes.txt), metadata/frontmatter
    # conflict, duplicate destination, existing meetings/2026/ folder, two non-default summaries
    # -> each raises Refusal with a message naming the folder or file
```

- [ ] **Step 3: Run and confirm failure** (`uv run python -m unittest tests.test_meetings_migration -v`).
- [ ] **Step 4: Implement** `scripts/meetings_migration.py` (plan side only).
- [ ] **Step 5: Run and confirm pass.**
- [ ] **Step 6: Commit** `feat(meetings): add migration pre-scan and deterministic plan`

---

### Task 7: Migration CLI (dry run)

**Files:**

- Create: `scripts/migrate-meetings-layout.py`
- Modify: `scripts/meetings_migration.py`
- Test: `tests/test_meetings_migration.py`

**Interfaces:**

- Consumes: Task 6 (`build_plan`, `plan_json`, `Refusal`).
- Produces: `run_cli(argv: list[str], *, environ: dict, process_check: Callable[[], list[str]]) -> int` in `meetings_migration.py`; `migrate-meetings-layout.py` calls it with `os.environ` and `default_process_check`.
- Flags: `--vault PATH` and `--state-dir PATH` (required), `--apply`, `--rehearsal`. `--apply` calls `apply(...)` from Task 8; until Task 8 lands it exits 1 with "not implemented".
- Refuses (exit 1) when `MEMORY_VAULT_DIR` or `LYT_STATE_DIR` is set and `Path(...).resolve()` differs from the flag.
- `--rehearsal` refuses (exit 1) if the vault resolves to the real vault (`vault_dir` in `~/.local/share/lyt-assistant/vault-config.json`, else `~/Documents/Work`) or the state dir resolves to `~/.local/share/lyt-assistant`.
- Dry run (default): prints `counts` first, then rewrites, ignored references, anchors dropped, action-item moves, hash refreshes, mismatches, `frozen_hash_check` and `dirty_files`. Writes `<state dir>/migration/plan.json` and appends one line per run to `<state dir>/migration/migration.log` (`<iso time> dry-run counts=<json>`). Exit 0, or 1 with the message on `Refusal`.

- [ ] **Step 1: Write the failing tests**

```python
def test_dry_run_writes_plan_and_log(self):
    rc = mm.run_cli(["--vault", v, "--state-dir", s], environ={}, process_check=lambda: [])
    self.assertEqual(rc, 0)
    self.assertEqual((s / "migration/plan.json").read_text(), mm.plan_json(mm.build_plan(v, s)[0]))
    self.assertIn("dry-run", (s / "migration/migration.log").read_text())
    # vault bytes unchanged (hash every file before/after)

def test_env_mismatch_refuses(self):
    rc = mm.run_cli([...], environ={"MEMORY_VAULT_DIR": "/elsewhere"}, process_check=lambda: [])
    self.assertEqual(rc, 1)

def test_rehearsal_refuses_real_paths(self):
    # patch HOME to a temp dir with .local/share/lyt-assistant/vault-config.json -> {"vault_dir": v}
    # run_cli([... "--rehearsal"]) -> 1
```

- [ ] **Step 2: Run and confirm failure.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run and confirm pass.**
- [ ] **Step 5: Commit** `feat(meetings): add migrate-meetings-layout dry run`

---

### Task 8: Migration `--apply`

**Files:**

- Modify: `scripts/meetings_migration.py`
- Test: `tests/test_meetings_migration.py`

**Interfaces:**

- Consumes: Task 3 (`migration_lock.acquire`, `release`), Task 6, Task 7.
- Produces:
  - `default_process_check() -> list[str]`: the reasons to refuse, from `pgrep -x Obsidian`, `pgrep -x claude`, and `pgrep -f` for each of `flush.py`, `compile.py`, `compile-meetings.py`. It ignores its own PID and parent PID.
  - `apply(vault: Path, state_dir: Path, *, process_check: Callable[[], list[str]], ts_fn: Callable[[], str] = lambda: time.strftime("%Y%m%d-%H%M%S"), fail_at: str | None = None) -> int`. Tests pass a fixed `ts_fn`. `fail_at` is a test hook that raises at a named step (`"write"`, `"verify"`, `"delete"`, `"refresh"`).
  - `restore_commands(vault: Path, state_dir: Path, ts: str) -> list[str]`: the five commands from the spec's Rollback section, in order: `mv <vault> <vault>.failed-<ts>`, `mv <vault>.pre-meetings-<ts> <vault>`, the same pair for the state dir, then `rm <state dir>/migration.lock`.

**Steps of `apply`** (spec "Steps (`--apply`)", in this order):

1. `acquire` the lock (an existing lock: exit 1, the lock is left alone).
2. Preconditions: `process_check()` returns nothing (skipped under `--rehearsal`), legacy folders exist, no `meetings/YYYY/` folder, and `plan_json(build_plan(...))` equals the saved `plan.json` byte for byte (missing file counts as a difference). On any failure: release the lock, exit 1.
3. Clone: `cp -c -pR <vault> <vault>.pre-meetings-<ts>` and the same for the state dir (`ts` = `%Y%m%d-%H%M%S`). Log both paths.
4. Write every entry of the outputs map (create parents; write to a temp file in the same dir, then `os.replace`). Apply `action_item_moves` to the action-item state (atomic write).
5. Verify against the legacy source, with the spec's checks. For each meeting, re-read the legacy files from disk and check that the written summary's fields equal the parsed legacy frontmatter plus `_metadata.json`, that its body equals `rewrite_links(legacy body)`, and that the transcript bytes match. Every rewritten link's target exists. Any failure raises.
6. `shutil.rmtree` each legacy folder. Then `find_legacy_dirs` must be empty and `find_old_references` must find nothing across the in-scope files.
7. Load `state.json` and, for each `hash_refresh` entry, set `after` if the current value still equals `before`. Write via temp file + `os.replace`. Every `meetings_ingested` key and every action-item `meeting_dir` must be an existing meeting ID, or the step raises.
8. Log the report (counts, clone paths), `release` the lock, exit 0.

Any exception after step 3, including `KeyboardInterrupt` (catch `BaseException`), prints `"MIGRATION FAILED at <step>: <error>"` plus `restore_commands(...)`, logs the same, **keeps the lock**, and exits 1.

- [ ] **Step 1: Write the failing tests** (`process_check=lambda: []`; each test builds a fresh fixture and runs the dry run first):

```python
def test_apply_end_to_end(self):
    self.assertEqual(mm.apply(v, s, process_check=lambda: []), 0)
    self.assertEqual(meetings.find_legacy_dirs(v / "meetings"), [])
    self.assertEqual(len(meetings.list_meetings(v / "meetings")), 5)
    self.assertFalse(ml.lock_path(s).exists())
    self.assertTrue(Path(f"{v}.pre-meetings-{TS}").is_dir())        # clock stubbed to TS
    # state.json: refreshed entries equal plan "after"; mismatched entry untouched
    # action-item state: moved key present, old key absent, status preserved

def test_apply_refuses_changed_plan_and_changed_source(self):
    # edit raw/daily/2026-05-11.md after the dry run -> exit 1, no lock, vault unchanged
    # delete plan.json -> exit 1

def test_apply_refuses_on_process_check(self):
    rc = mm.apply(v, s, process_check=lambda: ["Obsidian is running"])
    self.assertEqual(rc, 1); self.assertFalse(ml.lock_path(s).exists())

def test_apply_refuses_existing_lock(self):
    ml.acquire(s); self.assertEqual(mm.apply(v, s, process_check=lambda: []), 1)

def test_failure_before_delete_keeps_lock_and_legacy(self):
    for step in ("write", "verify"):
        # fresh fixture; fail_at=step -> exit 1, lock present,
        # legacy folders still present, stdout contains every restore command
        ...

def test_failure_after_delete_keeps_lock(self):
    # fail_at="refresh" -> exit 1, lock present, restore commands printed

def test_keyboard_interrupt_is_a_failure(self):
    # process_check passes; patch the write step to raise KeyboardInterrupt
    # -> exit 1, lock present, restore commands printed

def test_restore_commands_restore_the_vault(self):
    # fail_at="verify"; run the printed commands with subprocess (shell=False, split on spaces;
    # fixture paths have no spaces) -> vault tree hash equals pre-apply hash, no lock
```

- [ ] **Step 2: Run and confirm failure.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the full suite: `uv run python -m unittest discover -s tests -v`. Expected: all PASS.
- [ ] **Step 5: Commit** `feat(meetings): add migration apply with clone, verify and lock-on-failure`

---

### Task 9: Skill docs, schema docs and release metadata

**Files:**

- Modify: `skills/meeting-ingest/SKILL.md`, `skills/ingest/SKILL.md:46,111,201`, `skills/meeting-action-items/SKILL.md` (layout wording), `lib/agents-schema.md:44,551`, `.claude-plugin/plugin.json` (`"version": "3.0.0"`), `CHANGELOG.md`

**Interfaces:**

- Consumes: Task 2 CLI. The skill invokes it as `python3 "${CLAUDE_SKILL_DIR}/../../scripts/meetings.py"`, with the same `${CLAUDE_SKILL_DIR}` fallback note `meeting-action-items/SKILL.md:32` uses.

`meeting-ingest/SKILL.md` edits (spec "What changes" bullets):

- Description and intro: "skips meetings already in `meetings/`" and "writes one summary file plus a transcript per meeting under `meetings/YYYY/MM/DD/`".
- Reference Output: `meetings/2026/05/11/platform-standup.md` and `meetings/2026/05/11/platform-standup.transcript.md`.
- New Step 0: run `find /Users/ian.bartholomew/Documents/Work/meetings -maxdepth 1 -type d -name '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]-*'`. If it prints anything, **stop** and tell the user to run the meetings migration. Don't ingest anything.
- Step 4: for each candidate, `meetings.py find-uuid --vault <vault> <uuid>`; non-empty output means skip. Secondary check: meeting ID `{date_la}-{slug}` already listed (`ls meetings/YYYY/MM/DD/<slug>.md`).
- Steps 5b to 5e become one step. Compute `date_la` and `slug` exactly as today; build the transcript body and summary body exactly as today (minus their frontmatter); build `metadata` as the union of today's `_metadata.json` fields and the summary frontmatter fields (`meeting`, `date`, `template`, `provider`, `source`); pipe `{"date", "slug", "metadata", "summary_body", "transcript"}` to `meetings.py write`. Exit 2 means it was already ingested: report as skipped. The transcript keeps its own frontmatter block (meeting, date, source, duration) as part of the `transcript` string.
- Step 6: links are `[[meetings/YYYY/MM/DD/<slug>]]`.
- Quick sanity check and Edge Cases: drop "folder exists" wording, since `meetings.py` handles collisions.

`CHANGELOG.md` `## 3.0.0 (<release date>)`: breaking layout change, run `scripts/migrate-meetings-layout.py` once before updating (point to the spec); migration lock; Codex transcript extraction (#40).

- [ ] **Step 1: Make the edits.**
- [ ] **Step 2: Verify no legacy layout text remains**

Run: `grep -rnE 'summary-default|_metadata\.json|transcript-zoom|meetings/\{?date|meetings/<date|YYYY-MM-DD-\*' skills lib scripts --include=*.md`
Expected: no hits outside CHANGELOG and the migration description.

- [ ] **Step 3: Run the full suite** (both commands from Global Constraints). Expected: all PASS.
- [ ] **Step 4: Commit** `docs(meetings): document the year/month/day layout and bump to 3.0.0`

---

### Task 10: Local review and rehearsal on scratch clones

**Files:** none (verification only).

- [ ] **Step 1:** Run the `feature-dev:code-reviewer` agent on the branch diff against `origin/main`. Fix high-confidence findings (each in its own commit) or note why not.
- [ ] **Step 2: Scratch clones.** `TS=$(date +%Y%m%d-%H%M%S); cp -c -pR ~/Documents/Work /tmp/rehearsal-vault-$TS; cp -c -pR ~/.local/share/lyt-assistant /tmp/rehearsal-state-$TS`. (`/tmp` is on the same APFS volume; confirm with `df /tmp ~/Documents`.)
- [ ] **Step 3: Old-code baseline on the scratch copies.** Use `export MEMORY_VAULT_DIR=/tmp/rehearsal-vault-$TS LYT_STATE_DIR=/tmp/rehearsal-state-$TS` and `OLD=~/.claude/plugins/cache/ian-bartholomew-lyt-assistant/lyt-assistant/2.18.2`, then save each output to `/tmp/rehearsal-baseline-$TS/`:
  - `uv run --directory $OLD python $OLD/scripts/compile-meetings.py --dry-run`
  - `uv run --directory $OLD python $OLD/scripts/compile.py --dry-run`
  - `python3 $OLD/skills/meeting-action-items/meeting_action_items.py --vault $MEMORY_VAULT_DIR list --since 2000-01-01`
  - `jq -S .items $MEMORY_VAULT_DIR/.lyt-assistant/_action-item-state.json`
  - `find $MEMORY_VAULT_DIR/meetings -mindepth 1 -maxdepth 1 -type d | wc -l`
- [ ] **Step 4: Dry run.** `python3 scripts/migrate-meetings-layout.py --vault $MEMORY_VAULT_DIR --state-dir $LYT_STATE_DIR`. Expected counts: 298 meetings, 2 summaries dropped, 2 transcripts dropped, 7 stubs, `frozen_hash_check` 33/33, 0 action-item moves. Hash refreshes must include `ingested/2026-05-11.md`, `ingested/2026-06-08.md` and `daily_notes_ingested/2026-07-09-Thursday.md`. Any other number: stop and report it to Ian.
- [ ] **Step 5: Prove the process check works.** Run `--apply` without `--rehearsal` from this Claude session. Expected: exit 1 naming `claude` and `Obsidian`. Then confirm `pgrep -x claude` doesn't list the script's own PID.
- [ ] **Step 6: Apply.** `... --apply --rehearsal`. Expected exit 0, and note the wall time.
- [ ] **Step 7: New-code checks.** Run the Step 3 commands from the checkout (`uv run python scripts/compile-meetings.py --dry-run`, etc.). Diff against the baseline: the to-compile sets match, the action-item items are identical apart from planned moves, the pending keys match, and the meeting count matches (via `list_meetings`). Spot-check five rewritten links in Obsidian-free form with `test -f`.
- [ ] **Step 8: Plugin commands.** Confirm the exact `claude plugin` update and 2.18.2 downgrade commands and that auto-update is off for the `ian-bartholomew-lyt-assistant` marketplace (`claude plugin --help`, marketplace settings). Write them into the spec's Rollback and Rollout sections and commit `docs(meetings): record plugin commands from rehearsal`.
- [ ] **Step 9: Clean up.** `rm -rf /tmp/rehearsal-*-$TS /tmp/rehearsal-*-$TS.pre-meetings-*`. Report the results to Ian.

---

## PR 2: dotfiles skills (worktree `~/.dotfiles/.claude/worktrees/meetings-date-hierarchy`, branch `meetings-date-hierarchy` from `origin/main`)

### Task 11: Dotfiles skills read the new layout

**Files** (under `stow-packages/claude/.claude/skills/`):

- Modify: `daily-standup/SKILL.md` (step 3, around :141-148), `meeting-section-extract/SKILL.md` (:31 topic filter, :36-45 loop, :94-103 example output), `end-of-day/SKILL.md` (:161 diagram, :297 subagent prompt)

**Interfaces:**

- Shared legacy check, pasted into each of the three skills right before its first meeting read:

```bash
if find ~/Documents/Work/meetings -maxdepth 1 -type d -name '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]-*' | grep -q .; then
  echo "Legacy meetings layout found. Run the meetings migration first."; exit 1
fi
```

- `daily-standup`: `ls meetings/${LOOKBACK_DATE//-//}/*.md 2>/dev/null | grep -v '\.transcript\.md$'`; the title comes from the filename stem.
- `meeting-section-extract`: resolve each date in range to `meetings/YYYY/MM/DD/`; the summary files are `*.md` minus `*.transcript.md`; the topic filter matches the filename stem; example output headers become `=== meetings/2026/05/28/platform-standup.md ===`.
- `end-of-day`: the diagram says `meetings/YYYY/MM/DD/`. The prompt says "pulls ... into `~/Documents/Work/meetings/YYYY/MM/DD/<slug>.md`" and "list of new summary paths".

- [ ] **Step 1:** `git -C ~/.dotfiles fetch origin`, then create the worktree from `origin/main`.
- [ ] **Step 2: Make the edits.**
- [ ] **Step 3: Verify**

Run: `grep -nE 'meetings/\$|meetings/<date|summary-default|summary-\*|date-slug' daily-standup/SKILL.md meeting-section-extract/SKILL.md end-of-day/SKILL.md`
Expected: no hits.

Then run the `daily-standup` and `meeting-section-extract` bash snippets by hand against the rehearsal vault (before Task 10 Step 9 cleans it up) with `cd /tmp/rehearsal-vault-$TS`. They list summaries for a known date, and the legacy check fires when run against `~/Documents/Work` (still legacy).

- [ ] **Step 4: Commit** `feat(skills): read meetings from the year/month/day layout`. Push, open the PR, run `pr-gate`, and leave it unmerged (it merges during the sitting).

---

## After the tasks

PR 1 goes up after Task 10 passes. Run `pr-gate`, then merge and cut the 3.0.0 release, but don't update the plugin. Everything from there follows the spec's "Rollout order", "The sitting" steps 1 to 11, which Ian runs. Nothing in this plan touches `~/Documents/Work` or `~/.local/share/lyt-assistant` directly.
