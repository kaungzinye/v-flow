# Manage derived Project Assets

A **Project Asset** is derived media created during editing for one Story that is neither a Camera Original nor a Story export, such as Remotion renders, censored cuts, cleaned audio, script-made crops, or frame-rate conforms.

A Story's Project Assets live in `Assets/` inside its folder under the projects root: `4 Projects/<Story>/Assets` by default, with the root configurable via `v-flow set layout.projects <subpath>`. The Story's Resolve backups sit beside them in `Resolve/`, and shared SFX, songs, and LUTs live in `4 Projects/Library/`. Unlike flat Shoots, role subfolders such as `renders/`, `cleaned/`, `censored/`, and `conforms/` are preserved. The folder carries a hidden SHA-256 manifest (`.vflow-manifest.json`).

Every Project Asset belongs to one of two tiers:

- **Kept Asset** (`--tier kept`): copied into the Archive and verified by SHA-256 checksum. Use for hard-to-recreate assets like censored cuts, cleaned audio, or edited demos.
- **Rebuildable Asset** (`--tier rebuildable`): not copied by default. The manifest records its SHA-256, size, path, and a rebuild recipe (`--recipe`, plus optional `--tool`, `--composition`, `--repo`, `--commit`, `--script`, and `--input`). Pass `--archive` to copy and verify a rebuildable file into the Archive anyway.

## Add Project Assets

1. Resolve the Story name (`YYYY-MM_Name` or `YYYY_Misc`), the local source file or folder, the optional role subfolder, and the tier (`kept` or `rebuildable`). For `rebuildable`, confirm the rebuild recipe text and any optional recipe fields.

2. Preview first without writing anything:

   ```bash
   v-flow assets add --story <story> --source <path> --role <role> --tier kept --dry-run
   v-flow assets add --story <story> --source <path> --role <role> --tier rebuildable --recipe "<how>" [--tool <tool>] [--composition <id>] [--repo <repo>] [--commit <sha>] [--script <path>] [--input <path>] [--archive] --dry-run
   ```

   Summarize the planned files, tiers, destinations, and any conflicts.

3. After approval, run the same command without `--dry-run`. Source files are never moved or deleted.

   Complete when kept files are copied and verified (or rebuildable recipes are written) in the Story's hidden Assets manifest.

## List and verify Project Assets

List a Story's manifest, optionally filtered by `--role` or `--tier`, and pass `--verify` to check archived SHA-256 checksums on disk:

```bash
v-flow assets list --story <story> [--role <role>] [--tier kept|rebuildable] [--verify]
```

## Check out and clean up a Project Assets Working Copy

1. Offer Checkout to a named Working Location (`<working_root>/4 Projects/<Story>/Assets`) or Direct Archive Access. Preview Checkout first:

   ```bash
   v-flow assets checkout --story <story> --working-location <name> --dry-run
   v-flow assets checkout --story <story> --direct-archive-access
   ```

   Only archived assets are copied. Recipe-only rebuildables are listed with their rebuild instructions. After approval, run without `--dry-run`.

2. To remove a Project Assets Working Copy, preview every safety gate first (Archive safety, Archive checksum verification, Working Copy checksum verification, and Resolve relink validation):

   ```bash
   v-flow assets cleanup --story <story> --working-location <name> --dry-run
   ```

   Pass `--resolve-project <name>` if the Resolve project name differs from the Story.

3. Summarize the verified files and Resolve checks. Obtain explicit user approval, then run with `--confirm`:

   ```bash
   v-flow assets cleanup --story <story> --working-location <name> --confirm
   ```

   Use `--skip-resolve-validation` only when the user explicitly accepts that risk. Archive verification and `--confirm` still apply.

## Prune unused local asset versions by Resolve usage

When superseded renders or scratch files pile up in a local folder (such as `r4`, `r5`, `r7`, and `r12` beside the one active `r13`):

1. Run a read-only listing first to see which local files are used by any timeline in the Resolve Project and which are unused:

   ```bash
   v-flow assets prune --project <resolve-project> --source <local-dir>
   ```

2. To delete unused files, preview the deletion first:

   ```bash
   v-flow assets prune --project <resolve-project> --source <local-dir> --delete --dry-run
   ```

3. Review the exact unused file list with the user. Only after explicit approval, run with `--delete --confirm`:

   ```bash
   v-flow assets prune --project <resolve-project> --source <local-dir> --delete --confirm
   ```

   Pruning refuses any folder inside the Archive and refuses to delete when the Resolve Project has zero timelines.

## Safety gates

- Never move or delete originals during `assets add`.
- Stop on Archive content conflicts rather than overwriting.
- Keep Archive contents untouched during `assets cleanup` and `assets prune`.
- Never pass `--confirm` before the user approves the exact file list from a preview.
