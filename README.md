<p align="center"><img src="docs/reading-room.svg" alt="A colored sketch on an old scroll of a Victorian reading room: a big book titled shelfkeeper, wearing headphones, sits in a green wingback chair, by a fireplace, a bookcase and an arched window onto mountains at sunset" width="100%"></p>

# shelfkeeper

**shelfkeeper keeps an Audiobookshelf library tidy, complete and growing on its own.**

[Audiobookshelf](https://www.audiobookshelf.org) (ABS for short) is a free server for your own audiobooks: they sit on your
computer at home, and you listen on your phone. shelfkeeper runs next to it and looks after the library.

**New here?** Follow the [setup guide](docs/SETUP.md) from top to bottom. It explains each step and tells you what you should see.
Never used Docker or typed commands on a server? Start with [these basics](https://github.com/fa11en82/helpful-scripts/blob/main/BASICS.md).

Audiobookshelf is great at playing audiobooks, but the housekeeping is left to you: matching books that came in without
metadata, fixing messy genres and author spellings, keeping folders in one layout, building collections, filing new
downloads in the right place, and noticing when the next book in a series is out. On a big library that's hours of
clicking, and it starts over with every new book.

shelfkeeper does that work for you. You describe how the library should look in one config file, the way
[Kometa](https://kometa.wiki) does for Plex, and it runs on a schedule as a small Docker container, making the library
match and keeping it that way as books come and go. Metadata, collections, covers and audio files are changed through
Audiobookshelf's own API and tools; it starts in dry-run mode so you can see what it would do first, and covers and
folder moves can be undone.

### Screenshots

<p align="center"><img src="docs/screenshots/overview.png" alt="The Overview page: Audiobookshelf, config and schedule status, one card per function with its state, and counts of collections managed and covers changed" width="100%"></p>

| | |
|---|---|
| <img src="docs/screenshots/collections.png" alt="Collections page: your hand-picked and rule collections, with their kind, book count and sync state" width="100%"> | <img src="docs/screenshots/covers.png" alt="Covers and artwork page: each book's current cover beside the matched image from an artwork folder, with the pixel size and file size of both, alternates to a cover already in use, and Set cover and Dismiss" width="100%"> |
| **Collections**: hand-picked and rule collections, kept in sync with Audiobookshelf | **Covers & artwork**: covers matched from your own artwork folders, current and proposed sizes side by side |
| <img src="docs/screenshots/import.png" alt="Bulk import page: books found in a folder, the author folder each goes to and why, ready to import" width="100%"> | <img src="docs/screenshots/runs.png" alt="Runs and jobs page: current state, run now with chosen steps, and the scheduled jobs" width="100%"> |
| **Bulk import**: where each book would go, and why, before anything moves | **Runs & jobs**: run all or chosen steps now, see and pause the schedule |
| <img src="docs/screenshots/overview-light.png" alt="The Overview page in the light theme" width="100%"> | <img src="docs/screenshots/login.png" alt="The login page" width="100%"> |
| **Light theme**, or match your system | **Login page**, set up in Settings › General › Security |
| <img src="docs/screenshots/statistics.png" alt="Statistics page: an audiobook library's books, authors, narrators, series, length and size, how many books are one file, matched and with a cover, books added per month and top authors" width="100%"> | <img src="docs/screenshots/statistics-listening.png" alt="Statistics page: listening per day for the last 30 days, the most listened books, a row per listener, and the ebook library's totals" width="100%"> |
| **Statistics**: your audiobook libraries, at a glance | **Listening** across your users, and the ebook library |

<sub>Screenshots from a demo library of public-domain classics.</sub>

**Documentation: the [wiki](https://github.com/fa11en82/shelfkeeper/wiki)** has setup, every feature, a full configuration reference and an FAQ.

What it does, in short:

| Part | In plain words |
|---|---|
| **Collections** | Groups books for you, such as "Recently added" or one group per series |
| **Artwork** | Uses your own covers, and can draw small labels on them |
| **Metadata** | Fixes titles, authors, genres and other details of a book |
| **Intake** | Puts a finished download in the right folder of your library |
| **Audio files** | Joins a book of many files into one file with chapters |
| **Wanted list** | Keeps a list of books you want, and watches for new ones in your series |
| **Folder correction** | Renames book folders so they all follow one pattern |
| **Dry run** | Shows what it would do and changes nothing. It starts this way, so you can look around safely |

You don't have to use all of it: each part stays off until you turn it on.

### The details

- **Collections**: rule-based (`Recently Added`, `Quick Listens`, genre + year, and so on) and automatic (one collection per series, author, narrator, decade, genre, and so on). Collections are kept in sync, sorted, and deleted when you remove them from the config. Or keep them in the web UI: your Audiobookshelf collections are imported to edit there, you can make hand-picked and rule collections, and add books from the Wanted list and Suggestions (ones you don't have yet join when they arrive). Rules are built from groups that match all, any or none of their conditions, with groups inside groups (like qui's), and can use listening progress (finished or not), a book's number in its series and the day it was added, e.g. a To-Be-Read collection of every new download that's a standalone or the first of its series. A hand-picked collection can be turned into a rule collection, keeping the same Audiobookshelf collection.
- **Artwork**: custom covers from an asset folder, plus Kometa-style overlays (series number, NEW, runtime, ABRIDGED banners, or your own PNG badges) drawn on the covers.
- **Metadata**: matches the books you point it at (the Metadata page's **Fix metadata**, or `--book`; **Missing details** lists the books without an ASIN) using ABS's own providers (Audible, Google and others, tried in order), then applies cleanup rules: genre splitting, mapping and dropping, author and narrator spelling fixes, initials normalization, series renames, language codes, and title junk such as `(Unabridged)`. Fills in what Audible doesn't have (ISBN, original publication year, series) from Hardcover and Open Library, and makes any cover a match brings in square.
- **Co-authors**: rules for books with more than one author: drop translators, illustrators and foreword writers from the author list, put the co-author you collect first, keep regular teams in one shared folder, and file anthologies together. The same rules decide the author list in ABS, the author folder, and where new downloads go. A book already in one of its authors' folders stays there. When it can't tell, the book waits in `_unorganized` for you.
- **Intake**: watches a category in your download client (qBittorrent, Transmission, Deluge, rTorrent/ruTorrent, SABnzbd, NZBGet) or a plain watch folder, and copies (or hardlinks) each finished download into the library, in a folder named after the book's title; the download itself is never renamed or changed, so it keeps seeding. The author is confirmed with Audible and the book's own tags, and the book goes into the right author folder, or a new one named the way the library already names its folders. Afterwards the download is tagged and moved to another category, where the client supports that. Books that are already in the library wait for your review instead. The Downloads page shows what is still pending: progress, stalled or stuck downloads, and ones waiting to sync. Anything that isn't already one `.m4b` becomes **one m4b with chapters**: the release's own, or Audible's (looked up through ABS, across regions) when the runtime matches.
- **Audio files**: merges books made of many files into one `.m4b` with chapters (checked against the originals), and writes the library's metadata into the files' own tags whenever a book's metadata changes. Both use ABS's own tools, which keep backups.
- **Bulk import**: scan a folder of audiobooks, see where each would go, and import the ones you tick, with your own cover if you like (Bulk import page), optionally converting each to one m4b with chapters.
- **Suggestions**: what to get next, from Audible's catalog: the next books of your series (coming ones included, with a notification when a new one appears), books listeners pair with your recent downloads and favourite genres, and more from the authors you collect.
- **Wanted list**: search Audible by title, author or series and pick the books you want (or a book's whole series), and watch series and authors so their new books are added to it automatically; each is marked once it's in the library. A **release calendar** (week, month or year, colour-coded like Sonarr's) shows them on their release days, also in your phone's calendar app. shelfkeeper doesn't search indexers or download anything: Prowlarr search was removed in 1.7.0 so it can never break a tracker's rules on AI-written tools ([why](docs/GUIDE.md#173-why-prowlarr-search-was-removed-170)).
- **Folder correction**: renames book folders into one layout (default `Author/Series/01 - Title`), only for the folders you point it at (the Folders page's **Fix folders**, or `--folder`). Existing author folders are reused whatever their spelling. After moving, it waits for ABS's scan, checks every book is at its new folder, and clears entries ABS left behind as missing. Books it can't file without you (no author, unclear co-author, target folder taken) wait in `_unorganized` and are listed under **Needs review**; when the folder was taken by another copy of the same book, **Compare…** shows both copies (length, bitrate, format) and keeps the one you choose. Every move is logged and can be undone.
- **Web UI** on port 8585: status, statistics for your audiobook, podcast and ebook libraries and their listening, run buttons (all or chosen steps, dry run or live), scheduled jobs you can run now or pause, bulk import, a live log you can filter and search, a config editor that checks the config before saving, downloads waiting for your review, a history of imports, folder moves, unmatched books and managed collections, and a login (login page or browser pop-up, Remember me, optional no-login for your own network), a **Settings** page (general settings, login security, notification agents, connections, backups, the config file). The **Dry run** switch at the top turns dry run on or off for everything.
- **Notifications** to Discord, email, Gotify, LunaSea, ntfy, Pushbullet, Pushover, Slack, Telegram, any webhook (with your own JSON payload) or Apprise, for imports, books that need review, errors, finished runs, new books in your series and files Audiobookshelf can't read (a damaged file or a tag its ffmpeg rejects, which it otherwise leaves out of the library without a word). On Discord each notification type can go to its own channel, and the bot shows the shelfkeeper icon. Set each agent up, test it and pick its notification types in **Settings → Notifications**.
- **Connections** for other apps: Homepage, Home Assistant, Uptime Kuma or your own scripts, each with its own key and a ready-to-paste example; everything the web UI does, over a small JSON API.
- **Safe by default**: starts in dry-run mode. Every cover is backed up before it's changed, `--reset-covers` puts them all back, and `--undo-moves` reverses the last folder moves.

Each run goes in this order: **intake → ebooks → metadata → folders → files → collections → covers → missing → search** (ebooks only with an `ebooks:` section). Each step only runs if its section is in the config; metadata and folders only for the books and folders you point them at (see the guide).

## Automatic downloads (intake)

Point intake at a category in your download client and new audiobooks arrive in your library on their own. Works with
**qBittorrent, Transmission, Deluge, rTorrent/ruTorrent, SABnzbd and NZBGet**, and with any other downloader through a
watch folder.

1. **Wait until it's really done.** A download is only taken when the client says it's finished **and** the files are
   complete on disk: full size, no temporary sync files, and nothing changed for 5 minutes. This makes it safe with a
   remote seedbox and a sync tool such as Syncthing.
2. **Find the author.** Audible and the book's own tags or `.opf` are compared, so a wrong
   search result can't win.
3. **File it the way your library already looks.** Existing author folders are reused even when spelled slightly
   differently (`J.N. Chaney` = `J. N. Chaney`); new ones follow your library's habits for initials and co-authors; a
   book goes inside its series folder when there is one.
4. **Hardlink** it in (the default: the download keeps seeding and no space is used twice; or copy or move) under a hidden temporary name, check every file's size, then give it its real name, so ABS never
   sees half a book. Then ABS scans.
5. **Finish the download.** It gets your tags (also per tracker) and moves to another category, for example `seeding`,
   as far as the client supports that.

It checks every 10 minutes, whatever the main schedule. Nothing is ever overwritten: a book that's already in the
library, or a download without audio, waits for review on the Downloads page (keep the library copy, check
again, or ignore). Every import and review can be sent to Discord, ntfy, Pushover or Apprise, and the **History** tab shows what each source
said about the author.

```yaml
    intake:
      client: { type: qbittorrent, url: "${CLIENT_URL}", api_key: "${CLIENT_API_KEY}" }
      # or type: transmission / deluge / rtorrent / sabnzbd / nzbget / folder (see the guide)
      category: audiobooks
      path_map: { /data/torrents: /downloads }     # the client's path -> the path inside the container
      mode: hardlink                               # the default (or copy / move)
      after_import: { category: seeding }
```

Setup, every option and how to try it safely: [guide, section 7](docs/GUIDE.md#7-intake-importing-downloads).

## Covers and artwork

Pick covers from your own folders of artwork: a local disk, or a NAS share mounted on the host. **Scan sources** matches
every image to your audiobooks and ebooks (by ASIN or ISBN in the name, or by title and author, also
`Author/Title/cover.jpg`), and the **Covers & artwork** page shows each book's cover now next to the proposed one, with
the pixel size and file size of both, and **Set cover** and **Dismiss**, or match an image to a book by hand. An image that
already is the cover (even one set by hand in Audiobookshelf) is listed as in use, and a new image for that book shows up
as an alternate to compare. **Audiobooks without your own artwork** lists the rest: upload an image, find one online, or
pick one from your folders. Audiobook covers keep your overlays; ebook covers are
changed through CWA, nothing else about the book. Kometa-style overlays (badges, banners) and custom covers by ASIN work as
before. Guide: [section 11](docs/GUIDE.md#11-covers-artwork-and-overlays).

## Ebooks (Calibre-Web Automated)

Keep an ebook library too: a Calibre library run by [Calibre-Web Automated](https://github.com/crocodilestick/Calibre-Web-Automated).
shelfkeeper checks it (dead entries, files Calibre doesn't list, duplicates, books without an author, file-name titles)
and hands finished ebook downloads to CWA's ingest folder: hardlinked, never half a file, a new format added to a book you
already have, and a book you have with nothing new left for review. CWA stays the only program that writes the library;
shelfkeeper only reads it. Setup: [guide, section 18](docs/GUIDE.md#18-ebooks-calibre-web-automated).

## Security

**shelfkeeper is best run locally**, on your home network. It can move your library's folders, change metadata and read your Audiobookshelf and download-client keys, so if you give it web access, **it is strongly recommended that you make sure it's protected**: keep its login on (a login page with a username and password, set up in Settings → General → Security), put it behind HTTPS, and preferably add a VPN or your proxy's own login in front. Never publish port 8585 to the internet. Details: [Security and remote access](https://github.com/fa11en82/shelfkeeper/wiki/Security).

## Requirements

**Required:** Audiobookshelf (2.x) and an ABS API key (an admin's for the audio-file tools and conflict review), Docker with Compose, a `/config` folder, and the library folder mounted at the same path ABS uses. ffmpeg is included in the image.

**Optional** (each adds a feature, none is needed to run): a download client (qBittorrent, Transmission, Deluge, rTorrent, SABnzbd, NZBGet) or a watch folder for intake; a sync tool for a seedbox; Audible's public catalog; a Hardcover token and Open Library for extra metadata; notifications (Discord, email, Gotify, LunaSea, ntfy, Pushbullet, Pushover, Slack, Telegram, webhook, Apprise); a reverse proxy. Full list and what each one needs: [Before you start](docs/GUIDE.md#1-before-you-start).

## Quick start

New to it? **[The setup guide](docs/SETUP.md) walks through everything in order**, with a check after each step, including intake with a seedbox. The short version:

1. In Audiobookshelf, create an API key: **Settings → API Keys**.
2. On the machine that runs Docker, one box at a time:
   ```bash
   mkdir shelfkeeper && cd shelfkeeper
   curl -fsSLO https://raw.githubusercontent.com/fa11en82/shelfkeeper/main/docker-compose.yml
   ```
   Save your API key in a file called `.env` (put your own key in before you press Enter):
   ```bash
   printf 'ABS_TOKEN=your-abs-api-key\n' > .env
   ```
3. In `docker-compose.yml`, set `ABS_URL`, `TZ` and `user:`.
4. Start it:
   ```bash
   docker compose up -d
   ```
5. Open `http://<docker-host>:8585`, create your login account, set your library name under **Settings → Config file**, and click **Run** with **Dry run** ticked.
6. When the log looks right, set `dry_run: false`.

**The [wiki](https://github.com/fa11en82/shelfkeeper/wiki) (also in [docs/GUIDE.md](docs/GUIDE.md)) explains each feature in detail**, including:
- intake with a seedbox and a sync tool;
- Audible author matching, and author rules for co-authors;
- reviews in the web UI;
- undo, recovery and troubleshooting.

## Image

Published for amd64 and arm64:
- Docker Hub: [`fa11en82/shelfkeeper`](https://hub.docker.com/r/fa11en82/shelfkeeper)
- GitHub Container Registry: `ghcr.io/fa11en82/shelfkeeper`

Tags: `latest`, the version (`1.26.0`) and `major.minor` (`1.26`). What changed in each version: [CHANGELOG](CHANGELOG.md). 

Update to the newest version:
```bash
docker compose pull && docker compose up -d
```

For developers: to build it yourself instead, clone the repo, swap `image:` for `build: .` in `docker-compose.yml`, and run:
```bash
docker compose up -d --build
```

## Commands

You can do all of this in the web UI, so you may never need these. Run them in the folder that holds `docker-compose.yml`.

Run once now:
```bash
docker compose run --rm shelfkeeper --run
```

Preview only:
```bash
docker compose run --rm shelfkeeper --run --dry-run
```

One step only: intake, metadata / folders / files / collections / covers / missing (repeatable):
```bash
docker compose run --rm shelfkeeper --run --only intake
```

One library only:
```bash
docker compose run --rm shelfkeeper --run --library "Audiobooks"
```

Restore every original cover:
```bash
docker compose run --rm shelfkeeper --reset-covers
```

Update one book's metadata (--dry-run to preview):
```bash
docker compose run --rm shelfkeeper --run --book "Frank Herbert/Dune"
```

Move back the last run's folder moves:
```bash
docker compose run --rm shelfkeeper --undo-moves
```

Follow the log (Ctrl+C to stop looking):
```bash
docker compose logs -f shelfkeeper
```

While the web container is running, start runs from the web UI instead, so two runs never overlap. `--reset-covers` and `--undo-moves` follow `dry_run` in the config.

## Files

```
config/
  config.yml          your rules (the reference for every option is at the end of the file)
  assets/             custom covers
  overlays/           your PNG badges (optional)
  state/state.json    what shelfkeeper manages: collections, covers, matches, imported downloads
  state/moves.jsonl   every folder move, for undo
  state/originals/    backups of every cover it changed
  logs/shelfkeeper.log
docs/SETUP.md         setup, step by step
docs/GUIDE.md         every feature and option
```

## Questions and feedback

Found a bug? [Report a problem](https://github.com/fa11en82/shelfkeeper/issues/new?template=bug_report.yml): the form asks where it happened, about
your setup and for your logs, so it can be looked into without a round of questions. Remove passwords and tokens first,
because reports are public. Have an idea? [Suggest it](https://github.com/fa11en82/shelfkeeper/issues/new?template=idea.yml). For questions, or just to say hi, come to [#repo-chat](https://discord.gg/bEDxMuupYX) on my Discord server,
or message me there: [fa11en82](https://discord.com/users/495083764758872064).

## License

MIT. See [LICENSE](LICENSE).

### Third-party licenses

shelfkeeper uses these libraries, each under its own license. They aren't part of this repository; the Docker image
includes them.

| Library | Used for | License |
|---|---|---|
| [requests](https://github.com/psf/requests) | talking to ABS, download clients, Audible, Hardcover, Open Library | Apache-2.0 |
| [PyYAML](https://github.com/yaml/pyyaml) | reading `config.yml` | MIT |
| [Pillow](https://github.com/python-pillow/Pillow) | drawing overlays on covers | MIT-CMU |
| [Flask](https://github.com/pallets/flask) | the web UI | BSD-3-Clause |
| [waitress](https://github.com/Pylons/waitress) | serving the web UI | ZPL-2.1 |
| [mutagen](https://github.com/quodlibet/mutagen) | reading audio tags during intake | **GPL-2.0-or-later** |
| [DejaVu fonts](https://dejavu-fonts.github.io/) | overlay text (in the image) | Bitstream Vera / free |

**The Docker image includes mutagen, which is licensed under GPL-2.0-or-later.** Its source and license text are in
the image (`/usr/local/lib/python3.12/site-packages/mutagen` and its `COPYING` file) and at the link above.
shelfkeeper's own code stays MIT. The image also contains Python and Debian packages, each under its own license.

<p align="center"><a href="https://github.com/fa11en82"><img src="https://raw.githubusercontent.com/fa11en82/fa11en82/main/assets/f8.png" alt="fa11en82 logo" width="160"></a></p>
