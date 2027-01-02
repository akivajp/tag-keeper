# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed

- On macOS, files with an NFD name are found in the catalog when the MCP server or the CLI is given
  the NFC form.
- Where version history is not available (no `/proc`, as on macOS), the web UI says so instead of showing a
  raw error.

### Changed

- The tests also run on macOS in CI.

## [0.28.1] - 2026-12-27

### Fixed

- A plan no longer stops half-way (and creating one no longer fails) when a folder on the way has
  become a file or cannot be read; that item is skipped with the reason.
- If the journal cannot be written (disk full), the item just moved is put back and the run stops,
  instead of leaving a moved or quarantined file that undo does not know about.
- **undo** stops when the root is missing (unmounted or moved) instead of recreating the old
  path and putting the files there.
- Applying and undoing a plan skip items whose folder has been replaced by a symlink that leads
  outside the root.
- Saving which items to skip can no longer destroy the plan file when the write fails.
- Two scans of the same root at the same time (the web server's automatic scan and `tag-keeper
  scan`) no longer fail with a UNIQUE constraint error.
- Tags written by another process on the same machine (the web server and the MCP server, for
  example) at the same moment are no longer missed until the next change.
- A quarantine folder inside a root is not scanned any more; its items were suggested for
  cleanup again, which broke undo of the first plan. If yours is inside a root, run
  `tag-keeper scan` once after updating, before making a new plan.
- Searching under a folder finds it whichever Unicode form (NFC or NFD) its name has.
- The inbox list shows the suggested name as soon as it is ready instead of "…" until the page is
  opened again, and the notes on a suggestion are translated on the English screen.
- The summary and the reasons in a suggestion are written in the language of the document with
  small local models too; for English documents they were often in Japanese.
- With `cloud-sync`, the number of deletions reflected to the cloud was recorded as 0 when rclone
  keeps deleted files in a backup folder (`--backup-dir`).
- `import` reads back an export with U+2028 and similar characters in names, and the CLI
  reports a broken, locked or newer catalog in one line instead of a traceback.
- Moving, quarantining and undoing never replace a file that another program creates at the
  destination between the check and the rename (Linux; elsewhere the check is repeated just
  before the rename).
- **undo** also finds an item that was moved or quarantined just before a crash or power cut,
  before its result could be recorded, and an undo that stopped half-way can be run again to
  finish (including putting the tags back).
- A sync client paused for a plan is resumed even when the journal cannot be written (disk full).
- A scan overtaken by a move or a quarantine (from the MCP server, the web UI or the CLI) no
  longer records the move backwards or the moved files as gone.
- Plans made in the same second by two processes (two MCP servers, for example) no longer end
  up with the same ID, which mixed their journals and quarantine folders.
- The web API answers malformed requests (wrong types, names that are too long, broken Unicode,
  a broken `Host` or `Origin` header) with a 4xx error instead of 500.
- The MCP server and the CLI find a file or folder whose name on disk is NFD (made on a Mac) when
  the path is given in NFC, and moving into such a folder no longer creates a second folder with
  the same visible name.
- Scans, plan runs, undo and purge of the same root no longer overlap when they come from
  different processes (the command line, the web UI, the MCP server). Overlapping runs could
  leave tags on the old path, or bring back a half-deleted folder when an undo ran while its
  quarantine was being emptied. One waits for the other; a crashed process never blocks the next.
- Deleting (quarantining) something that was renamed outside the tool and not scanned since takes
  its tags along; they used to stay on the old path and did not come back with undo.
- One corrupt Office file (damaged compressed data, such as a half-synced file) no longer stops text
  extraction for every file after it; it is recorded as unreadable, like other broken files.
- Transcribing a batch no longer fails when a transcript or a file name contains U+2028 (or a
  similar character), or when a result is read while it is still being written.
- With `[extract] ocr_images = true`, photos without text are described as images again (they were
  sent to the model as empty documents), and reading an image again updates its description in
  the full-text index.
- A date that does not exist in the model's answer (`20250000` when it does not know the month) is
  ignored instead of suggesting a new folder like `2025年00月`.
- **Suggest again** in the web UI waits for the new suggestion (or shows why it failed) instead of
  showing the previous one again.
- A saved search opens in the root being searched, the one its count is for, instead of always in
  the first root.
- WebP, GIF and BMP images are sent to OpenAI-compatible servers with their real type instead of
  as JPEG, which some servers refuse.
- The `move_items` tool says which key is missing when an agent uses other names than `path` and
  `dest`.
- `usage` shows the cost of Claude Opus 5.6 and Sonnet 5.6, and both get the API's server-side
  fallback when a request is declined by mistake, like the models before them.
- Screen readers announce which file each checkbox of the file browser selects and how wide the
  panes are, and links are a little darker to be easier to read.


## [0.28.0] - 2026-12-23

### Added

- **Search page**: ticked results can be tagged, untagged and moved together, not only deleted,
  and the preview lets you edit the file's tags.
- **CLI**: `search` takes the conditions of the Web UI (`--untagged`, `--direct`, `--attr`,
  `--under`, `--after`, `--before`, `--min-size`, `--max-size`, `--order`) and `--json`, and
  follows tag aliases and parents. New commands: `plans` lists plans with their IDs and states,
  `tag-rename` and `tag-delete` maintain tags.
- **Web UI**: a first-run hint with an example config, page titles, a favicon, a message for
  unknown addresses, sorting from the keyboard, visible focus, and less motion when the system
  asks for it.

### Changed

- On a phone the search fields come first and the list of saved searches and tags is folded;
  pages no longer scroll sideways. The Files page no longer waits for the list of models.
- Clearer Japanese and English wording throughout the UI. The README starts with installation
  and a quick start.
- The config file rejects empty paths and root names, undefined environment variables in
  paths, and unknown names in `[hygiene] disabled`, which used to be accepted silently.
- `digest` without `--days` uses `[digest] days`.

### Fixed

- **Excluded items could be quarantined.** When the list of excluded items in a plan was over
  100 KB, saving it failed and the plan ran anyway, with everything in it. Large lists are
  accepted now, and a plan does not run if the list cannot be saved.
- **Tags followed the wrong item** after chained renames between two scans (`A` → `A_old`,
  `B` → `A`), swaps, and moves that overwrite a file. A deleted file's tags no longer jump to
  an unrelated new file that reuses its inode, unless the type or size also matches.
- **Undo moved an unrelated file** when the moved file had been moved on and another file had
  taken its name; it is skipped and reported now.
- Folders that contain something the scan skips (an excluded folder, a nested root, a replica)
  or the newer version of themselves are no longer offered for quarantine as a whole.
- Deleting a folder together with items inside it left the folder behind.
- A tag log cut off by a power failure no longer stops all tag features or loses the next
  entry; the decision log and plan journals are protected the same way.
- Tags and attributes of files that no longer exist can be removed.
- UTF-16 text files (Excel's "Unicode text", `.rdp`, `.mq5`) were indexed as garbage; run
  `tag-keeper extract --retry-errors` to read them again. Names with decomposed Japanese
  characters (NFD, from a Mac) are found by search and work as typed inbox folders. Excel's
  phonetic guides no longer mix into the text.
- Undoing from the CLI or MCP also takes back the accepted suggestion, as the Web UI does. A
  new file with the name of an earlier one gets its own suggestion.
- **MCP**: `add_tags` checks every tag name before adding any; `search` accepts an absolute
  `under` when `root` is given.
- **CLI**: a configured root given by its path is no longer registered twice; names with `[ ]`
  show up in tables; `serve` reports a port in use and listens on IPv6 addresses.
- When LibreOffice cannot convert an Office document (Calc or Impress not installed, for
  instance), the preview says so and shows the text and tables instead of a raw error.
- Invalid values and unexpected errors return JSON messages instead of HTML pages.

## [0.27.0] - 2026-11-24

### Added

- **Recent**: a new link in the top bar lists every file in a root newest first, regardless
  of folder structure. The search page has an order selector — by path, **Recently modified
  first**, or **Recently added first** (when the catalog first saw the file, which moves and
  renames keep) — that works with no other condition and combines with all of them; ordered
  results load 200 at a time with **Load more** (`order` and `offset` on `/api/search`, and
  `added` in each result). Before, sorting by date only reordered the first 500 results in
  path order.
- **MCP**: `search` takes `order` (`mtime` or `added`) to list items newest first across
  all roots, and returns `added` for each item.

## [0.26.0] - 2026-11-22

### Added

- **MCP**: `define_tag` adds or removes aliases and parents of a tag (an alias that is already
  a tag in use is merged into it), `rename_tag` renames a tag everywhere and reports `merged`
  when the new name was an existing tag, and `define_attr` defines an attribute, so an agent
  can now use `set_attr` without the Web UI. `search` takes `offset` and returns
  `next_offset` while more results remain; before, only the first 500 could be reached.

## [0.25.0] - 2026-11-19

### Added

- **Search page**: each selected tag chip has a `×` to drop it from the search; results have
  checkboxes with **Delete selected…**, and the preview has a **Delete…** button, so files
  can be deleted in a row without leaving the search. **Untagged only** lists items no tag
  applies to, and **Match direct tags only** ignores tags inherited from folders
  (`untagged=1` and `direct=1` on `/api/search`).
- The tag list shows the number of files a tag applies to, including tags inherited from
  folders and parent tags (`files` in `/api/tags`); the direct count is in the tooltip.
- **MCP**: `move_items`, `delete_items` and `undo_plan` move, rename and delete (quarantine)
  as one-off plans with snapshots, a journal and undo. `search` takes `untagged` and
  `direct_only`, `list_tags` returns `files` next to `count`, and `add_tags` takes `items`
  (`[{"paths": [...], "tags": [...]}]`) to tag different files differently in one call.

### Changed

- With cloud-sync (rclone bisync on a timer), a small change is no longer followed by a full
  sync run that the job waits for: when fewer files were quarantined or moved than half of
  cloud-sync's `max_delete`, the timer is restarted and the next scheduled sync reflects it.
  Deleting one file from the file browser took about two minutes before; now it returns at once.
- `tag-keeper apply` reports moves and renames separately from quarantined items, instead of
  calling everything "quarantined".

### Fixed

- Transcribing a video without an audio track (a screen recording) failed with
  `IndexError: tuple index out of range`; it is now skipped with the reason.

## [0.24.1] - 2026-11-19

### Added

- A Claude Code plugin that runs `tag-keeper mcp` with `uvx`:
  `claude plugin marketplace add akivajp/tag-keeper` and `claude plugin install tag-keeper@tag-keeper`.

## [0.24.0] - 2026-11-19

### Added

- **`tag-keeper mcp`**: an MCP server over stdio for AI agents such as Claude Code (optional
  extra `tag-keeper[mcp]`). Tools: `list_roots`, `search`, `get_item`, `read_text`,
  `list_tags`, `add_tags`, `remove_tags`, `set_attr`, `unset_attr`. It writes only to the tag
  log (source `agent`), never to files.

## [0.23.0] - 2026-11-16

### Added

- **Claude API as a model backend** (optional extra `tag-keeper[claude]`): write the model as
  `claude-haiku-5-5@anthropic`, with the effort in the name (`claude-opus-5-5:low@anthropic`)
  or in `[organize] claude_effort`. The key comes from `[organize] anthropic_key_file`,
  `TAG_KEEPER_ANTHROPIC_KEY` or `ANTHROPIC_API_KEY`. Claude models always count as sending
  content outside; rate limits, overload and an exhausted credit balance switch to the local
  model. `ANTHROPIC_BASE_URL` is not read (it may point at a Claude Code proxy).
- **`tag-keeper usage`**: tokens and estimated cost per model, effort and purpose, from a log of
  every Claude API answer.
- `scripts/eval_models.py` compares models on inbox suggestions over a copy of the catalog,
  with a cost estimate up front and a spending cap.

In a comparison on 16 inbox files on zefat, every Claude model read dates and amounts
correctly; one suggestion cost about $0.001 (Haiku 5.5), $0.013 (Sonnet 5.5), $0.026
(Opus 5.5) and $0.05 (Fable 5.2) at low effort, and took 5 to 9 seconds.

## [0.22.0] - 2026-11-15

A review of the whole code base. Nothing new to learn; many things that could go wrong no
longer do.

### Changed

- **The config file is checked.** Unknown sections and keys (typos such as `allow-cloud`) and
  values of the wrong type (`allow_cloud = "false"`, `exclude = "*.partial"`) are errors with a
  did-you-mean hint. Before, they were ignored, so a root meant to keep its content local could
  still be sent to a cloud model. `think` / `local_think` also accept TOML booleans.
- A model on an ollama server that is not on a local address counts as sending content
  outside, whatever its name. For a root with `allow_cloud = false`, a `local_model` that would
  itself send content outside is refused instead of used.
- Job logs older than 30 days are removed; the PDF preview cache is kept under 1 GB.

### Added

- `tag-keeper extract --retry-errors` re-reads files that could not be read before.
- Text of rewritten files, and of files deleted more than 30 days ago, is removed from the
  full-text index. Keeping a folder out of the index also removes what was already indexed.
- With several roots, each root card links to its Files, Inbox, Search and Review pages
  (`#/search?root=name`).
- CI runs on Python 3.14 and 3.15, and publishing creates the GitHub release from this file.

### Fixed

Plans — things that could quarantine the wrong file:

- A file changed after the scan that judged it (an empty file since written, a copy since
  edited) is left out of the plan.
- A copy or old version is quarantined only while the original or newer version is still
  there unchanged; this is checked again right before the move.
- Keeping (or allow-listing) a candidate no longer makes its parent folder the next candidate.
- The quarantine is journaled right after the move, so a failure while detaching tags can be
  undone. Plans made in the same second no longer overwrite each other, a plan cannot be
  deleted while it runs, and a refused rename leaves no draft plan behind.

Scan and tags:

- Entries whose attributes cannot be read are not recorded as deleted.
- A folder move is inferred only when most of its files moved with it (one shared `LICENSE`
  used to carry a folder's tags and type onto an unrelated folder); empty files are not linked
  by hash; identical files that come back to their paths are linked without asking.
- Folders kept out of the index, review decisions and declined relinks follow moves. Tags
  added under an alias on another host are found again. Folder types work for NFD names.

Models, extraction, transcription:

- Tag names used only in `allow_cloud = false` roots are left out of prompts sent outside.
- A bad request (HTTP 400) fails that file only instead of switching every file to the local
  model for 10 minutes; readings that fail because the model is down are retried later instead
  of being stored as errors; odd answers (non-list labels, `NaN`) no longer raise.
- Suggested names fit in 255 bytes. Shift_JIS text cut mid-character is no longer garbled.
- Folders kept out of the index are honoured by `tag-keeper transcribe` and by readings.
- Transcription no longer hangs on a noisy child, enforces its time limit, fails only the file
  being read when the process crashes, and skips over-long recordings before decoding them.

Web UI:

- A slow response for the previous folder or file no longer overwrites the current screen.
- A finished cloud sync no longer redraws the page being worked on (ticked rows, filters and
  half-typed names were lost on every sync).
- In dialogs, Enter confirms instead of cancelling, and the Enter that commits an IME
  conversion no longer confirms.
- A job whose log cannot be opened no longer blocks every later job. Excel preview of a
  workbook with a huge sheet no longer takes gigabytes. Video conversion no longer hangs on a
  noisy ffmpeg. Bad numbers return 400, and downloads of non-ASCII names keep their names.
- Narrow screens: the top bar wraps, and choosing a file scrolls to its details.

## [0.21.1] - 2026-11-08

### Added

- Scroll sideways over a video preview (tilt wheel, touchpad, or Shift + wheel) to seek:
  about 5 seconds per wheel notch. Vertical scrolling still scrolls the page.

## [0.21.0] - 2026-11-08

### Added

- `[organize] fallback` (default on): when the main model does not answer — ollama's cloud
  usage limit (HTTP 429), a stopped inference server, a timeout — inbox suggestions, document
  readings and directory-card drafts are redone with `local_model`, which keeps being used for
  the next 10 minutes. The result records the model actually used, and the inbox screen shows
  those suggestions when the main model has none. Before, readings failed and were stored as
  errors that were not retried.

### Changed

- `[organize] model` now defaults to `gemma4:12b` (was `gemma3:12b`). In a comparison on
  zefat, `gemma4:31b-cloud` was slightly better (no invented dates, steadier destinations) at
  the same speed, so a cloud model with `fallback` is a good setup where sending content to
  ollama's cloud is acceptable; the default stays local so nothing leaves the machine unasked.

### Fixed

- Thinking is now also turned off with `reasoning_effort: "none"` for OpenAI-compatible
  servers; Project Maya ignores `enable_thinking: false`.

## [0.20.0] - 2026-11-08

### Added

- **OpenAI-compatible servers** (Strata, Project Maya, llama.cpp, vLLM…) as model backends:
  list them under `[organize.endpoints]` and use `model-id@name`; their models show up in the
  model menu, images go to `vision_model` when the model is text-only, and an endpoint that is
  not on a local address counts as sending content outside.
- `[organize] local_think` (default `"false"`): with `think` left empty, local models answer
  without thinking. In a test on zefat, thinking made gemma4:12b take 1–4 minutes per inbox
  suggestion instead of about 8–12 seconds, with about the same quality.

### Changed

- `[organize] local_model` now defaults to `gemma4:12b`.

## [0.19.0] - 2026-11-08

### Added

- **Keep a folder's text out of the index** (inherited by the folders inside): a checkbox in
  the file browser's type and card panel; text extraction and transcription both skip it.

### Changed

- The README status is now alpha, and the roadmap lists what is left to consider.

## [0.18.0] - 2026-11-08

### Added

- **Snapshot watch**: each new snapshot is compared with the previous one per root; mass
  deletions or rewrites raise a warning on the Roots page with a button that keeps the earlier
  snapshot out of snapper's cleanup (`tag-keeper snapwatch`, `--protect`). Large files that
  remain only in snapshots can be listed.
- **Digest**: `tag-keeper digest` (and `GET /api/digest`) writes a Markdown summary; with
  `[digest] path` the web UI rewrites it every `every_hours`.

## [0.17.0] - 2026-11-08

### Added

- **Transcripts of audio and video** with faster-whisper (optional extras `transcribe` and
  `transcribe-gpu`): language detected automatically, timestamped text added to the
  full-text index, shown in the file details. Start from the details, `tag-keeper
  transcribe`, or `[transcribe] auto`. Runs in a separate process; a crashed GPU process is
  retried on the CPU. Voice detection threshold 0.2, silence-like segments dropped.

## [0.16.0] - 2026-11-08

### Added

- **Reading documents and images** (Review page): a model pulls the kind, date, party,
  amount, due date, required action, labels and a summary out of a document's text, and
  describes images (the description is added to the full-text index). Results are proposals
  to accept (tags and attributes with source `ai`) or reject, singly or in bulk; decisions are
  kept in the tag logs. Start from the Review page or a file's details, or set `[ai] auto`.
- **`allow_cloud = false`** on a root keeps its content off cloud models: `[organize]
  local_model` is used instead for suggestions, card drafts and reading.

### Changed

- The catalog schema is now version 4 (an `analyses` table is added on first use).

## [0.15.0] - 2026-11-08

### Added

- **More findings**: archives next to their extracted folder, versions superseded by a newer
  one (from *previous version* relations), and large files untouched for long (`stale-large`,
  `[hygiene] stale_min_mb` / `stale_days`; needs review, not in plans by default).
- **Keep with a reason**: any candidate or structure suggestion can be kept from the report
  page; kept items are listed there and can be released. Rules can be turned off with
  `[hygiene] disabled`.
- **Structure review** on the report page and in `tag-keeper report`: too many files in a
  folder (`[hygiene] fanout_max`), overlapping sibling names, numbering gaps and duplicates,
  mixed date formats, single-child chains, identical folders (grouped by where they differ)
  and folders mixing kinds of files.

## [0.14.0] - 2026-11-08

### Added

- **Folder types** (bundle, app-managed, dated, numbered, inbox, archive, excluded, normal):
  set from the file browser, inherited by the folders inside (normal stops it), otherwise
  guessed from the contents. Bundles and app-managed folders are not offered as
  destinations, inbox-typed folders join the Inbox page, excluded folders are not scanned.
- **Directory cards**: what belongs in a folder and how files there are named, written by
  hand or drafted by the model; inbox suggestions pass them to the model with the candidate
  folders (a folder with a card is a candidate even while empty).
- **Replicas and nested roots** are left out of scanning: `replicas` in `[[roots]]`, and any
  folder that is configured as another root. The Roots page lists what is not scanned.

## [0.13.0] - 2026-11-08

### Added

- **Paths match across NFC and NFD.** Management data refers to items by path in NFC, so a
  Japanese name written with composed or decomposed characters points at the same item.
- **Relations between two items** (previous version, derived from, attached to, or your own
  kinds) from the file browser's details. They follow moves, are detached when quarantined
  and come back with undo.
- **Moves needing confirmation.** Files whose content matched more than one recently gone
  file are listed under *Confirm moves* on the Roots page; picking the place it moved from
  carries over tags, attributes, relations and version history, and “new file” hides it from
  the list.
- **Export and import** all management data (tags, attributes, relations, dictionary, saved
  searches) as JSONL with `tag-keeper export` / `import` and `GET /api/export`.
- **CLI for the rest**: `tag-keeper tags`, `tag`, `alias`, `parent`, `attr`, `relate`.

## [0.12.0] - 2026-11-08

### Added

- **Tag aliases and parents.** An alias is folded into the real name when tagging and
  searching (making a name in use an alias merges it); a parent tag finds every item with a
  child tag. Manage both from the ⚙ button in the tag list; cycles are refused.
- **Typed attributes**: choice (one value at a time), flag, date, number and text. Define them
  on the Search page and set them on files and folders from the file browser and from search
  results. Folder values are inherited; attributes follow moves and come back with undo.
- **More search filters**: folder, modification date, size and attributes (`=`, `>=`, `<=`,
  or "has a value"); identical files grouped into one row; files that are gone can be
  included. "Open folder" in search results now opens the folder with the file selected.
- **Saved searches**: save the current conditions under a name; they are listed with their
  current counts at the top of the Search page.
- All of these live in the per-machine tag logs as new kinds of lines; older versions skip
  them.

## [0.11.0] - 2026-11-08

### Added

- **Empty the quarantine.** A plan's quarantined items can be deleted for good from the plan
  page — after a confirmation that says they cannot be brought back from the page and the
  plan can no longer be undone — or with `tag-keeper purge <plan> --yes`. Snapshots are
  taken before and after, each deletion is journaled, symlinks are deleted rather than
  followed, and the plans page shows how much the quarantine holds in total.

## [0.10.0] - 2026-11-08

### Added

- **Full-text search.** The Tags page became the Search page: search by name and folder, by
  the text inside PDF, Office and text files, by kind and by tags, in any combination, with
  the matches highlighted. Scanned PDFs without text are read with tesseract when it is
  installed (`jpn+eng` by default). Text is kept by content hash in an SQLite FTS5 trigram
  index, so Japanese works without word splitting; one- and two-letter words are searched
  without the index. While `serve` runs, documents are read in the background at low
  priority (`[extract]`); `tag-keeper extract` does the same from the command line, and
  `tag-keeper search` searches from it. `#/tags` links still open the page.
- **Moves found by content hash.** A move that arrives as "deleted here, new there" — a
  folder renamed on another device and brought in by rclone bisync gets new inodes — is
  matched after hashing: only one-to-one matches (or, inside a folder that moved, the file
  at the same relative path), never files the tool quarantined. The old catalog row comes
  back at the new path, a folder whose files all moved is recorded as one folder move, and
  tags and version history follow (`[scan] relink_days`).
- **The catalog keeps itself up to date** while `serve` runs: each root is refreshed every
  60 minutes and after every cloud-sync run (`[scan] auto_refresh`, `after_sync`). These
  jobs do not pop up toasts or redraw the page you are working on.
- The Roots page warns when the last scan is old and shows how many disappearances are on
  hold.
- The cache of MP4s made for playback is kept under 5 GB, removing the least recently
  watched first.

### Changed

- The catalog schema is now version 3 (`extracts` table rebuilt for the index, `gone_by`
  column). Older catalogs are upgraded on first use; older versions of tag-keeper cannot
  open an upgraded catalog.

### Fixed

- **Restoring an old version could write outside the root**, and the history and
  past-folder views could read outside it, through an empty path or a symlink inside the
  root. These paths are now checked like the rest of the file browser.
- An inbox plan could move a file outside the root through a symlink in its destination;
  moves are now also checked right before they run.
- Plans made from the file browser for a root whose name contains spaces or other
  characters could not be opened or undone from the web UI.
- One damaged line in a plan's journal (power loss while writing) made every page fail to
  load and the undo fail; unreadable lines are now skipped.
- A folder holding only files the scan skips (excluded or not readable as UTF-8) was
  offered as an empty folder and quarantined with its contents.
- A file name that is not valid UTF-8 made the whole scan fail; such names are now skipped
  with a warning.
- When a running cloud-sync run did not finish in time, applying a plan gave up but left the
  sync timer stopped and the plan stuck as interrupted. The timer is now restarted and the
  plan can be run again.
- Applying a plan restarted a sync timer or service that you had stopped yourself.
- Names that differ only in case (OneDrive treats them as the same) were not caught when
  moving, renaming, creating folders or accepting inbox suggestions.
- Renaming a folder and a file inside it between two scans left the file's tags on a path
  that does not exist.
- Tags of a quarantined item stayed on its path and attached themselves to the next file
  that took that name. They are now taken off and put back by undo.

## [0.9.1] - 2026-11-05

### Fixed

- **Tag search with non-ASCII tags.** Searching for a tag such as `種類:請求書` on the Tags page
  failed with "control characters are not allowed"; the search parameters were read as latin-1.
- **English text in the Japanese UI.** Toasts for finished jobs, the category labels on the
  report's plan form and some plan item details were translated to English even in the
  Japanese UI.

## [0.9.0] - 2026-10-30

### Added

- **Sync progress** in the banner shown while a cloud-sync run is going: phase, items applied
  (copies and deletions against what bisync queued), bytes transferred, speed, time left, the
  latest file and errors, read from the cloud-sync log (`progress` in `GET /api/sync`). Only the
  part of the log written since the last poll is read.

## [0.8.0] - 2026-10-18

### Added

- **`sync_client = "cloud-sync"`**: coordinate with an `rclone bisync` job run by a systemd timer
  (a small `cloud-sync` script outside this package). Applying a plan stops the timer, waits for
  a running sync to finish, quarantines, runs one sync that reflects the deletions (with a raised
  `--max-delete` for that run only) and starts the timer again.
- **Sync now** button on the Roots page and a banner on every page while a sync is running
  (`GET /api/sync`, `POST /api/sync/<root>/start`).

## [0.7.0] - 2026-10-09

### Added

- **New folder** in the file browser, created inside the current folder (names OneDrive
  cannot store, and names already taken, are refused).
- **Move** the ticked files and folders to another folder — type a destination (folders are
  suggested; one that does not exist yet is created) or drag rows onto a folder row or the
  breadcrumbs. Moves run as one-off plans with snapshots and undo; tags and catalog records
  follow, a folder cannot be moved into itself, and items inside a ticked folder move with
  it. File moves are added to the decision log as placement examples.

## [0.6.0] - 2026-10-09

### Added

- **Tag search and management.** The Tags page lists tags by namespace with a filter, and
  searches with several tags — all of them or any of them, minus excluded ones, narrowed by
  name, with tags on a folder counting for everything inside. Results sort by column and
  preview the picked file. A tag can be renamed everywhere (renaming onto an existing tag
  merges the two) or deleted; both are single `rename` / `delete` entries in the tag log.
  The search conditions live in the URL.

### Fixed

- Badges inside file-name cells, such as "Inbox" next to an inbox folder or "Gone now" in a
  past snapshot, stayed in Japanese in the English UI.
- Some tests wrote to the real tag log under `~/.local/share/tag-keeper/`; all tests now use
  temporary data and config directories.

## [0.5.0] - 2026-10-08

### Added

- **Play FLV, MKV, AVI and other videos the browser cannot play.** With ffmpeg installed,
  the file is turned into an MP4 for playback: when the video is already H.264 only the
  container changes (a 55 MB FLV takes about half a second), otherwise it is re-encoded
  to H.264 and AAC while the page shows the progress. The MP4 is cached by content hash,
  so seeking works and the next time is instant; the original is untouched. MP4 and MOV
  files the browser fails to play, such as HEVC, switch to this automatically.

## [0.4.2] - 2026-10-08

### Fixed

- **Rename and delete on the inbox page.** The file picked in the flat inbox list had no
  rename or delete buttons; it now has both, and the Delete key opens the delete dialog.
  Items renamed or deleted this way are dropped from the accept list.

## [0.4.1] - 2026-10-08

### Fixed

- **Suggestions follow the document's language.** Names, summaries, reasons and tags were
  pushed toward Japanese by the prompt; they now follow the document (and, for pictures
  without text, the file name), the destination folder's existing names, and the namespaces
  of the tags already in use. Stored suggestions are made again.

### Added

- README screenshots, taken from made-up demo data built by `scripts/make_demo.py`.

## [0.4.0] - 2026-10-08

### Added

- **Office previews.** Excel workbooks show as tables with sheet tabs (date cells as
  dates), Word documents as headings, paragraphs, tables and pasted images, PowerPoint
  decks as slides with their text and pictures — without extra tools. With LibreOffice
  installed, documents are also converted to PDF for an as-laid-out view (cached by
  content hash). Untrusted XML with a DTD is refused and part sizes are capped.
- **Open in OneDrive.** For roots synced by the OneDrive client for Linux, files and
  folders get an "Open in OneDrive" link, and Office documents an "Open in Office for the
  web" link, found through the client's own item database.

## [0.3.0] - 2026-10-08

### Added

- **Resizable panes.** The file browser and the inbox page have a divider between the list
  and the details; drag it (or use ←→, double-click to reset) and the width is remembered
  per page in the browser.
- **Sorting.** File browser columns (name, tags, size, modified) and plan items sort by
  clicking the header; the inbox list has a sort menu (folder, name, date, size, status).
  Names sort naturally ("2" before "10"), folders stay first, and the choice is remembered.

### Changed

- Pages use the full width of the window instead of a centered column.

## [0.2.0] - 2026-10-08

### Added

- **English UI.** The page follows the browser's language (Japanese, otherwise English) and
  can be switched from the top bar; the choice is remembered in the browser. Fixed labels,
  and the categories, steps and checks coming from the server, are translated by a small
  dictionary; file names, paths and tags are never touched, and anything without an
  entry stays as it is.
- **Dark mode switch.** A button in the top bar cycles between following the system,
  light and dark, and is remembered in the browser.

## [0.1.1] - 2026-10-08

### Added

- **Rename and delete from the file browser**, for any file or folder, not only inbox
  files. A rename takes any name you type, or the suggested one. A delete moves items to
  the quarantine folder. Both run as one-off plans, so they get the pre-move check,
  snapshots, journal and undo; renaming a folder carries its tags along, and file renames
  are added to the decision log as naming examples.

## [0.1.0] - 2026-10-08

First release. The web UI and messages are in Japanese.

### Added

- **Inventory.** `scan` walks a root read-only into an SQLite catalog kept outside the
  tree, tracking renames and moves by inode. Mass disappearances are held until a second
  scan confirms them; a missing or empty root aborts the scan. `hash` computes SHA-256
  incrementally.
- **Hygiene report.** `report` lists application data in synced folders, rebuildable
  artifacts, VM images, installers, temporary files, Office lock files, sync conflict copies
  (only when the original is next to them; differing copies are marked for review), empty
  files and folders, and duplicates confirmed by hash.
- **Tidy-up plans.** `plan` writes candidates to an editable TOML file; `apply` previews,
  then moves items to a quarantine folder outside the tree or renames and moves them inside
  it, skipping anything that changed since the plan was written, with snapper pre/post
  snapshots around the run. Every move is journaled and `undo` puts it back without
  overwriting anything new. Destinations are checked against OneDrive's naming rules.
- **Big deletions without stopping the sync client.** With `sync_client = "onedrive"`, a
  plan that removes a folder above the OneDrive client's `classify_as_big_delete` threshold
  stops the resident sync, reflects the deletions with one `onedrive --sync` whose threshold
  is raised just enough (never `--force`), and starts it again. A failed reflection leaves
  the sync stopped, is journaled, and can be retried or abandoned (`tag-keeper sync`).
- **Web UI** (`serve`): roots, report, plans (untick to skip), check, apply and undo, with
  background jobs and a progress panel. Loopback by default; other addresses require HTTP
  Basic auth, and writes must be same-origin.
- **File browser** with in-page previews for types that cannot run scripts; paths never
  leave the root.
- **Tags** on files and folders, inherited from folders, kept in append-only JSONL logs one
  per machine, and following moves seen by `scan` or made by plans.
- **Version history** from btrfs snapshots via btrfs-timeline: versions of a file, a folder
  at any snapshot, restoring an old version beside the current one. Moves are recorded, so
  history continues across them.
- **Inbox suggestions.** Files in folders named like `tmp` or `*未整理*` are listed flat;
  picking one asks an ollama model (local or cloud) for a `YYYYMMDD_title` name, destination
  folders among existing ones and tags, usually within seconds. Accepted suggestions run as
  one plan of renames and moves. Files elsewhere get suggestions on request.
- **Decision log.** Accepted suggestions, tag accept and reject, and undone plans are
  appended per machine; the closest past decisions are given to the model as examples.

[Unreleased]: https://github.com/akivajp/tag-keeper/compare/v0.28.1...HEAD
[0.28.1]: https://github.com/akivajp/tag-keeper/compare/v0.28.0...v0.28.1
[0.28.0]: https://github.com/akivajp/tag-keeper/compare/v0.27.0...v0.28.0
[0.27.0]: https://github.com/akivajp/tag-keeper/compare/v0.26.0...v0.27.0
[0.26.0]: https://github.com/akivajp/tag-keeper/compare/v0.25.0...v0.26.0
[0.25.0]: https://github.com/akivajp/tag-keeper/compare/v0.24.1...v0.25.0
[0.24.1]: https://github.com/akivajp/tag-keeper/compare/v0.24.0...v0.24.1
[0.24.0]: https://github.com/akivajp/tag-keeper/compare/v0.23.0...v0.24.0
[0.23.0]: https://github.com/akivajp/tag-keeper/compare/v0.22.0...v0.23.0
[0.22.0]: https://github.com/akivajp/tag-keeper/compare/v0.21.1...v0.22.0
[0.21.1]: https://github.com/akivajp/tag-keeper/compare/v0.21.0...v0.21.1
[0.21.0]: https://github.com/akivajp/tag-keeper/compare/v0.20.0...v0.21.0
[0.20.0]: https://github.com/akivajp/tag-keeper/compare/v0.19.0...v0.20.0
[0.19.0]: https://github.com/akivajp/tag-keeper/compare/v0.18.0...v0.19.0
[0.18.0]: https://github.com/akivajp/tag-keeper/compare/v0.17.0...v0.18.0
[0.17.0]: https://github.com/akivajp/tag-keeper/compare/v0.16.0...v0.17.0
[0.16.0]: https://github.com/akivajp/tag-keeper/compare/v0.15.0...v0.16.0
[0.15.0]: https://github.com/akivajp/tag-keeper/compare/v0.14.0...v0.15.0
[0.14.0]: https://github.com/akivajp/tag-keeper/compare/v0.13.0...v0.14.0
[0.13.0]: https://github.com/akivajp/tag-keeper/compare/v0.12.0...v0.13.0
[0.12.0]: https://github.com/akivajp/tag-keeper/compare/v0.11.0...v0.12.0
[0.11.0]: https://github.com/akivajp/tag-keeper/compare/v0.10.0...v0.11.0
[0.10.0]: https://github.com/akivajp/tag-keeper/compare/v0.9.1...v0.10.0
[0.9.1]: https://github.com/akivajp/tag-keeper/compare/v0.9.0...v0.9.1
[0.9.0]: https://github.com/akivajp/tag-keeper/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/akivajp/tag-keeper/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/akivajp/tag-keeper/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/akivajp/tag-keeper/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/akivajp/tag-keeper/compare/v0.4.2...v0.5.0
[0.4.2]: https://github.com/akivajp/tag-keeper/compare/v0.4.1...v0.4.2
[0.4.1]: https://github.com/akivajp/tag-keeper/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/akivajp/tag-keeper/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/akivajp/tag-keeper/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/akivajp/tag-keeper/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/akivajp/tag-keeper/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/akivajp/tag-keeper/releases/tag/v0.1.0
