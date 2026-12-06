# v-flow

Move footage and photos between camera cards, long-term storage, and editing drives without ever losing track of the safe copy.

## Wait, what does it do?

v-flow is a CLI for people who shoot a lot of video and photos. It copies your camera card into a protected archive and proves the copy with checksums. It puts temporary copies on your editing SSD, files everything you export by Story (a trip, event, or series), tracks derived Project Assets (either copied as kept files or recorded with rebuild recipes), saves DaVinci Resolve backups, and deletes an editing copy only after verifying the archived original. Nothing is ever moved or deleted as a side effect of anything else.

You can drive it from the terminal, or just talk to Claude Code, Codex, or Cursor. The bundled skill teaches your agent the whole workflow.

## Install

```bash
curl -fsSL https://raw.githubusercontent.com/kaungzinye/v-flow/main/install_vflow.sh | bash
```

That installs the `v-flow` command plus the agent skill. Claude Code and Cowork users can grab the plugin instead, and the skill installs the CLI from PyPI on first use:

```
/plugin marketplace add kaungzinye/v-flow
/plugin install v-flow@v-flow
```

Then point it at your drives:

```bash
v-flow make-config
```

Then check the whole environment in one command, which tells you in plain words what works and what to fix:

```bash
v-flow doctor
```

## Use it

Ingest a card. Footage lands in a Shoot, photos in a Collection, one command:

```bash
v-flow ingest --source "/Volumes/SDCARD" --auto
```

Put a Shoot on your editing drive, and clean it up when you're done (cleanup verifies checksums and your Resolve project first):

```bash
v-flow checkout --shoot "2026-08-02_Ingest" --working-location work_ssd
v-flow cleanup  --shoot "2026-08-02_Ingest" --working-location work_ssd --project "Iceland" --confirm
```

The archive drive is laid out by kind, and everything made is filed by Story, a folder named `YYYY-MM_Name` for the month it starts:

```
1 Video/<Shoot>/         camera video
2 Photos/<Collection>/   camera photos
3 Exports/<Story>/       finished videos, cutdowns, Selects/, Photos/, Drafts/
4 Projects/<Story>/      Resolve/ backups and Assets/, plus a shared Library/
5 Personal/              your own files, which v-flow leaves alone
```

Your working drive mirrors that layout. Export from Resolve straight into the Story's Working Copy, `<working drive>/3 Exports/<Story>/`, and point `exports` at that folder. Then archive the Story's exports, or the loose one-offs into a yearly `YYYY_Misc` Story. Every copy is checksum-verified and the working files stay put:

```bash
v-flow archive --story "2026-06_Iceland" --dry-run
v-flow archive --story "2026-06_Iceland"
v-flow archive --loose
```

Re-exported a file that's already archived? Archive stops and asks which version to keep. `--on-change replace` overwrites the archived one. `--on-change keep-both` moves it to the Story's archived `Drafts/` as `<name> (YYYY-MM-DD).<ext>`:

```bash
v-flow archive --story "2026-06_Iceland" --on-change keep-both
```

When the working drive fills up, list its Working Copies oldest first, then remove the ones you're done with. A Story's exports only leave once every file verifies in the Archive, and checkout brings them back whenever you want them:

```bash
v-flow cleanup --list
v-flow cleanup  --story "2025-03_Tokyo" --dry-run
v-flow cleanup  --story "2025-03_Tokyo" --confirm
v-flow checkout --story "2025-03_Tokyo"
```

Archive derived Project Assets under a role subfolder, record rebuildable renders with a recipe, or prune superseded local files no Resolve timeline uses:

```bash
v-flow assets add --story "2026-06_Iceland" --source "./cleaned" --role cleaned --tier kept
v-flow assets add --story "2026-06_Iceland" --source "./remotion/captions.mov" --role renders --tier rebuildable --recipe "npx remotion render Captions" --tool remotion --composition Captions
v-flow assets prune --project "Iceland" --source "./remotion"
```

Moved media on the drive? Relink Resolve from a CSV of `old_path,new_path`:

```bash
v-flow relink --map moves.csv --all-projects --dry-run
```

Or skip the flags entirely and ask your agent:

> Ingest this card, then put the footage on my SSD.

Every state-changing command supports a dry run, names the safety gate that failed, and leaves your card and archive intact on any error.

Every decision v-flow needs has a flag that carries it, such as `--confirm` for a deletion or `--merge-into` for a date overlap. Reach one without the flag and without a terminal to ask, and the command stops and names the flag rather than guessing. Long copies print plain progress lines, and an interrupted run resumes when you re-run the same command.

## Notes

This is a personal tool that grew documentation. It works on macOS, it's tested, and it guards your media obsessively. Still, expect sharp edges in places one person's workflow never reached.

## Docs

- [The agent skill](skills/v-flow/SKILL.md): the workflow reference, branch by branch
- [Domain language](CONTEXT.md): what Story, Shoot, Collection, Archive, and friends mean precisely
- Every command: `v-flow --help`

## Contributing

Issues and PRs welcome. Read [CONTEXT.md](CONTEXT.md) first. The vocabulary is load-bearing.
