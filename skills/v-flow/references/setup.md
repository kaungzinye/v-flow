# Set up drives

Explain the storage choices before asking for paths:

- **Archive** — the protected, long-term location for original media and retained outputs; usually an HDD.
- **Working location** — a named laptop or fast drive that holds Working Copies, laid out like the Archive: footage under `1 Video/`, Story exports under `3 Exports/`.
- **Exports** — the working location's exports root, such as `/Volumes/T7/3 Exports`, where Resolve renders land in one `YYYY-MM_Name` Story folder per trip, event, or series before v-flow copies them into long-term storage.

## Configure

1. Run `v-flow doctor` first, in this branch and whenever any v-flow command behaves unexpectedly.

   It reads configuration, every storage role, the Archive layout roots, the Resolve connection, and the installed version, changes nothing, and prints one line per check. A line marked `[fail]` names the exact next action; `[info]` lines describe what a later command will need. Relay the failing lines to the user in their own words.

   Complete when every `[fail]` line is either fixed or understood, or the output says the config file is absent. The `Story exports` line says whether `exports` is a working location's exports root. When it is not, suggest pointing it there so exports land in Story Working Copies.

2. Run `v-flow locations` to inspect what is already configured.

   Complete when each existing location has a path and availability result, or configuration is absent.

3. If configuration is absent, run `v-flow make-config`. It refuses to replace an existing file until the user asks for that, which `--overwrite` says. Ask for one location at a time, explain its purpose, and set the confirmed path:

   ```bash
   v-flow set archive <path>
   v-flow set exports <path>
   v-flow set working.<name> <path>
   v-flow set settings.laptop_free_space_reserve_gb <number>
   ```

   Set `working.<name>` before `exports`, and set `exports` to that working location's exports root, `<working location>/3 Exports` under the default layout.

   Complete when the long-term Archive, at least one working location, the Exports folder, and laptop free-space reserve are explicit.

   Five optional keys name where each root sits inside the Archive. Set them only when the user wants a layout other than the default, and keep each value a relative subpath of the Archive:

   ```bash
   v-flow set layout.video <subpath>     # default 1 Video: Shoots
   v-flow set layout.photos <subpath>    # default 2 Photos: Collections
   v-flow set layout.exports <subpath>   # default 3 Exports: Story exports
   v-flow set layout.projects <subpath>  # default 4 Projects: Story Resolve/ and Assets/, plus Library/
   v-flow set layout.personal <subpath>  # default 5 Personal: personal files v-flow leaves alone
   ```

4. Run `v-flow doctor` again.

   Complete when it exits 0, its reported Archive layout is the one the user wants, and unavailable drives are clearly identified without changing their saved paths.

## Refresh the installed skill

When the user wants installed v-flow guidance refreshed from a trusted checkout:

1. Show the repository and target skill directories.
2. Run `./install_vflow.sh --skills-only` from the checkout.
3. Confirm each target contains the checkout's single `vflow` skill.

Complete when Codex, Claude Code, and Cursor copies match the checkout. Media and configuration remain unchanged.

## Safety gates

- Change one confirmed setting at a time.
- Keep setup operations outside media folders.
- Treat an unplugged drive as unavailable, not as permission to choose another path.
