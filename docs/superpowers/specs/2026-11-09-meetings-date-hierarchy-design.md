# Meetings date hierarchy

Move the vault's meetings from one flat folder per meeting to a year/month/day tree with one summary file per meeting.

## Why

`meetings/` holds 298 folders named `YYYY-MM-DD-<slug>/` side by side. Ian finds meetings by clicking through the Obsidian sidebar by date, and that flat list is now too long to scan. A `YYYY/MM/DD/` tree keeps every level short.

Ian browses by date, not by name. Repeated filenames across days (`platform-standup.md` in many day folders) are fine. The alternative was date-prefixed filenames (`.../09/2026-11-09-platform-standup.md`): unique names in Cmd+O, search and the graph, at the cost of a redundant date in the sidebar. Ian considered it and chose plain names.

## Target layout

```
meetings/
  2026/
    11/
      09/
        platform-standup.md             summary + all metadata in frontmatter
        platform-standup.transcript.md  transcript
```

- The summary file is the meeting. Its frontmatter holds every field from `_metadata.json` plus the summary's existing frontmatter (`meeting`, `date`, `template`, `provider`, `source`). `_metadata.json` goes away.
- One summary per meeting:
  - Where a folder has `summary-default.md`, that's the one kept.
  - Two folders (`2026-04-06-load-perf-environment-kickoff`, `2026-04-08-rashif-load-testing`) also have a `summary-project_kickoff.md`. That second summary is dropped (Ian's decision).
  - A folder whose only summary is another template (`summary-standup.md`, `summary-sprint_planning.md`, `summary-brainstorming.md`) keeps that one.
- One transcript per meeting, named `<slug>.transcript.md`. Two folders have two transcripts (`2026-04-08-rashif-load-testing`, `2026-04-14-karpenter`). They keep the `transcript-openai_whisper-large-v3-*` file and drop `transcript-medium.md` (my call: the larger model is the more accurate transcript).
- Recordings (`recording.flac`, `.mp3`, `.wav`, 1.8 GB), dropped transcripts, dropped summaries and every `memos.md` are deleted. That includes the one non-empty memo, `2026-04-29-cicd-onboarding/memos.md` (Ian's decision). All of it survives in the backup.
- A meeting with a transcript but no summary (7 today) gets a stub `<slug>.md` that holds only frontmatter, so every meeting still has one file to click.
- Same-day name collisions keep the existing rule: append `-{first 8 chars of meeting_uuid, dashes removed, lowercased}` to the slug. No collisions exist today.

The local recorder that produced the 39 Mar to May meetings (`provider: lmstudio`) is retired. Only `meeting-ingest` writes meetings now.

## Meeting identity stays `YYYY-MM-DD-<slug>`

Code that needs a meeting ID derives it from the path: `meetings/2026/11/09/platform-standup.md` gives `2026-11-09-platform-standup`. That's the same string as today's folder name. So these keys need no rewrite:

- `.lyt-assistant/_action-item-state.json`: 407 items keyed `<meeting_dir>::<hash>`, with a `meeting_dir` field. The hash is over the action-item text. `meeting_action_items.py` already reads `summary-default.md` first, and that's the summary that survives, so the item hashes don't change.
- `~/.local/share/lyt-assistant/state.json` → `meetings_ingested`: 33 entries keyed by folder name.

## Compile hashes must be refreshed

`compile-meetings.py` and `compile.py` decide what to recompile by comparing a stored hash with the file's current hash. The migration edits files that have already been compiled, so without a refresh they'd all recompile and spend API money again. The affected entries in `state.json`:

- `meetings_ingested[*].hash`: `meeting_hash` covers every `summary-*.md` in the folder. The new summary differs because of the merged frontmatter, the new name and the dropped kickoff summary.
- `ingested["2026-05-11.md"]`, `ingested["2026-06-08.md"]` and `daily_notes_ingested["2026-07-09-Thursday.md"]` are `raw/` files whose links get rewritten. `raw/daily/2026-11-02.md` gets rewritten too, but it hasn't been compiled, so there's nothing to refresh.

The rule for each entry: if the stored hash equals the hash of the file **before** migration, store the hash of the file after migration. If they didn't match (the file had already changed since its last compile), leave the entry alone so it still recompiles, as it would today. Today all 33 meeting hashes match.

## Goals

- New meetings are written in the new layout.
- All 298 existing meetings are migrated in one pass, after a full backup.
- Every reader works against the new layout.
- Links into meetings from anywhere in the vault keep resolving.

### Definition of done

All of these pass on the real vault after `--apply`. Each is a command whose output gets compared to the value captured before migration:

- `compile-meetings.py --dry-run` and `compile.py --dry-run` report nothing to compile (or exactly what they reported before).
- `meeting_action_items.py` lists the same set of pending item keys as before.
- Meeting count is 298 before and 298 after. Every kept transcript is byte-identical to its source.
- Every rewritten link resolves to a file that exists.

## Non-goals

- Supporting both layouts at once. Code handles the new layout only.
- Changing summary content, templates or the action-item format.
- Re-ingesting anything from Zoom.
- Fixing links whose target folder doesn't exist (see "old path" below). Bare `[[<id>]]` links to real meetings *are* rewritten. They never resolved, but their target is unambiguous.

## Anti-goals (a failure even if the files move)

- Already-triaged action items come back up for triage.
- `compile-meetings.py` or `compile.py` recompiles something it has already compiled.
- Wiki `compiled_from` entries or `[[meetings/...]]` wikilinks break.
- `/end-of-day` re-ingests the last 5 days of Zoom meetings as duplicates because dedup can't see the migrated ones.
- A failed migration leaves the vault half-migrated.

## What changes

### lyt-assistant

- `scripts/utils.py` meeting helpers. Today they're `list_meeting_dirs`, `list_meeting_summaries`, `read_meeting_metadata` and `meeting_hash`. Replace them with helpers that:
  - list summary files under `meetings/YYYY/MM/DD/`, excluding `*.transcript.md`;
  - derive the meeting ID from the path;
  - read metadata from frontmatter;
  - hash the summary file.

  `compile-meetings.py` and `meeting_action_items.py` both use these helpers instead of walking directories themselves.

  Add two more helpers that become the only way meetings get written and found: `write_meeting()` (filename, collision suffix, merged frontmatter) and `find_meeting_by_uuid()`. Expose both through a small CLI, `scripts/meetings.py`. The migration script and `meeting-ingest` both go through it, so they produce identical files and dedup doesn't parse YAML in shell.

  The listing helper raises a clear error if any legacy `meetings/YYYY-MM-DD-*` folder exists. Every Python reader then stops loudly on an unmigrated vault instead of quietly finding zero meetings.
- `scripts/compile-meetings.py`:
  - Source paths in the prompt (`meetings/{dir}/summary-*.md`, `meetings/{dir}/`) become the new summary path.
  - `--meeting <id>` keeps taking `YYYY-MM-DD-<slug>`.
  - It skips stub summaries (nothing after the frontmatter).
- `skills/meeting-action-items/meeting_action_items.py`: the scan walks the tree and filters by the date taken from the path. It keeps writing `meeting_dir` as the meeting ID, and the display label is unchanged. It never advances `last_run` when the legacy-folder error fires. Today `apply` sets `last_run` (line 489) even when it saw zero meetings, which would make the next window skip recent meetings. Update the tests and the fixture vault.
- `skills/meeting-ingest/SKILL.md`:
  - New first step: **stop** if any legacy `meetings/YYYY-MM-DD-*` folder exists, and tell the user to run the migration. This guards against the duplicate re-ingest anti-goal.
  - Step 4 dedup calls `scripts/meetings.py find-uuid`. The old secondary check, which matched on folder name, becomes a check on meeting ID.
  - Steps 5b to 5e call `scripts/meetings.py write`, which picks the path (`meetings/{YYYY}/{MM}/{DD}/{slug}.md`) and writes one summary file (frontmatter merged) plus `<slug>.transcript.md`.
  - The Step 6 report links each meeting by its full summary path, not `[[folder-name]]` (my call: the bare form never resolved in Obsidian).
- `skills/ingest/SKILL.md`, `skills/meeting-action-items/SKILL.md`, `lib/agents-schema.md`: update the layout descriptions and examples.
- New `scripts/migrate-meetings-layout.py` (below), with tests against a fixture vault that covers every case above: two summaries, two transcripts, no summary, other template name, raw/ links, and a dangling link.
- Version bump and CHANGELOG entry. The change only takes effect after a release and a plugin update.
- A follow-up release about 30 days after the migration removes `migrate-meetings-layout.py`, the legacy-folder errors and guards, and the vendored legacy helpers.

### Dotfiles skills (`~/.dotfiles/stow-packages/claude/.claude/skills/`)

Each skill that reads meetings first checks for legacy `meetings/YYYY-MM-DD-*` folders and stops with "run the meetings migration" if any exist.

- `daily-standup/SKILL.md:144`: the lookback glob becomes `meetings/YYYY/MM/DD/*.md`, excluding `*.transcript.md`.
- `meeting-section-extract/SKILL.md`: the loop at :39 and the examples at :96 and :101 move to the new paths.
- `end-of-day/SKILL.md`: the layout text in the diagram (:161) and in the meeting-ingest subagent prompt (:297).

### Vault docs

- `~/Documents/Work/CLAUDE.md` and `AGENTS.md`: the "Meeting Notes" section (:110) and the `meetings/` row in the folder table (:28).

## Migration script

`scripts/migrate-meetings-layout.py`. It's run from the lyt-assistant checkout (`uv run python scripts/migrate-meetings-layout.py`), not from the plugin cache, so it doesn't depend on which plugin version is installed.

The default is a dry run. It starts with summary counts, each next to its expected value, so the plan can be judged at a glance. The expected values today are: 298 meetings moved, 2 summaries dropped, 2 transcripts dropped, 7 stubs written, about 250 link rewrites, 36 state hashes refreshed, plus a count of ignored references. After the counts come the details: per-meeting moves, every file dropped, link rewrites per file, state entries refreshed, and ignored references with the reason. The dry run is also saved as `plan.json` next to the backup. `--apply` does it.

### Frozen legacy helpers

The same release replaces `meeting_hash` and `read_meeting_metadata` in `utils.py`, but the migration needs the old behavior to compute "before" hashes: `meeting_hash` hashes the concatenation of every `summary-*.md`, sorted by name. The script carries its own frozen copies of both. A test checks that, on a fixture copied from real state, the frozen `meeting_hash` reproduces the hashes stored in `state.json`.

### What counts as an old path

Before anything changes, the script snapshots every legacy meeting ID and builds the full old-to-new path map. It saves both in the journal (below). A reference is "old" only if it names an ID in that snapshot. These match:

- `meetings/<id>/summary-<anything>.md`, and the same without `.md` (the wikilink form);
- `meetings/<id>/transcript-<anything>.md`;
- `meetings/<id>/` and `meetings/<id>`;
- a bare `[[<id>]]` or `[[<id>|label]]`.

Each is rewritten to the new summary path (or the transcript path, for transcript links). Links are written as full vault paths, so they resolve whatever Obsidian's link-format setting is. Headings and block anchors (`#...`, `^...`) are kept. Links to a dropped file (a kickoff summary, a medium transcript) point at the kept summary or transcript. If a `compiled_from` list ends up with the same path twice, collapse the duplicates.

Strings that look like old paths but name no ID in the snapshot are left alone and listed in the dry run. Examples: the already-dangling `wiki/_log.md:7385` link to `2026-09-28-interview-debrief-henry-canivel`, glob mentions like `meetings/2026-07-30-*/`, and test-fixture paths in `docs/superpowers/plans/`. They don't count against verification.

Scope: every `.md` file in the vault, including `raw/` and the meeting files themselves (summaries can link to other meetings), plus `.obsidian/workspace.json`.

### Steps (`--apply`)

1. **Preconditions.** Refuse to run if:
   - no legacy folders exist, or `meetings/YYYY/` folders already exist;
   - a journal from an earlier run exists (a partial run: tell the user to run `--rollback`);
   - Obsidian is running (`pgrep -x Obsidian`);
   - a compile, flush or action-items process is running.

   Then take a lock file in the state dir for the whole run.
2. **Backup.** Check that there's room for the archive (about 1.9 GB today, since the recordings don't compress). Archive `meetings/`, `.lyt-assistant/_action-item-state.json`, `~/.local/share/lyt-assistant/state.json` and every file the link rewrite will touch into one timestamped archive under `~/.local/share/lyt-assistant/backups/`. Then verify it: list it, compare a SHA-256 of every archived file with the original, and test-extract it to a temp dir. Stop if any check fails. The archive is the only remaining copy of the recordings outside Obsidian Sync's version history. It's kept until Ian deletes it, and the final report reminds him to after 30 days.
3. **Journal.** Write `journal.json` next to the archive: the ID snapshot, the path map, the list of files to be touched with their pre-migration SHA-256, and the step reached. Update it after each step.
4. **Stage.** Build the whole new tree in `meetings/.migrating/`.
5. **Verify the stage:**
   - 298 legacy IDs map to 298 staged summaries;
   - every summary parses as YAML frontmatter;
   - `meeting_uuid` is present wherever the old metadata had one;
   - the `date` and `source` from metadata and from the summary agree (they do today; stop on any conflict);
   - every staged transcript is byte-identical to its source.
6. **Rewrite.** Write the link rewrites and the state-hash refreshes. State files are written atomically (write a temp file, then rename).
7. **Promote.** Move the staging tree into place and delete the legacy folders.
8. **Verify the result:**
   - no reference to any snapshot ID remains in scope;
   - every rewritten link resolves to an existing file;
   - every key in `meetings_ingested` and the action-item state maps to an existing meeting.

   On success, write the final report (counts, plus the backup path and its delete-after date) and remove the journal.

### Rollback

If anything fails at steps 4 to 8, roll back automatically and exit non-zero:

- delete `meetings/.migrating/` and any `meetings/YYYY/` folders;
- restore `meetings/` from the archive;
- restore every touched file and both state files.

The vault then ends up exactly as it started.

`--rollback` does the same by hand, from the journal. It's for a crash or kill that skipped the automatic rollback, or for changing your mind soon after. It refuses if either state file, or any meeting under `meetings/YYYY/`, has changed since the migration (compared with the hashes in the journal and report), because restoring would wipe out work done since. `--rollback --force` overrides that refusal.

Code rollback: reinstall lyt-assistant 2.18.x (`claude plugin` at that version), then `git revert` the dotfiles skill change. New-layout code against an old-layout vault stops loudly, thanks to the legacy-folder errors, so nothing silently skips meetings while this happens.

### Tests

Run against a fixture vault that covers every case above: two summaries, two transcripts, no summary, another template name, raw/ links, links inside meeting files, anchors, a dangling link, and a bare `[[<id>]]`. Add failure-injection tests that make steps 4, 6 and 7 fail, and a test for a leftover journal. Each must end with the vault byte-identical to the start, or with step 1 refusing and pointing at `--rollback`.

## Rollout order

The whole sequence takes about an hour, and runs in one sitting with no `/start-of-day` or `/end-of-day` in between. `wiki-health` only runs Mondays at 09:00.

0. **Rehearse.** Make an APFS clone of the vault and the state dir (`cp -c -R`), point `LYT_STATE_DIR` and the vault path at the clone, and run `--apply` plus every check in "Definition of done" there. Fix anything it finds before touching the real vault.
1. **Checkpoint.** Commit the vault in git. The vault already has unrelated uncommitted changes, so this is a checkpoint commit, not a clean-tree gate. `git mv` isn't needed, because git detects the renames.
2. **Pause sync.** The vault syncs through Obsidian Sync. Close Obsidian on every other device (phone included) once it has finished syncing, so none of them pushes the old layout back. Then close desktop Obsidian.
3. **Ship code.** Merge and release lyt-assistant (PR 1), then update the plugin. Merge the dotfiles skill changes (PR 2), then `git pull` in `~/.dotfiles` (stow symlinks make that live). `~/.dotfiles` currently has uncommitted changes on `main`, so stash or commit those first. Only merge PR 2 after the plugin update.
4. **Migrate.** Run the dry run, check the counts against the expected values, then run `--apply`. Do this right after step 3, so the plugin and the vault are out of step for minutes, not hours.
5. **Verify.** Run every check in "Definition of done" and compare with the before values.
6. **Vault docs.** Update the "Meeting Notes" section and the folder table in the vault's `CLAUDE.md` and `AGENTS.md`, then commit the vault.
7. **Resume sync.** Open desktop Obsidian, let it finish syncing, then open it on the other devices.

## Left to the builder

- Frontmatter key order when merging. Keep the existing summary keys and add the metadata keys unchanged.
- YAML library: whatever the repo already uses or the standard library allows.
- Exact regexes for the link rewrite, as long as step 8 proves no old reference remains and every rewritten link resolves.
