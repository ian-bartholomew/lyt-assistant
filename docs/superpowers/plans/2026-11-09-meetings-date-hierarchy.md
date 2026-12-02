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
2. **No YAML library at runtime.** Frontmatter values are written plain only when no YAML 1.1 reader could mistype them, otherwise as JSON (JSON is valid YAML flow syntax). The reader also accepts block lists (`key:` then `- item`) and one-level block maps (`key:` then `  k: v`), which is what Obsidian writes if Ian edits a property, and decodes `''` inside single-quoted values. The migration refuses source frontmatter it can't parse exactly, and the rehearsal cross-checks every migrated summary with real PyYAML (`uv run --with pyyaml`), so the hand-rolled code never gets the last word.
3. **`meeting_uuid` is optional in `write_meeting()`.** 38 meetings (verified count) have no UUID. It's only required when a collision needs the suffix; `meetings.py write` (the ingest path) still requires it, per the spec.
4. **`--rehearsal` flag on the migration.** The rehearsal runs from a Claude session with Obsidian open, so the process preconditions would always refuse. `--rehearsal` skips only the process check, and refuses outright if `--vault` or `--state-dir` resolves to the real vault or state dir. A separate `--check-preconditions` flag runs only the process check, takes no lock and writes nothing, so the check itself can be proven from a live session.
5. **Version 3.0.0, in its own release PR.** The layout change breaks old vaults, so it's a major bump. Following the repo's convention (`ee95273 chore(release): 2.18.2`), the version bump and CHANGELOG entry go in a separate `chore(release): 3.0.0` PR. It stays unmerged until sitting step 5, right before the plugin update, so main never carries 3.0.0 while the vault is legacy (the marketplace is GitHub `ian-bartholomew/lyt-assistant`, so main HEAD is what installs). Aborting the sitting means leaving it unmerged. The release also carries the unreleased #40, so rolling back to 2.18.2 also drops the Codex transcript extraction.
6. **Process check uses `ps`, not `pgrep`.** macOS `pgrep` skips its own ancestors (verified: `pgrep -x claude` from this session doesn't list its parent `claude`, PID 25957). The check runs two `ps` calls (`ps -axww -o pid=,comm=` and `ps -axww -o pid=,args=`) and joins them by PID in Python, because `comm` can contain spaces (`Obsidian Helper (Renderer)`).
7. **Plugin auto-update goes off before PR 1 merges.** `~/.claude/plugins/known_marketplaces.json` has `autoUpdate: true` for `ian-bartholomew-lyt-assistant` today (verified), which would push 3.0.0 to every session before the sitting. The spec assumed it was off. Codex also runs lyt-assistant's hooks from its own marketplace clone (`~/.codex/config.toml`, verified), so the plugin is disabled there for the same window. Both go back on after the sitting.
8. **The lock protects 3.0.0 writers, not the sitting.** During the apply the installed plugin is still 2.18.2, which ignores the lock. What protects the sitting is that Claude, Codex and Obsidian are closed and the process check confirms it. The lock matters after the plugin update: a stale lock from a failed apply stops 3.0.0 hooks and skills from writing to a half-restored tree.
9. **No off-volume backup (Ian's call).** Time Machine has no destination (`tmutil destinationinfo`: "No destinations configured", verified). Ian chose to rely on the same-disk APFS clones only; the spec records that as an accepted risk.
10. **Migration log lives outside both swapped trees.** `plan.json` and `migration.log` go to `~/.local/share/lyt-assistant-migration/` (`--log-dir`, default that path), so a restore that moves the state dir aside doesn't take the audit trail with it.

## Review Focus

1. Ian edits a meeting property in Obsidian, which rewrites the frontmatter in block style (`attendees:` then `- Name`). `parse_frontmatter` must still return `meeting_uuid` and the list. Test in Task 1.
2. A stray file in a day folder (`.DS_Store`, `Untitled.md`, `Notes 2.md`) must not become a meeting or crash listing. Listing takes only `<slug>.md` with a valid slug. Test in Task 1.
3. Ctrl-C during `--apply`. Before the clones finish: lock released, partial clones removed, nothing else changed. After: a failure like any other, the lock stays, legacy folders stay (if not yet deleted), restore commands print. Test in Task 8.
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
    for s in ["No", "yes", "OFF", "None", "Null", "~", "012", "1_000", "10:30", "1e3", "45m 2s"]:
        self.assertTrue(m.render_value(s).startswith('"'), s)      # YAML 1.1 would mistype these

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
  - `render_value`: emit a string plain iff it matches `^[A-Za-z][A-Za-z0-9./@+-]*$` and its lowercase isn't one of `y n yes no true false on off null none`, or it's a bare `^\d{4}-\d{2}-\d{2}$` date. Everything else (including every non-string) is `json.dumps(value, ensure_ascii=False)`. Colons, underscores, spaces and leading digits always get quoted.
  - Also produce `is_simple_frontmatter(block: str) -> bool`: True iff every line is `key: value` where the value is one line and either valid JSON or plain text (plain = doesn't start with `>`, `|`, `&`, `*`, `!`, `{`, `[`, `'` or `"`, and contains no `: ` and no ` #`), or a `key:` followed only by `  - item` or `  k: v` lines. This is looser than `render_value`'s plain rule on purpose: `meeting: Platform Standup` passes here and gets quoted on write. The migration uses it to refuse anything else.
  - `parse_frontmatter`: per top-level line `key: value`, try `json.loads(value)`, else the stripped string (strip one pair of matching quotes if present; inside single quotes, `''` decodes to `'`). `key:` with an empty value followed by `- item` lines becomes a list of items parsed the same way; followed by indented `k: v` lines it becomes a dict of values parsed the same way. Any other line shape attaches its raw text to the previous key as a string; never raise.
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
  - `write_meeting(meetings_dir: Path, date: str, slug: str, fields: dict, summary_body: str | None, transcript: str | None) -> Path`. Writes `render_frontmatter(fields) + (summary_body or "")` to the summary path, and `transcript` byte-for-byte (UTF-8) to the transcript path when not None. Raises `ValueError` for a bad `date` (`datetime.date.fromisoformat`) or a slug failing `SLUG_RE`. Creates parent dirs.
    - Collisions: if the base **or** the suffixed summary path exists with a `meeting_uuid` equal to `fields["meeting_uuid"]` (case-insensitive), raise `MeetingExistsError` (already ingested), so a retry after a suffixed write is a skip, not a failure. Otherwise retry once with the collision suffix; the suffixed slug is re-checked against `SLUG_RE`. Raise `CollisionExhaustedError` if the suffixed path also exists or there's no UUID.
    - Serialized, atomic write: hold `fcntl.flock(LOCK_EX)` on `<meetings_dir>/.write.lock` for the whole call (collision check, both publishes, cleanup), so two writers can't interleave. Inside it: write both files to temp files in the day folder (fsync each), `os.replace` the transcript into place first and the summary last. On any error, remove the temps and the transcript this call placed. A summary only exists once its transcript does, so `find-uuid` never sees half a meeting. `list_meetings` ignores `.write.lock` (it isn't in a day folder).
  - `class CollisionExhaustedError(MeetingExistsError)`: raised when the suffixed path is also taken by a different UUID, or there's no UUID to suffix with.
    - A transcript with no matching summary (left by an interrupted earlier write) is overwritten, so a retry succeeds.
  - `find_meeting_by_uuid(meetings_dir: Path, uuid: str) -> Path | None` (case-insensitive, whitespace-stripped compare against `parse_frontmatter(summary)["meeting_uuid"]`; uses `list_meetings`, so it raises `LegacyLayoutError` on a legacy vault).
  - `main(argv: list[str] | None = None) -> int`, CLI:
    - `meetings.py write --vault <path> --date D --slug S --meta-file M [--summary-file F] [--transcript-file T]`: `M` is a JSON object (must contain `meeting_uuid`) used as `fields`; `F` and `T` are read as UTF-8 text (absent means None). Files, not stdin, so the skill writes them with the Write tool and never puts a transcript inside a shell command. Prints the summary path. Exit 0 ok, 2 when the same UUID is already ingested (`MeetingExistsError`), 4 on `CollisionExhaustedError`, 3 when the migration lock is present (`exit_if_locked` on `$LYT_STATE_DIR`, default `~/.local/share/lyt-assistant`), 1 on anything else (message on stderr).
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

def test_write_meeting_same_uuid_raises_and_writes_nothing(self): ...
    # same uuid twice -> MeetingExistsError on the second; directory listing unchanged

def test_write_meeting_third_distinct_collision_raises(self): ...
    # uuid A at base, uuid B at suffixed path, uuid B' with the same first 8 hex -> CollisionExhaustedError

def test_write_meeting_concurrent_same_slug(self): ...
    # two threads write the same date/slug with different uuids and different transcripts
    # -> two summaries (base and suffixed), each paired with its own transcript text

def test_write_meeting_retry_after_suffix_is_skip(self): ...
    # uuid A at base, uuid B at suffixed path; writing B again -> MeetingExistsError (not CollisionExhaustedError)

def test_write_meeting_failed_transcript_leaves_no_summary(self): ...
    # patch os.replace to raise on the first call -> no standup.md, no temp files left

def test_write_meeting_overwrites_orphan_transcript(self): ...
    # standup.transcript.md exists alone -> write succeeds, transcript replaced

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
    # subprocess: python3 scripts/meetings.py write --vault <v> --date ... --meta-file ... -> exit 0, stdout path
    # same files again (same uuid) -> exit 2; a third distinct uuid with a taken suffix -> exit 4
    # metadata without meeting_uuid -> exit 1; lock present in LYT_STATE_DIR -> exit 3, nothing written
    # find-uuid on written uuid -> stdout path, exit 0; unknown uuid -> "" and exit 0
    # find-uuid on a vault with a legacy folder -> exit 1
```

- [ ] **Step 2: Run and confirm failure** (`uv run python -m unittest tests.test_meetings -v`, new tests ERROR).
- [ ] **Step 3: Implement** `write_meeting`, `find_meeting_by_uuid`, `main`, and `if __name__ == "__main__": sys.exit(main())`.
- [ ] **Step 4: Run and confirm pass.**
- [ ] **Step 5: Commit** `feat(meetings): add meeting writer, uuid lookup and CLI`

---

### Task 3: Migration lock honored by 3.0.0 writers

**Files:**

- Create: `scripts/migration_lock.py`
- Modify: `scripts/utils.py:35-37` (`save_state`), `scripts/flush.py:193-205`, `scripts/compile.py:503`, `scripts/compile-meetings.py:318`, `scripts/lint.py:260`, `scripts/query.py:158`, `scripts/session-start.py`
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
- `flush.py main()`, right after reading `context_file` and `session_id`: if `lock_status(STATE_DIR) != "none"`, log at INFO (`live`) or ERROR (`stale`, message includes the lock path and the context file path), and `return` **without** unlinking the context file. These kept files are not replayed later: the migration report lists any it finds in the state dir, and Ian deletes them after the sitting.
- `session-start.py`: when `lock_status(STATE_DIR) != "none"`, prepend one line to the injected context: `"WARNING: meetings migration lock present at <path> (<status>). Compile, flush and meeting state writes are paused until it's resolved."`
- Scope, stated plainly: this lock stops 3.0.0 code. During the sitting the installed plugin is 2.18.2 and ignores it; closed processes plus the process check protect the apply (Decision 8). `meetings.py write` (Task 2) and `meeting_action_items.py apply` (Task 5) also check it.
- Test isolation: no test may reach an LLM or the real vault. Every subprocess test sets `MEMORY_VAULT_DIR` and `LYT_STATE_DIR` to temp dirs, puts a temp dir first on `PYTHONPATH` holding a stub `claude_agent_sdk/__init__.py` that raises `RuntimeError("SDK called in test")` on import, and passes `timeout=60`. Tests that need `utils` under a different state dir run it in a subprocess, not via `importlib.reload`, because `config` resolves paths at import time.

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

def test_session_start_warns_when_locked(self):
    # lock present -> additionalContext starts with "WARNING: meetings migration lock"
    # no lock -> no warning
```

- [ ] **Step 2: Run and confirm failure** (`uv run python -m unittest tests.test_migration_lock -v`).
- [ ] **Step 3: Implement** the module, the seven entry-point edits and the session-start warning.
- [ ] **Step 4: Run** `uv run python -m unittest discover -s tests -v`. Expected: all PASS, including `tests/test_transcript_hooks.py`.
- [ ] **Step 5: Commit** `feat(state): add migration lock honored by 3.0.0 state writers`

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
    # in a subprocess (config caches paths at import): python -c that imports compile-meetings with env set,
    # calls _build_meeting_prompt(...) and prints it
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
- `cmd_apply`: before reading input or touching state, if `meetings.find_legacy_dirs(vault / "meetings")` is non-empty, message to stderr and return 2. `last_run` is therefore never advanced on a legacy vault. Also before touching state: if `migration.lock` exists in `$LYT_STATE_DIR` (default `~/.local/share/lyt-assistant`), message and return 3. It imports `migration_lock` the same way it imports `meetings`.
- New `extract_action_items_text(text: str) -> list[str]` holds the current parsing logic; `extract_action_items(summary_path)` becomes `return extract_action_items_text(summary_path.read_text(encoding="utf-8", errors="replace"))`. The migration calls the text version on in-memory bodies.

- [ ] **Step 1: Write the failing tests** (add to the existing file; existing tests must keep passing against the moved fixture):

```python
def test_list_legacy_folder_exits_2():
    # copy fixture vault, mkdir meetings/2026-06-03-old -> list exits 2, "migrat" in stderr

def test_apply_exits_3_when_locked():
    # LYT_STATE_DIR=<tmp> with migration.lock -> apply exits 3; state file byte-identical

def test_apply_legacy_folder_exits_2_and_keeps_last_run():
    # copy fixture vault, mkdir legacy folder, run apply --dry-run with empty payload
    # -> exit 2; state file byte-identical to before (last_run unchanged)

def test_extract_text_matches_path_version():
    # for each fixture summary: extract_action_items_text(p.read_text()) == extract_action_items(p)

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

- Consumes: Task 1/2 (`render_frontmatter`, `parse_frontmatter`, `split_frontmatter`, `summary_path_for`, `transcript_path_for`, `ID_RE`), and `normalize`, `key_for`, `extract_action_items_text` (Task 5) from `skills/meeting-action-items/meeting_action_items.py` (loaded via `importlib` from the repo root).
- Produces:
  - `class Refusal(Exception)`
  - `legacy_meeting_hash(legacy_dir: Path) -> str` and `legacy_read_metadata(legacy_dir: Path) -> dict`: frozen copies of the 2.18.2 `utils.meeting_hash` / `read_meeting_metadata` (see `git show 853eadf:scripts/utils.py`, lines 225-246).
  - `@dataclass(frozen=True) class Target: summary: str; transcript: str | None; dropped_summaries: frozenset[str]; dropped_transcripts: frozenset[str]; summary_anchors: frozenset[str]; transcript_anchors: frozenset[str]`. `summary` and `transcript` are vault-relative paths without `.md` (`meetings/2026/04/06/kickoff`, `meetings/2026/04/06/kickoff.transcript`). `dropped_*` are legacy file stems (`summary-project_kickoff`, `transcript-medium`). Anchors are lowercased heading texts plus `^block` ids of the kept file.
  - `rewrite_links(text: str, id_map: dict[str, Target]) -> tuple[str, list[dict]]`. Each returned dict: `{"old", "new", "line", "col", "anchor_dropped": bool}`. `line` is the 0-based line index in the original text (rewriting never changes the line count); `col` is the 0-based character offset of `new` in the rewritten line. For kept summaries, records are keyed by the new summary path and lines count from the first line of the body (frontmatter is re-rendered, not rewritten). The same rendering function (`render_frontmatter`) that `write_meeting` uses builds every migrated summary, so migrated and newly ingested files have the same shape.
  - `find_old_references(text: str, ids: set[str]) -> list[str]` (same patterns, used by verification).
  - `build_plan(vault: Path, state_dir: Path) -> tuple[dict, dict[str, bytes]]`: the JSON-able plan and the final bytes of every file to write, keyed by vault-relative path.
  - `plan_json(plan: dict) -> str`: `json.dumps(plan, sort_keys=True, indent=2, ensure_ascii=False) + "\n"`.
- `tests/migration_fixture.py` produces `build_vault(root: Path) -> tuple[Path, Path]` (vault, state dir), a synthetic vault covering every case below. No real meeting content.

**Plan contents** (keys of the dict, all lists sorted):

- `meetings`: per legacy ID: `id`, `new_summary`, `new_transcript` (or null), `summary_source`, `transcript_source`, `stub`, `deleted` (every legacy file not carried over).
- `rewrites`: `{relpath: [rewrite dicts]}`; `ignored`: `[{file, line, text, reason}]`; `anchors_dropped`: count plus entries.
- `action_item_moves`: `[{old_key, new_key}]`.
- `hash_refresh`: `[{state_key, entry, before, after}]`; `hash_unchanged_mismatch`: entries whose stored hash didn't match the pre-migration bytes; `frozen_hash_check`: `{"matched": n, "total": n}` over `meetings_ingested`.
- `dirty_files`: in-scope files to be rewritten that `git --no-optional-locks -C <vault> status --porcelain` already reports (the flag stops `git status` from rewriting `.git/index`, so the dry run writes nothing in the vault) (empty if not a git repo).
- `source_sha256`: `{relpath: sha256}` for every file read or rewritten.
- `counts`: meetings, summaries kept/dropped, transcripts kept/dropped, stubs, files rewritten, links rewritten, ignored, action-item moves, hashes refreshed.

**Rules the code must implement** (values from the spec):

- Summary choice: `summary-default.md` if present, else the only `summary-*.md`. Two non-default summaries and no default: `Refusal`.
- Transcript choice: the only `transcript-*.md`; with two, the `transcript-openai_whisper-large-v3-*` one. Any other multi-transcript case: `Refusal`.
- Summary fields: parsed summary frontmatter (order kept), then `_metadata.json` keys not already present (order kept). Final summary bytes = `render_frontmatter(fields) + rewrite_links(body)`. Stub = `render_frontmatter(metadata)` only.
- Refusals (spec "Pre-scan refusals"): non-matching folder name; unknown file (allowed: `_metadata.json`, `summary-*.md`, `transcript-*.md`, `recording.*`, `memos.md`, `.DS_Store`, which is listed in `deleted`); same key in both with different parsed values; any duplicate destination path; any new-layout `meetings/YYYY/` folder already present; a summary frontmatter block where `is_simple_frontmatter` is False (names the file and line; 0 of 1461 real frontmatter lines today); any in-scope `[[summary-...]]` or `[[transcript-...]]` shortest-path link (0 in the vault today; refusing beats breaking them silently).
- Link patterns, with `ID = \d{4}-\d{2}-\d{2}-[a-z0-9-]+`, `<name> = [A-Za-z0-9_.-]+?` (lazy, so it ends before `.md`, `#`, `|`, `]`, `)`, a quote or whitespace), and lookbehind `(?<![\w.-])` before `meetings/`:
  - `meetings/<ID>/summary-<name>(\.md)?`, `meetings/<ID>/transcript-<name>(\.md)?`, each followed by a lookahead for `#`, `|`, `]`, `)`, `"`, `'`, whitespace or end of line, and optionally carrying `#heading` / `#^block` when inside `[[...]]`
  - `meetings/<ID>/` or `meetings/<ID>` followed by a char that isn't `[\w.-]` (so `meetings/<ID>/recording.flac` doesn't match);
  - `[[<ID>(#heading|#^block)?(|label)?]]`.
  - The ID must be in the snapshot, else the match goes to `ignored` (reason `unknown-id`).
- Replacement: summary targets become `meetings/YYYY/MM/DD/<slug>` plus `.md` when the original had `.md` **or** wasn't inside `[[`. Folder links follow the same `.md` rule. Transcript links go to the transcript if the meeting has one, else the summary. Bare `[[<ID>...]]` becomes `[[meetings/YYYY/MM/DD/<slug>...]]`. Anchor rules are the same for path-form and bare links. A `#heading` or `#^block` is kept, except when the link came from a dropped file and the kept file lacks that heading (case-insensitive heading text match) or `^block` id. Then it's removed and counted in `anchors_dropped`. Text before `meetings/` (an absolute path prefix) is left as is.
- `compiled_from` duplicates: in a YAML list under `compiled_from:`, remove later lines whose value equals an earlier one after rewriting. Each removal is recorded in the file's rewrite list as `{"deleted_line": <0-based original line index>, "text": <the original line, before rewriting>}`, so verification can put it back. Rewrite records on a deleted line stay in the list but verification skips them, since the deleted line is restored from its original text.
- Scope: every `*.md` under the vault, walking with `followlinks=False` and skipping any path component starting with `.`; plus `.obsidian/workspace.json`; plus the kept summaries (rewritten inside their new bytes). Transcripts are never rewritten; old references inside them go to `ignored` (reason `transcript`). Files that aren't UTF-8 go to `ignored` (reason `undecodable`).
- Action-item moves: for each kept summary, zip `extract_action_items_text` over the old and new body; where `normalize` differs, `key_for(id, old)` → `key_for(id, new)`, recorded only if the old key is in `.lyt-assistant/_action-item-state.json`.
- Stale state refusal: any `meetings_ingested` key or action-item `meeting_dir` that isn't a legacy meeting ID in the snapshot is a `Refusal` (0 today, per the round 3 review).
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
    # conflict, duplicate destination, existing meetings/2026/ folder, two non-default summaries,
    # summary frontmatter with a folded scalar ("notes: >") or unquoted colon ("title: A: B"),
    # a [[summary-default]] shortest-path link, a meetings_ingested key or action-item meeting_dir
    # that isn't a legacy meeting ID -> each raises Refusal naming the folder, file or key
    # (and "meeting: Platform Standup" in summary frontmatter does NOT refuse)

def test_dedup_is_recorded(self):
    plan, _ = mm.build_plan(vault, state)
    self.assertEqual(sum("deleted_line" in r for r in plan["rewrites"]["wiki/concepts/a.md"]), 1)

def test_ds_store_allowed(self):
    # .DS_Store in a legacy folder -> no Refusal; listed in that meeting's "deleted"

def test_link_name_stops_at_delimiters(self):
    # "[[meetings/<ID>/summary-default#Risks|r]]", "(meetings/<ID>/summary-default.md)",
    # '"meetings/<ID>/summary-default.md"' -> each rewritten with the delimiter kept intact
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
- Produces `default_process_check` here (its spec and test are listed under Task 8 Interfaces, but the code and `test_process_check_parses_ps` land in this task, so the CLI imports cleanly).
- Produces: `run_cli(argv: list[str], *, environ: dict, process_check: Callable[[], list[str]]) -> int` in `meetings_migration.py`; `migrate-meetings-layout.py` calls it with `os.environ` and `default_process_check`.
- Flags: `--vault PATH` and `--state-dir PATH` (required), `--log-dir PATH` (default `~/.local/share/lyt-assistant-migration`, must not be inside the vault or state dir, checked with `Path.resolve().is_relative_to`, not a string prefix), `--apply`, `--rehearsal`, `--check-preconditions`. `--apply` calls `apply(...)` from Task 8; until Task 8 lands it exits 1 with "not implemented". `--check-preconditions` prints the `process_check()` reasons, takes no lock, writes nothing, and exits 1 if there are any, else 0.
- Refuses (exit 1) when `--vault` or `--state-dir` is empty, relative, or not an existing directory, or when the two overlap (`is_relative_to` either way).
- Refuses (exit 1) when `MEMORY_VAULT_DIR` or `LYT_STATE_DIR` is set and `Path(...).resolve()` differs from the flag.
- `--rehearsal` refuses (exit 1) if the vault resolves to the real vault (`vault_dir` in `~/.local/share/lyt-assistant/vault-config.json`, else `~/Documents/Work`) or the state dir resolves to `~/.local/share/lyt-assistant`.
- Dry run (default): prints `counts` first, then rewrites, ignored references, anchors dropped, action-item moves, hash refreshes, mismatches, `frozen_hash_check` and `dirty_files`. Writes `<log dir>/plan.json` and appends one line per run to `<log dir>/migration.log` (`<iso time> dry-run counts=<json>`). Exit 0, or 1 with the message on `Refusal`.

- [ ] **Step 1: Write the failing tests**

```python
def test_dry_run_writes_plan_and_log(self):
    rc = mm.run_cli(["--vault", v, "--state-dir", s], environ={}, process_check=lambda: [])
    self.assertEqual(rc, 0)
    # run_cli gets "--log-dir", lg (a temp dir outside v and s)
    self.assertEqual((lg / "plan.json").read_text(), mm.plan_json(mm.build_plan(v, s)[0]))
    self.assertIn("dry-run", (lg / "migration.log").read_text())
    # vault bytes unchanged (hash every file before/after)

def test_env_mismatch_refuses(self):
    rc = mm.run_cli([...], environ={"MEMORY_VAULT_DIR": "/elsewhere"}, process_check=lambda: [])
    self.assertEqual(rc, 1)

def test_bad_paths_refuse(self):
    # "--vault", "" / relative "vault" / missing dir / state dir inside vault -> 1, nothing written

def test_check_preconditions_only_reports(self):
    rc = mm.run_cli([..., "--check-preconditions"], environ={}, process_check=lambda: ["claude (pid 1)"])
    self.assertEqual(rc, 1)   # and no lock, no plan.json, no log line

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
  - `default_process_check(ps_output: tuple[str, str] | None = None) -> list[str]`: the reasons to refuse, one per process, as `"<name> (pid <n>)"`. Runs `ps -axww -o pid=,comm=` and `ps -axww -o pid=,args=` (`-ww`, so long command lines aren't cut off) (or takes `(comm_output, args_output)` in tests) and joins them by PID, so a `comm` with spaces (`.../Obsidian Helper (Renderer)`) stays one field. Refuses on any process whose `comm` basename, lowercased, is `claude`, `codex` or `obsidian`, or starts with `obsidian helper` / `claude helper`; any process whose first `args` word has basename `claude` or `codex` (npm installs show `comm` as `node`); and any process whose args contain `flush.py`, `compile.py`, `compile-meetings.py`, `meeting_action_items.py` or `meetings.py write`. It excludes only its own PID (never the parent, so the launching Claude session is caught). This also matches the Claude desktop app, which must be closed for the sitting.
  - `apply(vault: Path, state_dir: Path, *, log_dir: Path, rehearsal: bool = False, process_check: Callable[[], list[str]], ts_fn: Callable[[], str] = lambda: time.strftime("%Y%m%d-%H%M%S"), fail_at: str | None = None) -> int`. Tests pass a fixed `ts_fn` and a temp `log_dir` (never the default), so nothing reads or writes outside the temp dirs. `fail_at` is a test hook that raises at a named step (`"clone-state"`, `"write"`, `"verify"`, `"delete"`, `"refresh"`).
  - `restore_commands(vault: Path, state_dir: Path, ts: str, completed: set[str]) -> list[str]`: built from the steps that actually finished, every path `shlex.quote`d. With both clones complete, the commands from the spec's Rollback section, in order: `mv <vault> <vault>.failed-<ts>`, `mv <vault>.pre-meetings-<ts> <vault>`, the same pair for the state dir, then `cp <vault>.failed-<ts>/.obsidian/core-plugins.json <vault>/.obsidian/core-plugins.json` (the clone has Sync off; the live file never changed, so this puts Sync back; omitted if the file doesn't exist), then `rm -f <state dir>/migration.lock` (`-f` so the same list works as a rollback after a successful apply). With no clone complete it returns `[]` (nothing changed). It never emits a `mv` for a clone that doesn't exist.

**Steps of `apply`** (spec "Steps (`--apply`)", in this order):

1. `acquire` the lock (an existing lock: exit 1, the lock is left alone). Everything after this runs inside one `try`/`except BaseException`/`finally`, so no exit path skips the rules below.
2. Preconditions: `process_check()` returns nothing (skipped under `--rehearsal`), legacy folders exist, no `meetings/YYYY/` folder, neither clone destination exists, and `plan_json(build_plan(...))` equals the saved `plan.json` byte for byte (missing file counts as a difference).
3. Clone: `cp -c -pR <vault> <vault>.pre-meetings-<ts>` and the same for the state dir (`ts` = `%Y%m%d-%H%M%S`). Each clone is marked complete only after `cp` exits 0. Then set `"sync": false` in each clone's `.obsidian/core-plugins.json` (if present), so opening a clone in Obsidian by mistake can't push it to Sync. Log both paths and the full `restore_commands(...)` right away, then log `step=<name>` before each later step, so a crash that prints nothing still leaves the restore commands and the last step in `migration.log`. At entry, `apply` installs SIGHUP and SIGTERM handlers that raise `KeyboardInterrupt`, so closing the terminal follows the failure rules.
4. Write every entry of the outputs map (create parents; write to a temp file in the same dir, fsync it, then `os.replace`). Apply `action_item_moves` to the action-item state (same atomic write).
5. Verify independently of the rewrite code. For each rewritten file: first re-insert every `deleted_line` (its original text) in ascending `line` order, which restores original line indexes; then, for each remaining line, undo its rewrite records right to left by `col` (replace the `new` span with `old`), skipping records on deleted lines. The result must equal the legacy bytes exactly. This proves the plan was applied as recorded and nothing else changed; it doesn't prove each target is right, which the target-exists check and the rehearsal's independent grep cover. For each meeting, the written body must reverse to the legacy summary body, the transcript bytes must equal the legacy transcript, and every legacy frontmatter and `_metadata.json` key must be present with an equal value. Every rewritten link's target exists. `find_old_references` with the snapshot IDs, over the written in-scope files (transcripts and unknown IDs excluded, as they're allowed to keep old text), finds nothing. Every `meetings_ingested` key and every action-item `meeting_dir` is a meeting ID in the plan. All of these are reads, so they run before anything is deleted. Any failure raises.
6. `shutil.rmtree` each legacy folder. Then `find_legacy_dirs` must be empty.
7. Load `state.json` and, for each `hash_refresh` entry, set `after` if the current value still equals `before`. Write via temp file + fsync + `os.replace`.
8. Log the report (counts, clone paths, kept flush context files found in the state dir) and the `restore_commands(..., completed)` for a later rollback, `release` the lock, exit 0.

Failure rules (any exception, including `KeyboardInterrupt`):

- Before both clones are complete (steps 1 to 3): remove any partial clone this run created, release the lock, print `"MIGRATION ABORTED at <step>: <error>; nothing changed"`, exit 1.
- After both clones are complete: print `"MIGRATION FAILED at <step>: <error>"` plus `restore_commands(..., completed)`, log the same, **keep the lock**, exit 1.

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

def test_apply_refuses_existing_clone_destination(self):
    # mkdir f"{v}.pre-meetings-{TS}" -> exit 1, no lock, vault unchanged

def test_failure_during_clone_releases_lock_and_cleans_up(self):
    # fail_at="clone-state" (vault clone done, state clone raises) -> exit 1, no lock,
    # no *.pre-meetings-* dirs left, vault and state unchanged, no restore commands printed

def test_process_check_parses_ps(self):
    comm = ("  1 /Applications/Obsidian.app/Contents/MacOS/Obsidian\n"
            "  2 /Applications/Obsidian.app/Contents/Frameworks/Obsidian Helper (Renderer).app/Contents/MacOS/Obsidian Helper (Renderer)\n"
            f" {os.getppid()} claude\n 7 /usr/bin/python3\n 8 node\n 9 /Users/x/.codex/bin/codex\n"
            f" {os.getpid()} python3\n")
    args = ("  1 Obsidian\n  2 Obsidian Helper (Renderer) --type=renderer\n"
            f" {os.getppid()} claude --resume\n 7 python3 compile.py\n 8 /usr/local/bin/claude\n 9 codex app-server\n"
            f" {os.getpid()} python3 migrate-meetings-layout.py\n")
    reasons = mm.default_process_check((comm, args))
    self.assertEqual(len(reasons), 6)   # both Obsidian, parent claude, compile.py, npm claude, codex; not itself

def test_verify_catches_a_bad_rewrite(self):
    # patch rewrite_links to also change an unrelated word -> fail_at none, apply exits 1 at
    # "verify", legacy folders still present

def test_clones_have_sync_off(self):
    # after a successful apply, both clones' .obsidian/core-plugins.json have "sync": false;
    # the live vault's file is unchanged

def test_success_logs_restore_commands(self):
    # migration.log in the log dir contains every restore command after exit 0

def test_restore_commands_logged_before_write(self):
    # fail_at="write" with stdout discarded -> migration.log already holds the restore commands
    # and a "step=write" line

def test_verify_round_trips_deleted_and_rewritten_lines(self):
    # wiki file: two links on one line, a dedup-deleted line above it, a rewritten line below
    # -> apply exits 0 (verify reproduces the legacy bytes)

def test_restore_commands_quote_paths(self):
    cmds = mm.restore_commands(Path("/tmp/a b"), Path("/tmp/s"), "T", {"clone-vault", "clone-state"})
    self.assertIn("'/tmp/a b'", cmds[0])
    self.assertEqual(mm.restore_commands(Path("/v"), Path("/s"), "T", set()), [])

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
    # same again with signal.raise_signal(SIGTERM) from the patched step

def test_restore_commands_restore_the_vault(self):
    # fixture vault has .obsidian/core-plugins.json with "sync": true
    # fail_at="verify"; run the printed commands with subprocess (shlex.split, shell=False)
    # -> vault tree hash equals pre-apply hash, no lock
```

- [ ] **Step 2: Run and confirm failure.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the full suite: `uv run python -m unittest discover -s tests -v`. Expected: all PASS.
- [ ] **Step 5: Commit** `feat(meetings): add migration apply with clone, verify and lock-on-failure`

---

### Task 9: Skill docs, schema docs and sitting prep

**Files:**

- Modify: `skills/meeting-ingest/SKILL.md`, `skills/ingest/SKILL.md:46,111,201`, `skills/meeting-action-items/SKILL.md` (layout wording), `lib/agents-schema.md:44,551`, `docs/superpowers/specs/2026-11-09-meetings-date-hierarchy-design.md`
- Create: `docs/superpowers/specs/2026-11-09-meetings-vault-instructions.md` (the exact replacement text for the vault's `CLAUDE.md`/`AGENTS.md` meetings sections, so the sitting only pastes it)
- Not here: `.claude-plugin/plugin.json` and `CHANGELOG.md` move to the separate release PR (see "After the tasks").

**Interfaces:**

- Consumes: Task 2 CLI. The skill invokes it as `python3 "${CLAUDE_SKILL_DIR}/../../scripts/meetings.py"`, with the same `${CLAUDE_SKILL_DIR}` fallback note `meeting-action-items/SKILL.md:32` uses.

`meeting-ingest/SKILL.md` edits (spec "What changes" bullets):

- Description and intro: "skips meetings already in `meetings/`" and "writes one summary file plus a transcript per meeting under `meetings/YYYY/MM/DD/`".
- Reference Output: `meetings/2026/05/11/platform-standup.md` and `meetings/2026/05/11/platform-standup.transcript.md`.
- New Step 0: run `find /Users/ian.bartholomew/Documents/Work/meetings -maxdepth 1 -type d -name '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]-*'`. If it prints anything, **stop** and tell the user to run the meetings migration. Don't ingest anything.
- Step 4: for each candidate, `meetings.py find-uuid --vault <vault> <uuid>`; non-empty output means skip. Secondary check, only for meetings ingested before UUIDs: skip if `meetings/YYYY/MM/DD/<slug>.md` exists **and** has no `meeting_uuid` in its frontmatter. If it has a different UUID, it's a different meeting and goes ahead (the writer adds the suffix).
- Slug: as today, then transliterate to ASCII (`unicodedata.normalize("NFKD", s).encode("ascii", "ignore")`), lowercase, collapse runs of anything outside `[a-z0-9]` to `-`, trim `-`, fall back to `meeting` if empty.
- Steps 5b to 5e become one step. Compute `date_la` and `slug` as above; build the transcript body and summary body exactly as today (minus their frontmatter); build `metadata` as the union of today's `_metadata.json` fields and the summary frontmatter fields (`meeting`, `date`, `template`, `provider`, `source`); write `metadata` (JSON), the summary body and the transcript to three temp files under `$TMPDIR` with the Write tool, then run `meetings.py write --vault <vault> --date <date_la> --slug <slug> --meta-file ... --summary-file ... --transcript-file ...`. Delete the temp files after. Exit 2 means it was already ingested: report as skipped. Exit 4 means a same-day same-slug collision couldn't be resolved: report as FAILED with both UUIDs. Exit 3 means the migration lock is present: stop the whole run and tell the user. Exit 1 is a failure: report the meeting, the topic and the stderr message in the run summary as FAILED, and carry on with the next meeting. The transcript keeps its own frontmatter block (meeting, date, source, duration) as part of the `transcript` string.
- Step 6: links are `[[meetings/YYYY/MM/DD/<slug>]]`.
- Quick sanity check and Edge Cases: drop "folder exists" wording, since `meetings.py` handles collisions.

Spec edits (they record decisions made after approval):

- "Before the sitting": replace "release PR 1" with "PR 1 and the release PR are approved but unmerged; both merge at sitting step 5". Add: turn plugin auto-update off for `ian-bartholomew-lyt-assistant` (Claude) and disable `lyt-assistant@ian-bartholomew-lyt-assistant` in `~/.codex/config.toml`; both come back after the sitting. Add: commit the vault's outstanding changes, never stash them (882 dirty entries on 2026-11-09; a stash would hide files from the migration and bring legacy paths back on pop), so the migration commit holds only migration changes. Add: capture the recent Zoom UUIDs (spec step 10 input) before Claude is closed for the sitting. Replace "Delete the scratch copies afterwards" with "delete the scratch copies after PR 2's snippets are checked against them".
- "The sitting" step 1: also quit Codex (the app-server daemon included) and check `launchctl list | grep -i -e lyt -e codex` and `crontab -l` for scheduled jobs.
- "The sitting", new go/no-go before `--apply`: (a) `git -C <worktree> diff --stat <rehearsed SHA> -- scripts skills hooks lib` is empty and `git -C <worktree> status --porcelain` is empty (the worktree is where the apply runs), (b) the dry-run counts equal fresh `find`/`jq` derivations (the Task 10 Step 3 commands, against the live paths), (c) `dirty_files` is empty or each entry is accepted by Ian, (d) no refusal. Any no: abort. Abort means: Sync back on, auto-update and the Codex plugin stay off until the next attempt, PR 1, the release PR and PR 2 stay unmerged, nothing else to undo.
- "The sitting" step 4: "If the apply fails, open no Claude session, Codex or Obsidian until the restore commands have run. A 2.18.2 session would ignore the lock."
- "The sitting" step 8: commit only the paths in `plan.json` (`git add -- <paths>` from the plan, not `git add -A`).
- Rollback, new "after a successful apply" runbook: the restore commands are in `~/.local/share/lyt-assistant-migration/migration.log`. Anything written after the apply (new meetings, compiles) is lost by the swap; copy those files out of `<vault>.failed-<ts>` by hand. Code rollback: `git revert` the release and PR 1 merge commits on main, push, then `claude plugin update` (the marketplace installs main HEAD, so there's no version pin). Before sitting step 5, copy `~/.claude/plugins/cache/ian-bartholomew-lyt-assistant/lyt-assistant/2.18.2` to `~/.local/share/lyt-assistant-migration/plugin-2.18.2` in case the update prunes it. The downgrade can't be rehearsed without touching the live install; say so.
- Clones: Sync is switched off inside each clone. Recover recordings or memos with `cp` from the clone; never open a clone in Obsidian. The `.failed-<ts>` trees join the same 30-day cleanup reminder as the clones.
- Process check: `ps -axww`-based, catches the launching session and the desktop app.
- Interface: document the `meetings.py write`/`find-uuid` CLI and its exit codes (0 written, 2 already ingested, 3 locked, 4 collisions exhausted, 1 other), and that `plan.json` and `migration.log` live in `~/.local/share/lyt-assistant-migration/` (`--log-dir`).
- Replace "at the release tag" with "at the rehearsed SHA". Sitting step 5 order: copy the cache, merge PR 1, rebase and merge the release PR, diff `origin/main` against the rehearsed SHA, update the plugin.
- Baseline commands run the 2.18.2 scripts with `UV_PROJECT_ENVIRONMENT` set outside the plugin cache.
- Rollback, new "lock present, no FAILED or ABORTED line" runbook (the apply was killed hard): read the last `step=` line and the restore commands from `migration.log`, then run the restore commands as logged (they only name clones that finished, so they're safe from any step). If the log has no restore commands, the clones never finished and nothing was written: just `rm -f` the lock.
- Release: separate `chore(release): 3.0.0` PR; rolling back to 2.18.2 also drops #40.
- Backups: Time Machine has no destination (`tmutil destinationinfo`, 2026-11-09), and the vault repo has no remote. The clones on the same disk are the only backup. Ian accepted this risk on 2026-11-10; record it as accepted, not mitigated.

`2026-11-09-meetings-vault-instructions.md`: the before/after text for every vault `CLAUDE.md`/`AGENTS.md` passage that names `meetings/<date>-<slug>/`, `summary-default.md` or `_metadata.json` (find them with `grep -rn` on `~/Documents/Work/CLAUDE.md ~/Documents/Work/AGENTS.md`, read-only).

- [ ] **Step 1: Make the edits.**
- [ ] **Step 2: Verify no legacy layout text remains**

Run: `grep -rnE 'summary-default|_metadata\.json|transcript-zoom|meetings/\{?date|meetings/<date|YYYY-MM-DD-\*' skills lib scripts hooks --include=*.md --include=*.py --include=*.json`
Expected: no hits outside `scripts/meetings_migration.py`, `scripts/migrate-meetings-layout.py` and their tests (they read the legacy layout on purpose).

- [ ] **Step 3: Run the full suite** (both commands from Global Constraints). Expected: all PASS.
- [ ] **Step 4: Commit** `docs(meetings): document the year/month/day layout`

---

### Task 10: Local review and rehearsal on scratch clones

**Files:** none (verification only).

- [ ] **Step 1:** Run the `feature-dev:code-reviewer` agent on the branch diff against `origin/main`. Fix high-confidence findings (each in its own commit) or note why not.
This Claude session has `MEMORY_VAULT_DIR` set to the real vault, so every command below (migration included) gets `MEMORY_VAULT_DIR=<V> LYT_STATE_DIR=<S>` inline, and `--log-dir ~/.cache/lyt-rehearsal/log-<TS>`. Shell variables don't survive between Bash tool calls. Pick `TS` once in Step 2, then write every later command with the literal paths (`~/.cache/lyt-rehearsal/vault-20261109-153000`, not `$TS`), and pass `MEMORY_VAULT_DIR=... LYT_STATE_DIR=...` inline on each command that needs them. Below, `<V>` and `<S>` stand for those literal paths. If any step's check fails: stop, fix the code, re-run Step 1's review on the fix, delete the scratch copies, and start again from Step 2. The same holds for any code change after a passing rehearsal (review fixes included): re-run Steps 2 to 8 and Task 11 Step 3 at the new SHA, and replace the evidence in PR 1's description.

- [ ] **Step 2: Scratch clones.** Run `date +%Y%m%d-%H%M%S` and use the output as `TS`. Then `mkdir -p ~/.cache/lyt-rehearsal` (not `/tmp`, which macOS cleans out after a few days, and Task 11 needs these later), `cp -c -pR ~/Documents/Work ~/.cache/lyt-rehearsal/vault-<TS>` and `cp -c -pR ~/.local/share/lyt-assistant ~/.cache/lyt-rehearsal/state-<TS>`. Confirm `df ~/.cache ~/Documents` shows one volume. If not, stop and ask Ian (the copies would be full copies, not clones). Then set `"sync": false` in `~/.cache/lyt-rehearsal/vault-<TS>/.obsidian/core-plugins.json`, and never open the scratch vault in Obsidian. Record `git rev-parse HEAD` as the rehearsed SHA, and confirm `git status --porcelain` is empty.
- [ ] **Step 3: Old-code baseline on the scratch copies.** `OLD=~/.claude/plugins/cache/ian-bartholomew-lyt-assistant/lyt-assistant/2.18.2` (also written literally). Save each output to `~/.cache/lyt-rehearsal/baseline-<TS>/`:
  - `MEMORY_VAULT_DIR=<V> LYT_STATE_DIR=<S> UV_PROJECT_ENVIRONMENT=~/.cache/lyt-rehearsal/venv-<TS> uv run --directory <OLD> python <OLD>/scripts/compile-meetings.py --dry-run` (the venv override keeps `uv` from writing into the plugin cache; confirm `git -C <OLD> status` or a before/after `find <OLD> -newer` shows nothing new)
  - the same prefix for `<OLD>/scripts/compile.py --dry-run`
  - `python3 <OLD>/skills/meeting-action-items/meeting_action_items.py --vault <V> list --since 2000-01-01`
  - `jq -S .items <V>/.lyt-assistant/_action-item-state.json`
  - Expected counts, derived now rather than hardcoded: `find <V>/meetings -mindepth 1 -maxdepth 1 -type d | wc -l` (meetings), `find <V>/meetings -mindepth 1 -maxdepth 1 -type d '!' -exec sh -c 'ls "$1"/summary-*.md >/dev/null 2>&1' _ {} ';' -print | wc -l` (stubs), `jq '.meetings_ingested | length' <S>/state.json` (frozen hash total), and summaries/transcripts dropped from `find <V>/meetings -mindepth 2 -maxdepth 2 -name 'summary-*.md' ! -name summary-default.md` (each one in a folder that also has `summary-default.md` is a drop) and the same idea for second transcripts. Today those are 2 and 2.
  - Expected hash refreshes: the jq and grep pair from Step 4, saved to `~/.cache/lyt-rehearsal/baseline-<TS>/hash-refresh-expected.txt`.
  - Independent link baseline: `grep -rnE 'meetings/[0-9]{4}-[0-9]{2}-[0-9]{2}-|\[\[[0-9]{4}-[0-9]{2}-[0-9]{2}-' <V> --include=*.md --include=workspace.json > ~/.cache/lyt-rehearsal/baseline-<TS>/old-links.txt`.
  - UUIDs from the last 5 days of Zoom meetings (from the Zoom MCP, as meeting-ingest gets them), saved to `~/.cache/lyt-rehearsal/baseline-<TS>/recent-uuids.txt`.
  - First confirm `uv run --directory <OLD>` works in the cache dir and that the old `meeting_action_items.py --help` takes the same flags. If either doesn't, stop and ask Ian.
- [ ] **Step 4: Dry run.** `MEMORY_VAULT_DIR=<V> LYT_STATE_DIR=<S> python3 scripts/migrate-meetings-layout.py --vault <V> --state-dir <S> --log-dir ~/.cache/lyt-rehearsal/log-<TS>`. Expected: meetings and stubs equal the Step 3 counts, `frozen_hash_check` matched == total == the Step 3 total, summaries and transcripts dropped equal the Step 3 derivations, 0 action-item moves. Hash refreshes equal the Step 3 list of state entries whose source text names a legacy meeting path: `jq -r '(.ingested // {}, .daily_notes_ingested // {}) | keys[]' <S>/state.json`, kept where `grep -lE 'meetings/[0-9]{4}-[0-9]{2}-[0-9]{2}-' <V>/<path>` hits (save it as `hash-refresh-expected.txt` in Step 3). On 2026-11-09 that was `ingested/2026-05-11.md`, `ingested/2026-06-08.md` and `daily_notes_ingested/2026-07-09-Thursday.md`. Any difference: stop and report it to Ian.
- [ ] **Step 5: Prove the process check works.** `MEMORY_VAULT_DIR=<V> LYT_STATE_DIR=<S> python3 scripts/migrate-meetings-layout.py --vault <V> --state-dir <S> --log-dir ~/.cache/lyt-rehearsal/log-<TS> --check-preconditions` from this Claude session. Expected: exit 1, listing this session's parent `claude` PID (compare with `ps -o ppid= -p $$`), the `codex` app-server, and `Obsidian` if it's running. Confirm no lock, no new log line and no change under `<V>`.
- [ ] **Step 6: Apply.** `MEMORY_VAULT_DIR=<V> LYT_STATE_DIR=<S> python3 scripts/migrate-meetings-layout.py --vault <V> --state-dir <S> --log-dir ~/.cache/lyt-rehearsal/log-<TS> --apply --rehearsal`. Expected exit 0. Note the wall time.
- [ ] **Step 7: New-code checks.** Run the Step 3 commands from the checkout (`MEMORY_VAULT_DIR=<V> LYT_STATE_DIR=<S> uv run python scripts/compile-meetings.py --dry-run`, etc.). Diff against the baseline: the to-compile sets match, the action-item items are identical apart from planned moves, the pending keys match, and the meeting count matches (via `list_meetings`). Spot-check five rewritten links with `test -f`. Re-run the Step 3 link grep on `<V>`: every remaining hit must appear in `plan.json` `ignored` (transcripts, unknown IDs), and every Step 3 hit not remaining must appear in `rewrites`. Then run `python3 scripts/meetings.py find-uuid --vault <V> <uuid>` for each line of `recent-uuids.txt` that meeting-ingest has already ingested: each prints a path.
- [ ] **Step 8: Independent YAML check.** `uv run --with pyyaml python - <V>` with a short script that loads every `<V>/meetings/*/*/*/*.md` (not `*.transcript.md`) frontmatter with `yaml.safe_load` and compares each value with the same key in the clone's legacy `_metadata.json` and summary frontmatter (`<V>.pre-meetings-*`). Expected: 0 parse errors, 0 mismatches. Dates may come back as `datetime.date`; compare them as ISO strings.
- [ ] **Step 9: Plugin commands.** Confirm the exact `claude plugin update` command and the auto-update switch (`claude plugin --help`), and how Codex disables a plugin in `~/.codex/config.toml`. Write them into the spec's Rollback and Rollout sections and commit `docs(meetings): record plugin commands from rehearsal`.
- [ ] **Step 10: Keep the scratch copies.** Don't delete them yet: Task 11 Step 3 runs against them. Report Steps 4 to 8 results to Ian, quoting the counts and diff output.

---

## PR 2: dotfiles skills (worktree `~/.dotfiles/.claude/worktrees/meetings-date-hierarchy`, branch `meetings-date-hierarchy` from `origin/main`)

### Task 11: Dotfiles skills read the new layout

**Files** (under `stow-packages/claude/.claude/skills/`):

- Modify: `daily-standup/SKILL.md` (step 3, around :141-148), `meeting-section-extract/SKILL.md` (:31 topic filter, :36-45 loop, :94-103 example output), `end-of-day/SKILL.md` (:161 diagram, :297 subagent prompt)

**Interfaces:**

- Shared legacy check, pasted into each of the three skills right before its first meeting read:

```bash
VAULT="${VAULT:-$HOME/Documents/Work}"
if find "$VAULT/meetings" -maxdepth 1 -type d -name '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]-*' | grep -q .; then
  echo "Legacy meetings layout found. Run the meetings migration first."; exit 1
fi
```

- `daily-standup`: `day="$VAULT/meetings/${LOOKBACK_DATE//-//}"; if [ -d "$day" ]; then find "$day" -maxdepth 1 -type f -name '*.md' ! -name '*.transcript.md' | sort; fi` (absolute path, so it works from any working directory; the `if` guard means a day with no meetings prints nothing and exits 0; a bare `[ -d ] &&` would exit 1); the title comes from the filename stem.
- `meeting-section-extract`: resolve each date in range to `$VAULT/meetings/YYYY/MM/DD/` with the same `-d` guard; the summary files are `*.md` minus `*.transcript.md`; the topic filter matches the filename stem; example output headers become `=== meetings/2026/05/28/platform-standup.md ===`.
- `end-of-day`: the diagram says `meetings/YYYY/MM/DD/`. The prompt says "pulls ... into `~/Documents/Work/meetings/YYYY/MM/DD/<slug>.md`" and "list of new summary paths".

- [ ] **Step 1:** `git -C ~/.dotfiles fetch origin`, then create the worktree from `origin/main`.
- [ ] **Step 2: Make the edits.**
- [ ] **Step 3: Verify**

Run: `grep -nE 'meetings/\$LOOKBACK_DATE-|meetings/<date|summary-default|summary-\*|date-slug' daily-standup/SKILL.md meeting-section-extract/SKILL.md end-of-day/SKILL.md`
Expected: no hits.

Then run the `daily-standup` and `meeting-section-extract` bash snippets by hand with `VAULT=~/.cache/lyt-rehearsal/vault-<TS>` (the literal Task 10 path, `~` expanded), from a different working directory such as `~`. They list summaries for a known date and print nothing (exit 0) for an empty date. The legacy check fires with `VAULT` unset (the live vault is still legacy).

- [ ] **Step 4: Commit** `feat(skills): read meetings from the year/month/day layout`. Push, open the PR, run `pr-gate`, and leave it unmerged (it merges during the sitting).
- [ ] **Step 5: Clean up the scratch copies.** `rm -rf ~/.cache/lyt-rehearsal/vault-<TS> ~/.cache/lyt-rehearsal/state-<TS> ~/.cache/lyt-rehearsal/vault-<TS>.pre-meetings-* ~/.cache/lyt-rehearsal/state-<TS>.pre-meetings-* ~/.cache/lyt-rehearsal/baseline-<TS> ~/.cache/lyt-rehearsal/log-<TS> ~/.cache/lyt-rehearsal/venv-<TS>` (literal paths; check each with `ls -d` first).

---

## After the tasks

1. **Gate: auto-updates off.** Ian turns plugin auto-update off for `ian-bartholomew-lyt-assistant` (via `/plugin` marketplace settings) and disables `lyt-assistant@ian-bartholomew-lyt-assistant` in `~/.codex/config.toml`. Verify with `jq '."ian-bartholomew-lyt-assistant".autoUpdate' ~/.claude/plugins/known_marketplaces.json` (must print `false`) and `grep -A1 'lyt-assistant@ian-bartholomew-lyt-assistant"]' ~/.codex/config.toml` (must show `enabled = false`), quoting both outputs. Nothing merges until both hold.
2. **PR 1** goes up after Task 10 and Task 11 Step 3 pass. The description carries an evidence block: the quoted output of both test commands, the rehearsed SHA, the Task 10 Step 4 counts, the Step 7 diffs and link reconciliation, the Step 8 YAML check result and the apply wall time. There's no CI in this repo, so `pr-gate` only confirms there are no checks; the evidence block plus Ian's review is the gate. Ian approves it; it stays **unmerged** until sitting step 5.
3. **Release PR** `chore(release): 3.0.0`, matching `ee95273`, touching only those two files: `.claude-plugin/plugin.json` `"version": "3.0.0"` and `CHANGELOG.md` `## 3.0.0 (<release date>)` (breaking layout change, run `scripts/migrate-meetings-layout.py` once before updating, pointing at the spec; migration lock; Codex transcript extraction #40). Also unmerged until sitting step 5. The marketplace installs main HEAD from GitHub, so keeping both unmerged is what keeps 3.0.0 off every install while the vault is legacy.
4. Everything from there follows the spec's "Before the sitting" and "The sitting" steps, which Ian runs, with the go/no-go check before `--apply`. The apply runs from this worktree at the rehearsed SHA. At step 5: copy the 2.18.2 cache aside, merge PR 1, rebase the release PR on the new main and merge it, `git fetch origin`, confirm `git diff <rehearsed SHA> origin/main -- scripts skills hooks lib` is empty, then update the plugin. A non-empty diff: stop before the update. After a failed apply, no Claude session, Codex or Obsidian opens until the restore commands have run.
5. The new ingest path first runs for real at sitting step 9. If it writes a duplicate, delete the new files; nothing else has changed.
6. After the sitting: turn Claude auto-update back on. Re-enable the Codex plugin only after spec step 10 passes on every device: refresh Codex's marketplace clone to 3.0.0 first, confirm its cached `plugin.json` says `3.0.0`, then set `enabled = true`. Verify both with the same commands as item 1.

Nothing in this plan touches `~/Documents/Work` or `~/.local/share/lyt-assistant` directly.
