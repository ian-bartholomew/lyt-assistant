# Adversarial review: Meetings date hierarchy

- **Plan:** docs/superpowers/specs/2026-11-09-meetings-date-hierarchy-design.md
- **Reviewed:** 2026-11-09
- **Rounds:** 3
- **Termination:** round-limit-save

## Findings incorporated this session

Round 1 (all incorporated, commit 7a54c04): see the commit diff.

Round 2 (all incorporated, commit 1a173d1): see the commit diff. Main change: the round 1 recovery design was replaced with APFS clones.

Round 3 (all incorporated):

- [ARCH, AGY, CODEX] Steps: write new files, verify against the legacy source, then delete legacy folders.
- [ARCH, CODEX, PE] Lock: holds the PID, stays in place on failure until restore; honored by flush, compile, compile-meetings, lint, query and `utils.save_state`; `flush.py` keeps its context file and logs loudly on a stale lock.
- [PE, ARCH, TPM] Close every Claude session; `pgrep -x claude` precondition; the script takes its own clones (`cp -c -pR`) after the lock and preconditions.
- [TPM, AGY] Rollout: release PR 1 and stage PR 2 before the sitting; sitting order is close, pause sync, baseline, migrate, plugin update, PR 2, verify, docs and commit, ingest, resume sync.
- [PE, TPM] Rollback window closes when sync resumes; recovery for legacy folders pushed back by a device.
- [CODEX, ARCH] Pre-scan moves action-item state keys for any line a rewrite changes (0 today); definition of done compares every key and status.
- [CODEX] Transcripts are excluded from link rewriting.
- [CODEX] Pre-scan refuses on metadata conflicts, unknown files, bad folder names and destination collisions.
- [CODEX, ARCH] `plan.json` is deterministic and records source SHA-256 hashes.
- [ARCH] Real-state hash check is rehearsal-only; committed tests use synthetic fixtures.
- [ARCH] Vault commit includes every path in `plan.json`.
- [ARCH] `meetings.py write` and `find-uuid` interface specified.
- [TPM] Rehearsal takes its own old-code baseline; command paths named; vault docs before the ingest check; ingest must write nothing for baseline meetings.
- [AGY] Bare-ID wikilinks with heading, block and label parts; Markdown-link and YAML forms covered.

Pushed back in round 3:

- CODEX `foo.transcript` collision: slugs are `[a-z0-9-]` only. The destination collision check covers it anyway.
- AGY "unplanned" recording loss: dropping them was Ian's decision; they live in the clone for 30 days; `*.mp3` and `*.flac` are already gitignored.
- AGY open file handles on swap: Obsidian and every Claude session are closed during the sitting.

## Final round persona reports

## Staff Platform Engineer

### Critical issues

1. **Old-version hooks ignore the lock.** Any Claude session opened before Rollout step 3 keeps its old `CLAUDE_PLUGIN_ROOT`. When it ends, SessionEnd runs the 2.18.x `flush.py`, which has no lock check. That flush appends to `raw/daily/<today>.md`, and after 18:00 it starts the old `compile.py` (`flush.py:144-175`). That `compile.py` loads `state.json`, then saves it non-atomically at the end (`utils.py:37`). If it saved after the migration's step 4, it would wipe out the refreshed hashes and trigger a full paid recompile. The `pgrep` only catches processes that are already running, not ones that start later.
2. **Stale sessions can also run the old `/end-of-day` meeting-ingest.** On a migrated vault it finds no legacy folders, so dedup sees nothing and it re-ingests the last 5 days in the old layout. That is the duplicate anti-goal, and the legacy guard that would stop it only exists in the new code.
3. **The clone check is existence-only.** A clone left over from an earlier aborted attempt would pass. Separately, sessions that end during step 3 (which is probably done inside Claude) write to the vault after the clone was taken, so a rollback silently drops those writes.
4. **Rollback stops being safe at step 7, and the plan says "same sitting" instead.** Sync's database lives in app data, not in the vault. Once desktop has synced the new tree, swapping the clone back gives a mix of both layouts, which is the half-migrated anti-goal.
5. **A killed run leaves the lock behind.** If the script dies from SIGKILL, a closed terminal or a crash, the lock stays and every later `flush.py` exits quietly. The plan doesn't say whether the context file is kept for a later retry; `flush.py` deletes it on its other skip paths. Every session flush after that is lost with no alert.

### Missing or unaddressed

- `lint.py` and `query.py` also call `save_state` and don't honor the lock.
- The step 1 baseline is taken before step 3. Today's daily log changing in between can make the compile.py dry-run comparison fail, or hide a real difference.

### Assumptions to challenge

- That `cp -c -R` keeps file mtimes. If it doesn't, a rollback marks every file as changed for Sync and for mtime-based queries. Check this in the rehearsal, or use `-p`.

### Suggested changes

- Rollout order: before step 2, close every Claude session, and add a precondition that `pgrep -f claude` finds nothing. Make the clone the last step before `--apply`.
- Steps / Preconditions: create the lock before running `pgrep`. Write the PID into the lock. Check that the clone is fresh by comparing it with the live `state.json` and the `meetings/` listing. Have `flush.py` keep the context file and log loudly when the lock holder's PID is dead.
- Rollback: state plainly that the rollback window ends when step 7 starts.

### Verdict: accept-with-changes

---

## Staff Software Architect

### Critical issues

1. **Removing the lock on failure opens the worst window.** Step 2 deletes the legacy folders before Step 3 verifies anything. If verification fails, the script still removes `migration.lock`. That leaves a new-layout vault with stale `state.json` hashes, the legacy-folder guard no longer fires, and the next session-end hook runs `flush.py` → `compile.py`, which recompiles everything (spending API money) or writes state on top of a broken tree. On failure the lock should stay until the restore is done.
2. **Deleting before verifying.** "Byte-identical to its source" and "summary body unchanged" need a source, but Step 2 has already deleted it. Either verify against the clone (the plan doesn't say so) or write the new tree, verify it, and only then delete the legacy folders.
3. **The clone can go stale.** The clones are taken in Rollout step 2, then step 3 ships code, most likely from a Claude session (`gh pr merge`, plugin update). That session's hooks can write `state.json` and wiki files after the clone exists, and no lock exists yet. The precondition only checks that a clone "exists next to the vault", not that it's fresh or the right one. Fix: the script takes the clones itself, after preconditions and after creating the lock.
4. **The real-state fixture leaks private data.** The test "on a fixture copied from real state" puts private meeting summaries in the lyt-assistant repo. It should be a local-only check during the rehearsal, not a committed fixture.

### Missing or unaddressed

- Rollout step 6 commits only `meetings/` and the docs, so the link rewrites in `wiki/` and `raw/` are left uncommitted among the unrelated dirty files. The vault's git history then has broken links at that commit.
- The `scripts/meetings.py write` contract is unspecified: how the meeting-ingest skill passes the summary body, the transcript and the metadata (stdin JSON? temp files?), and its exit codes.

### Assumptions to challenge

- "Item hashes don't change." Link rewrites inside summary bodies would change any action-item line that contains a meeting link. There are 0 such links today (I grepped), but nothing guards against one appearing before apply. The pre-scan should flag action-item lines it would rewrite.
- `--apply` refuses if the plan differs from the saved `plan.json`. That only works if the plan is deterministic: no timestamps, sorted keys. The plan doesn't say so.

### Suggested changes

- Steps (`--apply`): reorder to write new, verify, delete legacy; on failure, keep the lock.
- Rollback: the script creates the clones itself while holding the lock, and Rollout step 2 is reduced to pausing sync.
- Tests: replace the committed real-state fixture with a rehearsal-only check.
- Rollout step 6: commit every path the migration rewrote, taken from `plan.json`.
- Migration script: specify the `meetings.py write` interface and make `plan.json` deterministic.

### Verdict: accept-with-changes

---

## Technical Project Manager

### Critical issues

1. The window from baseline through clone to apply (steps 1 to 4) has no protection. `migration.lock` only exists during `--apply`. Step 3 (PR merges with CI gating, `claude plugin` update) will realistically happen in a Claude session. Its hooks run `flush.py`, which spawns `compile.py` (scripts/flush.py:145-170) and writes vault logs and `state.json` after the baseline and after the clone. The result is a noisy DoD diff, and a rollback that silently drops those writes.
2. Release CI sits on the critical path while Sync is off everywhere and Obsidian is closed. If PR 1's CI or the release fails in step 3, Ian is stranded with a stale clone. "About an hour" has no basis.
3. The rehearsal has nothing to compare against. Step 0 runs the DoD checks on scratch copies, but the old-code baseline only exists in step 1, and only for the real vault. The plan also never says which code path runs each DoD command: plugin cache, checkout, or installed version.
4. Step 5 runs `meeting-ingest` (a Claude session) before step 6 updates the vault `CLAUDE.md`/`AGENTS.md`, so the agent reads stale layout docs. "Finds no duplicates" is also unfalsifiable if Zoom has no meetings from the last 5 days.
5. The clone precondition is weak. "Exists next to the vault" with `<ts>` is satisfied by any older clone, for example one from an aborted attempt. The state-dir clone isn't checked at all.

### Missing or unaddressed

- What to do if step 7 finds legacy folders pushed back from a device.
- An explicit statement that clone rollback is invalid once Sync resumes, since swapping the clone back would push old folders to every device.
- `compile-meetings.py` doesn't honor the lock.

### Assumptions to challenge

- That cutting a release doesn't auto-update the plugin in other sessions before step 4.
- That step 3 can be done "from a plain terminal" when CLAUDE.md requires the `pr-gate` subagent before merge.

### Suggested changes

- Rollout order step 1: create `migration.lock` by hand before the baseline. Keep it until step 5, and have `--apply` accept a lock that's already there.
- Rollout order step 3: merge and release PR 1 (and stage PR 2) before the sitting. During the sitting, do only the plugin update and the PR 2 merge. Confirm auto-update is off.
- Rollout order step 0: capture an old-code baseline on the scratch copies first, and name the exact command path for both old and new code.
- Steps (`--apply`) precondition 1: require `--vault-clone`/`--state-clone` paths, and check that their `state.json` hash equals the live one.
- Rollout order: move step 6 before step 5's ingest. Define the expected ingest output: zero writes for meetings that existed at baseline.
- Rollout order step 7: add a legacy-folder recovery action, and state that clone rollback closes here.

### Verdict: accept-with-changes

---

## Codex — Independent Skeptic

### Critical issues

1. **Failure releases the lock on a broken vault.** After the legacy folders are deleted, verification or the state refresh can still fail. Removing the lock then lets hooks compile partly migrated data, and the legacy-folder guard sees nothing wrong. The clone allows recovery but doesn't stop further writes before the restore.
2. **Link rewrites can change action-item identity.** Item hashes depend on the action-item text, so rewriting a meeting link inside an item changes its key. Keeping the same summary doesn't stop already-triaged items from coming back, and comparing only pending keys misses this.
3. **The transcript requirements contradict each other.** Transcripts are Markdown, so they're inside the rewrite scope, yet every kept transcript must stay byte-identical. A transcript containing an old meeting link can't satisfy both. Decide which guarantee wins before implementation.
4. **The filename namespace allows destructive collisions.** Meetings named `foo` and `foo.transcript` on the same day produce the same path for the first meeting's transcript and the second meeting's summary. The same-slug collision rule doesn't cover this. Excluding every `*.transcript.md` also hides the second summary without warning.
5. **Metadata preservation has no conflict policy.** If `_metadata.json` and the summary frontmatter have the same key with different values, one flat mapping can't keep both. "Every field … equal" becomes impossible, and that may only be discovered after the destructive writes.

### Missing or unaddressed

- Explicitly rejecting or keeping unrecognized files before whole legacy folders are deleted.
- An immutable input manifest. Matching counts and rewrite details don't prove the source bytes stayed the same after review.

### Assumptions to challenge

- Unchanged meeting IDs don't imply unchanged action-item identities.
- Valid slugs aren't necessarily safe across the combined summary and transcript namespace.

### Suggested changes

- **Steps (`--apply`):** keep a persistent failure marker that every writer honors until the restore or a successful verification.
- **Definition of done:** compare every triaged key and its status. Explicitly migrate the keys affected by rewritten item text.
- **Target layout:** reserve the transcript suffix, and check every destination path for collisions before writing.
- **Migration script:** pre-check for metadata conflicts and unknown files, and tie the approval to hashes of the source content.
- **What counts as an old path:** reconcile transcript rewriting with byte preservation.

### Verdict: accept-with-changes

---

## Antigravity — Independent Skeptic

### Critical issues

1. **Early deletion:** step 2 deletes the legacy folders before step 3 verifies the metadata, YAML and links. Any verification failure aborts with files already destroyed, which forces a full directory-swap rollback instead of a clean exit.
2. **Inverted deployment order:** step 3 ships code and updates the plugin before step 4 migrates the vault. Because the new readers error out on legacy folders, a migration failure leaves the tools unusable until the plugin is downgraded and the dotfiles are reverted.
3. **Unplanned recording destruction:** 1.8 GB of recordings are deleted and survive only in clones that get purged after 30 days, which is permanent loss with no archive. Step 6 also adds only `*.wav` to `.gitignore`, missing `*.mp3` and `*.flac`.
4. **Sync resurrection gap:** turning Sync back on for mobile devices routinely restores deleted folders from their local cache. Step 7 checks for resurrected legacy folders but defines no automatic cleanup, so the readers stay halted by the legacy-folder guard.

### Missing or unaddressed

- Anchor handling for bare links: the rewrite patterns leave out variants like `[[<id>#heading]]` and `[[<id>#^block|label]]`.
- Ambiguous clone validation: step 1 checks for timestamped clones (`.pre-meetings-<ts>`) without an explicit path flag, so a stale rehearsal clone could satisfy the guard.
- Vault git contamination: the link rewrite edits files that already have uncommitted changes, mixing migration diffs with unrelated work.

### Assumptions to challenge

- *That swapping directories is safe:* swapping live vault directories with `mv` breaks open file handles, Obsidian's file watchers and the git index.
- *That only wikilinks exist:* the rewrite logic ignores standard Markdown links (`[text](meetings/<id>/...)`).

### Suggested changes

- Steps (`--apply`): move the legacy-folder deletion to after step 3's verification passes.
- Rollout order: swap steps 3 and 4. Migrate and verify the vault before releasing code and updating the plugin.
- Rollout order: add a proper archive for the audio files, and add `*.mp3` and `*.flac` to the vault `.gitignore`.

### Verdict: reject

## Final consolidated findings

1. [ARCH, AGY, CODEX] Steps: write new, verify against the legacy source, then delete legacy.
2. [ARCH, CODEX, PE] Lock: PID inside, kept on failure, honored by every writer; `flush.py` keeps its context file and logs a stale lock.
3. [PE, ARCH, TPM] Close every Claude session; `pgrep` precondition; the script takes its own clones with `cp -c -pR`.
4. [TPM, AGY] Rollout: release PR 1 before the sitting; migrate before the plugin update and PR 2 merge.
5. [PE, TPM] Rollback window closes when sync resumes; recovery for resurrected legacy folders.
6. [CODEX, ARCH] Action-item identity: pre-scan moves affected keys; definition of done compares every key and status.
7. [CODEX] Transcripts excluded from link rewriting.
8. [CODEX] Pre-scan refusals for metadata conflicts, unknown files and destination collisions; deterministic `plan.json` with source hashes.
9. [ARCH] Real-state hash check rehearsal-only.
10. [ARCH] Vault commit includes every path in `plan.json`.
11. [ARCH] `meetings.py write` interface.
12. [TPM] Rehearsal baseline, named command paths, docs before ingest check, zero-write ingest expectation.
13. [AGY] Bare-ID anchor and label variants.

## Final verdicts

PE: accept-with-changes | ARCH: accept-with-changes | TPM: accept-with-changes | CODEX: accept-with-changes | AGY: reject
