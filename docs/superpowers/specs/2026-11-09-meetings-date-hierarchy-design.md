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
- Recordings (`recording.flac`, `.mp3`, `.wav`, 1.8 GB), dropped transcripts, dropped summaries and every `memos.md` are deleted. That includes the one non-empty memo, `2026-04-29-cicd-onboarding/memos.md` (Ian's decision). All of it survives in the pre-migration clone (see Rollback).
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
- All 298 existing meetings are migrated in one pass, after the vault and state dir are cloned.
- Every reader works against the new layout.
- Links into meetings from anywhere in the vault keep resolving.

### Definition of done

Baselines are captured with the old 2.18.x code before anything ships (Rollout step 1). After `--apply`, the same commands run with the new code, and each result must match:

- `compile-meetings.py --dry-run` and `compile.py --dry-run` report the same to-compile set as the baseline (nothing new).
- `meeting_action_items.py list --since 2000-01-01` returns the same set of pending item keys as the baseline. That covers every meeting, not just the last-run window.
- The meeting count is the same before and after, and every kept transcript is byte-identical to its source.
- Every rewritten link resolves to an existing file.
- One real `meeting-ingest` run on the new layout finds no duplicates of migrated meetings.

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
- `scripts/flush.py` and `scripts/compile.py` exit straight away if the migration lock file (`<state dir>/migration.lock`) exists. That stops the session-end and pre-compact hooks (which spawn `flush.py`, which spawns `compile.py`) from writing `state.json` mid-migration.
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

`scripts/migrate-meetings-layout.py`. It's run from the lyt-assistant checkout in a plain terminal (not inside a Claude session, whose hooks would fire). It doesn't depend on the installed plugin version.

`--vault` and `--state-dir` are required flags with no defaults, so a rehearsal can never touch the real vault by accident. The script also refuses to run if `MEMORY_VAULT_DIR` or `LYT_STATE_DIR` is set to something other than those flags.

Every run starts with a pre-scan that computes the expected counts from the vault itself: meetings, summaries and transcripts dropped, stubs, link rewrites per file, state hashes to refresh, and ignored references. The dry run (the default) prints those counts first, then the details, and saves the whole plan as `plan.json` in `<state dir>/migration/`. `--apply` recomputes the plan and refuses if it differs from the saved `plan.json`, so what runs is exactly what was reviewed. Each run appends to `<state dir>/migration/migration.log`.

### Frozen legacy helpers

The same release replaces `meeting_hash` and `read_meeting_metadata` in `utils.py`, but the migration needs the old behavior to compute "before" hashes: `meeting_hash` hashes the concatenation of every `summary-*.md`, sorted by name. The script carries its own frozen copies of both. A test checks that, on a fixture copied from real state, the frozen `meeting_hash` reproduces the hashes stored in `state.json`.

### What counts as an old path

The pre-scan snapshots every legacy meeting ID and builds the full old-to-new path map. A reference is "old" only if it matches one of these patterns **and** names an ID in that snapshot:

- `meetings/<id>/summary-<anything>.md`, and the same without `.md` (the wikilink form);
- `meetings/<id>/transcript-<anything>.md`;
- `meetings/<id>/` and `meetings/<id>`;
- a bare `[[<id>]]` or `[[<id>|label]]`.

Each is rewritten to the new summary path (or the transcript path, for transcript links), written as a full vault path so it resolves whatever Obsidian's link-format setting is. Headings and block anchors (`#...`, `^...`) are kept when the target file has them. A link redirected from a dropped file (a kickoff summary, a medium transcript) to the kept one loses any anchor the kept file doesn't have, and the dry run lists each one. If a `compiled_from` list ends up with the same path twice, collapse the duplicates.

Left alone, and listed in the dry run as ignored: strings that name no snapshot ID (the already-dangling `wiki/_log.md:7385` link, glob mentions like `meetings/2026-07-30-*/`, test-fixture paths in `docs/superpowers/plans/`), and bare IDs in prose that aren't links (for example `(2026-08-17-platform-standup` in `_log.md`).

Scope: every `.md` file in the vault, including `raw/` and the meeting files themselves (summaries can link to other meetings), plus `.obsidian/workspace.json`. The vault has no `.canvas` files, and no other `.obsidian` file references meetings.

### Steps (`--apply`)

1. **Preconditions.** Refuse to run if:
   - no legacy folders exist, or `meetings/YYYY/` folders already exist;
   - Obsidian is running (`pgrep -x Obsidian`);
   - a `flush.py`, `compile.py` or `compile-meetings.py` process is running (`pgrep -f`);
   - the clone from Rollout step 2 doesn't exist next to the vault.

   Then create `<state dir>/migration.lock` for the rest of the run. `flush.py` and `compile.py` honor it.
2. **Write.** In place, write every new summary and transcript in its final form, with the link rewrites inside them already applied. Rewrite links in every other in-scope file. Delete the legacy folders.
3. **Verify the files:**
   - the meeting count matches the pre-scan;
   - every summary parses as YAML frontmatter;
   - every metadata field from `_metadata.json` and the old summary frontmatter is present with an equal value;
   - every summary body is unchanged apart from link rewrites;
   - every kept transcript is byte-identical to its source;
   - rewrites done equal rewrites planned, and every rewritten link resolves to an existing file;
   - no reference matching the patterns above names a snapshot ID.
4. **Refresh hashes.** Compute the refreshed state hashes from the final bytes. Write `state.json` atomically (temp file, then rename). Check that every key in `meetings_ingested` and the action-item state maps to an existing meeting.
5. **Finish.** Write the report (counts, clone paths) to the migration log and remove the lock.

On any failure the script stops, removes the lock, and prints the exact commands to restore from the clone. It never tries to repair a partial state itself.

### Rollback

Rollout step 2 makes APFS clones (`cp -c -R`) of the vault and the state dir before `--apply`: `~/Documents/Work.pre-meetings-<ts>` and `~/.local/share/lyt-assistant.pre-meetings-<ts>`. Clones are instant and byte-exact, and they take no extra space until files diverge. They also hold the recordings.

To roll back, swap each clone into place with two `mv` commands each (current → `.failed-<ts>`, clone → original name). The script prints these on failure, and the doc for the rollout lists them too. Rollback is meant for the same sitting. Restoring days later would throw away notes, compiles and triage done since, so after that point fix forward instead.

Code rollback: reinstall lyt-assistant 2.18.2, and confirm the exact `claude plugin` command during the rehearsal. Then `git revert` the dotfiles skill change. New-layout code against an old-layout vault stops loudly, thanks to the legacy-folder errors, so nothing silently skips meetings in between.

The clones are deleted by hand after 30 days. A Todoist reminder is created as part of the rollout.

### Tests

Run against a fixture vault that covers: two summaries, two transcripts, no summary, another template name, `raw/` links, links inside meeting files, anchors (kept and dropped), a dangling link, a bare `[[<id>]]`, and a bare ID in prose. Also test that each precondition refuses, that `--apply` refuses a changed plan, and that the frozen `meeting_hash` reproduces real stored hashes.

## Rollout order

The whole sequence takes about an hour, in one sitting from a plain terminal, with no `/start-of-day` or `/end-of-day` in between.

0. **Rehearse.** Clone the vault and the state dir (`cp -c -R`) to scratch paths, then run with every override pointed at the scratch copies:

   ```
   export MEMORY_VAULT_DIR=<scratch vault> LYT_STATE_DIR=<scratch state>
   uv run python scripts/migrate-meetings-layout.py --vault <scratch vault> --state-dir <scratch state>
   uv run python scripts/migrate-meetings-layout.py --vault <scratch vault> --state-dir <scratch state> --apply
   ```

   Then run every "Definition of done" check against the scratch copies (`meeting_action_items.py --vault <scratch vault> ...`), and confirm the plugin downgrade command. Delete the scratch copies afterwards.
1. **Baseline.** With 2.18.x still installed, run the "Definition of done" commands against the real vault and save their output.
2. **Clone and pause sync.** Turn off Obsidian Sync in the settings on every other device (phone included). Closing the app isn't enough, because mobile can sync in the background. Close desktop Obsidian. Make the two APFS clones (see Rollback).
3. **Ship code.**
   - Merge and release lyt-assistant (PR 1), then update the plugin.
   - In `~/.dotfiles`, commit or stash the uncommitted changes on `main` and remove `end-of-day/SKILL.md.orig`.
   - Merge the dotfiles skill PR (PR 2) with `gh pr merge --squash --admin` (signed-commit ruleset), then `git pull` in `~/.dotfiles` (stow symlinks make that live).
   - Only merge PR 2 after the plugin update.
4. **Migrate.** Dry run, check the counts, then `--apply` with `--vault ~/Documents/Work --state-dir ~/.local/share/lyt-assistant`. Do this right after step 3, so the code and the vault are out of step for minutes, not hours.
5. **Verify.** Run the "Definition of done" commands and compare them with the step 1 baseline. Run `meeting-ingest` once.
6. **Vault docs.** Update the "Meeting Notes" section and the folder table in the vault's `CLAUDE.md` and `AGENTS.md`, and add `*.wav` to the vault `.gitignore`. Commit only these paths plus `meetings/`, not the vault's unrelated dirty files.
7. **Resume sync.** Open desktop Obsidian and let it finish syncing. Then turn sync back on for the other devices one at a time. Afterwards, re-run the legacy-folder check to confirm no device pushed old folders back.
8. **Reminders.** Create Todoist reminders for deleting the clones and for the follow-up removal release, both 30 days out. Cut that release only once step 7 has passed on every device.

## Left to the builder

- Frontmatter key order when merging. Keep the existing summary keys and add the metadata keys unchanged.
- YAML library: whatever the repo already uses or the standard library allows.
- Exact regexes for the link rewrite, as long as step 3 proves no old reference remains and every rewritten link resolves.
