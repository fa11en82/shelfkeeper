<p align="center"><img src="shelfkeeper/web/logo.svg" alt="shelfkeeper logo: books on a shelf by a window, one wearing headphones" width="320"></p>

# shelfkeeper

Kometa-style automation for **Audiobookshelf**, run as a Docker container on a schedule:

- **Collections**: rule-based (`Recently Added`, `Quick Listens`, genre + year, and so on) and automatic (one collection per series, author, narrator, decade, genre, and so on). Collections are kept in sync, sorted, and deleted when you remove them from the config.
- **Artwork**: custom covers from an asset folder, plus Kometa-style overlays (series number, NEW, runtime, ABRIDGED banners, or your own PNG badges) drawn on the covers.
- **Metadata**: matches books that are missing data using ABS's own providers (Audible, Google and others, tried in order), then applies cleanup rules: genre splitting, mapping and dropping, author and narrator spelling fixes, initials normalization, series renames, language codes, and title junk such as `(Unabridged)`.
- **Intake**: watches a category in your download client (qBittorrent, Transmission, Deluge, rTorrent/ruTorrent, SABnzbd, NZBGet) or a plain watch folder, and copies each finished download into the library. The author is confirmed with MyAnonamouse, Audible and the book's own tags, and the book goes into the right author folder, or a new one named the way the library already names its folders. Afterwards the download is tagged and moved to another category, where the client supports that. Books that are already in the library wait for your review instead.
- **Audio files**: merges books made of many files into one `.m4b` with chapters (checked against the originals), and writes the library's metadata into the files' own tags whenever a book's metadata changes. Both use ABS's own tools, which keep backups.
- **Bulk import**: scan a folder of audiobooks, see where each would go, and import the ones you tick (Import tab).
- **Missing books**: lists the books of your series that you don't have yet, coming ones included, from Audible's catalog, and can tell you when a new one appears.
- **Folder correction**: renames book folders into one layout (default `Author/Series/01 - Title`). Every move is logged and can be undone.
- **Web UI** on port 8585: status, run buttons (all or chosen steps, dry run or live), scheduled jobs you can run now or pause, bulk import, a live log you can filter and search, a config editor that checks the config before saving, downloads waiting for your review, and a history of imports, folder moves, unmatched books and managed collections.
- **Notifications** to Discord, ntfy, Pushover, Apprise (Slack, Telegram, email and more) or your own webhook, for imports, downloads that need review, errors and finished runs.
- **API tokens** for scripts and home automation: everything the web UI does, over a small JSON API.
- **Safe by default**: starts in dry-run mode. Every cover is backed up before it's changed, `--reset-covers` puts them all back, and `--undo-moves` reverses the last folder moves.

Each run goes in this order: **intake → metadata → folders → files → collections → covers → missing**. Each step only runs if its section is in the config.

## Automatic downloads (intake)

Point intake at a category in your download client and new audiobooks arrive in your library on their own. Works with
**qBittorrent, Transmission, Deluge, rTorrent/ruTorrent, SABnzbd and NZBGet**, and with any other downloader through a
watch folder.

1. **Wait until it's really done.** A download is only taken when the client says it's finished **and** the files are
   complete on disk: full size, no temporary sync files, and nothing changed for 5 minutes. This makes it safe with a
   remote seedbox and a sync tool such as Syncthing.
2. **Find the author.** MyAnonamouse (optional), Audible and the book's own tags or `.opf` are compared, so a wrong
   search result can't win.
3. **File it the way your library already looks.** Existing author folders are reused even when spelled slightly
   differently (`J.N. Chaney` = `J. N. Chaney`); new ones follow your library's habits for initials and co-authors; a
   book goes inside its series folder when there is one.
4. **Copy, hardlink or move** it in under a temporary name, check the size, then give it its real name, so ABS never
   sees half a book. Then ABS scans.
5. **Finish the download.** It gets your tags (also per tracker) and moves to another category, for example `seeding`,
   as far as the client supports that.

It checks every 10 minutes, whatever the main schedule. Nothing is ever overwritten: a book that's already in the
library, or a download without audio, waits under **Needs review** on the Dashboard (keep the library copy, check
again, or ignore). Every import and review can be sent to Discord, ntfy, Pushover or Apprise, and the **History** tab shows what each source
said about the author.

```yaml
    intake:
      client: { type: qbittorrent, url: "${CLIENT_URL}", api_key: "${CLIENT_API_KEY}" }
      # or type: transmission / deluge / rtorrent / sabnzbd / nzbget / folder (see the guide)
      category: audiobooks
      path_map: { /data/torrents: /downloads }     # the client's path -> the path inside the container
      mode: copy                                   # or hardlink / move
      after_import: { category: seeding }
```

Setup, every option and how to try it safely: [guide, section 7](docs/GUIDE.md#7-intake-importing-downloads).

## Quick start

New to it? **[The setup guide](docs/SETUP.md) walks through everything in order**, with a check after each step, including intake with a seedbox. The short version:

1. In Audiobookshelf, create an API key: **Settings → API Keys**.
2. On the Docker host:
   ```bash
   mkdir shelfkeeper && cd shelfkeeper
   curl -fsSLO https://raw.githubusercontent.com/fa11en82/shelfkeeper/main/docker-compose.yml
   printf 'ABS_TOKEN=your-abs-api-key\nWEBUI_PASSWORD=choose-a-password\n' > .env
   ```
3. In `docker-compose.yml`, set `ABS_URL`, `TZ` and `user:`.
4. Start it: `docker compose up -d`.
5. Open `http://<docker-host>:8585`, log in as `admin`, set your library name on the **Config** tab, and click **Run** with **Dry run** ticked.
6. When the log looks right, set `dry_run: false`.

**The [guide](docs/GUIDE.md) explains each feature in detail**, including:
- intake with a seedbox and a sync tool;
- MyAnonamouse and Audible author matching;
- reviews in the web UI;
- undo, recovery and troubleshooting.

## Image

Published for amd64 and arm64:
- Docker Hub: [`fa11en82/shelfkeeper`](https://hub.docker.com/r/fa11en82/shelfkeeper)
- GitHub Container Registry: `ghcr.io/fa11en82/shelfkeeper`

Tags: `latest`, the version (`1.1.2`) and `major.minor` (`1.1`). Update with `docker compose pull && docker compose up -d`.

To build it yourself instead, clone the repo, swap `image:` for `build: .` in `docker-compose.yml`, and run `docker compose up -d --build`.

## Commands

```bash
docker compose run --rm shelfkeeper --run                     # run once now
docker compose run --rm shelfkeeper --run --dry-run           # preview only
docker compose run --rm shelfkeeper --run --only intake       # or metadata / folders / files / collections / covers / missing (repeatable)
docker compose run --rm shelfkeeper --run --library "Audiobooks"
docker compose run --rm shelfkeeper --reset-covers            # restore every original cover
docker compose run --rm shelfkeeper --undo-moves              # move back the last run's folder moves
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

## License

MIT. See [LICENSE](LICENSE).
