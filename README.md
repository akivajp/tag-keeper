# tag-keeper

Tag, search and tidy your existing file trees from the outside — without moving a file.

[日本語版 README はこちら](README.ja.md)

> **Status: alpha.** The inventory, plans with undo, tags and attributes, full-text search
> (with OCR and transcripts), version history from btrfs snapshots, model-assisted reading
> and inbox suggestions, folder types and a structure review all work. See [Roadmap](#roadmap).

![Inbox: pick a file and a model suggests a name, a folder and tags](https://raw.githubusercontent.com/akivajp/tag-keeper/main/docs/screenshots/inbox.png)

| File browser with Office preview | Dark mode | Hygiene report |
|---|---|---|
| ![File browser previewing an Excel workbook](https://raw.githubusercontent.com/akivajp/tag-keeper/main/docs/screenshots/files.png) | ![File browser in dark mode with a PDF preview](https://raw.githubusercontent.com/akivajp/tag-keeper/main/docs/screenshots/files-dark.png) | ![Hygiene report grouped by category](https://raw.githubusercontent.com/akivajp/tag-keeper/main/docs/screenshots/report.png) |

![Search page: full-text search with the matches highlighted, combined with tags on the left](https://raw.githubusercontent.com/akivajp/tag-keeper/main/docs/screenshots/search.png)

*Screenshots use made-up demo data (`scripts/make_demo.py`).*

**Contents**: [Why](#why) · [Install](#install) · [Quick start](#quick-start) ·
[What it does today](#what-it-does-today) · [Web UI](#web-ui) ·
[From an AI agent (MCP)](#from-an-ai-agent-mcp) · [Configuration](#configuration) ·
[Roadmap](#roadmap)

## Why

Most document managers take ownership of your files: they ingest them into their own
storage and lay them out flat. That is the opposite of how a cloud drive is actually
used. Its folders already mean something — a numbered project folder, a source code
repository with its own layout, a year/month archive — and that meaning lives in each
folder, not in one global category tree.

tag-keeper leaves the tree alone. It keeps its own catalog next to the tree, and from
there it helps you keep the tree clean:

- **It never takes ownership.** No copying, renaming or converting. You keep using your
  file manager and shell as before.
- **It follows what you do outside it.** Files you move or rename keep their records.
- **Changes are proposals.** Anything that would move a file is written down as a plan,
  shown first, and only runs once you approve it. Nothing is ever deleted: files go to a
  quarantine folder, and every plan can be undone.

## Install

Requires Python 3.11+ and Linux. The web UI is in Japanese and English (it follows the browser
and can be switched in the top bar); command-line messages are in Japanese.

```console
$ pipx install tag-keeper        # or: uv tool install tag-keeper
$ tag-keeper --help
```

Optional tools, each used only by the feature that needs it:

| Tool | Used for |
|---|---|
| poppler-utils (`pdftotext`, `pdftoppm`) | reading PDFs for full-text search and inbox suggestions |
| tesseract-ocr (with `jpn` for Japanese) | OCR of scanned PDFs for full-text search |
| [ollama](https://ollama.com/) | inbox suggestions, reading documents and images (local models) |
| btrfs and snapper | version history, and snapshots around plans |
| OneDrive client for Linux | coordinating big deletions with the sync, links to OneDrive on the web |
| LibreOffice (with Calc and Impress for Excel and PowerPoint) | Office previews as laid out (PDF) |
| ffmpeg | playing FLV, MKV, AVI and other videos the browser cannot play |
| faster-whisper (`[transcribe]` / `[transcribe-gpu]`) | transcripts of audio and video |
| the anthropic SDK (`[claude]`) | the Claude API as the model for suggestions and readings |
| the MCP SDK (`[mcp]`) | the MCP server for AI agents (`tag-keeper mcp`) |

From source:

```console
$ git clone https://github.com/akivajp/tag-keeper.git
$ cd tag-keeper
$ uv run tag-keeper --help
$ uv run --extra dev pytest
```

## Quick start

1. List the folders to manage in `~/.config/tag-keeper/config.toml`:

   ```toml
   [[roots]]
   name = "documents"
   path = "~/Documents"
   ```

2. Scan them and open the web UI:

   ```console
   $ tag-keeper scan      # build the catalog (read-only; nothing is written to the folders)
   $ tag-keeper serve     # open http://127.0.0.1:8090/
   ```

While the web UI runs, it keeps scanning, hashing and indexing by itself. To use a model for
suggestions or for reading documents, see `[organize]` under [Configuration](#configuration).

## What it does today

```console
$ tag-keeper scan ~/CloudSync/OneDrive     # read-only walk; updates the catalog
$ tag-keeper hash ~/CloudSync/OneDrive     # SHA-256 of files that changed since last time
$ tag-keeper report ~/CloudSync/OneDrive   # what is probably not worth keeping in the cloud
$ tag-keeper extract                       # read the text of documents into the full-text index
$ tag-keeper search --text invoice         # search by name, text (--text), kind and tags
$ tag-keeper search --kind pdf --untagged --order mtime   # PDFs without tags, newest first
$ tag-keeper embed                         # optional: build the index for search by meaning (needs [semantic] model)
$ tag-keeper search --meaning "will I be paid if a storm damages the roof"
```

- **scan** records path, size, mtime and inode of every file and folder. Renames and
  moves are tracked by inode, so a moved file keeps its row (and its hash).
  - Moves that arrive as "deleted here, new there" — a folder renamed on another device and
    brought in by rclone bisync, for instance, gets new inodes — are matched by content
    hash after **hash**: only one-to-one matches, and a folder whose files all moved is
    recorded as one folder move, so tags and version history follow it.
  - **Safety valve:** if a large share of files vanishes at once — an unmounted drive, a
    sync client accident — the deletions are *held*, not recorded. They are recorded only
    if they are still missing on the next scan (or with `--accept-missing`).
  - A root that is missing or empty aborts the scan instead of looking like "everything
    was deleted". Folders that cannot be read are not treated as gone either.
- **hash** computes SHA-256 only for files that are new or changed, with a progress bar
  and ETA. A file that changes while being hashed is skipped.
- **report** lists candidates by category, with sizes and examples:
  - application data that slipped into a synced folder (game data, caches) — reported
    once per folder, at the deepest folder that matches, so it never swallows your own
    documents next to it
  - rebuildable artifacts (`node_modules`, `__pycache__`, …), VM disk images, installers
    and disk images, temporary files and Office lock files
  - sync conflict copies (OneDrive for Linux `-safeBackup-`, pCloud `[conflicted]`,
    rclone bisync `.conflict1`, device-name suffixes, `(1)` copies) — only when the
    original sits next to it, since a lone "copy" may be the only version. Copies whose
    content differs from the original are marked as needing review
  - empty files and folders
  - exact duplicates, confirmed by hash (never guessed from size)
  - archives next to the folder they were extracted to, versions superseded by a newer one
    (from a *previous version* relation), and large files untouched for a long time (as
    candidates for other storage; these need review and stay out of plans by default)
  - **Keep** any candidate with a reason (from the report page) and it stops being reported;
    rules can be turned off with `[hygiene] disabled`.
  - **Structure review**: folders with too many files, sibling folders whose names overlap
    (`invoices` / `Invoices2`… with the same digits), duplicate or missing numbers in numbered
    folders, mixed date formats, chains of single subfolders, identical folders and folders
    mixing kinds of files. These are suggestions only; archive, bundle and app-managed folders
    are not reviewed.

The catalog is an SQLite file outside the tree (`~/.local/share/tag-keeper/catalog.db` by
default). None of these commands writes into the tree.

### Cleaning up with a plan

```console
$ tag-keeper plan onedrive                  # write the report's candidates to a plan file
$ $EDITOR ~/.local/share/tag-keeper/plans/<plan-id>.toml   # delete the lines you want to keep
$ tag-keeper apply <plan file>              # preview only
$ tag-keeper apply <plan file> --yes        # move them to the quarantine folder
$ tag-keeper plans                          # list plans with their IDs and states
$ tag-keeper undo <plan-id> --yes           # put everything back
$ tag-keeper purge <plan-id> --yes          # or: delete the quarantined items for good
```

- **plan** writes one line per item, grouped by category. `--category` limits it to some
  categories (`app-data`, `vm-image`, `conflict`, …). Candidates that need review stay out
  unless you pass `--include-review`.
- **apply** previews by default. With `--yes` it moves each item, by rename, to
  `<quarantine_dir>/<plan-id>/` under its original relative path. Right before each move
  it checks that the item has not changed since the plan was written (inode, size,
  modification time, and for folders the file count and total size); changed items are
  skipped and reported.
- With `snapper_config` set, a snapper *pre* snapshot is taken before the run and a *post*
  snapshot after it. If the pre snapshot fails, nothing is moved.
- Every move is appended to a journal (`~/.local/share/tag-keeper/journal/<plan-id>.jsonl`).
  **undo** reads the journal and moves items back; it never overwrites something that has
  appeared at the original path since, and it skips an item that has been moved on elsewhere.
  If the root itself is missing (unmounted or moved), nothing is touched.
- The catalog is updated as items move, so the next scan does not mistake a large
  quarantine for a mass disappearance.
- Items leave the cloud when the sync client notices they are gone, but they stay on this
  disk, in the quarantine folder, until you empty it.
- **purge** (or *Empty quarantine* on the plan page, after a confirmation that says it cannot
  be undone) deletes a plan's quarantined items for good, with snapshots before and after;
  the plan can no longer be undone. Symlinks are deleted, never followed. If the quarantine
  folder is inside a snapper-managed subvolume, the space only comes back once the
  snapshots that still hold the items expire.

### Big deletions without stopping your sync client

The [OneDrive client for Linux](https://github.com/abraunegg/onedrive) treats the local
removal of a folder with many children (`classify_as_big_delete`, 1000 by default) as an
accident: it refuses to sync and exits. Run under systemd, it keeps exiting on every
restart, so syncing silently stops. When *you* approve a big deletion, tag-keeper
coordinates with the client instead (set `sync_client = "onedrive"` on the root):

1. stop the resident sync (`systemctl --user stop onedrive.service`),
2. quarantine the items,
3. run one `onedrive --sync` with the threshold raised just above the largest folder in this
   plan — not `--force`, which would also let unrelated accidents through,
4. start the resident sync again.

Prefer rclone? tag-keeper also works with
[cloud-sync](https://github.com/akivajp/misc-scripts), a script that runs `rclone bisync`
from a systemd timer. Set `sync_client = "cloud-sync"` and `sync_service =
"cloud-sync-<name>.service"`: tag-keeper stops the timer, waits for a running sync to finish,
quarantines, runs one sync with a raised `--max-delete` for that run only, and starts the
timer again. The Roots page then shows a *Sync now* button and every page shows a banner
while a sync is running, with its progress read from the cloud-sync log (phase, items
applied, bytes transferred, speed, time left, the latest file and errors).

If step 3 fails, the resident sync is left stopped (restarting it would only exit again),
the failure is journaled, and the web UI and `tag-keeper sync <plan-id> --retry` offer to
try again. Small plans are left to the running client as usual.

## Web UI

```console
$ tag-keeper serve                  # http://127.0.0.1:8090/
```

Everything above can be done in the browser: refresh a root (scan and hash), read the
report, create a plan, untick what you want to keep, check it, run it and undo it. Long
operations run in the background, and a panel at the bottom shows each step, a progress
bar, speed, time remaining and the latest log lines. It works on a phone too.
The top bar switches the language (Japanese or English; the browser's language by default)
and the theme (system, light or dark).

- Only loopback is served by default. To listen elsewhere (for example on a Tailscale
  address), give credentials for HTTP Basic auth with `--auth-file` (one line,
  `user:password`) or `TAG_KEEPER_AUTH`; without them a non-loopback address is refused
  unless you pass `--allow-no-auth`. Basic auth is not encrypted: use it over a VPN such as
  Tailscale, or behind TLS.
- Writes require a same-origin request, and without auth the `Host` header must name the
  bound address (against DNS rebinding).
- One job runs at a time. Each job also writes its own log under
  `~/.local/share/tag-keeper/logs/jobs/` (logs older than 30 days are removed).
- Scans, plan runs, undo and purge of the same root also take turns with the command line and
  the MCP server. A job in the web UI waits in the background for up to 10 minutes, a command
  waits until the other one has finished, and an agent is told to try again after 20 seconds.
- **Kept up to date by itself.** While the server runs, each root is refreshed (scan, hash
  and the content-hash move matching) every 60 minutes and after every cloud-sync run
  (`[scan]`), and documents are read into the full-text index in the background at low
  priority (`[extract]`). The Roots page warns when a scan is old or deletions are on hold.

### Files, tags and history

- **Browse** a root folder by folder, preview PDFs, images, audio, video and text in the
  page, and download anything. Columns sort by clicking the header, and the divider between
  the list and the preview can be dragged; both are remembered in the browser. Only types that
  cannot run scripts open in the page; HTML and SVG are shown as plain text, everything else
  downloads. Paths never leave the root, symlinks included.
- **Office documents** preview without extra tools: Excel as tables with sheet tabs, Word
  as headings, paragraphs, tables and images, PowerPoint as slides. With LibreOffice
  installed they can also be shown as laid out, converted to PDF.
- **Videos the browser cannot play** (FLV, MKV, AVI, WMV, MPEG-TS, HEVC in MP4 and so on)
  are turned into an MP4 for playback with ffmpeg — only the container changes when the
  video is already H.264 — and cached, so seeking works.
- **Open in the cloud.** For a root synced by the OneDrive client for Linux, files and
  folders link to OneDrive on the web, and Office documents to Office for the web.
- **Create folders, move, rename and delete** from the browser. Move ticked items by typing a
  destination or by dragging them onto a folder or the breadcrumbs. Type any name or take the
  suggested one; deleting moves items to the quarantine folder. Both run as one-off plans,
  with snapshots and undo, and a renamed folder keeps its tags.
- **Tag** files and folders from the browser. A folder's tags are inherited by everything
  under it. Tags live in append-only JSONL logs, one file per machine
  (`~/.local/share/tag-keeper/tags/<host>.jsonl`), so they stay readable without the tool
  and never conflict when synced. When a tagged item is moved — by you or by a plan — the
  log records the move and the tags follow. Paths are matched as NFC, so a name written in
  NFC or NFD (the two Unicode spellings of Japanese characters) points at the same item.
- **Folder types and directory cards.** Each folder can have a type that tells the tool how to
  treat it: *bundle* (a repository, an event's photos), *app-managed* (an Obsidian vault, a
  Zotero or Calibre library), *dated*, *numbered*, *inbox*, *archive*, *excluded* or *normal*.
  Folders without a type are guessed from their contents (`.git`, `.obsidian`, child names
  like `2025` or `01_…`, inbox-like names); a type you set is inherited by the folders inside
  (*normal* stops it). Bundles and app-managed folders are never offered as destinations,
  inbox folders join the Inbox page whatever their name, and excluded folders are not scanned.
  A directory card says what belongs in a folder and how files there are named; a model can
  draft it, and inbox suggestions show it to the model when choosing a destination.
- **Replicas and nested roots.** A folder inside a root that is a copy of another root
  (`replicas = { "OneDrive" = "onedrive" }`) is left out of scanning, duplicates and plans, and
  so is a folder that is itself configured as another root. A quarantine folder inside a root
  (when the root is your home folder, for example) is left out too.
- **Relations between two items** (previous version, derived from, attached to, …; you can add
  your own kinds) can be linked from the file browser's details. They follow moves and come
  back with undo.
- **Moves needing your confirmation.** When several places lost a file with the same content
  just before a new one appeared, the tool cannot tell which one moved, so it does not guess.
  They are listed under *Confirm moves* (linked from the Roots page): pick the place it moved
  from to carry over tags, attributes, relations and version history, or say it is a new file.
- **Export and import** the whole management data (tags, attributes, relations, the tag
  dictionary, saved searches) as JSONL with `tag-keeper export` / `import` (also *Export* at
  `/api/export`). Importing skips what is already there.
- Tags, aliases, parents, attributes, relations, export and import are scriptable:
  `tag-keeper tags`, `tag`, `tag-rename`, `tag-delete`, `alias`, `parent`, `attr`, `relate`,
  `export`, `import`.
- **Keep a folder's text out of the index** (a repository, an app library) from the folder's
  type and card panel; transcripts and model readings follow the same switch, and turning it
  on also removes the text already indexed.
- **Search** by name and folder, by the text inside documents, by kind (documents, PDF,
  Office, images, videos and so on) and by tags, in any combination. Full-text search covers
  PDF, Office and text files; scanned PDFs without text are read with tesseract when it is
  installed. Text is stored by content hash in an SQLite FTS5 index (trigram, so Japanese
  works without word splitting; one- and two-letter words are searched without the index),
  and the matches are highlighted in the results. Rebuildable folders such as `node_modules`
  and application data are left out. Text of files that were rewritten, or deleted more than 30
  days ago, is removed from the index; `tag-keeper extract --retry-errors` re-reads files that
  could not be read before.
- **Narrow it down** by folder, modification date, size and attributes; group identical
  files into one row (the other places are listed under it); include files that are gone —
  deleted, or moved away from that path — which link to the version history. **Save** any set
  of conditions under a name: saved searches sit at the top of the page with their current
  counts, as work lists.
- **Recent** in the top bar lists every file in a root newest first, regardless of folder
  structure. Switch the order to *Recently added first* to sort by when the catalog first saw
  each file (so copies and downloads that keep an old modification time still show up when
  they arrived; moves and renames keep the date). It combines with the other conditions and
  tags, and *Load more* reads further.
- **Find and manage tags** on the same page: filter the tag list, search with several tags
  (all of them or any of them, minus excluded ones) — tags on a folder count for everything
  inside — and rename a tag everywhere (renaming onto an existing tag merges the two) or
  delete it. Results show a preview of the picked file, where its tags can be edited; tick
  several results to tag, move or delete them together.
- **Tag aliases and parents.** An alias (`company:ATID` for `company:Atid`) is folded into the
  real name when you tag and when you search; making a name that is already in use an alias
  merges it. A parent (`type:invoice` → `type:accounting`) makes every item with the child
  tag show up when you search for the parent; cycles are refused.
- **Typed attributes.** Define attributes once — a choice (`status`: to do / doing / done), a
  flag, a date, a number or text — and set them on files and folders from the file browser or
  from search results. A choice holds a single value, values set on a folder are inherited by
  everything inside it, and attributes follow moves and come back with undo, like tags.
- **Snapshot watch.** While the server runs, each new snapshot is compared with the one before
  for every root; if many files vanished or were rewritten (a sync accident, ransomware), the
  Roots page warns and offers to keep the snapshot from before the change out of snapper's
  automatic cleanup (`tag-keeper snapwatch --protect N` does the same). It can also list large
  files that remain only in snapshots, to help decide how long snapshots are kept.
- **Version history** comes from btrfs snapshots through
  [btrfs-timeline](https://github.com/akivajp/btrfs-timeline): the versions of a file, a
  folder as it was at any snapshot (including what has since been deleted), and restoring
  an old version next to the current file under a dated name (never overwriting).
  tag-keeper records renames and moves it sees, so a file's history continues across them.

### Reading documents and images (Review page)

A model can read a document's extracted text and pull out its kind, date, party, amount, due
date, the action it asks for, a few category labels and a summary; images are described
(document, photo, screenshot…) by a vision model, and the description goes into the full-text
index, so photos can be found by what they show. The results are proposals: the **Review**
page lists them, you untick what you do not want and accept (tags and attributes are added
with source `ai`) or reject, one by one or in bulk. Start reading from the Review page or
from a file's details; with `[ai] auto = true` new items are read in the background.

Set `allow_cloud = false` on a root whose content must not leave the machine (work files):
models outside it (ollama's cloud, the Claude API…) are then replaced by `[organize]
local_model` for that root, for inbox suggestions, directory-card drafts and reading alike.

### Digest

`tag-keeper digest` writes a Markdown summary: new files in inboxes, candidates by category,
structure suggestions, items waiting for review or move confirmation, the snapshot watch and
what the quarantine holds. With `[digest] path` set, the web UI rewrites that file every
`every_hours` (point it into an Obsidian vault to read it there).

### Transcripts of audio and video

With the optional `transcribe` extra (`pipx install 'tag-keeper[transcribe]'`, or
`[transcribe-gpu]` for CUDA, which brings cuDNN and cuBLAS as pip packages), audio and video
files are transcribed with faster-whisper, the language detected automatically, and the text
— with a timestamp per segment — goes into the full-text index, so a recording can be found by
what was said. Start from a file's details or `tag-keeper transcribe`; with `[transcribe] auto =
true` new recordings are transcribed in the background. Transcription runs in a separate
process (a GPU process that cannot load cuDNN dies rather than raising, so it is retried on the
CPU without taking the web UI down). Voice detection uses a lower threshold (0.2) and segments
that look like silence are dropped, because Whisper tends to invent phrases over silence.

### Inbox suggestions

Folders whose name matches `inbox_patterns` (by default `tmp`, `temp`, `*未整理*`, `*inbox*`)
are treated as inboxes. The **Inbox** page lists every file in them flat, without the folder
hierarchy. Pick a file and a model (a local [ollama](https://ollama.com/) by default; [the
Claude API and others](#configuration) work too) reads it — text from PDFs and Office files,
the image itself for photos and scanned PDFs — and suggests, usually within seconds:

- a name, by default `YYYYMMDD_title`, following past decisions and the date style of the
  destination folder, and keeping a meaningful existing name;
- up to three destination folders among the folders you already have: candidates are
  narrowed by character-bigram TF-IDF over each folder's path and file names, then the model
  picks. Year and month folders are moved to the document's date;
- tags, preferring the ones you already use; new ones are marked as such.

Clicked files jump the queue and the next two are read ahead. Accepted suggestions go to an
accept list, which you run as one plan of renames and moves — with snapshots and undo — or
save to review on the plan page. Files outside the inboxes get a suggestion only when you ask
for one from the file browser.

**Learning from your decisions.** What you accept (suggested versus final name, folder and
tags), the suggested tags you add or reject, and plans you undo are appended to a log, one
JSONL file per machine (`~/.local/share/tag-keeper/decisions/`). Files you move out of an
inbox yourself count too. When suggesting, the closest past decisions are added to the prompt
as examples and their folders join the candidates; tags you keep rejecting are avoided. The
log pairs each suggestion with your decision, so it can be exported as training data.

**Models.** The default is a local ollama model. Ollama's cloud models (`…:cloud`, `…-cloud`),
the Claude API and OpenAI-compatible servers can be chosen too (see
[Configuration](#configuration)). With a model outside your machine, the file's content is sent
to its provider; the page marks those models with ☁. Suggestions are stored by
content hash and model, so a file is read once per model.

### From an AI agent (MCP)

`tag-keeper mcp` is an MCP server (over stdio) for AI agents such as Claude Code and Claude
Desktop. Ask the agent to "find the quotes from last year and tag them with the client" and it
searches the catalog, reads extracted text, adds tags and attributes, and moves or deletes
files, which you can undo. It needs the optional extra `mcp` (`pipx install 'tag-keeper[mcp]'`).

In Claude Code the easiest way is the plugin (it runs `tag-keeper[mcp]` with `uvx`, so nothing
needs to be installed first). Plugins live in `plugins/` and `settings.json`, so profiles that
share those get it in one go.

```console
$ claude plugin marketplace add akivajp/tag-keeper
$ claude plugin install tag-keeper@tag-keeper
```

Or register the MCP server directly:

```console
$ claude mcp add -s user tag-keeper -- tag-keeper mcp                     # an installed tag-keeper
$ claude mcp add -s user tag-keeper -- tag-keeper --config ~/my.toml mcp  # with a config file
```

| Tool | What it does |
|---|---|
| `list_roots` | root names, paths, file counts and the last scan |
| `search` | search by name, text, kind, tags, attributes, folder, date and size (same as the Web UI); `untagged` for items with no tag, `direct_only` to ignore tags inherited from folders; `order` (`mtime`, `added`) sorts newest first across roots; `offset` and `next_offset` page through long results; `meaning` ranks by meaning when `[semantic]` is set |
| `get_item` | one item: direct and inherited tags and attributes, relations, identical files; a folder's children |
| `read_text` | extracted text (PDF, Office documents, OCR, transcripts) |
| `list_tags` | existing tags (direct count, number of files the tag applies to including inheritance, aliases, parents), attribute definitions, saved searches |
| `add_tags`, `remove_tags` | add or remove tags; `add_tags` takes `items` to give different tags to different files in one call |
| `set_attr`, `unset_attr` | set or clear a defined attribute |
| `define_tag` | add or remove aliases (a name already in use is merged into the tag) and parents of a tag |
| `rename_tag` | rename a tag everywhere; renaming to an existing tag merges them and reports `merged` |
| `define_attr` | define an attribute (`choice`, `flag`, `date`, `number` or `text`) before `set_attr` |
| `move_items` | move or rename files and folders (tags and attributes follow; never overwrites) |
| `delete_items` | delete files and folders (moved to the quarantine folder, not erased) |
| `undo_plan` | undo a `move_items` or `delete_items` run |

- Moves, renames and deletions run as one-off plans, as in the Web UI (snapshots before and
  after, a journal, undo). Deleting only moves things to the quarantine folder; there is no
  tool to empty it. The runs also show up on the Plans page.
- Tags and attributes from the agent are recorded with the source `agent` (people's are
  `manual`, readings are `ai`).
- The tag log is append-only and reloads changes from other processes, so it can run alongside
  the Web UI server.
- It searches the scanned catalog; scan first (Web UI or `tag-keeper scan`) to find new files.

## Configuration

The config file is `~/.config/tag-keeper/config.toml`. Only `[[roots]]` is needed; write the
other settings only to change them (the values below are defaults or examples).
Unknown sections and keys (typos) and values of the wrong type (`allow_cloud = "false"`) are
reported as errors instead of being ignored.

```toml
[[roots]]
name = "onedrive"
path = "~/CloudSync/OneDrive"
exclude = ["*.partial"]              # never scanned (glob on the path relative to the root)

[hygiene]
allow = ["archive/**"]               # never reported ("I decided to keep these")
device_names = ["zefat", "hermon"]   # suffixes your sync client adds to conflict copies
app_data_names = ["MyLauncher"]      # extra folder names to treat as application data
app_data_min_files = 500             # a folder with this many files, most without an extension, counts as application data
disabled = ["stale-large"]           # detection rules to turn off (short category names)
stale_min_mb = 500                   # "large and untouched for long": the size (MB)…
stale_days = 365                     # …and the days without a change
fanout_max = 200                     # structure review: "too many files directly in a folder"

[safety]
mass_missing_ratio = 0.2             # hold deletions when more than this share vanishes
mass_missing_min = 100

[plan]
quarantine_dir = "~/.local/share/tag-keeper/quarantine"  # must be on the root's filesystem
snapper_config = "home"              # snapper config for pre/post snapshots ("" = none)

[scan]
auto_refresh = 60                    # while `serve` runs, refresh each root every N minutes (0 = never)
after_sync = true                    # also refresh a root after each cloud-sync run
relink_days = 30                     # match moves by content hash against files gone this recently (0 = off)

[extract]
enabled = true                       # while `serve` runs, read documents into the full-text index
ocr = true                           # OCR scanned PDFs when tesseract is installed
ocr_images = false                   # also OCR images (slow, and photos give noise)
ocr_lang = "jpn+eng"                 # tesseract languages ("jpn+jpn_vert+eng" for vertical text)
ocr_pages = 3                        # pages of a scanned PDF to OCR
max_chars = 50000                    # text kept per file
max_mb = 200                         # larger files are not read
```

Search by meaning (experimental, off by default). With an embedding model set, the text already in
the full-text index is embedded with ollama (`[organize] ollama_url`) by `tag-keeper embed`, and in
the background while `serve` runs. `search --meaning`, a field on the search page and the `meaning`
argument of the MCP `search` tool then rank up to 50 documents by meaning, among those that match
the other conditions; documents containing every word you typed come first, so numbers and names
still work. The index lives in the catalog, is rebuilt when the model or these settings change, and
`tag-keeper embed --clear` removes it. Roots with `allow_cloud = false` are never sent to a cloud
model or to an ollama that is not on your own network.

```toml
[semantic]
model = ""                           # e.g. "embeddinggemma-2:270m" (run `ollama pull` first); "" = off
chunk_chars = 800                    # text is split into pieces of about this many characters…
chunk_overlap = 100                  # …sharing this many with the piece before
max_chunks = 20                      # pieces embedded per file, from the beginning
query_prompt = ""                    # "" = the model's documented prefix if known; must contain {text}
document_prompt = ""
```

Per root, for coordinating with a sync client:

```toml
[[roots]]
name = "onedrive"
path = "~/CloudSync/OneDrive"
sync_client = "onedrive"             # "" (default) = no coordination / "cloud-sync" = rclone bisync timer
sync_service = "onedrive.service"    # the systemd --user unit running `onedrive --monitor`
sync_guard = "auto"                  # "auto": only for big deletions / "always": every run
replicas = { "OneDrive" = "onedrive" }  # folders inside that copy another root: not scanned
allow_cloud = true                   # false: never send this root's content to cloud models
```

Tags and inbox suggestions:

```toml
[tags]
dir = "~/.local/share/tag-keeper/tags"   # where the per-machine tag logs live

[organize]
inbox_patterns = ["tmp", "temp", "*未整理*", "*inbox*"]  # case-insensitive globs on folder names
ollama_url = "http://127.0.0.1:11434"
model = "gemma4:12b"                     # e.g. "gemma4:31b-cloud" (content is sent to ollama's cloud)
vision_model = ""                        # model that reads images (empty: `model` reads them)
model_choices = ["gemma4:31b-cloud"]     # extra models offered on the page
local_model = "gemma4:12b"               # used instead of a cloud model for roots with allow_cloud = false
think = ""                               # "true" / "false" for thinking models; "" = model default (local_think for local models)
local_think = "false"                    # local models answer 4-20x faster without thinking, with about the same quality
fallback = true                          # use local_model when the main model does not answer (e.g. cloud usage limit)
use_images = true
max_chars = 4000                         # text passed to the model
candidates = 15                          # destination folders the model chooses from
temperature = 0.2                        # lower gives the same suggestion every time
timeout = 300                            # seconds to wait for one answer
anthropic_key_file = ""                  # file holding the Claude API key (empty: read the environment)
claude_effort = ""                       # Claude API effort: low / medium / high / xhigh / max (empty: the model's default)

[organize.endpoints]                     # OpenAI-compatible servers; use a model as "model-id@name"
strata = "http://127.0.0.1:18080/v1"     # e.g. model = "qwen3.8-flash-next-iq3_s@strata"

[transcribe]
auto = false                             # transcribe new audio and video in the background
model = "large-v3-turbo"                 # faster-whisper model
device = "auto"                          # auto (GPU when possible) / cuda / cpu
device_index = 0                         # which GPU, when there are several
compute_type = "auto"                    # auto: float16 on a GPU, int8 on the CPU
language = ""                            # "" = detect automatically
vad_threshold = 0.2                      # lower catches quieter voices; too low invents text over noise
max_minutes = 240                        # longer recordings are skipped

[digest]
path = ""                                # rewrite a Markdown digest here while the web UI runs ("" = off)
every_hours = 24
days = 7                                 # what counts as new

[ai]
auto = false                             # read new documents and images in the background
images = true                            # also describe images (needs a vision model)
batch = 10                               # items per background round
```

With roots configured, `tag-keeper scan` (no arguments) scans all of them.
Every command accepts `--log-file PATH` to keep a timestamped log (put it before the
subcommand: `tag-keeper --log-file scan.log scan`).

Besides ollama, any OpenAI-compatible server (Strata, Project Maya, llama.cpp, vLLM…) can be
used: list it under `[organize.endpoints]` and name a model `model-id@name`; its models also
appear in the model menu. An endpoint whose address is not local (loopback, LAN or Tailscale)
counts as sending content outside, like ollama's cloud models. Text-only models read images
through `vision_model`.

The **Claude API** works too: install the optional extra `claude` (`pipx install
'tag-keeper[claude]'`) and write the model as `claude-haiku-5-5@anthropic`. Set the effort in
the model name (`claude-opus-5-5:low@anthropic`) or with `claude_effort`. The API key comes
from the file in `anthropic_key_file`, or from `TAG_KEEPER_ANTHROPIC_KEY` /
`ANTHROPIC_API_KEY`. Content goes to Anthropic, so these models count as sending content
outside. Token use is recorded, and `tag-keeper usage` shows tokens and estimated cost per
model, effort and purpose.

When the main model does not answer (ollama's cloud usage limit, a stopped server, a timeout),
the file is redone with `local_model`, which keeps being used for the next 10 minutes
(`fallback = false` turns this off). Suggestions and readings record the model actually used.

## Roadmap

1. **Inventory and hygiene report**, tidy-up plans with snapshots and undo, emptying the
   quarantine. *(done)*
2. **Tags and search** — tags with aliases and parents, typed attributes, relations, search
   by name, text, kind, folder, date, size, tags and attributes, saved searches, version
   history across moves, export and import. *(done)*
3. **Content extraction** — text and OCR for full-text search, transcripts of audio and
   video, documents read into fields and images described by a model, with a review page.
   *(done)*
4. **Placement and structure** — inbox suggestions, folder types and directory cards, a
   structure review, a snapshot watch and a digest. *(done)*
5. **Maybe later** — search by meaning for images (for text there is an experimental version), saved searches as virtual folders (WebDAV), scanning
   cloud storage through its API without a local copy, moves between roots.

## License

MIT
