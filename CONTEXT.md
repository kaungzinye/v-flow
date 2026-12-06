# v-flow Media Lifecycle

v-flow preserves camera originals, places media for active editing, and retains everything made from them, filed by Story, without taking ownership of DaVinci Resolve's editing and grading model.

## Archive layout

The Archive root is the drive root. Each root below is a configurable subpath of it (`layout.video`, `layout.photos`, `layout.exports`, `layout.projects`, `layout.personal`):

```
1 Video/<Shoot>/                    camera video
2 Photos/<Collection>/              camera photos
3 Exports/<Story>/                  everything made
4 Projects/<Story>/Resolve/         Project Backups
4 Projects/<Story>/Assets/          Project Assets
4 Projects/Library/                 shared SFX, Songs, Grades and LUTs
5 Personal/                         non-media personal files
```

v-flow manages the first four roots. It leaves the contents of `5 Personal/` alone, and doctor only reports whether it exists.

## Language

**Story**:
The unit of creative work: a trip, event, or series, such as Iceland, DBS PayNow, or Year End. A Story folder is named `YYYY-MM_Name` for the month the Story starts. A one-off video with no Story belongs to the yearly `YYYY_Misc` Story. One Story has one export folder under the exports root and one folder under the projects root, and maps to one Resolve project.
_Avoid_: Project folder, job, album

**Story Export**:
Anything made for a Story and kept in its export folder. Story Exports are written into the Story's Working Copy under the exports root of the working location, then archived. Finished videos and their cutdowns (TikTok, LinkedIn, vertical versions) sit at the top level with their sidecars (`.srt`, `.ttml`, `.wav`, `.mp3`) beside them. Graded single clips sit in `Selects/`, photo exports in `Photos/`, and drafts in `Drafts/`. Test renders live in the Working Copy's `Tests/` folder and stay out of the Archive. The archived folder carries a hidden SHA-256 manifest recording each file's name, relative path, size, checksum, and archive time.
_Avoid_: Deliverable, render dump, Render folder, Editing Exports

**Loose Export**:
A file at the top level of the working location's exports root, outside any Story folder. Archiving files it into the `YYYY_Misc` Story for the year in its embedded creation time, or its modification time when no creation time is readable.
_Avoid_: Orphan, stray render

**Library**:
Shared editing material used across Stories, such as sound effects, songs, grades, and LUTs, held in `Library/` under the projects root.
_Avoid_: Project Asset, Story

**Shoot**:
Footage captured in a certain date range and stored as one named collection, held as one flat folder under the configured video root, `1 Video` by default. A Shoot receives one or more Import Batches and is independent of the Stories that use it.
_Avoid_: Story, day folder

**Import Batch**:
The media received from one camera card or source folder during a single ingest, recorded per file in every manifest that ingest writes. One card carrying both footage and photos records the same Import Batch into its Shoot Manifest and its Collection's manifest.
_Avoid_: Batch folder, card folder

**Shoot Manifest**:
The hidden `.vflow-manifest.json` inside a Shoot or Collection folder. It records the checksum algorithm and, per file, its name, byte size, checksum, card-relative path, Import Batch, and ingest time, plus the files excluded or deduplicated during ingest and the capture-date span its folder's contents cover.
_Avoid_: Sidecar, index

**Partial Shoot Manifest**:
A Shoot Manifest marked `"partial": true`, holding checksums for some of its folder's files while the rest stay unrecorded. Ingest writes one when a size match on an unindexed folder makes it hash a candidate file, so that file is never hashed again.
_Avoid_: Draft manifest, incomplete index

**Indexing**:
Hashing the files already sitting in a Shoot or Collection folder to give it a complete Shoot Manifest. Indexing is explicitly invoked, adds only the hidden manifest, moves and renames nothing, and leaves the folder's visible contents byte-for-byte identical. Entries it writes carry `"source": "indexed-in-place"` instead of Import Batch provenance.
_Avoid_: Scan, import, migration

**Collection**:
A freely named group of photos held as one flat folder under the configured photos root, `2 Photos` by default, together with their editing sidecars and a Shoot Manifest. A Collection takes the name of the Shoot its card fed, and an explicit Collection name overrides that. A Collection is its own folder with its own manifest, so it stands on its own where no footage exists, and v-flow never renames one.
_Avoid_: Photo shoot, album, day folder

**Camera Original**:
Unmodified source media together with its companion metadata, audio, proxy, and sidecar files.
_Avoid_: RAW when the camera format is not raw

**Project Asset**:
Derived media created during editing for one Story that is neither a Camera Original nor a Story Export, such as Remotion renders, censored or blurred cuts, cleaned audio, script-made crops, or frame-rate conforms. A Story's Project Assets live in `Assets/` inside its folder under the projects root, `4 Projects/<Story>/Assets` by default, with role subfolders preserved (such as `renders/`, `cleaned/`, `censored/`, and `conforms/`) and a hidden SHA-256 manifest recording each file's tier, size, relative path, source path, and time added.
_Avoid_: Scratch render, project dump, working folder

**Kept Asset**:
A Project Asset in the `kept` tier that is hard or slow to recreate, such as a censored cut, cleaned audio track, or edited demo. It is copied into the Archive and verified by checksum.
_Avoid_: Master, raw clip

**Rebuildable Asset**:
A Project Asset in the `rebuildable` tier that can be regenerated from code or inputs, such as a Remotion overlay or caption render. By default it is not copied into the Archive, and the manifest records a recipe (`how`, plus optional tool, composition, git repo and commit, script, and inputs) instead. An explicit flag can archive a copy anyway.
_Avoid_: Temp file, disposable cache

**Archive**:
Protected retained storage. Archiving copies an asset into the Archive and verifies the copy; it never moves or deletes the original location. When a Story Export already in the Archive has changed, archiving asks the user whether the new version replaces the archived one or both are kept.
_Avoid_: Backup-and-delete, cold storage

**Working Copy**:
An optional copy of archived media on a working location, either a Shoot's footage for editing or a Story's exports for quick access. It mirrors the Archive's folder layout and is removable after the Archive and Resolve safety gates pass, which is how older Stories and Shoots leave a full working location.
_Avoid_: Master, archive copy

**Direct Archive Access**:
Editing Camera Originals in place from the Archive without creating a Working Copy.
_Avoid_: Checkout

**Checkout**:
The creation or repair of a Working Copy of a Shoot or a Story's exports from the Archive at a working location. Without a named location, it uses the working location that holds the exports root. Checkout restores any file missing from the Working Copy.
_Avoid_: Restore, move

**Project Backup**:
A portable snapshot of a Story's Resolve project that preserves timelines, edits, and grades without owning the Camera Originals. It lives in `Resolve/` inside the Story's folder under the projects root.
_Avoid_: Project Library, media archive

**Finish**:
The state in which a Story has a verified Project Backup and every Story Export in its Working Copy is archived. Finish also reports whether the Project Assets used in the Story's Resolve timelines are archived or recorded. Finish does not remove local files.
_Avoid_: Cleanup, archive

**Relink**:
Pointing Resolve media-pool items at the new paths of moved files, from a map of old paths to new paths.
_Avoid_: Reconnect, conform

**Cleanup**:
An explicit removal of eligible Working Copies after archive verification, Resolve validation for Shoot footage, and user confirmation. When a working location runs short of space, Cleanup lists its Working Copies oldest first, and the user and their agent choose which leave.
_Avoid_: Archive, finish

**Restore**:
The creation of a new copy from the Archive at a chosen destination without changing the archived asset.
_Avoid_: Checkout when the destination is an active media workspace
