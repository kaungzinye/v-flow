# Put media on an editing drive or free that space

A **Working Copy** is a verified copy of archived media on a working location, a laptop or SSD. It mirrors the Archive layout: a Shoot's footage sits at `<working location>/1 Video/<Shoot>/` and a Story's exports at `<working location>/3 Exports/<Story>/`. **Checkout** creates or repairs one; **Cleanup** removes one.

## Put footage on a laptop or SSD

1. Resolve which Shoot the user means and where they want to edit.

   Offer two choices:
   - copy the footage to a configured laptop or SSD;
   - edit directly from the Archive without creating another copy.

   Introduce these as Checkout to a named Working Location and Direct Archive Access. Complete when exactly one choice is explicit.

2. For a Working Copy, preview first:

   ```bash
   v-flow checkout --shoot <shoot> --working-location <name> --dry-run
   ```

   Summarize verification, conflicts, required space, and destination. After approval, run the same command without `--dry-run`.

   For editing directly from long-term storage, run:

   ```bash
   v-flow checkout --shoot <shoot> --direct-archive-access
   ```

   Complete when the CLI reports a verified Working Copy or the Archive paths to edit from.

3. Report the active editing path and the protected Archive path separately.

## Bring back a Story's exports

A Story's exports Working Copy is where Resolve renders land and where `v-flow archive --story` reads from. Checkout recreates it from the Archive, or repairs it by restoring every missing file, verified by SHA-256 with modification times kept. A file that differs from the archived version stays as it is and is listed, because it is a newer export waiting for `v-flow archive --story <story> --on-change replace|keep-both`.

```bash
v-flow checkout --story <story> --dry-run
v-flow checkout --story <story>
```

Without `--working-location`, the Story lands on the working location whose exports root is the configured `exports` folder. Name another working location with `--working-location <name>`.

Complete when the CLI reports every archived file copied or already verified.

## See what fills a working location

```bash
v-flow cleanup --list [--working-location <name>]
```

The list shows every Shoot and Story exports Working Copy on the working location, oldest first by its newest file, with sizes, file counts, and archive status by path and size. It removes nothing. Help the user choose what leaves, then clean each one up below.

## Remove a Story's exports

1. Resolve the Story. Preview:

   ```bash
   v-flow cleanup --story <story> --dry-run
   ```

   Cleanup checks every file in the Working Copy against the archived Story, by SHA-256 against the Story manifest and a fresh hash of the archived copy. Any file that is unarchived, changed, or in `Tests/` stops it and is listed. Archive those first, or let the user move them out.

2. Obtain the user's approval in words, then run with `--confirm` (or `--yes`):

   ```bash
   v-flow cleanup --story <story> --confirm
   ```

   Complete when deleted and failed counts account for every planned file. The archived Story is unchanged, and `v-flow checkout --story <story>` brings it back.

## Remove temporary editing footage

1. Confirm that the target is a Checkout-created Working Copy, not the Archive. Resolve its Shoot, named Working Location, and Resolve Project.

2. Explain that Cleanup first verifies the Archive copy and checks whether Resolve still depends on the temporary files. Preview every check:

   ```bash
   v-flow cleanup --shoot <shoot> --working-location <name> --project <project> --dry-run
   ```

   Complete when Archive checksums pass and Resolve media is confirmed or listed for relinking.

3. Summarize the Resolve effects and exact files planned for deletion. Obtain the user's approval in words, then run the same command without `--dry-run` and with `--confirm`, which answers the deletion confirmation gate:

   ```bash
   v-flow cleanup --shoot <shoot> --working-location <name> --project <project> --confirm
   ```

   Without `--confirm` the CLI stops and names the flag rather than deleting anything, so never pass it before the user has approved the file list.

   Complete when deleted and failed counts account for every planned file.

Use `--skip-resolve-validation` only when the user explicitly accepts that one risk. Archive verification and `--confirm` still apply.

## Safety gates

- Keep Archive contents in place.
- Stop a Shoot Checkout on a content conflict, and any Checkout on insufficient drive capacity or an archived file that fails its checksum.
- Keep a changed Story export in place during Checkout.
- Stop Cleanup on an Archive target, checksum failure, unresolved Resolve media, unavailable Resolve, a Story file not verified in the Archive, or a deletion the user has not approved with `--confirm`.
- `cleanup --list` never removes anything.
