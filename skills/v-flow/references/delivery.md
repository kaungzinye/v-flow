# Archive Story exports and the Resolve project

Everything the user makes is filed by **Story**: a trip, event, or series, in a folder named `YYYY-MM_Name` for the month it starts (such as `2026-06_Iceland`). A one-off video with no Story belongs to the yearly `YYYY_Misc` Story.

Resolve exports land straight in the Story's Working Copy, `<working location>/3 Exports/<Story>/`, which the configured `exports` location points at. When a Story's Working Copy is missing or incomplete, `v-flow checkout --story <story>` restores it from the Archive (see [working-copies.md](working-copies.md)). The Story's Working Copy holds:

- finished videos and their cutdowns (TikTok, LinkedIn, vertical versions) at the top level, with sidecars (`.srt`, `.ttml`, `.wav`, `.mp3`) beside them
- `Selects/` for graded single clips
- `Photos/` for photo exports
- `Drafts/` for drafts
- `Tests/` for test renders, which stay out of the Archive

## Archive a Story

**Archive** copies the Story's Working Copy to `3 Exports/<Story>/` in the Archive, every file type, subfolders kept. Hidden files (`.DS_Store`, `._*`) and `Tests/` stay out. Each copy is verified by SHA-256 and recorded in the Story's hidden `.vflow-manifest.json`. Working files are never moved or deleted.

1. Resolve the Story folder name. If the user's folder does not follow `YYYY-MM_Name` or `YYYY_Misc`, ask them to rename it first. The command refuses other names.

2. Preview:

   ```bash
   v-flow archive --story <story> --dry-run
   v-flow archive --story <story> --file <name> [--file <name> ...] --dry-run
   ```

   `--file` takes a file name or a Story-relative path such as `Selects/A001.mov`. The preview lists each file as Would copy, Already archived, or Changed.

   Complete when the user has seen what copies and every changed file.

3. A Changed file is a re-export whose content differs from the version already archived at the same path. Without an answer the command stops, changes nothing, and names `--on-change`. Ask the user which they want:
   - `--on-change replace`: the new version replaces the archived one.
   - `--on-change keep-both`: the archived version moves to the archived Story's `Drafts/` as `<stem> (YYYY-MM-DD)<ext>`, dated by when it was archived, and the new version takes the original path.

   Either way the manifest is updated and every copy is verified. Preview again with the chosen flag and `--dry-run`.

4. After approval, run the same command without `--dry-run`. Re-running is safe: files already archived with the same checksum are reported and skipped.

   Complete when every file is copied, replaced, kept both, or already archived and the Story's Working Copy is unchanged.

## Archive loose one-offs

Files at the top level of the exports folder, outside any Story folder, file into `3 Exports/<YYYY>_Misc/`. The year comes from the file's embedded creation time when ffprobe is available, else its modification time.

```bash
v-flow archive --loose --dry-run
v-flow archive --loose
```

Summarize which `YYYY_Misc` Story each file lands in before running without `--dry-run`.

## Save the Resolve project

**Finish** completes a Story when every export in its Working Copy is archived and a portable Project Backup is verified at `4 Projects/<Story>/Resolve/`. Finish also reports the Story's Project Assets from `4 Projects/<Story>/Assets/`. Finish keeps local files.

1. Resolve the Story and its Resolve project name. Pass `--resolve-project` when the Resolve project is named differently from the Story folder.
2. Run `v-flow finish --story <story> [--resolve-project <name>] --dry-run`.
3. Explain the planned Resolve backup, any export not yet archived, and the Project Assets summary. After approval, run without `--dry-run`.
4. Report verified exports, the Project Backup path, copied or already-present backups, Project Assets status (archived, recorded, or untracked), and local retention.

Complete when Resolve exports a verified Project Backup with stills and LUTs and every local file remains present.

## Relink Resolve after media moved

When files moved on the drive, relink Resolve from a CSV whose header is `old_path,new_path`:

```bash
v-flow relink --map <csv> --project <resolve-project> --dry-run
v-flow relink --map <csv> --all-projects --dry-run
```

The preview reports per project the items matched, the items already at a new path, and old paths no item uses. After approval, run without `--dry-run` and report relinked and unresolved items.

## Copy metadata

When the user wants metadata copied into exports, resolve the exact original and export folders, explain that target-file metadata changes in place, then run:

```bash
v-flow copy-meta --source-folder <source> --target-folder <target>
```

Complete when updated and unmatched targets are reported.

## Safety gates

- Name every Story `YYYY-MM_Name` or `YYYY_Misc`.
- Keep Archive and Finish copy-only.
- Stop on any changed archived export and let the user choose with `--on-change`.
- Access Resolve through the supported adapter.
