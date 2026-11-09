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
- Recordings (`recording.flac`, `.mp3`, `.wav`, 1.8 GB), dropped transcripts, dropped summaries and every `memos.md` are deleted. That includes the one non-empty memo, `2026-04-29-cicd-onboarding/memos.md` (Ian's decision). All of it survives in the pre-migration clone for 30 days (see Rollback).
- A meeting with a transcript but no summary (7 today) gets a stub `<slug>.md` that holds only frontmatter, so every meeting still has one file to click.
- Same-day name collisions keep the existing rule: append `-{first 8 chars of meeting_uuid, dashes removed, lowercased}` to the slug. No collisions exist today. Slugs are `[a-z0-9-]` only, so a slug can never end in `.transcript`.

The local recorder that produced the 39 Mar to May meetings (`provider: lmstudio`) is retired. Only `meeting-ingest` writes meetings now.

## Meeting identity stays `YYYY-MM-DD-<slug>`

Code that needs a meeting ID derives it from the path: `meetings/2026/11/09/platform-standup.md` gives `2026-11-09-platform-standup`. That's the same string as today's folder name. So these keys need no rewrite:

- `.lyt-assistant/_action-item-state.json`: 407 items keyed `<meeting_dir>::<hash>`, with a `meeting_dir` field. The hash is over the action-item text. `meeting_action_items.py` already reads `summary-default.md` first, and that's the summary that survives. The one way an item hash could change is a link rewrite inside an action-item line. No action-item line contains a meeting link today, but the pre-scan checks anyway: for any line a rewrite would change, it computes the new hash and moves the state entry to the new key, and the dry run lists each move.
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

Baselines are captured with the old 2.18.2 code, run from the plugin cache (`~/.claude/plugins/cache/ian-bartholomew-lyt-assistant/lyt-assistant/2.18.2/`), before the migration. After `--apply`, the same commands run with the new code from the lyt-assistant checkout at the release tag, and each result must match:

- `compile-meetings.py --dry-run` and `compile.py --dry-run` report the same to-compile set as the baseline (nothing new).
- Every key in `_action-item-state.json` is still there with the same status (todo, dismissed, skipped), apart from key moves listed in `plan.json`. `meeting_action_items.py list --since 2000-01-01` returns the same set of pending item keys as the baseline.
- The meeting count is the same before and after, and every kept transcript is byte-identical to its source.
- Every rewritten link resolves to an existing file.
- One real `meeting-ingest` run on the new layout writes nothing for any meeting that existed at baseline. Any Zoom meeting newer than the baseline is written in the new layout.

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

  Add two more helpers that become the only way meetings get written and found: `write_meeting()` (filename, collision suffix, merged frontmatter) and `find_meeting_by_uuid()`. Expose both through a small CLI, `scripts/meetings.py`. The migration script and `meeting-ingest` both go through it, so they produce identical files and dedup doesn't parse YAML in shell. Its interface:
  - `meetings.py write --vault <path>` reads one JSON object on stdin: `date` (`YYYY-MM-DD`, Los Angeles time), `slug`, `metadata` (object, must include `meeting_uuid`), `summary_body` (string, or `null` for a stub) and `transcript` (string, or `null`). It prints the summary path on stdout. Exit 0 on success, 2 if the final path (after the collision suffix) already exists, 1 on any other error.
  - `meetings.py find-uuid --vault <path> <uuid>` prints the summary path of the matching meeting, or nothing. Exit 0 either way, 1 on error.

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
- New `scripts/migrate-meetings-layout.py` (below), with tests against a synthetic fixture vault.
- Migration lock, `<state dir>/migration.lock`, holding the PID of the migration process:
  - `flush.py`, `compile.py`, `compile-meetings.py`, `lint.py` and `query.py` exit at startup while it exists. That stops the session-end and pre-compact hooks (which spawn `flush.py`, which spawns `compile.py`) from writing mid-migration.
  - `utils.save_state` also refuses to write while it exists, as a backstop for any caller missed above.
  - When `flush.py` skips because of the lock, it keeps the context file it was handed instead of deleting it, so the flush can run later. If the PID in the lock isn't running, it also logs a loud error naming the stale lock file.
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

`scripts/migrate-meetings-layout.py`. It's run from the main lyt-assistant checkout in a plain terminal, with every Claude session closed. It doesn't depend on the installed plugin version.

`--vault` and `--state-dir` are required flags with no defaults, so a rehearsal can never touch the real vault by accident. The script also refuses to run if `MEMORY_VAULT_DIR` or `LYT_STATE_DIR` is set to something other than those flags.

Every run starts with a pre-scan that computes the expected counts from the vault itself: meetings, summaries and transcripts dropped, stubs, link rewrites per file, action-item key moves, state hashes to refresh (and how many stored hashes the frozen helper reproduces), and ignored references. It also lists in-scope files that already have uncommitted git changes, since the vault commit after migration will include those changes too. The dry run (the default) prints the counts first, then the details, and saves the whole plan as `plan.json` in `<state dir>/migration/`.

`plan.json` is deterministic: sorted keys, sorted lists, no timestamps. It records the SHA-256 of every source file the migration reads or rewrites. `--apply` recomputes the plan and refuses unless it's byte-identical to the saved `plan.json`, so what runs is exactly what was reviewed, on exactly the bytes that were reviewed. Each run appends to `<state dir>/migration/migration.log`.

### Pre-scan refusals

Before anything is written, the pre-scan refuses (in dry run and in `--apply`) if:

- a folder under `meetings/` doesn't match `YYYY-MM-DD-[a-z0-9-]+`;
- a legacy folder holds a file that isn't `_metadata.json`, `summary-*.md`, `transcript-*.md`, `recording.*` or `memos.md`;
- a key appears in both `_metadata.json` and the summary frontmatter with different values;
- any two destination paths (summaries, transcripts and stubs together) are the same.

### Frozen legacy helpers

The same release replaces `meeting_hash` and `read_meeting_metadata` in `utils.py`, but the migration needs the old behavior to compute "before" hashes: `meeting_hash` hashes the concatenation of every `summary-*.md`, sorted by name. The script carries its own frozen copies of both. The committed tests use synthetic fixtures only. Proof that the frozen `meeting_hash` reproduces the real stored hashes comes from the rehearsal's pre-scan count (33 of 33), so no private meeting content goes into the repo.

### What counts as an old path

The pre-scan snapshots every legacy meeting ID and builds the full old-to-new path map. A reference is "old" only if it matches one of these patterns **and** names an ID in that snapshot:

- `meetings/<id>/summary-<anything>.md`, and the same without `.md` (the wikilink form);
- `meetings/<id>/transcript-<anything>.md`;
- `meetings/<id>/` and `meetings/<id>`;
- a bare wikilink `[[<id>]]`, with optional `#heading`, `#^block` and `|label` parts.

The path patterns match wherever the path appears, so they cover wikilinks, Markdown links (`[text](meetings/<id>/...)`) and YAML `compiled_from` entries alike.

Each is rewritten to the new summary path (or the transcript path, for transcript links), written as a full vault path so it resolves whatever Obsidian's link-format setting is. Headings and block anchors (`#...`, `^...`) are kept when the target file has them. A link redirected from a dropped file (a kickoff summary, a medium transcript) to the kept one loses any anchor the kept file doesn't have, and the dry run lists each one. If a `compiled_from` list ends up with the same path twice, collapse the duplicates.

Left alone, and listed in the dry run as ignored: strings that name no snapshot ID (the already-dangling `wiki/_log.md:7385` link, glob mentions like `meetings/2026-07-30-*/`, test-fixture paths in `docs/superpowers/plans/`), bare IDs in prose that aren't links (for example `(2026-08-17-platform-standup` in `_log.md`), and any old reference inside a transcript.

Scope: every `.md` file in the vault, including `raw/` and the summary files themselves (summaries can link to other meetings), plus `.obsidian/workspace.json`. Transcripts are out of scope: they're copied byte for byte. The vault has no `.canvas` files, and no other `.obsidian` file references meetings.

### Steps (`--apply`)

1. **Lock.** Create `<state dir>/migration.lock` with this process's PID. Refuse if a lock already exists.
2. **Preconditions.** Refuse to run, and remove the lock (nothing has changed yet), if:
   - no legacy folders exist, or `meetings/YYYY/` folders already exist;
   - Obsidian is running (`pgrep -x Obsidian`);
   - any Claude Code process is running. Match on the process name (`pgrep -x claude`), not the full command line, because the checkout path can contain `.claude`. The rehearsal confirms the match catches a live session and not the script itself;
   - a `flush.py`, `compile.py` or `compile-meetings.py` process is running (`pgrep -f`);
   - the recomputed plan differs from the saved `plan.json`.
3. **Clone.** Make the APFS clones (see Rollback) and record their paths in the migration log. From here on, any failure keeps the lock.
4. **Write.** Write every new summary and transcript in its final form, with the link rewrites inside them already applied. Rewrite links in every other in-scope file. Apply any action-item key moves. The legacy folders are still in place.
5. **Verify against the legacy source:**
   - the meeting count matches the pre-scan;
   - every summary parses as YAML frontmatter;
   - every metadata field from `_metadata.json` and the old summary frontmatter is present with an equal value;
   - every summary body equals its source apart from the planned link rewrites;
   - every kept transcript is byte-identical to its source;
   - rewrites done equal rewrites planned, and every rewritten link resolves to an existing file.
6. **Delete legacy.** Delete the legacy folders. Then check that none remain and that no reference matching the patterns above names a snapshot ID.
7. **Refresh hashes.** Compute the refreshed state hashes from the final bytes. Write `state.json` atomically (temp file, then rename). Check that every key in `meetings_ingested` and the action-item state maps to an existing meeting.
8. **Finish.** Write the report (counts, clone paths) to the migration log and remove the lock.

On any failure after step 3 the script stops, **leaves the lock in place**, and prints the exact restore commands. The lock keeps every hook and script from compiling or writing state against a broken tree until the restore is done. The script never tries to repair a partial state itself.

### Rollback

The script takes its own APFS clones in step 3, after the lock and the preconditions, so the clone is always fresh and always belongs to this run: `cp -c -pR` (`-p` keeps mtimes) to `~/Documents/Work.pre-meetings-<ts>` and `~/.local/share/lyt-assistant.pre-meetings-<ts>`. Clones are instant and byte-exact, and they take no extra space until files diverge. They also hold the recordings.

To roll back, swap each clone into place with two `mv` commands (current → `.failed-<ts>`, clone → original name), then remove `migration.lock` from the restored state dir (the state clone was taken while the lock existed). The script prints these commands on failure, with the real paths filled in.

The rollback window closes when sync resumes (sitting step 10). Sync keeps its own database outside the vault, so once other devices have seen the new tree, swapping the clone back gives a mix of both layouts. After that point, fix forward.

Code rollback: reinstall lyt-assistant 2.18.2 (exact `claude plugin` command confirmed in the rehearsal). Then `git revert` the dotfiles skill change. New-layout code against an old-layout vault stops loudly, thanks to the legacy-folder errors, so nothing silently skips meetings in between.

The clones are deleted by hand after 30 days. A Todoist reminder is created as part of the rollout.

### Tests

Run against a synthetic fixture vault that covers: two summaries, two transcripts, no summary, another template name, `raw/` links, links inside summary files, an old link inside a transcript (left alone), Markdown-link and `compiled_from` forms, anchors (kept and dropped), bare `[[<id>]]` with heading, block and label parts, a dangling link, a bare ID in prose, and an action-item line containing a meeting link (key moved). Also test that:

- each precondition and each pre-scan refusal refuses;
- `--apply` refuses a changed plan and a changed source file;
- the same vault gives a byte-identical `plan.json` twice;
- a failure injected after the clone leaves the lock and the legacy folders in place;
- every lock-honoring entry point exits while the lock exists, and `flush.py` keeps its context file.

## Rollout order

### Before the sitting

1. **Rehearse.** Clone the vault and the state dir (`cp -c -pR`) to scratch paths. With every override pointed at the scratch copies (`export MEMORY_VAULT_DIR=<scratch vault> LYT_STATE_DIR=<scratch state>`):
   - capture the old-code baseline, running the "Definition of done" commands from the 2.18.2 plugin cache;
   - run the dry run, check the counts (33 of 33 hashes reproduced), then `--apply`;
   - run the "Definition of done" commands from the checkout and compare;
   - confirm `pgrep -x claude` catches a live session and not the script, the plugin update and downgrade commands, that plugin auto-update is off, and how long the run takes.

   Delete the scratch copies afterwards.
2. **Release PR 1.** Merge lyt-assistant PR 1 (after `pr-gate`) and cut the release. Don't update the plugin yet. Auto-update being off means no session picks it up early.
3. **Stage PR 2.** Open the dotfiles skill PR, run `pr-gate`, leave it unmerged. In `~/.dotfiles`, commit or stash the uncommitted changes on `main` and remove `end-of-day/SKILL.md.orig`.

### The sitting

In one go from a plain terminal, with no `/start-of-day` or `/end-of-day` in between. Budget the rehearsal's run time plus about 30 minutes.

1. **Close everything.** Quit every Claude Code session and desktop Obsidian.
2. **Pause sync.** Turn off Obsidian Sync in the settings on every other device (phone included). Closing the app isn't enough, because mobile can sync in the background.
3. **Baseline.** With 2.18.2 still installed, run the "Definition of done" commands from the plugin cache against the real vault and save their output.
4. **Migrate.** Dry run, check the counts, then `--apply` with `--vault ~/Documents/Work --state-dir ~/.local/share/lyt-assistant`. On failure, run the printed restore commands and stop: the old code is still installed, so the restore is the whole rollback.
5. **Update the plugin** to the PR 1 release.
6. **Merge PR 2** with `gh pr merge --squash --admin` (signed-commit ruleset), then `git pull` in `~/.dotfiles` (stow symlinks make that live).
7. **Verify.** Run the "Definition of done" commands from the checkout and compare them with the step 3 baseline.
8. **Vault docs and commit.** Update the "Meeting Notes" section and the folder table in the vault's `CLAUDE.md` and `AGENTS.md`, and add `*.wav` to the vault `.gitignore`. Commit `meetings/`, every path in `plan.json`, the two docs and `.gitignore`, and nothing else.
9. **Ingest check.** In a new Claude session, run `meeting-ingest` once. It must write nothing for meetings that existed at baseline.
10. **Resume sync.** This closes the rollback window. Open desktop Obsidian and let it finish syncing. Then turn sync back on for the other devices one at a time, re-running the legacy-folder check after each. If a device pushed `meetings/YYYY-MM-DD-*` folders back, they're stale copies (their content is in the clone): delete them, let the deletion sync, and re-run the check before the next device.
11. **Reminders.** Create Todoist reminders for deleting the clones and for the follow-up removal release, both 30 days out. Cut that release only once step 10 has passed on every device.

## Left to the builder

- Frontmatter key order when merging. Keep the existing summary keys and add the metadata keys unchanged.
- YAML library: whatever the repo already uses or the standard library allows.
- Exact regexes for the link rewrite, as long as steps 5 and 6 prove every rewritten link resolves and no old reference remains.
