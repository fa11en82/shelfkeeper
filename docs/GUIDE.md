# shelfkeeper guide

How each feature works and every option. Setting up for the first time? Follow the [setup guide](SETUP.md) first: it goes through everything in order. The [README](../README.md) has the short version.

**Contents**

1. [Before you start](#1-before-you-start)
2. [Install](#2-install)
3. [First run (dry run)](#3-first-run-dry-run)
4. [The web UI](#4-the-web-ui)
5. [Going live](#5-going-live)
6. [Metadata](#6-metadata)
7. [Intake: importing downloads](#7-intake-importing-downloads)
8. [Folder correction](#8-folder-correction)
9. [Audio files: merge and embed metadata](#9-audio-files-merge-and-embed-metadata)
10. [Collections](#10-collections)
11. [Covers and overlays](#11-covers-and-overlays)
12. [Undo and recovery](#12-undo-and-recovery)
13. [Troubleshooting](#13-troubleshooting)
14. [Notifications](#14-notifications)
15. [Missing books in your series](#15-missing-books-in-your-series)
16. [API for scripts](#16-api-for-scripts)
17. [Prowlarr: search and download missing books](#17-prowlarr-search-and-download-missing-books)

---

## 1. Before you start

You need:

- **Audiobookshelf** (ABS) with at least one book library.
- **Docker** with the Compose plugin on the machine that will run shelfkeeper. The same machine as ABS is easiest.
- An **ABS API key** for a user that can update, upload and delete. Create it in ABS under **Settings → API Keys**. On older versions it's under **Settings → Users → (user) → API Token**.

Only for some features:

| Feature | Also needs |
|---|---|
| Folder correction | The library folder mounted into shelfkeeper, at the same container path ABS uses |
| Intake | A download client shelfkeeper can reach (qBittorrent, Transmission, Deluge, rTorrent/ruTorrent, SABnzbd or NZBGet), or a watch folder, and the download folder and library mounted into shelfkeeper |

Nothing is changed until you switch off dry-run mode (step 5).

## 2. Install

1. On the Docker host, make a folder and download the compose file:
   ```bash
   mkdir shelfkeeper && cd shelfkeeper
   curl -fsSLO https://raw.githubusercontent.com/fa11en82/shelfkeeper/main/docker-compose.yml
   ```
   It uses the published image `fa11en82/shelfkeeper:latest` (Docker Hub, amd64 and arm64). To build from source instead, clone the repo and replace `image:` with `build: .`.
2. Create a file named `.env` next to `docker-compose.yml`:
   ```
   ABS_TOKEN=paste-your-abs-api-key-here
   WEBUI_PASSWORD=choose-a-password
   ```
   Keep this file private. It is not part of the repository.
3. Open `docker-compose.yml` and check these settings:
   - `ABS_URL`: the address shelfkeeper uses to reach ABS, for example `http://<abs-host>:13378`. If both containers are on the same Docker network, use `http://audiobookshelf:80`.
   - `TZ`: your time zone (for example `Europe/London`). Scheduled runs use it.
   - `user:`: the user and group IDs that own `./config` and the library folders, for example `"1000:1000"`.
   - `volumes:`: add the library (and, for intake, the download folder) when you need those features. See sections 7 and 8.
4. Start it:
   ```bash
   docker compose up -d
   ```
   To update later: `docker compose pull && docker compose up -d`. Your `config/` folder is kept.
5. Open `http://<docker-host>:8585` and log in as `admin` with your `WEBUI_PASSWORD`.

On first start, shelfkeeper writes an example `config/config.yml` with `dry_run: true`.

## 3. First run (dry run)

1. Go to the **Config** tab.
2. Under `libraries:`, change `Audiobooks` to the exact name of your library in ABS. Add more libraries the same way if you have them.
3. Delete or comment out the examples you don't want: collections, overlays, cleanup rules.
4. Click **Validate**. It checks the config without saving and names the setting that has a problem.
5. Click **Save**. The previous version is kept as `config.yml.bak`.
6. Go to the **Dashboard**, leave **Dry run** ticked, and click **Run**.
7. Read the **Log**. Every change it would make is listed as `[dry-run] ...`. Nothing in ABS or on disk has changed.

Repeat until the log shows what you want.

## 4. The web UI

**Dashboard**
- **Status**: what's running now, the last run and its result, the next scheduled run, and whether the config is in dry-run mode.
- **Needs review**: appears only when intake has a download for you to decide on (see 7.6).
- **Run now**: choose steps, a library, and dry run or live, then **Run**. Steps that run on command only (**metadata** and **folders**, unless you changed them) start unticked. Metadata and folder correction only touch the books and folders you point them at: use **Fix metadata** and **Fix folders** for that. Only one run happens at a time. Starting one while another is running is refused.
- **Needs review**: downloads intake left for you, and books waiting in the review folder (`_unorganized`) with the reason; **Fix folder…** and **Dismiss** for those (see 8).
- **Fix metadata**: matching and cleanup for the books you list, one folder per line, relative to the library folder (`Frank Herbert/Dune`) or as a full path. **Missing details** fills in the books missing an ASIN (or whatever `when_missing` lists); **Author fixes** the books your `authors` rules would change (see 6.3). **Preview** writes what would change to the log, **Update** does it (see 6).
- **Fix folders**: folder correction for the folders you list, one per line, relative to the library folder (`Wicked [B002V8N45C]`, `Star Wars Saga`) or as a full path. **No author folder** fills in the book folders that sit straight in the library folder. **Preview** writes the moves to the log, **Move** does them (see 8).
- **Undo**: **Undo last folder moves** and **Restore original covers**. Both follow the Dry run switch.
- **Jobs**: every scheduled job: the main run, steps on their own schedule (`step_schedules` below), steps that run on command only and the download check. Each shows when it runs, its next and last run, **Run now** and **Pause** (on-command jobs have only **Run now**). A paused job skips its schedule until you resume it, also after a restart (kept in `config/state/jobs.json`).
- **Log**: streams live. Untick **Follow** to scroll back. Type in the filter box, or pick **Warnings and errors** or **Errors only**, to show only matching lines; **Search all logs** (or Enter) searches the log files too, back to before the last restart, and **Back to live log** returns.

**Config**: edit `config.yml` in the browser. Ctrl+S saves. A saved config applies on the next run, and schedule changes apply straight away.

**Import**: bulk import from a folder (see 7.9).

**Wanted**: the books you want, from missing books, watched series and authors, or added by hand, with their last search and best result, and **Search**, **Skip** and **Remove** (see 17.1).

**History**
- Counters for collections, covers, matches, folder moves and imported downloads.
- **Downloads (intake)**: every download intake looked at, what it decided and where the book went.
- **Folder moves**: every move, from → to.
- **No match found**: books no metadata provider matched.
- **Managed collections**: collections shelfkeeper created or adopted.
- **Missing from your series**: the books you don't have yet, with **Search** and **Want** (see 15 and 17).
- **Sent to download (Prowlarr)**: every release sent to the download client, and whether it arrived (see 17).

**Settings**
- **Appearance** sets the theme: **Light**, **Dark** or **Match system** (the default). The sun/moon button at the top right of every page switches between light and dark too. The choice is saved in your browser.
- **Notifications**: **Send test notification** sends one message to every target in `settings.notifications` (see 14).
- **API tokens**: create and revoke tokens for scripts (see 16).

The UI asks for the password whenever `WEBUI_PASSWORD` is set. Don't expose port 8585 to the internet. Put it behind your reverse proxy with authentication if you need remote access.

## 5. Going live

1. In the config, set `dry_run: false` and save.
2. Scheduled runs (`settings.schedule`, default `03:00`) now make real changes. With `run_on_start: true`, a run also happens when the container starts.

   To run a step on times of its own instead of in the main run, list it under `step_schedules`, for example the missing-books check at another hour:
   ```yaml
   settings:
     schedule: ["03:00"]
     step_schedules:
       missing: "05:30"          # one time, or a list: ["01:00", "13:00"]
       covers: ["01:00", "13:00"]
   ```
   Those steps then leave the main run. Intake has its own `interval_minutes`, so it can't be listed.

   Instead of times, a step can be `manual` (it runs only when you start it: **Run now** on its job, or `--only STEP`) or `run` (it stays in the main run). **Metadata and folders are `manual` by default**, and they only change the books and folders you point them at (see 6 and 8). New downloads that intake files are still put in the right place straight away.
3. To try one live run first, untick **Dry run** on the Dashboard and click **Run**.

Each run goes through the steps in this order: **intake → metadata → folders → files → collections → covers → missing → search**. A step runs only if its section is in the config. Intake also runs on its own every few minutes (see 7).

## 6. Metadata

```yaml
metadata:
  match:
    providers: [audible, google]
    when_missing: [asin]
    override_details: false
  cleanup:
    split_genres: true
    author_map: { Stephen E. King: Stephen King }
```

**Only the books you point it at** (since 1.5.0): metadata isn't changed on a schedule. To update books:

1. On the Dashboard, under **Fix metadata**, list the book folders, one per line: relative to the library folder (`Frank Herbert/Dune`) or a full path. A folder can hold many books (`Frank Herbert` updates every book inside it). **Missing details** fills in every book missing a field in `when_missing` (an ASIN by default).
2. Click **Preview** and read the log: which books would be matched, and through which provider.
3. Click **Update**. Each run does at most `max_per_run` books; click again for the next batch.

From the command line: `docker compose run --rm shelfkeeper --run --book "Frank Herbert/Dune"` (add `--dry-run` to preview). Over the API: `POST /api/run` with `{"action": "run", "books": ["..."]}`; `GET /api/metadata/needs-match` lists the books missing details.

New books that intake files or you import aren't matched on their own any more: click **Missing details** now and then to pick them up (they lack an ASIN), or set `scope: library`.

To check **every** book instead, as before 1.5.0, set `metadata.scope: library`. It then runs on command (the **Metadata** job, or `--only metadata`), or in the main run with `settings.step_schedules: { metadata: run }` (see 5).

- **Matching** runs ABS's own quick match, the same as the Match button. It tries each provider in order until one matches.
  - A book you point at is matched even if nothing is missing or it was matched before. With `scope: library`, only books missing a field in `when_missing` are matched; a matched book isn't matched again, and unmatched books are retried after `retry_unmatched_days`.
  - With `override_details: false` it only fills empty fields.
  - **Covers come out square.** Audible's covers are square; other providers give tall book covers. When a match brings in a new cover that isn't square, shelfkeeper makes it square: the whole cover centred on a blurred, darkened copy of itself, so nothing is cut off (`square_covers: pad`, the default). `crop` takes the centre square instead; `false` leaves covers as they come. Covers a match didn't change are never touched.
  - `max_per_run` limits each run.
- **Cleanup** rules run on the same books, and only change something when a rule applies. You can split, rename and drop genres, fix author, narrator and series spellings, normalise initials, map language codes, and strip title junk such as `(Unabridged)`.
- All changes go through the ABS API, so ABS updates its own `metadata.json` and a rescan won't undo them.

### 6.1 Filling in what Audible doesn't have

Audible never gives an ISBN, its year is when the audiobook came out, and some books have no series there. `enrich` looks those up elsewhere, after matching and on the same books, and fills only empty fields:

```yaml
metadata:
  enrich:
    sources: [hardcover, openlibrary]       # tried in order
    fields: [isbn, original_year, series]
    hardcover_token: ${HARDCOVER_TOKEN}     # hardcover.app > Settings > Hardcover API
    contact_email: ${OPENLIBRARY_CONTACT}
```

- **isbn**: a print edition's ISBN-13 (the audiobook itself usually has none).
- **original_year**: when the book first came out. By default it's added as a tag, `First published 1839` (`original_year_tag`), so ABS's year stays the audiobook's; `original_year: year` replaces the year instead. Nothing is added when it's the same year as the audiobook.
- **series**: only for books with no series.
- A result is used only when its title and an author agree with the book.

Each source is used within its own rules:

- **Hardcover** needs your own free API token, with only the **read:catalog** scope (public catalog data and search; nothing in your account): https://hardcover.app/account/api/keys/new?scope=read:catalog opens the form with it ticked. The free plan allows 60 lookups a minute and 5,000 a day; shelfkeeper waits a second between lookups and stops for the run if Hardcover says the limit is reached. Hardcover tokens can be reset while their API is in beta: if lookups start failing with HTTP 401/403, make a new one.
- **Open Library** needs no key, but asks apps to send a contact email (`contact_email`), to make at most one request a second, and not to download in bulk. So it's only used for books you point at, never with `scope: library`. If Open Library blocks your IP, contact openlibrary@archive.org.
- **Google Books** isn't offered: its terms forbid keeping permanent copies of what its API returns. **Goodreads** has no public API.

With `scope: library`, enrich looks up books missing a field in `fields` and doesn't look a book up again for `retry_days` (30).

### 6.2 Covers: always square

Audible's covers are square; book covers from other providers are tall. When a match brings in a new cover that isn't square, shelfkeeper makes it square:

- `square_covers: pad` (default): the whole cover, centred on a blurred, darkened copy of itself. Nothing is cut off.
- `square_covers: crop`: the centre square.
- `square_covers: false`: covers stay as they come.

It's set under `metadata.match`. Covers that a match didn't change (one you picked, or `override_cover: false` keeping the old one) are never touched.

### 6.3 Co-authors: who the book belongs to

Co-authored books list their authors in whatever order the provider gave: the adapter before Neil Gaiman for *The Sandman*, a translator next to the author, seven names for an anthology. By default (as before 1.6.0) the first-listed author wins: their name leads in Audiobookshelf and their folder gets the book. The `authors` section of a library changes that. It applies in three places with the same result: the author list in Audiobookshelf (metadata cleanup, on the books you point at), the author folder (folder correction), and where intake and bulk import file new books.

```yaml
libraries:
  Audiobooks:
    authors:
      drop_roles: [translator, illustrator, foreword, introduction, afterword, producer, adaptation]
      main_author: library            # first: as listed (default); library: the co-author you collect most
      never_main: [Dirk Maggs]        # adapters and the like: never the main author when others are listed
      primary:                        # when both are listed, the second name leads
        Terry Maggert: J.N. Chaney
      teams:                          # these authors together share one folder: "Sharon Lee & Steve Miller"
        - [Sharon Lee, Steve Miller]
      team_join: " & "
      anthology: { min_authors: 4, folder: Anthologies }
      unclear: review                 # no co-author stands out: review (wait in _unorganized) or first
```

What each rule does, in the order they're applied:

1. **`drop_roles`**: providers often list contributors as `Ingrid Wolf - translator` or `Neil Gaiman - foreword`. Names with one of these roles are taken out of the author list (`editor/translator` counts when any part is listed). A book never ends up with no author: if every name has a role, they all stay. Leave `editor` out of the list if your anthologies are filed by their editor.
2. **`teams`**: when a book's authors are exactly a team, it goes in the team's shared folder (`Sharon Lee & Steve Miller`, joined with `team_join`). The author list in ABS keeps both names.
3. **`anthology`**: a book with at least `min_authors` authors (after roles are dropped) goes in the anthology folder (`Anthologies`) instead of a folder named after seven people.
4. **`primary`**: `Terry Maggert: J.N. Chaney` means: when both are listed, J.N. Chaney leads, whatever the order.
5. **`main_author: library`**: otherwise the co-author you collect most leads: first one with a folder of their own in your library, then the one with the most books. A book's current folder doesn't count as evidence for itself. **`never_main`** names never lead when someone else is listed (with `main_author: first` it still applies).
6. **`unclear`**: with `main_author: library`, when no co-author stands out (both or neither have a folder, and as many books) and no rule above applies, the book isn't guessed: `review` sends it to the review folder (`_unorganized`, see 8) until you decide; `first` uses the first-listed author.

To see what the rules would change, click **Author fixes** in the Dashboard's **Fix metadata** box: it fills in every book whose author list or author folder would change. **Preview** shows the new author lists; the same paths in **Fix folders** preview the moves. `GET /api/authors/changes` gives the same list. A full library scan suits this because it's read-only; nothing changes until you click **Update** or **Move**.

## 7. Intake: importing downloads

Intake watches one category in your download client, or a watch folder. When a download in it is finished and complete on disk, intake copies the book into your library, in the right author folder, then tells ABS to scan.

### 7.1 How the files reach shelfkeeper

Shelfkeeper must see the downloaded files. Two common setups:

- **Same machine.** The client saves to `/data/downloads/audiobooks` and shelfkeeper mounts that same folder.
- **Remote seedbox plus a sync tool.** The client saves on a seedbox, and a sync tool such as Syncthing copies the folder to your server. Intake waits until the sync is complete before importing.

`path_map` translates the client's path into the path inside the shelfkeeper container. For example, the client reports `/data/torrents/audiobooks/Some Book`, the sync tool puts it on your server at `/srv/synced/audiobooks/Some Book`, and you mount `/srv/synced` into the container at `/downloads`:

```yaml
# docker-compose.yml
    volumes:
      - ./config:/config
      - /srv/audiobooks:/audiobooks          # the library: same container path as in ABS
      - /srv/synced:/downloads               # where the downloads arrive
```

```yaml
# config.yml
    intake:
      path_map:
        /data/torrents: /downloads
```

### 7.2 The download client

Set `client:` under `intake:`, with the `type` of client and how to reach it. Keep keys and passwords in `.env` and
pass them through in `docker-compose.yml`.

| `type` | Needs | Category is | `after_import` |
|---|---|---|---|
| `qbittorrent` | `url`; `api_key` (5.2+) or `username` + `password` | the category | `category` and `tags` |
| `transmission` | `url` (e.g. `http://transmission:9091`); `username` + `password` if set | a label, or the last folder of the download directory | `category` swaps the label; `tags` add labels |
| `deluge` | `url` of the web UI (e.g. `http://deluge:8112`), its `password` | a label (turn on the **Label** plugin) | `category` (no tags in Deluge) |
| `rtorrent` | `url` of the XML-RPC endpoint (e.g. `https://host/RPC2`, as ruTorrent and Flood use); `username` + `password` if set | the ruTorrent label | `category` (no tags in rTorrent) |
| `sabnzbd` | `url`, `api_key` (**Config → General**) | the category | none (finished jobs can't be changed) |
| `nzbget` | `url` (e.g. `http://nzbget:6789`); `username` + `password` (**Settings → Security → ControlUsername / ControlPassword**) | the category | `category` |
| `folder` | `path`: a folder inside the container | not used | none |

```yaml
    intake:
      client:
        type: qbittorrent           # see the table
        url: ${CLIENT_URL}          # e.g. http://qbittorrent:8080
        api_key: ${CLIENT_API_KEY}  # qBittorrent 5.2+: Tools → Options → WebUI → API key
        # username: ${CLIENT_USER}  # instead of api_key, or for clients that log in
        # password: ${CLIENT_PASSWORD}
        # verify_ssl: false         # only for a self-signed https certificate
      category: audiobooks          # the category (or label) to watch
```

Notes per client:

- **qBittorrent**: the older form `qbittorrent: { url: ..., api_key: ... }` (without `client:`) still works.
- **Transmission**: give the address without a path; shelfkeeper adds `/transmission/rpc`. Without labels, put the
  audiobooks in their own download folder (e.g. `/downloads/audiobooks`) and set `category: audiobooks`.
- **Deluge**: shelfkeeper talks to the web UI, which must be connected to the daemon (it connects to the first one if
  it isn't).
- **rTorrent**: needs an XML-RPC endpoint (`/RPC2`) your web server exposes; ruTorrent's labels are the categories.
- **SABnzbd / NZBGet**: finished jobs come from the history. Usenet downloads are unpacked after downloading, so
  readiness is judged by `settle_minutes` alone (no size check). SABnzbd refuses requests to hostnames it doesn't
  know: add the name shelfkeeper uses (e.g. `sabnzbd`) under **Config → Special → host_whitelist**.
- **Watch folder** (`type: folder`): for any other downloader (aria2, rqbit, JDownloader, a manual copy...). Every
  file or folder that appears in `path` is a download; it's imported once nothing in it has changed for
  `settle_minutes` and no temporary files (`.part`, `.!qB`, Syncthing's) are left. `path` is the folder **inside the
  container**, so `path_map` isn't needed. With `mode: copy` the originals stay; use `mode: move` to empty the folder.

### 7.3 Finding the author

Intake reconciles two sources:

| Source | What it gives | Setting |
|---|---|---|
| **Audible** | Official author spelling and series, by ASIN or by title | `audible_region: us` (default; `null` turns it off) |
| **The download** | An `.opf` or `metadata.json`, then the audio tags (album artist, then artist without the narrators) | always on |

- **MyAnonamouse isn't used** (removed in 1.6.0). MAM's rule 1.7 doesn't allow tools written with AI help to use its site or API, and shelfkeeper is one. A config with `intake.mam` is refused with a message saying so: delete it, and `MAM_ID` from `.env`. Prowlarr searches skip a MyAnonamouse indexer for the same reason (see 17).
- **Audible** is only trusted when the title matches and it shares an author with the other sources, so a wrong search result can't win.
- **Choosing the folder:** if any source names an author folder that already exists, that folder is used. Otherwise a new folder gets Audible's spelling, then the files'. As a last resort, the download name is matched against your existing author folders.
- **Co-authors** follow the library's `authors` rules (see 6.3): roles dropped, main author first, team and anthology folders. When the lead is unclear (`unclear: review`), the book goes to the review folder.
- If nothing works, the book goes to `unknown_author_folder` (default `_unorganized`) for you to sort.

The **History** tab shows what each source said for every download.

### 7.4 Where the book goes

`<library>/<Author>/<download name>`, following the style your library already uses:

- **Existing author folders are reused** when the name matches loosely: `J.N. Chaney`, `J. N. Chaney` and `jn chaney` are the same author, and so are `A, B` and `B, A`.
- **New author folders copy your library's habits**, learned from the folders already there:
  - several authors: `A, B` together or the first author only (`multi_author: auto | combined | first`);
  - initials: `J.R.R.` or `J. R. R.` (`initials: auto | compact | spaced | keep`);
  - characters that can't be used in folder names (`replace`, default `:` → `꞉` and `?` → `_`).
- **Series folders**: if the author folder already has a folder for the book's series, the book goes inside it (`nest_series: true`).

### 7.5 Copy, hardlink or move

| `mode` | What happens |
|---|---|
| `copy` (default) | Copies the files. Seeding and syncing are not affected. |
| `hardlink` | Links the files instead, which takes no extra space. Only possible when the download folder and the library are on the same file system; otherwise it copies and says so once in the log. |
| `move` | Moves the files. A torrent client can no longer seed them. With a watch folder, this empties it. |

Files are placed under a temporary `*.shelfkeeper-partial` name and the size is checked before the folder gets its real name, so ABS never sees half a book.

### 7.6 After the import, and reviews

```yaml
      after_import:
        category: seeding                       # move the download to this category
        tags: []                                # tags to add to every imported download
        tracker_tags: { example-tracker.org: EX }   # add a tag when the tracker matches
```

After a book is safely in the library, the download gets its tags and moves to `category`, as far as the client supports it (see the table in 7.2; what a client can't do is skipped with a note in the log). With qBittorrent's Automatic Torrent Management on, the category change also moves its files to that category's folder, which takes them out of the synced download folder. If the client can't be reached, this is retried on the next check.

**Needs review.** Intake never overwrites anything. A download waits on the Dashboard under **Needs review** when:

- the book is already in the library: the target folder exists, or a folder with the same name is anywhere in that author's folder;
- the download has no audio files.

Nothing is copied, and the download stays in its category, untouched. Choose one:

| Button | Effect |
|---|---|
| **Keep library copy** | The book in the library is right. The download gets its tags and category (`after_import`). |
| **Check again** | Look at it again on the next check, for example after you removed or renamed the library copy. |
| **Ignore** | Leave the download alone and stop asking. |

### 7.7 Timing and notifications

- Intake checks every `interval_minutes` (default 10), and at the start of every scheduled run.
- A download is only taken when it's finished in the client **and** complete in the download folder: total size reached, no temporary sync files, and nothing changed for `settle_minutes` (default 5).
- Each download is handled once. This is remembered in `config/state/state.json` under `intake`.
- Messages for imports and reviews: see [Notifications](#14-notifications). The older `discord_webhook` under `intake:` still works and posts both.

### 7.8 Trying it

1. Uncomment the `intake:` section in the config and fill it in. Keep `dry_run: true`.
2. On the Dashboard, tick only **intake** and click **Run**.
3. The log shows each download and what would happen to it, for example:
   ```
   [Audiobooks] intake: 'Some Book' authors: Audible Jane Doe; files Jane Doe
   [dry-run] [Audiobooks] intake: Some Book  ->  Jane Doe/Some Book  (author from Audible)
   [dry-run] [Audiobooks] intake: qBittorrent: 'Some Book' tag EX, category -> seeding
   ```
4. When it's right, go live (section 5).

### 7.9 Bulk import

For a folder of audiobooks that's already on disk (an old collection, a friend's drive) rather than in a download client.

1. Mount the folder into the container, next to the library (folder correction's mount), for example `- /mnt/old-audiobooks:/import` in `docker-compose.yml`.
2. On the **Import** tab, pick the library, type the folder (`/import`) and click **Scan**.
3. Each book gets a row: where it would go and why (the same author matching and folder naming as intake, using the library's `intake:` settings, or intake's defaults when the library has none, and its `authors` rules). The book folder keeps its name, except that a leading author name is dropped because the book already goes into that author's folder: `Martha Wells - All Systems Red` becomes `Martha Wells/All Systems Red`. Books already in the library, under either name, can't be ticked.
4. Tick the books you want, pick **Copy**, **Hardlink** or **Move**, and click **Import ticked books**. **Dry run** (ticked at first) only writes to the log. When it's done, ABS scans the library.

What counts as a book: a folder with audio files in it, or a folder whose audio is only in disc folders (`CD1`, `Disc 2`, `Part 3`). Loose audio files right in the scanned folder are a book each. Up to 1000 books per scan.

Imports show on the **History** tab with the intake ones, and are sent as `import` notifications. The scan and import run like a run, so they wait for any run in progress, and runs wait for them.

## 8. Folder correction

Renames book folders into one layout, by default `Author/Series/01 - Title`. **It only touches the folders you point it at**: renaming books already in your library changes paths that other tools (players, backups, scripts) may rely on, so nothing is renamed on a schedule or across the whole library unless you choose that.

1. Mount the library into shelfkeeper with **the same host folder and the same container path** as in your ABS container. If the paths differ, set `folders.path_map` (`ABS path: container path`).
2. On the Dashboard, under **Fix folders**, list the folders to fix, one per line: relative to the library folder (`Wicked [B002V8N45C]`) or a full path. A folder can hold many books (`Star Wars Saga` fixes every book inside it). **No author folder** fills in every book folder that sits straight in the library folder, with no author folder above it.
3. Click **Preview** and read the `move A -> B` lines in the log. Remove any folder you want left alone.
4. Click **Move**. Each run moves at most `max_moves_per_run` folders; click again for the next batch.

From the command line: `docker compose run --rm shelfkeeper --run --folder "Wicked [B002V8N45C]" --folder "Star Wars Saga"` (add `--dry-run` to preview). Over the API: `POST /api/run` with `{"action": "run", "folders": ["..."]}`.

To check **every** book instead, as before 1.4.0, set `folders.scope: library`. It then runs on command (the **Folders** job, or `--only folders`), or on a schedule with `settings.step_schedules: { folders: run }` (see 5).

Books with more than one author go under the first author Audiobookshelf lists, unless the library has `authors` rules (see 6.3): then they decide, the same way intake does.

**The review folder.** Some books can't be filed without you. They go to `review_folder` (default `_unorganized`, the same folder intake uses for unknown authors) and show up on the Dashboard under **Needs review**, with the reason:

- **no author**: the book has no author in Audiobookshelf;
- **co-authors: unclear which one leads** (see 6.3, `unclear: review`);
- **target taken**: another book already has the folder this one should go to. Instead of skipping it, it waits in the review folder; nothing is merged or overwritten.

On the review list, **Fix folder…** puts the book's path in the **Fix folders** box: fix its author in Audiobookshelf (or add an `authors` rule, or rename the other book), then **Preview** and **Move**, and it leaves the review list. **Dismiss** takes it off the list and leaves it where it is. A book already in the review folder whose target is still taken stays put.

How it works:
- **Renamed, never copied.** Folders are renamed on the same disk. A renamed folder keeps its inode, and ABS uses that to recognise the book, so progress, bookmarks and collections stay. Moves across disks are refused.
- **Nothing is merged.** If the target exists, the book goes to the review folder instead (see above) and is logged as a conflict. Loose single-file books in the library root are left alone. Empty folders left behind are removed.
- **ABS catches up.** After moving, shelfkeeper starts a library scan and waits `scan_wait_seconds`.
- **Undoable.** Every move is written to `config/state/moves.jsonl`, and **Undo last folder moves** reverses the most recent run's moves.
- **Templates** use the overlay variables plus `{series_sequence_padded}` (`1` → `01`).
- **Permissions.** The container's `user:` must be allowed to rename folders in the library.

## 9. Audio files: merge and embed metadata

The `files` step does two things, both with Audiobookshelf's own tools (an item's **Manage** menu), so ABS's bundled ffmpeg does the work. Both need an admin API key. Merging runs first.

### 9.1 Merge into one m4b

Turns a book made of many audio files (MP3 parts, CD rips) into a single `.m4b` with chapters, cover and metadata: ABS's **Merge into M4B**.

```yaml
    files:
      merge_m4b:
        min_files: 2          # books with at least this many audio files
        codec: aac            # passed to ABS; aac 128k stereo is ABS's default
        bitrate: 128k
        channels: 2
        max_per_run: 1        # each merge re-encodes the whole book and can take a long time
        timeout_minutes: 180
        retry_failed_days: 7
        # filter: { genre: Fantasy }
```

`merge_m4b: true` uses those defaults.

How it works:
- **One at a time.** shelfkeeper starts the merge and waits for it to finish, then asks ABS to rescan the book. The run (and the 10-minute intake check) waits meanwhile, so keep `max_per_run` low; the rest follow on later runs.
- **Checked.** After the merge, ABS must see exactly one audio file, and its length must match the originals (within 0.5%, at least 5 seconds). Otherwise the book is logged as an error (and sent as an `error` notification) and not tried again for `retry_failed_days`.
- **Originals kept by ABS.** ABS moves the original files into its `metadata/cache/items/<item id>` folder. They stay there until you purge ABS's cache (**Settings → Purge cache**), so check a few merged books before you do.
- **Disk and CPU.** Encoding is CPU-heavy, and the cache holds a second copy of every merged book.
- **Dry run** lists the books it would merge.

### 9.2 Embed metadata

Writes the library's metadata (title, authors, narrators, series, genres, description, cover and so on) into the tags of the audio files themselves, so other players and a rebuilt library see the same details: ABS's **Embed metadata**.

```yaml
    files:
      embed_metadata:
        backup: true          # ABS keeps a copy of each original file in its metadata/cache/items folder
        chapters: false       # true = also write ABS's chapters into the files
        embed_existing: false # true = also do every book on the first run, max_per_run at a time
        max_per_run: 50
        # filter: { genre: Fantasy }
```

`embed_metadata: true` uses those defaults.

How it works:
- **Only changed books.** shelfkeeper remembers a fingerprint of each book's metadata. The first run only notes how every book is now. After that, a book is embedded again whenever its metadata changes, for example after a match or a cleanup rule in the same run. To do the whole library once, set `embed_existing: true` before the first run.
- **In the background.** ABS queues the books and writes the files after the run; watch its **Tasks** panel. A book ABS is already busy with is tried again next run.
- **Backups take space.** With `backup: true`, ABS keeps the original files in its cache until you purge it (**Settings → Purge cache**). Turn it off once you trust it.
- **Dry run** lists the books it would embed.

## 10. Collections

- **`collections:`**: one collection per rule, built from a `filter` and a `sort`, with optional `limit`, `description` and `minimum_items`.
- **`dynamic_collections:`**: one collection per author, series, narrator, decade, genre and so on, for groups with at least `min_items` books.
- **`sync_mode: sync`** (default) makes the collection exactly match its filter; **`append`** only adds books.
- **Ownership**: shelfkeeper remembers the collections it created. A collection that already existed with the same name is *adopted*: its books are synced but it's never deleted. Created collections removed from the config are deleted (`delete_removed_collections`).

Filters, sort keys and template variables are listed at the end of `config/config.yml`.

## 11. Covers and overlays

**Custom covers**: put images in `config/assets/<Library name>/` (or `config/assets/`), named by ASIN, ISBN, ABS item id, `Author - Title` or `Title`. Overlays are drawn on custom covers too.

**Overlays**: text badges (series number, NEW, runtime, ABRIDGED) or your own PNGs, placed on the cover. Each is drawn on the saved original, so they never stack.
- If a book stops matching every overlay, its original cover is restored.
- If you change a cover in ABS yourself, your new cover becomes the original.
- Originals are kept in `config/state/originals/`.

## 12. Undo and recovery

| To | Do |
|---|---|
| Reverse the last folder moves | Dashboard: **Undo last folder moves** (live mode), or `docker compose run --rm shelfkeeper --undo-moves`. Repeat to go further back. |
| Put every original cover back | Dashboard: **Restore original covers**, or `--reset-covers` |
| Re-check a download intake already handled | Needs review: **Check again**; for other downloads, remove its entry from `intake` in `config/state/state.json` while the container is stopped |
| Go back to the previous config | `config/config.yml.bak` |

Back up the whole `config/` folder. It holds your rules, the state and the cover originals.

## 13. Troubleshooting

| Log message | Cause and fix |
|---|---|
| `config error: ...` | The config has a mistake. **Validate** on the Config tab shows where. |
| `library 'X' not found in Audiobookshelf (have: ...)` | The name under `libraries:` must match ABS exactly, including capitals. |
| `Audiobookshelf error: ... HTTP 401` | Wrong or expired `ABS_TOKEN`. |
| `can't see '...' inside the container` | Folder correction: the library isn't mounted at the path ABS uses. Fix the volume or `folders.path_map`. |
| `can't move ...: source and target are on different filesystems` | Folder correction only renames within one disk. Change the template so books stay on their disk. |
| `intake: library folder '...' isn't visible in the container` | Mount the library, or set `intake.library_path`. |
| `intake: <client> unreachable` / `refused the request (HTTP 401/403 ...)` | Check `client.url` and the API key or username and password. The client's own reason is shown in brackets (SABnzbd: `Hostname verification failed` → see 7.2). |
| `intake: qBittorrent login failed` | Wrong username or password, or too many failed logins (qBittorrent then blocks the address for a while). |
| `waiting for '...': not in the download folder yet` | The sync hasn't started yet, or `path_map` is wrong: check the path in the log. |
| `waiting for '...': still syncing (...)` | Normal: it's imported once the sync is complete. |
| `intake.mam: MyAnonamouse support was removed` | Delete `mam:` under `intake:` (and `MAM_ID` from `.env`); see 7.3. |
| `can't hardlink into ..., copying instead` | The download and library are on different file systems; `mode: hardlink` copies there. |
| `WEBUI_PASSWORD is not set` | Anyone on your network can use the web UI. Set it in `.env`. |
| A web UI action says `a run is in progress` | Wait for the run to finish and try again. |
| `embed metadata into '...' failed: ... HTTP 403` | `ABS_TOKEN` isn't an admin's API key. ABS only lets admins use its file tools. |
| `merge m4b: '...': the merged file is ... min long` | The merge lost audio. Play the book, and if it's wrong, put the originals back from ABS's `metadata/cache/items/<id>` folder. |
| `merge m4b: '...': still running after ... minutes` | Raise `timeout_minutes`. ABS keeps going; the next run checks the book again. |
| `bulk import: ... that folder is inside the library already` | Scan a folder outside the library. To tidy books that are already in the library, use folder correction. |
| `notification to <target> failed: HTTP 401/403` | Wrong token or key for that target. `ConnectionError`: the URL isn't reachable from the container. |

## 14. Notifications

shelfkeeper can tell you when something happens. Add targets under `settings:`; each one picks its events.

| Event | Sent when |
|---|---|
| `import` | Intake put a download in the library (one message per check, listing every book). |
| `review` | A download is waiting under **Needs review** on the Dashboard. |
| `error` | A run, or the intake check, logged an error. The message holds the first 10 error lines. A config that stops loading is reported too, to the targets of the last config that worked. |
| `run` | A run finished, with how long it took and its result. Not sent for the 10-minute intake check. |
| `missing` | A book you don't have appeared in one of your series (see 15). Not sent for what the first check finds. |
| `grab` | A release was sent to the download client from a Prowlarr search (see 17). |

Without `events:`, a target gets `import`, `review`, `error`, `missing` and `grab`. Dry runs send nothing.

```yaml
settings:
  notifications:
    - type: discord
      webhook: ${DISCORD_WEBHOOK}
    - type: ntfy
      topic: shelfkeeper              # https://ntfy.sh/shelfkeeper, or your own server:
      # url: https://ntfy.example.com
      # token: ${NTFY_TOKEN}          # or username: / password:
      # priority: 3                   # 1-5; errors default to 4
      events: [import, review, error, run, missing]
    - type: pushover
      app_token: ${PUSHOVER_APP_TOKEN}
      user_key: ${PUSHOVER_USER_KEY}
      # priority: 0                   # errors default to 1; device: and sound: are optional
    - type: apprise                   # an Apprise API server: reaches Slack, Telegram, Gotify, email and 100+ more
      url: http://apprise:8000
      key: shelfkeeper                # a saved Apprise config (optional tag: limits it), or instead:
      # urls: "tgram://bot-token/chat-id, mailto://user:pass@example.com"
      # token: ${APPRISE_TOKEN}       # if the Apprise server wants one
    - type: webhook                   # your own endpoint: POSTs {event, title, lines, text} as JSON
      url: http://example.local/hook
      # headers: { Authorization: "Bearer ${HOOK_TOKEN}" }
      events: [error]
```

- Keep tokens in `.env` and use `${VAR}`, like the ABS token. Failed sends are logged without the URL, because it usually holds a token.
- `name:` (optional) labels a target in the log.
- Discord, ntfy and Apprise get Markdown, Pushover gets the same text as HTML, and the webhook gets plain text.
- To check your targets, save the config and click **Send test notification** on the Settings tab.

Logs are in `config/logs/shelfkeeper.log`, and in `docker compose logs -f shelfkeeper`. Add `--debug` to a command-line run for more detail.

## 15. Missing books in your series

Lists the books of your series that aren't in the library yet, including ones that are announced but not out, using Audible's public catalog. It's the last step of a run, and the list is on the **History** tab, with a link to each book on Audible.

```yaml
    missing:
      audible_region: us        # the Audible store to ask: us uk ca au de fr it es jp in
      refresh_days: 7           # check each series again after this many days
      max_lookups_per_run: 50   # series per run; the rest follow on later runs
      include_unreleased: true  # also list books with a release date in the future
      language: english         # only list books in this language (Audible's name for it); off when left out
      ignore_series: [Star Wars]
      # filter: { genre: Fantasy }   # only series of these books
```

`missing: true` uses those defaults.

How it works:
- For each series, a book that has an **ASIN** leads to Audible's series. A series where no book has an ASIN can't be checked. **Fix metadata** (section 6) fills ASINs in: **Missing details** lists the books without one.
- **Series names don't have to match Audible's exactly.** Audible often names a series a little differently, and a book is often in a wider series too: your `Mistborn` is Audible's `The Mistborn Saga`, and the same book is also in `The Cosmere`. shelfkeeper picks the Audible series with the same name, then the same name without `The`, `Saga`, `Series`, `Trilogy` and the like, then one whose name contains the other. When none of those is clear, the series shows **Audible doesn't list this series** rather than a guess: rename the series in ABS to Audible's name, or watch it by its Audible link (17.2).
- Only numbered books count. Box sets (`1-3`) and unnumbered extras are skipped, and a number you already have counts as owned, whichever edition.
- New books that turn up later are sent as a `missing` notification (section 14), so you hear about new releases in series you collect.
- Each series costs two or three catalog calls, so the first check of a big library is spread over several runs.

## 16. API for scripts

Everything the web UI does goes through a small JSON API under `/api/`, so scripts, cron jobs and home automation can use it too.

1. On the **Settings** tab, under **API tokens**, give the token a name and click **Create token**. Tick **Read-only** for anything that only needs to look. Copy the token: it's shown once. Only a hash of it is kept (`config/state/tokens.json`).
2. Send it as a bearer token:
   ```bash
   curl -H "Authorization: Bearer sk_..." http://shelfkeeper:8585/api/status
   curl -X POST -H "Authorization: Bearer sk_..." -H "Content-Type: application/json" \
        -d '{"only": ["missing"], "dry_run": false}' http://shelfkeeper:8585/api/run
   ```

A token works only on `/api/` and can't create or revoke tokens. A read-only token can only `GET`. Runs started with a token show up as `api (<name>): ...`. Revoke a token on the Settings tab and it stops working at once. Without `WEBUI_PASSWORD` the API is open to anyone who can reach port 8585, token or not.

| Endpoint | What it does |
|---|---|
| `GET /api/status` | Version, current and last run, next scheduled run, config state. |
| `POST /api/run` | Start a run. Body: `only` (list of steps), `library`, `dry_run`, `folders` (folders to fix: implies `only: ["folders"]`), `books` (book folders whose metadata to update: implies `only: ["metadata"]`); or `action`: `undo_moves` / `reset_covers`. 409 while a run is going. |
| `GET /api/jobs` | Scheduled jobs with next and last run. |
| `GET /api/folders/no-author` | Book folders straight in the library folder, with no author folder above them (`?library=` for one library). |
| `GET /api/authors/changes` | Books whose author list or author folder the `authors` rules would change, with the new list and folder (`?library=`). |
| `POST /api/folders/review/dismiss` | Take a book off the review list (`{"id": "..."}`); it stays where it is. |
| `GET /api/metadata/needs-match` | Books missing what `metadata.match.when_missing` lists (an ASIN by default), with their folder paths (`?library=` for one library). |
| `POST /api/jobs/<id>/run`, `/pause`, `/resume` | Run a job now, or pause or resume its schedule. Ids: `run`, a step name, `intake`. |
| `GET /api/state` | History: imports, folder moves, unmatched books, collections, missing books. |
| `GET /api/logs?after=<seq>` | Recent log lines after a sequence number. |
| `GET /api/logs/search?q=&level=&limit=` | Search the log files. `level`: `WARNING` or `ERROR`. |
| `GET /api/config`, `PUT /api/config`, `POST /api/config/validate` | Read, save (checked first) or check `config.yml` as `{"text": "..."}`. |
| `POST /api/intake/resolve` | Settle a download that needs review: `{"hash": ..., "action": "keep" / "retry" / "ignore"}`. |
| `GET /api/import`, `POST /api/import/scan`, `POST /api/import/run` | Bulk import: the last scan, scan `{"library", "path"}`, import `{"ids", "mode", "dry_run"}`. |
| `POST /api/notify/test` | Send a test message to every notification target. |
| `POST /api/prowlarr/test` | Check the Prowlarr connection; lists its indexers. |
| `POST /api/prowlarr/search` | Search Prowlarr for a book: `{"library", "book": {"title", "authors", "asin", "series", "sequence"}, "query"}` (query optional). Returns scored `results` and a `search_id`. |
| `POST /api/prowlarr/grab` | Send one result to intake's client: `{"search_id", "guid"}`. Searches are kept for an hour. |
| `GET /api/wanted` | The wanted list. |
| `POST /api/wanted` | Add a book: `{"library", "book": {"title", "authors", "asin", "series", "sequence", "release_date"}}`. |
| `POST /api/wanted/skip`, `/unskip`, `/remove`, `/search` | Change one entry: `{"library", "key"}` (`key` from `GET /api/wanted`). `search` searches it on the next search step. |

## 17. Prowlarr: search and download missing books

With [Prowlarr](https://prowlarr.com) connected, each book under **Missing from your series** (History tab) has a **Search** button. It asks your Prowlarr indexers for the book, scores what they find, and **Grab** sends the release you pick to the library's intake download client, in the intake category. When the download finishes, intake files it as that book.

```yaml
settings:
  prowlarr:
    url: ${PROWLARR_URL}            # e.g. http://prowlarr:9696
    api_key: ${PROWLARR_API_KEY}    # Prowlarr: Settings > General > API Key
    # indexers: [AudioBookBay]   # only these, best first (default: every indexer except MyAnonamouse)
    # categories: [3030]            # Newznab categories to search (3030 = audiobooks)
    # timeout: 90                   # seconds to wait for all indexers

libraries:
  Audiobooks:
    intake: { ... }                 # needed: grabs go to this client and category
    search:                         # optional; these are the defaults
      prefer_formats: [m4b, mp3]
      prefer_protocol: torrent      # torrent | usenet
      min_seeders: 1
      reject_words: [abridged, epub, mobi, azw3, pdf]
      min_size_mb: 15
```

Click **Test connection** under **Prowlarr** on the Settings tab to check it.

How a result is scored (0 to 100):
- It's **ruled out** when its name doesn't contain the book's title (see below for titles with a colon), it has a reject word, it's smaller than `min_size_mb`, a torrent has fewer than `min_seeders` seeders, or it's the wrong kind for your client (a torrent for SABnzbd or NZBGet, an .nzb for a torrent client). Ruled-out results are greyed out with the reason, and you can still grab them.
- **MyAnonamouse is never searched**, even when it's one of your Prowlarr indexers: MAM's rule 1.7 doesn't allow tools written with AI help, and shelfkeeper is one. Every other enabled indexer is searched as before; if MAM is listed under `indexers`, it's skipped with a warning.
- Points for: the title (40), the author's last name (20), the series number (10, or 5 for the series name), a preferred format (15 for the first, 8 for the second), the preferred protocol (5), seeders (up to 10), and the indexer's place in `indexers` (up to 5).

**Titles with a colon.** Audible titles often carry the series or extras after a colon, and some put the series first. shelfkeeper searches for, and requires, the part that names the book:

| Title | Searched as (with the author's last name) |
|---|---|
| `The Final Empire: Mistborn Book 1` | `The Final Empire`: after the colon is only series or book information (book, volume, part, novel, series, saga, trilogy, edition...) or the series name |
| `Project Hail Mary: A Novel` | `Project Hail Mary` |
| `Mistborn: Secret History` (series Mistborn) | `Secret History`: before the colon is the book's series |
| `Star Wars: Thrawn` | `Star Wars Thrawn`: not clear, so a release must have both parts |

Text in brackets at the end, such as `(Unabridged)` or `(We Are Bob)`, is left out. This keeps a release of another book in the same series, such as `Mistborn 01 - The Final Empire` for `Mistborn: Secret History`, from passing the title check.

The search box shows what was searched (title and author's last name). Edit it and search again when nothing turns up.

What a grab does:
- **Torrent clients** (qBittorrent, Transmission, Deluge, rTorrent) get the .torrent file or magnet link, and **SABnzbd and NZBGet** get the .nzb, fetched through Prowlarr. The download is put straight into intake's category (Transmission and Deluge: label).
- shelfkeeper remembers the download (info hash or job id) with the book's ASIN, title and authors (`state.json`, under `grabs`). When intake imports it, the ASIN leads the Audible lookup, so the book lands in the right author and series folder even when the download's name is unclear.
- With a **watch folder** (`type: folder`), Prowlarr's own grab sends it to the download client set up in Prowlarr instead, so make that client save into the watch folder.
- With `dry_run: true`, Grab only logs what it would send.
- Each grab is listed under **Sent to download** on the History tab, and sent as a `grab` notification (section 14).

### 17.1 The wanted list and the search step

The **Wanted** tab lists the books you want. Add one there by title and author (an ASIN helps), with **Want** next to a missing book on the History tab, or let `want_missing: true` put every missing book on it. Watched series and authors (17.2) add theirs too.

The **search** step runs last in each run (or on its own times with `settings.step_schedules: { search: "04:00" }`). It searches Prowlarr for each wanted book that's due:

- A book that found nothing usable is searched again after 1 day, then 3, then 7, then every week. **Search** on the Wanted tab opens the same search window as on the History tab, any time.
- With `auto_grab: true`, the best release scoring at least `min_score` is grabbed, up to `max_grabs_per_run` a run. Without it, the step only searches, and the best result shows on the Wanted tab for you to grab.
- A book that isn't out yet waits as **not out yet** and is searched from its release date.
- A grab that hasn't been imported after `grab_timeout_days` counts as failed: that release is blocked for the book, and it's searched again.
- A book that turns up in the library (same ASIN, or same title and author) is marked **in the library**, however it got there. **Skip** keeps a book on the list without searching for it.

```yaml
    search:
      want_missing: false
      auto_grab: false              # start with false and look at the scores on the Wanted tab first
      min_score: 70
      max_searches_per_run: 10      # Prowlarr asks every indexer per search, so keep this modest
      max_grabs_per_run: 5
      grab_timeout_days: 3
```

With `dry_run: true` the step searches and logs what it would grab, and changes nothing.

### 17.2 Watching series and authors

New books of the series and authors you watch go on the wanted list, from Audible's catalog. The search step checks them before it searches, every `refresh_days`.

```yaml
    watch:
      series:
        - Stormlight Archive                         # a series the library has a book of (with an ASIN)
        - https://www.audible.com/series/B0BR9HX5RP  # or any Audible series link, or just its ASIN
      authors: [Brandon Sanderson, Martha Wells]
      # min_release_year: 2024      # also want authors' books from this year on, from the first check
      # language: english           # only books in this language
      # include_unreleased: true    # also books not out yet (they wait for their release date)
      # audible_region: us          # default: the region of missing:, or us
      refresh_days: 3
```

- **A series**: every numbered book of it that isn't in the library goes on the wanted list, old or new. A series named by its title needs a book of it in the library with an ASIN; the name is matched to Audible's the same loose way as for missing books (section 15), so `Mistborn` finds `The Mistborn Saga`. For any other series, or when the name doesn't match, give its Audible link or ASIN.
- **An author**: the first check only notes the books Audible already has, so a long back catalog doesn't flood the list. Books not out yet, and any book that turns up later, are wanted. Set `min_release_year` to also want the books from that year on. Podcasts and abridged editions are left out, and so are books where the author is only a narrator or co-credit under another name.
- Books already in the library (same ASIN, or same title and author) are never added. New books are sent as a `missing` notification.
- With `auto_grab: true` (17.1), a watched book is grabbed as soon as it's out and a release scores well enough.

