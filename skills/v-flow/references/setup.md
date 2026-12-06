# Set up drives

Explain the storage choices before asking for paths:

- **Archive** — the protected, long-term location for original media and retained outputs; usually an HDD.
- **Exports** — the folder where rendered videos appear before v-flow copies them into long-term storage.
- **Working location** — a named laptop or fast drive that may hold temporary footage for editing.

## Configure

1. Run `v-flow doctor` first, in this branch and whenever any v-flow command behaves unexpectedly.

   It reads configuration, every storage role, the Archive layout roots, the Resolve connection, and the installed version, changes nothing, and prints one line per check. A line marked `[fail]` names the exact next action; `[info]` lines describe what a later command will need. Relay the failing lines to the user in their own words.

   Complete when every `[fail]` line is either fixed or understood, or the output says the config file is absent.

2. Run `v-flow locations` to inspect what is already configured.

   Complete when each existing location has a path and availability result, or configuration is absent.

3. If configuration is absent, run `v-flow make-config`. It refuses to replace an existing file until the user asks for that, which `--overwrite` says. Ask for one location at a time, explain its purpose, and set the confirmed path:

   ```bash
   v-flow set archive <path>
   v-flow set exports <path>
   v-flow set working.<name> <path>
   v-flow set settings.laptop_free_space_reserve_gb <number>
   ```

   Complete when the long-term Archive, Exports folder, at least one editing location, and laptop free-space reserve are explicit.

   Three optional keys name where each media kind sits inside the Archive. Set them only when the user wants a layout other than the default, and keep each value a relative subpath of the Archive:

   ```bash
   v-flow set layout.footage_raw <subpath>     # default Video/RAW
   v-flow set layout.photo_raw <subpath>       # default Photo/RAW
   v-flow set layout.project_assets <subpath>  # default Project Assets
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
