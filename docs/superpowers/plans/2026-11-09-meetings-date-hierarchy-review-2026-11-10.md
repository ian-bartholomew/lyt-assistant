# Adversarial review: meetings date hierarchy implementation plan

- **Plan:** docs/superpowers/plans/2026-11-09-meetings-date-hierarchy.md
- **Spec:** docs/superpowers/specs/2026-11-09-meetings-date-hierarchy-design.md
- **Reviewed:** 2026-11-10
- **Rounds:** 3
- **Termination:** round-limit-save
- **Findings applied:** 48 (16 per round), plan commits 7fc743b, 658e31c, 0485004

## Findings incorporated this session

### Round 1 (all incorporated)

I checked four things against the live system:
- **Auto-update is on** for the lyt-assistant marketplace.
- **`pgrep` skips its own parent processes.** It doesn't see this session (PID 25957).
- **No shortest-path links exist.** The vault has no `[[summary-*]]` or `[[transcript-*]]` links.
- **`~/Documents` isn't synced to iCloud.**

1. **[PE] Auto-update (confirmed on).** Add a first step before PR 1 merges: turn off `autoUpdate` for `ian-bartholomew-lyt-assistant`, check the JSON, and only then merge. The spec assumed it was off. Rolling back to 2.18.2 also drops #40; I'll note that.
2. **[ARCH, AGY, PE] Process check (confirmed broken).** Replace `pgrep` with `ps -axo pid=,comm=,args=`, parsed in Python:
   - match `claude` and `obsidian` case-insensitively on the executable's base name;
   - exclude only the script's own PID;
   - find flush, compile and compile-meetings by their command line.

   Add a `--check-preconditions` mode that takes no lock and writes nothing. Task 10 Step 5 uses it instead of a real `--apply`.
3. **[PE, CODEX, AGY] Lock and clone lifecycle.**
   - Wrap everything from `acquire` on in `try/finally`. A failure before or during the clone releases the lock and deletes any partial clone.
   - Refuse if a clone destination already exists.
   - Build the restore commands from the steps that actually completed, and quote them with `shlex.quote`.
   - Reject empty or relative paths.
   - fsync before every `os.replace`.
4. **[CODEX, ARCH] `write_meeting` atomicity and idempotency.**
   - Write both files to temp files first, then move the transcript into place and the summary last.
   - If the base path already holds a meeting with the same UUID, that's `MeetingExistsError` (exit 2). This fixes the contradictory test.
   - An orphan transcript with no summary gets overwritten, so a retry after a failed write succeeds.
   - Re-validate the suffixed slug.
5. **[CODEX, ARCH] Ingest skill rules.**
   - The secondary ID check skips a meeting only when the existing file has no `meeting_uuid`, so two different meetings on the same day with the same slug both land.
   - Slugs are transliterated to ASCII (NFKD), with the existing `meeting-` fallback.
   - Exit 1 is reported as a failure with its reason.
6. **[ARCH, AGY, CODEX] Frontmatter safety.**
   - Plain values are only `^[A-Za-z][A-Za-z0-9./@+-]*$` (excluding the YAML 1.1 bool and null words) or a bare `YYYY-MM-DD`. Everything else is quoted JSON. The round-trip tests add `No`, `None`, `012`, `1_000` and `10:30`.
   - The pre-scan refuses any source frontmatter line that isn't simple `key: value`.
   - The rehearsal parses every new summary with real PyYAML (`uv run --with pyyaml`) and compares the result with the source metadata.
7. **[ARCH] Independent verify.** Step 5 rebuilds each legacy body by reversing the recorded rewrites and compares the bytes with the legacy file, instead of re-running the rewrite code.
8. **[ARCH] Link grammar.** Define `<name>` as `[A-Za-z0-9_.-]+?`, ending before `.md`, `#`, `|`, `]`, `)`, a quote or whitespace. Anchor rules apply to path-form links too. Shortest-path `[[summary-*]]` and `[[transcript-*]]` links make the pre-scan refuse (there are 0 today).
9. **[ARCH] Action items.** Add a text-based `extract_action_items_text(text)` to `meeting_action_items.py`, and make the path version wrap it.
10. **[CODEX] Post-delete check.** State that the check uses the same scope (transcripts excluded) and snapshot IDs only, so the fixture's permitted leftovers pass.
11. **[PE, TPM] Rehearsal mechanics.**
    - Every command uses literal paths, because env vars don't carry between Bash calls.
    - Expected counts come from a `find`/`jq` taken at baseline time, not hardcoded numbers.
    - A failure means: re-clone, re-review, rerun.
    - The scratch copies stay until Task 11 has been checked against them.
12. **[PE] Task 3 tests.** Put a stub `claude_agent_sdk` that raises on PYTHONPATH, so the red phase can't spend API money. Set `MEMORY_VAULT_DIR` to a temp dir and put `timeout=60` on every subprocess.
13. **[PE] Stale-lock banner.** `session-start.py` prints one line when a lock exists.
14. **[TPM] Release.** The version bump moves to its own `chore(release): 3.0.0` PR, following the repo's convention. Release means merging to main, since the marketplace source is `./`.
15. **[TPM] Sitting prep and evidence.**
    - Task 9 drafts the exact vault `CLAUDE.md`/`AGENTS.md` replacement text.
    - The PR description quotes the test output and the rehearsal diffs.
    - The plan states that the ingest check first runs for real at sitting step 9. If it writes a duplicate, delete the new file; nothing else has changed.
    - Add the spec note: "after a failed apply, open no Claude session until the restore is done."
16. **[AGY] Skill snippets.** Use `find ... ! -name '*.transcript.md'` instead of `ls | grep -v`.

**Pushed back:**
- **AGY: the lock gets cloned.** Already handled: the restore commands end with `rm` of the lock.
- **AGY: a fallback when `cp -c` fails.** A clone failure is loud and, with #3, leaves nothing changed. A full copy fallback isn't wanted, since the vault and state dir sit on the same APFS volume (verified).
- **AGY: disk space.** APFS clones are copy-on-write.
- **AGY: a partial `rmtree`.** The lock stays in place and the clone restore covers it.
- **CODEX and ARCH: make `meetings.py write` and action-item `apply` honor the lock.** Both run only inside Claude sessions, which are closed for the sitting and caught by the fixed process check. `apply` also refuses on a mixed tree, because it sees legacy folders.
- **ARCH: the date-equality assumption.** I checked it against real data: 0 conflicts across 293 summaries.
- **ARCH: move `normalize` and `key_for` into `meetings.py`.** The import only goes one way (migration → action-item script → `meetings.py`), so it isn't circular. #9 handles the interface.

One thing to know, not a plan change: Time Machine will back up the two clones as full copies for the 30 days they exist.

### Round 2 (all incorporated)

**I verified these:**
- Codex runs lyt-assistant's hooks, and its app-server is live.
- `tmutil` has no destinations. **My round 1 Time Machine note was wrong.**
- Sync is on in the vault config, so the clones inherit it.
- The vault has 882 dirty entries and no git remote.
- This session has `MEMORY_VAULT_DIR` set to the real vault.
- No legacy meeting folder contains a `.DS_Store` today.
- The marketplace is GitHub `ian-bartholomew/lyt-assistant`, so main HEAD is what installs, with no pin.

### Migration correctness

1. **[CODEX, AGY, ARCH] Verification.**
   - Each rewrite record carries a column span plus `old`/`new`. The `compiled_from` dedup emits explicit `deleted_line` records (line number and text), and step 5 replays spans and deletions in reverse to rebuild the legacy bytes.
   - The rehearsal adds a plain `grep -rnE 'meetings/[0-9]{4}-[0-9]{2}-[0-9]{2}-'`, and every hit must reconcile against `ignored`.
   - The plan will state the limit: this proves the plan was applied as recorded, while the target-exists check and spot checks cover correctness.
2. **[ARCH, PE, TPM] Process check.**
   - Use two `ps` calls (`pid=,comm=` and `pid=,args=`) joined by PID.
   - Match `codex` too, and match `claude` on the args basename (npm installs show as `node`).
3. **[PE, TPM] Codex as a second writer.**
   - Sitting step 1 quits the Codex app-server.
   - The auto-update gate also disables `lyt-assistant` in `~/.codex/config.toml` until after the sitting.
4. **[CODEX, ARCH] `write_meeting` and the ingest contract.**
   - Publish the summary with `os.link(tmp, final)`, which fails if the file exists, so creation is exclusive. Cleanup only removes files this call created.
   - Exit codes: 2 means the same UUID is already ingested, 4 means every suffix is taken.
   - The CLI becomes `write --vault V --meta-file M --summary-file S --transcript-file T`, and the skill writes the temp files with the Write tool.
5. **[CODEX, AGY] Frontmatter reader.**
   - Decode `''` inside single quotes.
   - Read one-level block maps (`key:` then `  k: v`) into a dict, which covers Obsidian rewriting `speaker_map`.
   - Add tests for both.

### Locks and small fixes

6. **[CODEX, ARCH] Honest lock scope.**
   - `meetings.py write` and `meeting_action_items.py apply` check the lock (via `$LYT_STATE_DIR`, defaulting to `~/.local/share/lyt-assistant`) and exit 3.
   - Task 3's title becomes "honored by 3.0.0 writers".
   - The plan says plainly that during the sitting, closed processes are the protection.
   - It also drops "flush can run later": any kept context files are listed in the report and deleted after.
7. **[ARCH, PE] Small correctness fixes.**
   - Allow `.DS_Store` in legacy folders and delete it with the folder.
   - Use `git --no-optional-locks status`.
   - Task 4's prompt test runs in a subprocess.

### Rehearsal and dotfiles

8. **[ARCH] Rehearsal env.** Every Task 10 command passes `MEMORY_VAULT_DIR=<V> LYT_STATE_DIR=<S>` inline, migration commands included, because this session has the real vault set.
9. **[TPM] Tie rehearsal to sitting.**
   - Record the rehearsed SHA.
   - At the sitting, require `git diff --stat <sha>..HEAD -- scripts skills` to be empty, or re-rehearse.
10. **[CODEX, AGY, ARCH] Task 11 snippets.**
    - Use `VAULT="${VAULT:-$HOME/Documents/Work}"` with absolute paths, so the same snippet runs against `/tmp`.
    - Guard with `[ -d "$dir" ] &&` before `find`.
    - Fix the verify regex so it doesn't match `${LOOKBACK_DATE`.

### Rollout

11. **[TPM, ARCH] Release timing and rollback.**
    - The release PR merges at sitting step 5, right before the plugin update. Main never carries 3.0.0 while the vault is legacy. The abort state is simply "release PR unmerged".
    - Rollback means `git revert` of the release and PR 1 on main, then a plugin update, with a copy of the 2.18.2 cache kept aside.
    - The plan states the downgrade can't be rehearsed.
12. **[PE] Off-volume backup.** Before the sitting, copy `meetings/` and the state dir somewhere off this disk. The destination is your call (question 2). The spec's Time Machine note gets corrected.
13. **[PE, TPM] Clones and Sync.**
    - Right after cloning, set `"sync": false` in each clone's `.obsidian/core-plugins.json`, for both the scratch copies and the sitting clones.
    - Recovery from a clone is `cp` only and never opens Obsidian.
14. **[PE] Audit trail and post-success rollback.**
    - `migration.log` and `plan.json` move to `~/.local/share/lyt-assistant-migration/`, outside both swapped trees.
    - `restore_commands` are logged on success too.
    - The spec gains a "rollback after success" runbook, warning that writes made after the apply are lost.
    - The `.failed-<ts>` trees join the cleanup reminder.
15. **[TPM, PE] Sitting go/no-go.**
    - The sitting dry run must match freshly derived counts.
    - A refusal means abort: sync back on, auto-update stays off, PR 2 and the release stay unmerged.
    - `dirty_files` must be empty, or each one is listed and accepted. Before the sitting, you commit or stash the 882 dirty entries.
    - Step 8 commits only plan paths.
16. **[TPM] Loose ends.**
    - Fix the spec's "delete the scratch copies" line.
    - Add `UV_PROJECT_ENVIRONMENT=<tmp>` to the `uv run --directory <OLD>` baseline so it doesn't write into the cache.
    - Step 5 lists Obsidian only if it's running.
    - Add a `find-uuid` check for the last 5 days of Zoom UUIDs against the scratch vault.

### Pushed back

- **AGY: auto-clear stale locks.** No. A stale lock after a failed apply means a restore is owed, and clearing it would hide that. The session-start banner makes it visible.
- **AGY: Obsidian Git races, iCloud, Spotlight blocking `mv`.**
  - Obsidian is closed for the sitting.
  - There's no iCloud sync.
  - A same-volume `mv` is a rename, and open handles don't block it on macOS.
- **ARCH: "2 summaries dropped" is hardcoded.** These are fixed historical facts; lmstudio is retired, so nothing new adds multi-summary folders. I'll still derive it with a `find` for consistency.

### Round 3 (all incorporated)

I verified two of these:
- Codex's lyt-assistant clone is pinned at `ee95273` (2.18.2).
- `~/dev/lyt-assistant` is `main` at `853eadf`, so go/no-go (a) as written can never pass.

**Write path**

1. **[ALL FIVE] `write_meeting` race.** Drop the `os.link` approach. A per-vault `fcntl.flock` on `meetings/.write.lock` will cover collision selection and both publishes, with the transcript going in first and the summary last. The race test gets two real threads writing the same slug.
2. **[CODEX, ARCH] Retry idempotency.** Compare the UUID at both the base path and the suffixed path. A match at either one means exit 2, so a retry after a suffixed write isn't reported as FAILED.
3. **[ARCH] `is_simple_frontmatter` fix.** A value passes if it's one line and either valid JSON or plain text. Plain text here means not starting with `> | & * ! { [ ' "`, no unquoted `: `, and no ` #`. This is separate from `render_value`'s strict regex, which as written would refuse `meeting: Platform Standup`.

**Migration correctness**

4. **[ARCH, AGY] Verification coordinates.**
   - `line` is 0-based in the original file and `col` is a character offset in the original line.
   - Verification first undoes the spans on the rewritten file. It then re-inserts deleted lines in ascending order. Dedup only deletes lines that weren't rewritten, so that order is exact.
   - Kept-summary records are keyed by the new path, and their lines count from the start of the body.
5. **[AGY, ARCH, PE] Read-only checks before deletion.** The old-reference scan and the check that every state key exists move into step 5, before `rmtree`. `build_plan` also refuses on stale state keys (0 today, per PE).
6. **[AGY] `ps -axww`** on both process calls.
7. **[ARCH] `apply` signature.** Add `log_dir: Path` and `rehearsal: bool`, and every test passes a temp `log_dir`. `default_process_check` moves to Task 7, and the overlap check uses `Path.is_relative_to`.

**Crash safety and restore**

8. **[PE] Restore info written early.**
   - Right after the clones, `apply` writes the restore commands plus a step marker to `migration.log`, and updates the marker at each step.
   - SIGHUP and SIGTERM get turned into exceptions.
   - The spec gets a runbook for "lock present, no FAILED/ABORTED line": read the log, then use the logged restore commands.
9. **[PE, CODEX] Sync after restore.** The restore commands copy `.obsidian/core-plugins.json` back from `<vault>.failed-<ts>` (the live copy was never changed). The restore test's fixture has Sync on and the tree hash still matches.

**Rollout**

10. **[PE, TPM] Go/no-go and merge check.**
    - (a) becomes `git -C <worktree> diff --stat <SHA> -- scripts skills hooks lib` plus an empty `git status --porcelain`.
    - After the merges, `git diff <SHA> origin/main -- scripts skills hooks lib` must be empty before the plugin update.
    - The release PR is based on main after PR 1 merges.
11. **[PE, TPM] Codex re-enable.** Refresh Codex's marketplace to 3.0.0, confirm its cache version, and only then set `enabled = true`. This happens after spec step 10 passes on every device.
12. **[TPM] Post-review loop.** Any code change after the rehearsal means re-running Task 10 Steps 2 to 8 and Task 11 Step 3, and refreshing the evidence block. The scratch copies live under `~/.cache/lyt-rehearsal/` instead of `/tmp`, so a reboot doesn't wipe them.
13. **[TPM] More spec edits.**
    - The CLI interface and its exit codes.
    - The `plan.json`/log location.
    - "At the release tag" becomes "at the rehearsed SHA".
    - Sitting step 5's merge order.
    - The baseline's `UV_PROJECT_ENVIRONMENT`.
    - Zoom UUIDs captured before Claude is closed.
14. **[PE] Commit only, never stash,** for the dirty vault tree.
15. **[CODEX] Task 11 snippet** uses `if [ -d "$day" ]; then find ...; fi`.
16. **[ARCH] Task 10 Steps 4 to 6** get the inline env and `--log-dir` written into each command, and the hash-refresh expectations come from a baseline `jq`.

**Pushed back**

- **[ARCH] iCloud.** Checked in round 1: no sign of iCloud on `~/Documents`.
- **[PE] The meeting-ingest Step 0 path is hardcoded, so ingest can't be rehearsed.** Already accepted: the first real run is at sitting step 9, and the fallback is to delete the new files.
- **[PE] Downgrading past a higher installed version.** Folded into the existing "can't be rehearsed" note. The 2.18.2 cache copy is the manual fallback.

## Final round persona reports

## Staff Platform Engineer

### Critical issues
1. Turning Codex back on after the sitting brings back 2.18.2. Its marketplace clone is pinned at `ee95273` (`~/.codex/config.toml:165-169`, last_updated 2026-08-22). The 2.18.2 `list_meeting_dirs` regex (`\d{4}-\d{2}-\d{2}-`) finds zero meetings on the new layout, so compile goes silent. Its meeting-ingest would also write legacy folders, and then every 3.0.0 reader raises `LegacyLayoutError`. Step 6 of "After the tasks" never refreshes or checks Codex's clone.
2. Go/no-go (a) diffs the wrong repo. `~/dev/lyt-assistant` is `main` at `853eadf`, not the worktree, so the diff is never empty: the gate either always fails or gets waved through. `SHA..HEAD` also misses uncommitted edits in the worktree.
3. Turning Sync off in the clones makes the restore inexact. A restored vault comes back with the Sync core plugin off, and no runbook says to turn it back on, so the desktop silently stops syncing. `test_restore_commands_restore_the_vault` (tree hash equal) contradicts `test_clones_have_sync_off`, unless the fixture has no `core-plugins.json`, in which case the restore test never covers the real case.
4. The restore commands are written only at the end of the run. SIGHUP (closing the terminal tab) and SIGTERM skip `except BaseException`, and a second Ctrl-C inside the handler loses the printout. Either way you're left with a lock, no restore commands and no record of the last step. The next run refuses because of the lock, and no runbook covers that.
5. The `write_meeting` race fix is incomplete. The transcript `os.replace` lands before the exclusive summary link, so the writer that loses the race has already overwritten the winner's transcript. The cleanup rule then keeps it, because a summary exists. The "lost race" test can't pass as written.
6. "Commit or stash" for the 882 dirty vault entries happens while Sync is still on. A stash, especially with `-u`, reverts or deletes files on disk, and Sync pushes that to every device.

### Missing or unaddressed
- The new meeting-ingest Step 0 hardcodes the real vault path, so the skill can't be rehearsed on the scratch copy. The new ingest path first runs for real at sitting step 9.
- The step 7 orphan-ID check runs after `rmtree`; it belongs in the dry run. It passes today: 0 orphans in action-item state or `meetings_ingested`, 301 folders.
- `/tmp` is wiped on reboot, and Task 11 Step 3 needs the scratch copies days later.

### Assumptions to challenge
- That `claude plugin update` will go down to 2.18.2 after a revert, when the installed version is higher.
- That Codex never refreshes its marketplace clone or re-trusts changed hook hashes on its own.

### Suggested changes
- After the tasks, step 6: refresh Codex's marketplace to 3.0.0 and check its cache version before setting `enabled = true`.
- Spec edits, go/no-go (a): `git -C <worktree> diff --stat <SHA> -- scripts skills` plus an empty `git status --porcelain`.
- Task 8, step 3: right after the clones, write the restore commands and a per-step marker to `migration.log`, and turn SIGHUP/SIGTERM into exceptions. Add a runbook for a lock with no FAILED/ABORTED line.
- Task 8, restore: add `"sync": true` back in the restore commands, or don't edit the clones at all.
- Task 2: publish the transcript exclusively too (`os.link`), or take a per-day `flock`.
- Spec edits, "Before the sitting": commit only, never stash.

### Verdict: accept-with-changes

---

## Staff Software Architect

### Critical issues
1. **`apply()` has no `log_dir` or `rehearsal` parameter.** Task 7 writes `plan.json` to `--log-dir`, but Task 8's `apply(vault, state_dir, *, process_check, ts_fn, fail_at)` can't find it, and step 2 says "skipped under `--rehearsal`" with no flag to read. Every Task 8 test calls `mm.apply(v, s, ...)`, so they'd fall back to the real `~/.local/share/lyt-assistant-migration`, reading and writing outside the temp dirs.
2. **The transcript publish isn't exclusive.** The transcript `os.replace` runs before the summary `os.link`. A writer that loses the race has already overwritten the winner's transcript before it moves to the suffix. The "lost race" test only fakes the other writer's summary, so it can't catch this.
3. **The verification coordinates are undefined.** Task 6 doesn't say whether `line` uses original or rewritten numbering, whether it's 0- or 1-based, or whether `col` counts characters or bytes. Task 8 undoes spans first and then re-inserts deleted lines, which is only correct if `line` uses post-delete numbering. Rewrite records on a line that dedup later deletes aren't addressed. For kept summaries, the frontmatter is re-rendered, so it's unclear whether line numbers count from the body or the whole file, and whether records are keyed by the new path or the legacy one.
4. **Checks that can fail run after the deletion.** The step 6 `find_old_references` scan and the step 7 check that every `meetings_ingested` key and action-item `meeting_dir` exists are pure reads. Both run after `rmtree`, so stale state that was already there forces a full restore instead of a dry-run `Refusal`.
5. **Task 7 depends on Task 8.** `migrate-meetings-layout.py` passes `default_process_check`, and `--check-preconditions` needs it too, but it doesn't exist until Task 8. The Task 7 commit ships a CLI that fails on import.

### Missing or unaddressed
- `is_simple_frontmatter` says "value plain or JSON as above". Read literally (`render_value`'s plain regex), it refuses `meeting: Platform Standup`, and with it the whole vault.
- Re-ingesting a meeting stored at the suffixed path exits 4 (FAILED), not 2 (skipped), because the suffixed file's UUID is never compared.
- The literal commands in Task 10 Steps 4-6 leave out the inline env and `--log-dir` that the preamble requires. As written, Step 4 exits 1 on the env mismatch.

### Assumptions to challenge
- That `~/Documents` isn't synced to iCloud. If it is, the `Work.pre-meetings-*` and `.failed-*` trees upload as full copies.
- That the Step 4 expectations can stay hardcoded (three hash-refresh entries, 0 action-item moves). That contradicts "derived now rather than hardcoded".

### Suggested changes
- Task 8 Interfaces: add `log_dir: Path` and `rehearsal: bool` to `apply`; tests pass a temp `log_dir`.
- Task 2: publish the transcript with `os.link` as well, deleting a confirmed orphan explicitly first. Extend the race test so the other writer also creates a transcript.
- Task 6: define `line` as 0-based original numbering and `col` as a character offset. Specify the order (re-insert, then undo) and forbid rewrite records on deleted lines.
- Task 6 Rules: make `build_plan` refuse on stale state keys, and move the old-reference scan into step 5.
- Task 7: move `default_process_check` into Task 7. Use `Path.is_relative_to` for the log-dir check, since a string-prefix check would wrongly flag `lyt-assistant-migration` as inside `lyt-assistant`.

### Verdict: accept-with-changes

---

## Technical Project Manager

### Critical issues
1. The go/no-go diff checks the wrong tree. Task 9 step (a) runs `git -C ~/dev/lyt-assistant diff <rehearsed SHA>..HEAD -- scripts skills`. That's the main checkout, whose HEAD is main without PR 1, and PR 1 is still unmerged at go/no-go. The diff is the whole PR in reverse, so it can never be empty and every sitting aborts. "After the tasks" item 4 says the apply runs from the worktree, but the spec says "main lyt-assistant checkout", and none of the Task 9 spec edits fix either line.
2. Nothing checks that the merged code matches the rehearsed code. If PR 1 is squash-merged, main gets a new SHA, and nothing confirms main's `scripts/ skills/ hooks/` tree matches the rehearsed SHA before `claude plugin update` installs main HEAD. Sitting step 7 then verifies the worktree, not the installed code. The `scripts skills` scope also misses `hooks/` and `lib/`.
3. Re-enabling Codex (item 6) puts it back on its stale marketplace clone at 2.18.2. A 2.18.2 meeting-ingest from Codex would write legacy folders and duplicate the last 5 days, which is exactly what the design is built to prevent.
4. There's no loop for review changes after the rehearsal. Ian reviews PR 1 after Task 11 Step 5 has deleted the scratch copies. Any change he asks for in `scripts/` or `skills/` breaks go/no-go (a), and no step says to re-clone, re-rehearse, re-check PR 2's snippets and refresh the evidence block.
5. The Task 9 spec edits leave contradictions in place. The spec still says `meetings.py write` reads stdin JSON with exits 0/2/1 (the plan uses files and 2/3/4), that `plan.json` lives under `<state dir>/migration/` (the plan uses `--log-dir`), and that Definition of done runs "at the release tag" (no tag is ever cut). Sitting step 5 says only "update the plugin".

### Missing or unaddressed
- The release PR's base branch and merge method. If it's based on PR 1's branch, the squash duplicates the diff.
- The sitting baseline drops the `UV_PROJECT_ENVIRONMENT` override, so `uv` writes into the 2.18.2 cache.
- The CHANGELOG `<release date>` is still a placeholder at approval time.
- How Zoom UUIDs get captured for the sitting baseline while Claude is closed.

### Assumptions to challenge
- That "after the sitting" is a clear point. Re-enabling auto-update before step 10 has passed on every device is undefined.

### Suggested changes
- Task 9 spec edits, go/no-go (a): run `git -C <worktree> diff --stat <SHA>..HEAD -- scripts skills hooks lib`.
- After the tasks, item 4: after the merges, require `git diff <SHA> origin/main -- scripts skills hooks lib` to be empty before the plugin update.
- After the tasks, item 6: `git pull` the Codex marketplace clone to 3.0.0 before re-enabling it, gated on spec step 10.
- After the tasks, item 2: any code change after the rehearsal means re-running Task 10 Steps 2 to 8 and Task 11 Step 3.
- Task 9 spec edits: add lines for the CLI interface, the `plan.json` location, the release tag and sitting step 5.

### Verdict: accept-with-changes

---

## Codex - Independent Skeptic

### Critical issues
1. **Task 2 still permits transcript corruption between concurrent writers.** Both writers replace `standup.transcript.md` before either exclusively publishes `standup.md`. Writer A can publish its summary after writer B overwrites its transcript. B then loses publication and retries with a suffix, leaving A’s summary paired with B’s transcript. Exclusive summary publication does not protect the pair.

2. **The rehearsal’s rollback assertion contradicts the backup mutation.** Task 8 changes the vault clone’s Sync configuration, then tests that restoring that clone reproduces the pre-apply tree hash exactly. A fixture containing enabled Sync cannot pass both requirements. A fixture without that configuration hides the contradiction. Define the permitted difference and verify everything else.

3. **Task 11’s empty-date command returns failure.** `[ -d "$day" ] && find ... | sort` returns status 1 when the directory is absent. The plan explicitly requires exit 0 and claims this avoids shell failure behavior. Under `set -e`, an enclosing caller can terminate; without it, the documented verification still fails.

4. **UUID retries are not idempotent after a collision.** Once UUID B occupies `standup-<suffix>.md`, retrying B finds UUID A at the base and then an occupied suffix. The specified collision rule reports exhaustion instead of “already ingested.” A successful write whose response is interrupted becomes a persistent FAILED ingestion on retry.

### Missing or unaddressed
- No concurrency test interleaves two transcript replacements before summary publication.
- No rollback fixture explicitly starts with Sync enabled.
- No test retries a successfully suffixed meeting.

### Assumptions to challenge
- Exclusively publishing one file makes a two-file write exclusive.
- A deliberately modified clone remains byte-identical to its source.
- Producing no output implies shell success.

### Suggested changes
- **Task 2:** Serialize destination selection and publication across writers; test the damaging interleaving. Check UUID equality at both base and suffixed destinations.
- **Task 8:** Specify and test the exact permitted Sync configuration difference during restoration.
- **Task 11:** Use an explicit `if ...; then ...; fi` with a guaranteed successful empty-date result.

### Verdict: accept-with-changes

---

## Antigravity - Independent Skeptic

### Critical issues
1. **Destructive deletion precedes reference check (Task 8, Step 6)**: `apply` runs `shutil.rmtree` on legacy folders *before* executing `find_old_references`. If an unmigrated reference is detected, the check raises after source folders are already destroyed, unnecessarily escalating an abortable verification failure into a forced disk rollback.
2. **Transcript decoupling on collision fallback (Task 2)**: `write_meeting` commits the transcript to `<slug>.transcript.md` via `os.replace` *before* attempting `os.link` for the summary. If `os.link` hits a collision race and diverts to `<slug>-<suffix>.md`, the transcript is left stranded under the unsuffixed filename, either clobbering an existing transcript or divorcing the suffixed summary from its audio text.
3. **macOS `ps` argument truncation blinds process check (Task 8 & Decision 6)**: Darwin's `ps -axo pid=,args=` without `-ww` truncates command lines to buffer/window width. Invocations nested inside long virtualenv or package paths (e.g. `uv run <long-path>/compile-meetings.py`) risk having script names truncated past column limits, silently bypassing the process gate.
4. **Line-index drift in reverse-rewrite verification (Task 8, Step 5)**: When multiple `compiled_from` duplicate lines are dropped within one file, re-inserting them sequentially at static original line numbers into mutated text causes index drift. This triggers false verification failures on correctly migrated files.

### Missing or unaddressed
- The `-ww` flag on macOS `ps` commands to guarantee full argument capture.
- Running `find_old_references` prior to invoking `shutil.rmtree`.
- Atomically pairing the transcript destination with the summary's final collision-resolved slug.

### Assumptions to challenge
- That legacy folder deletion can safely precede post-migration link verification.
- That `os.replace` on the transcript is safe before the final summary slug is locked.
- That standard macOS `ps` output will never truncate script arguments.

### Suggested changes
- Task 8 (Steps of `apply`): Invert Step 6 to run `find_old_references` before deleting legacy directories.
- Task 2 (Interfaces): Stage both temp files and finalize the transcript name only after `os.link` locks the summary path.
- Task 8 (Interfaces): Change `ps` invocations to `ps -axww -o pid=,comm=` and `ps -axww -o pid=,args=`.

### Verdict: accept-with-changes

## Final consolidated findings

I verified two of these:
- Codex's lyt-assistant clone is pinned at `ee95273` (2.18.2).
- `~/dev/lyt-assistant` is `main` at `853eadf`, so go/no-go (a) as written can never pass.

**Write path**

1. **[ALL FIVE] `write_meeting` race.** Drop the `os.link` approach. A per-vault `fcntl.flock` on `meetings/.write.lock` will cover collision selection and both publishes, with the transcript going in first and the summary last. The race test gets two real threads writing the same slug.
2. **[CODEX, ARCH] Retry idempotency.** Compare the UUID at both the base path and the suffixed path. A match at either one means exit 2, so a retry after a suffixed write isn't reported as FAILED.
3. **[ARCH] `is_simple_frontmatter` fix.** A value passes if it's one line and either valid JSON or plain text. Plain text here means not starting with `> | & * ! { [ ' "`, no unquoted `: `, and no ` #`. This is separate from `render_value`'s strict regex, which as written would refuse `meeting: Platform Standup`.

**Migration correctness**

4. **[ARCH, AGY] Verification coordinates.**
   - `line` is 0-based in the original file and `col` is a character offset in the original line.
   - Verification first undoes the spans on the rewritten file. It then re-inserts deleted lines in ascending order. Dedup only deletes lines that weren't rewritten, so that order is exact.
   - Kept-summary records are keyed by the new path, and their lines count from the start of the body.
5. **[AGY, ARCH, PE] Read-only checks before deletion.** The old-reference scan and the check that every state key exists move into step 5, before `rmtree`. `build_plan` also refuses on stale state keys (0 today, per PE).
6. **[AGY] `ps -axww`** on both process calls.
7. **[ARCH] `apply` signature.** Add `log_dir: Path` and `rehearsal: bool`, and every test passes a temp `log_dir`. `default_process_check` moves to Task 7, and the overlap check uses `Path.is_relative_to`.

**Crash safety and restore**

8. **[PE] Restore info written early.**
   - Right after the clones, `apply` writes the restore commands plus a step marker to `migration.log`, and updates the marker at each step.
   - SIGHUP and SIGTERM get turned into exceptions.
   - The spec gets a runbook for "lock present, no FAILED/ABORTED line": read the log, then use the logged restore commands.
9. **[PE, CODEX] Sync after restore.** The restore commands copy `.obsidian/core-plugins.json` back from `<vault>.failed-<ts>` (the live copy was never changed). The restore test's fixture has Sync on and the tree hash still matches.

**Rollout**

10. **[PE, TPM] Go/no-go and merge check.**
    - (a) becomes `git -C <worktree> diff --stat <SHA> -- scripts skills hooks lib` plus an empty `git status --porcelain`.
    - After the merges, `git diff <SHA> origin/main -- scripts skills hooks lib` must be empty before the plugin update.
    - The release PR is based on main after PR 1 merges.
11. **[PE, TPM] Codex re-enable.** Refresh Codex's marketplace to 3.0.0, confirm its cache version, and only then set `enabled = true`. This happens after spec step 10 passes on every device.
12. **[TPM] Post-review loop.** Any code change after the rehearsal means re-running Task 10 Steps 2 to 8 and Task 11 Step 3, and refreshing the evidence block. The scratch copies live under `~/.cache/lyt-rehearsal/` instead of `/tmp`, so a reboot doesn't wipe them.
13. **[TPM] More spec edits.**
    - The CLI interface and its exit codes.
    - The `plan.json`/log location.
    - "At the release tag" becomes "at the rehearsed SHA".
    - Sitting step 5's merge order.
    - The baseline's `UV_PROJECT_ENVIRONMENT`.
    - Zoom UUIDs captured before Claude is closed.
14. **[PE] Commit only, never stash,** for the dirty vault tree.
15. **[CODEX] Task 11 snippet** uses `if [ -d "$day" ]; then find ...; fi`.
16. **[ARCH] Task 10 Steps 4 to 6** get the inline env and `--log-dir` written into each command, and the hash-refresh expectations come from a baseline `jq`.

**Pushed back**

- **[ARCH] iCloud.** Checked in round 1: no sign of iCloud on `~/Documents`.
- **[PE] The meeting-ingest Step 0 path is hardcoded, so ingest can't be rehearsed.** Already accepted: the first real run is at sitting step 9, and the fallback is to delete the new files.
- **[PE] Downgrading past a higher installed version.** Folded into the existing "can't be rehearsed" note. The 2.18.2 cache copy is the manual fallback.

## Final verdicts

PE: accept-with-changes | ARCH: accept-with-changes | TPM: accept-with-changes | CODEX: accept-with-changes | AGY: accept-with-changes

Round history: round 1 had CODEX reject; round 2 had CODEX and AGY reject; round 3 all five accept-with-changes.
