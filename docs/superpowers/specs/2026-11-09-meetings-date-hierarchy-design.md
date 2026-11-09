# Meetings date hierarchy

Move the vault's meetings from one flat folder per meeting to a year/month/day tree with one summary file per meeting.

## Why

`meetings/` holds 298 folders named `YYYY-MM-DD-<slug>/` side by side. Ian finds meetings by clicking through the Obsidian sidebar by date, and that flat list is now too long to scan. A `YYYY/MM/DD/` tree keeps every level short.

Ian browses by date, not by name. Repeated filenames across days (`platform-standup.md` in many day folders) are fine.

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

## Non-goals

- Supporting both layouts at once. Code handles the new layout only.
- Changing summary content, templates or the action-item format.
- Re-ingesting anything from Zoom.
- Fixing links that are already broken today (see "old path" below).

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
- `scripts/compile-meetings.py`:
  - Source paths in the prompt (`meetings/{dir}/summary-*.md`, `meetings/{dir}/`) become the new summary path.
  - `--meeting <id>` keeps taking `YYYY-MM-DD-<slug>`.
  - It skips stub summaries (nothing after the frontmatter).
- `skills/meeting-action-items/meeting_action_items.py`: the scan walks the tree and filters by the date taken from the path. It keeps writing `meeting_dir` as the meeting ID, and the display label is unchanged. Update the tests and the fixture vault.
- `skills/meeting-ingest/SKILL.md`:
  - New first step: **stop** if any legacy `meetings/YYYY-MM-DD-*` folder exists, and tell the user to run the migration. This guards against the duplicate re-ingest anti-goal.
  - Step 4 dedup reads `meeting_uuid` from summary frontmatter across `meetings/*/*/*/*.md`. The old secondary check, which matched on folder name, becomes a check on meeting ID.
  - Step 5b computes `meetings/{YYYY}/{MM}/{DD}/{slug}.md`.
  - Steps 5c to 5e write one summary file (frontmatter merged) plus `<slug>.transcript.md`.
  - The Step 6 report links each meeting by its full summary path, not `[[folder-name]]` (my call: the bare form never resolved in Obsidian).
- `skills/ingest/SKILL.md`, `skills/meeting-action-items/SKILL.md`, `lib/agents-schema.md`: update the layout descriptions and examples.
- New `scripts/migrate-meetings-layout.py` (below), with tests against a fixture vault that covers every case above: two summaries, two transcripts, no summary, other template name, raw/ links, and a dangling link.
- Version bump and CHANGELOG entry. The change only takes effect after a release and a plugin update.

### Dotfiles skills (`~/.dotfiles/stow-packages/claude/.claude/skills/`)

- `daily-standup/SKILL.md:144`: the lookback glob becomes `meetings/YYYY/MM/DD/*.md`, excluding `*.transcript.md`.
- `meeting-section-extract/SKILL.md`: the loop at :39 and the examples at :96 and :101 move to the new paths.
- `end-of-day/SKILL.md`: the layout text in the diagram (:161) and in the meeting-ingest subagent prompt (:297).

### Vault docs

- `~/Documents/Work/CLAUDE.md` and `AGENTS.md`: the "Meeting Notes" section (:110) and the `meetings/` row in the folder table (:28).

## Migration script

`scripts/migrate-meetings-layout.py`. The default is a dry run that prints the full plan: per-meeting moves, every file dropped, link rewrites per file, state entries refreshed, and references left alone with the reason. `--apply` does it.

### What counts as an old path

A reference is "old" only if it names a folder that actually exists in the legacy layout. These match that test:

- `meetings/<id>/summary-<anything>.md`, and the same without `.md` (the wikilink form);
- `meetings/<id>/transcript-<anything>.md`;
- `meetings/<id>/` and `meetings/<id>`;
- a bare `[[<id>]]` or `[[<id>|label]]`.

Each is rewritten to the new summary path (or the transcript path, for transcript links). Links to a dropped file (a kickoff summary, a medium transcript) point at the kept summary or transcript. If a `compiled_from` list ends up with the same path twice, collapse the duplicates.

Strings that look like old paths but name no real folder are left alone and listed in the dry run. Examples: the already-dangling `wiki/_log.md:7385` link to `2026-09-28-interview-debrief-henry-canivel`, glob mentions like `meetings/2026-07-30-*/`, and test-fixture paths in `docs/superpowers/plans/`. They don't count against verification.

Scope: every `.md` file in the vault outside `meetings/`, including `raw/`, plus `.obsidian/workspace.json`.

### Steps (`--apply`)

1. Refuse to run if no legacy folders exist, if `meetings/YYYY/` folders already exist, or if Obsidian is running (`pgrep -x Obsidian`). An open Obsidian can rewrite `.obsidian/workspace.json` and re-index during the move.
2. Check that the backup location has room for the archive: about 1.9 GB today, since the recordings don't compress. Then back up `meetings/`, `.lyt-assistant/_action-item-state.json`, `~/.local/share/lyt-assistant/state.json` and every file the link rewrite will touch into one timestamped archive under `~/.local/share/lyt-assistant/backups/`. Stop if the backup fails. The archive is the only remaining copy of the recordings.
3. Build the whole new tree in a staging folder, `meetings/.migrating/`.
4. Verify the staging tree:
   - every legacy folder has exactly one summary in it;
   - every summary parses as YAML frontmatter;
   - `meeting_uuid` is present wherever the old metadata had one;
   - the `date` and `source` from metadata and from the summary agree (they do today; stop on any conflict).
5. Write the link rewrites and the state-hash refreshes.
6. Move the staging tree into place and delete the legacy folders.
7. Verify that no old path remains anywhere in scope.

If anything fails at steps 3 to 7, roll back and exit non-zero:
- delete `meetings/.migrating/` and any `meetings/YYYY/` folders;
- restore `meetings/` from the archive;
- restore every touched file and both state files. The vault then ends up exactly as it started. `--rollback <archive>` does the same restore by hand.

## Rollout order

Do this in one sitting, with no `/start-of-day` or `/end-of-day` run in between:

1. Merge and release lyt-assistant (PR 1), then update the plugin.
2. Merge the dotfiles skill changes (PR 2). Merge this only after the plugin update, never before, because the dotfiles skills assume the new layout.
3. Close Obsidian, run the dry run, review it, then run `--apply`.
4. Reopen Obsidian and spot-check a few days and a few wiki links.

The legacy-folder guard in `meeting-ingest` covers the case where step 3 gets skipped.

## Left to the builder

- Frontmatter key order when merging. Keep the existing summary keys and add the metadata keys unchanged.
- YAML library: whatever the repo already uses or the standard library allows.
- Exact regexes for the link rewrite, as long as step 7 proves no old path remains.
- Vault git: about 45 meeting files are tracked. The migration doesn't commit. Ian commits the vault himself.
