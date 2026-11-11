# Vault instructions: meetings section replacement

Paste these into `~/Documents/Work/CLAUDE.md` and `~/Documents/Work/AGENTS.md` at the sitting (vault docs step). Both files carry the same two passages, at lines 28 and 108-115 on 2026-11-09. Replace the "Before" text exactly with the "After" text. Nothing else in either file mentions `meetings/<date>-<slug>/`, `summary-default.md` or `_metadata.json`.

## 1. Folder table row (line 28)

Before:

```
| `meetings/`          | User  | Meeting recordings, transcripts, summaries               |
```

After:

```
| `meetings/`          | User  | Meetings by date: summaries and transcripts              |
```

## 2. Meeting Notes section (lines 108-115)

Before:

```
## Meeting Notes

Meeting notes live in `meetings/YYYY-MM-DD-topic/` with:

- `summary-*.md` — AI-generated summary
- `transcript-*.md` — Full transcript
- `recording.*` — Audio file (gitignored)
- `_metadata.json` — Optional metadata
```

After:

```
## Meeting Notes

Meeting notes live in `meetings/YYYY/MM/DD/`. Each meeting has:

- `<slug>.md` - the summary. Its frontmatter holds all the metadata (`meeting`, `date`, `source`, `meeting_uuid`, attendees and so on). A meeting with a transcript but no summary has a frontmatter-only `<slug>.md`.
- `<slug>.transcript.md` - the full transcript (optional)

The meeting ID is `YYYY-MM-DD-<slug>`, taken from the path. Link a meeting with `[[meetings/YYYY/MM/DD/<slug>]]`. Don't create `meetings/YYYY-MM-DD-*` folders. New meetings are written by `meeting-ingest` only.
```
