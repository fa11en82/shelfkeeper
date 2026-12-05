<p align="center"><img src="shelfkeeper/web/logo.svg" alt="shelfkeeper logo: books on a shelf by a window, one wearing headphones" width="320"></p>

# shelfkeeper

Kometa-style automation for **Audiobookshelf**, run as a Docker container on a schedule:

- **Collections**: rule-based (`Recently Added`, `Quick Listens`, genre + year, and so on) and automatic (one collection per series, author, narrator, decade, genre, and so on). Collections are kept in sync, sorted, and deleted when you remove them from the config.
- **Artwork**: custom covers from an asset folder, plus Kometa-style overlays (series number, NEW, runtime, ABRIDGED banners, or your own PNG badges) drawn on the covers.
- **Metadata**: matches books that are missing data using ABS's own providers (Audible, Google and others, tried in order), then applies cleanup rules: genre splitting, mapping and dropping, author and narrator spelling fixes, initials normalization, series renames, language codes, and title junk such as `(Unabridged)`.
- **Intake**: watches a qBittorrent category and copies each finished download into the library. The author is confirmed with MyAnonamouse, Audible and the book's own tags, and the book goes into the right author folder, or a new one named the way the library already names its folders. Afterwards the torrent is tagged and moved to another category. Books that are already in the library wait for your review instead.
- **Folder correction**: renames book folders into one layout (default `Author/Series/01 - Title`). Every move is logged and can be undone.
- **Web UI** on port 8585: status, run buttons (all or chosen steps, dry run or live), a live log, a config editor that checks the config before saving, downloads waiting for your review, and a history of imports, folder moves, unmatched books and managed collections.
- **Safe by default**: starts in dry-run mode. Every cover is backed up before it's changed, `--reset-covers` puts them all back, and `--undo-moves` reverses the last folder moves.

Each run goes in this order: **intake → metadata → folders → collections → covers**. Each step only runs if its section is in the config.

## Quick start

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

**The [guide](docs/GUIDE.md) has step-by-step instructions** for each feature, including:
- intake with a seedbox and a sync tool;
- MyAnonamouse and Audible author matching;
- reviews in the web UI;
- undo, recovery and troubleshooting.

## Image

Published for amd64 and arm64:
- Docker Hub: [`fa11en82/shelfkeeper`](https://hub.docker.com/r/fa11en82/shelfkeeper)
- GitHub Container Registry: `ghcr.io/fa11en82/shelfkeeper`

Tags: `latest`, the version (`1.1.0`) and `major.minor` (`1.1`). Update with `docker compose pull && docker compose up -d`.

To build it yourself instead, clone the repo, swap `image:` for `build: .` in `docker-compose.yml`, and run `docker compose up -d --build`.

## Commands

```bash
docker compose run --rm shelfkeeper --run                     # run once now
docker compose run --rm shelfkeeper --run --dry-run           # preview only
docker compose run --rm shelfkeeper --run --only intake       # or metadata / folders / collections / covers (repeatable)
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
docs/GUIDE.md         step-by-step instructions
```

## License

MIT. See [LICENSE](LICENSE).
