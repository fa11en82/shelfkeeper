# shelfkeeper setup

One path from nothing to a running shelfkeeper, in order, with a check after each step so you know it worked before
you move on. Nothing in Audiobookshelf or on disk changes until step 7, so you can't break anything by trying.

**Good to know before you start**
- You need [Audiobookshelf](https://www.audiobookshelf.org) working, with at least one library.
- You type commands in a terminal on the machine that runs Docker. Never done that? Read [these basics](https://github.com/fa11en82/helpful-scripts/blob/main/BASICS.md) first.
- Every grey box has a **copy button** in its top right corner. The line above a box says whether it's a command to run or text to
  paste into a file.
- `<abs-host>` and other words between `< >` are places for your own values. Leave out the `<` and `>`.

**Words used here**

| Word | Meaning |
|---|---|
| **ABS** | Audiobookshelf |
| **Host** | The computer or server that Docker runs on |
| **Container** | An app that runs in its own box in Docker. It only sees the folders you give it |
| **`docker-compose.yml`** | The text file that lists your containers and their settings. Spaces at the start of a line matter |
| **Volume** | A folder you give to a container, written `folder on the host:folder in the container` |
| **`.env`** | A text file for passwords and keys, next to `docker-compose.yml` |
| **API key** | A long password that lets one program use another. Keep it secret |
| **Web UI** | The pages of an app that you open in your browser |
| **Dry run** | It shows what it would do and changes nothing |
| **Intake** | shelfkeeper picks up finished downloads and files them in your library |
| **Download client** | The program that downloads, such as qBittorrent or SABnzbd |
| **Seedbox** | A rented server that does the downloading for you |
| **Hardlink** | The same file in two folders without using the space twice. Both folders must be on the same disk |

The [guide](GUIDE.md) explains every feature and option in detail; this page links to it where you need more.

**Steps**

1. [Write down what you'll need](#1-write-down-what-youll-need)
2. [Install shelfkeeper](#2-install-shelfkeeper)
3. [First dry run](#3-first-dry-run)
4. [Give shelfkeeper the library folder](#4-give-shelfkeeper-the-library-folder) (folder correction and intake)
5. [Set up the download client and the download folder](#5-set-up-the-download-client-and-the-download-folder) (intake)
6. [Turn on intake](#6-turn-on-intake) (intake)
7. [Go live](#7-go-live)
8. [Keep it running](#8-keep-it-running)
9. [What next](#what-next)

Only want collections, covers and metadata? Do steps 1–3, then 7 and 8.

---

## 1. Write down what you'll need

Fill this in first. Every later step uses it.

| What | Where to find it | Example |
|---|---|---|
| ABS address | The URL you open Audiobookshelf with | `http://<abs-host>:13378` |
| ABS API key | ABS: **Settings → API Keys → Add** (older ABS: **Settings → Users → (you) → API Token**). The user needs update, upload and delete rights | `eyJhbGciOi...` |
| Library name | ABS: **Settings → Libraries**, exactly as written, capitals included | `Audiobooks` |
| Library folder, as ABS sees it | ABS: **Settings → Libraries → (library) → Folders** | `/audiobooks` |
| Library folder, on the host | The left side of that volume in ABS's `docker-compose.yml` | `/srv/media/audiobooks` |
| User and group ID | The two numbers from the `id` command below: `uid` and `gid` | `1000:1000` |
| Time zone | [List of tz names](https://en.wikipedia.org/wiki/List_of_tz_database_time_zones) | `Europe/London` |

For the user and group ID, run this on the host as the user that owns the library:
```bash
id
```
It prints something like `uid=1000(sam) gid=1000(sam)`. You need the numbers, written as `1000:1000`.

For intake, also:

| What | Where to find it | Example |
|---|---|---|
| Download client and its address | The URL you open its web UI with (qBittorrent, Transmission, Deluge, ruTorrent, SABnzbd, NZBGet) | `http://<client-host>:8080` |
| Its API key or login | Step 5.1 | |
| The category (or label) to watch | Step 5.1 | `audiobooks` |
| That category's save path, as the client sees it | qBittorrent: right-click the category → **Edit category**; other clients: their category/label settings | `/data/torrents/audiobooks` |
| Where those files appear on the shelfkeeper host | The same folder (same machine) or the sync tool's folder (seedbox) | `/srv/synced/audiobooks` |

## 2. Install shelfkeeper

You need Docker with the Compose plugin. This prints a version number if you have it:
```bash
docker compose version
```
If it says `command not found`, [install Docker](https://docs.docker.com/engine/install/) first.

1. Make a folder, download the compose file, and create the config folder yourself so it belongs to you, not root:
   ```bash
   mkdir shelfkeeper && cd shelfkeeper
   curl -fsSLO https://raw.githubusercontent.com/fa11en82/shelfkeeper/main/docker-compose.yml
   mkdir config
   ```
2. Create `.env` next to `docker-compose.yml`, with your ABS API key in place of `paste-the-api-key`:
   ```bash
   printf 'ABS_TOKEN=%s\n' 'paste-the-api-key' > .env
   ```
   Make it readable only by you:
   ```bash
   chmod 600 .env
   ```
3. Open `docker-compose.yml` in an editor (save with **Ctrl+S**, close with **Ctrl+X**):
   ```bash
   nano docker-compose.yml
   ```
   and change:
   - `user:` → your user and group ID, for example `"1000:1000"`;
   - `TZ=` → your time zone;
   - `ABS_URL=` → the ABS address. If shelfkeeper joins ABS's Docker network, `http://audiobookshelf:80` works too.
4. Start it:
   ```bash
   docker compose up -d
   ```

**Check:** look at its messages:
```bash
docker compose logs shelfkeeper
```
They show `no config found - wrote the example to /config/config.yml` (nothing runs
until you've set it up in step 3), and
`http://<docker-host>:8585` asks you to create the login account (the first time only; then it shows the login page).

## 3. First dry run

1. Open **Settings → Config file**.
2. Under `libraries:`, replace `Audiobooks` with your library name from step 1.
3. Remove what you don't want from the examples: collections, overlays, cleanup rules. Leave `dry_run: true`.
4. Click **Validate**, then **Save**.
5. Open **Runs & jobs**, keep **Dry run** (top bar) ticked and click **Run**.

**Check:** the log ends without errors and lists `[dry-run] ...` lines for what it would do. If it says
`library 'X' not found`, the name doesn't match ABS exactly. Other messages: [troubleshooting](GUIDE.md#13-troubleshooting).

Change the config and run again until the log shows what you want. Details per feature:
[metadata](GUIDE.md#6-metadata), [collections](GUIDE.md#10-collections), [covers, artwork and overlays](GUIDE.md#11-covers-artwork-and-overlays).

## 4. Give shelfkeeper the library folder

*Needed for folder correction and intake. Skip it otherwise.*

shelfkeeper must see the library at **the same path inside its container as ABS uses**, because ABS reports book
locations with its own paths.

1. In `docker-compose.yml`, under `volumes:`, add the host folder and ABS's path from step 1:
   ```yaml
       volumes:
         - ./config:/config
         - /srv/media/audiobooks:/audiobooks
   ```
   Using intake? Its default, `mode: hardlink`, only works inside a single mount (otherwise it copies). Mount one parent folder
   that holds both the library and the downloads (for example `- /srv/media:/srv/media`) and use those paths
   everywhere, including in ABS.
2. Apply it:
   ```bash
   docker compose up -d
   ```
3. Check that the `user:` you set can write there (use your own folder):
   ```bash
   ls -ln /srv/media/audiobooks
   ```
   The third and fourth columns should be your user and group ID (or the folders are group-writable for that group).

**Check:** this lists your author folders:
```bash
docker compose exec shelfkeeper ls /audiobooks
```

Folder correction itself (the layout template and undo): [guide, section 8](GUIDE.md#8-folder-correction).

## 5. Set up the download client and the download folder

*Intake only.* The steps below use qBittorrent. For the other clients see [Other download clients](#other-download-clients)
right after them; the rest of the setup is the same.

### 5.1 qBittorrent

1. **Category:** in qBittorrent, add a category (for example `audiobooks`) with its own save path, and add a second
   one (for example `seeding`) for after the import. Set the category on your audiobook torrents, or have your
   download tool (autobrr, an RSS rule) set it. Step by step for every client, and what to do with downloads you
   already have: [guide 7.2](GUIDE.md#72-the-download-client), under **Setting up the categories**.
2. **Automatic Torrent Management (optional but useful):** in **Tools → Options → Downloads**, set **Default Torrent
   Management Mode** to **Automatic**. Then a torrent's files move to the `seeding` folder when intake changes its
   category, which takes them out of the folder being watched or synced.
3. **API key** (qBittorrent 5.2 or newer): **Tools → Options → WebUI**, create an API key, and add it to `.env`:
   ```bash
   echo 'CLIENT_API_KEY=paste-the-key' >> .env
   ```
   Older qBittorrent: put `CLIENT_USER=...` and `CLIENT_PASSWORD=...` in `.env` instead, and use `username:` /
   `password:` in step 6.
4. In `docker-compose.yml`, uncomment (remove the `#` in front of) `CLIENT_URL=` (set it to the qBittorrent address) and `CLIENT_API_KEY=`.

**Check:** run this on the shelfkeeper host, with your own address and key:
```bash
curl -s http://192.0.2.10:8080/api/v2/app/version -H "Authorization: Bearer paste-the-key"
```
It prints a version number. `Forbidden` means a wrong key, or the WebUI only accepts its own subnet.

#### Other download clients

Do the same three things in your client: a category (or label) for audiobooks, ideally a second one for after the
import, and a way for shelfkeeper to log in. Step-by-step instructions per client are in
[guide 7.2](GUIDE.md#72-the-download-client), under **Setting up the categories**. Then use `client:` in step 6 instead of `qbittorrent:`, with the `type`
and keys from the [guide, 7.2](GUIDE.md#72-the-download-client):

| Client | Category | Login |
|---|---|---|
| Transmission | a label (Transmission 3+), or a download folder of its own | the RPC username and password, if set |
| Deluge | a label (**Preferences → Plugins → Label**) | the web UI password |
| rTorrent / ruTorrent | a ruTorrent label | the XML-RPC address (`/RPC2`), and its username and password if set |
| SABnzbd | a category (**Config → Categories**) | the API key (**Config → General**); add shelfkeeper's hostname to **Config → Special → host_whitelist** |
| NZBGet | a category (**Settings → Categories**) | **Settings → Security → ControlUsername / ControlPassword** |
| Anything else | a folder the downloader saves finished books to | none: use `type: folder` with that folder |

### 5.2 Getting the files to shelfkeeper

Pick the one that matches your setup.

**Client on the same machine.** Mount the category's save path into shelfkeeper:
```yaml
      - /srv/media/downloads/audiobooks:/downloads/audiobooks
```

**Client on a remote seedbox.** Use a sync tool to bring the category folder home, then mount that.
With Syncthing:
1. On the seedbox, share the category's save path (for example `/data/torrents/audiobooks`) as a folder.
2. On the home server, accept it into a local folder (for example `/srv/synced/audiobooks`). **Receive Only** is the
   safest folder type here: nothing you do at home is sent back to the seedbox.
3. Mount the local folder into shelfkeeper:
   ```yaml
         - /srv/synced/audiobooks:/downloads/audiobooks
   ```
Intake waits until the sync is complete: the full size has arrived, no Syncthing temporary files are left, and
nothing changed for `settle_minutes`. Other sync tools (Resilio, rsync, rclone) work the same way.

Apply it:
```bash
docker compose up -d
```

**Check:** this lists the downloads in that category:
```bash
docker compose exec shelfkeeper ls /downloads/audiobooks
```

## 6. Turn on intake

1. Under **Settings → Config file**, uncomment the `intake:` section under your library and fill it in. The minimum:
   ```yaml
       intake:
         client:
           type: qbittorrent                    # or transmission / deluge / rtorrent / sabnzbd / nzbget / folder
           url: ${CLIENT_URL}
           api_key: ${CLIENT_API_KEY}             # or username + password, depending on the client
         category: audiobooks
         path_map:                              # the client's path : the same folder in this container
           /data/torrents/audiobooks: /downloads/audiobooks
         mode: hardlink                         # the default; needs one shared mount (step 1), else it copies
         after_import:
           category: seeding
   ```
   `path_map` is what links the two worlds: the left side is the save path **as the client reports it** (step 1),
   the right side is where you mounted it in step 5.2. When the client runs in the same container setup and the
   paths already match, map the folder to itself. (`type: folder` needs no `path_map`.)
2. Optional extras, each explained in the guide:
   - **Messages** for every import and review, on Discord, ntfy, Pushover or through Apprise: see
     [notifications](GUIDE.md#14-notifications);
   - **Tags** on imported downloads, also per tracker ([7.6](GUIDE.md#76-after-the-import-and-reviews)).
3. **Validate**, **Save**, then `docker compose up -d` if you changed `.env` or `docker-compose.yml`.
4. On **Runs & jobs**, tick only **intake**, keep **Dry run** ticked, and click **Run**.

**Check:** for each finished download in the category, the log shows where the author came from and where the book
would go:
```
[Audiobooks] intake: 'Some Book' authors: Audible Jane Doe; files Jane Doe
[dry-run] [Audiobooks] intake: Some Book  ->  Jane Doe/Some Book  (author from Audible)
[dry-run] [Audiobooks] intake: qBittorrent: 'Some Book', category -> seeding
```
- `waiting for '...': not in the download folder yet` → the sync hasn't started, or the left side of `path_map` doesn't
  match the client's path. The log shows the path it looked for.
- A book that is already in your library appears under **Needs review** instead. That's intended: intake never
  overwrites.

## 7. Go live

1. Untick **Dry run** in the top bar (or under **Settings → General**). It's saved in config.yml at once and applies to
   everything: scheduled runs, the download check and the web UI.
2. To watch the first real run, click **Run** on **Runs & jobs**. Otherwise wait for the schedule
   (`settings.schedule`, default 03:00). Intake also checks on its own every `interval_minutes` (default 10).

**Check:**
- Metadata and collections: open a few books and collections in ABS.
- Intake: the book appears in ABS in the right author folder, the torrent is in the `seeding` category in qBittorrent,
  and the **History** tab lists the import.
- Something wrong? **Undo last folder moves** (Folders page) and **Restore original covers** (Covers page) are there; the rest is in
  [undo and recovery](GUIDE.md#12-undo-and-recovery).

## 8. Keep it running

- **Update**, in the folder with `docker-compose.yml`. Your `config/` folder is kept:
  ```bash
  docker compose pull && docker compose up -d
  ```
- **Back up** the `shelfkeeper` folder: `config/config.yml`, `config/state/` (what it manages, folder-move history,
  original covers) and `.env`. Keep `.env` private: it holds your API keys.
- **Logs:** the **Log** panel, the file `config/logs/shelfkeeper.log`, or this (Ctrl+C to stop looking):
  ```bash
  docker compose logs -f shelfkeeper
  ```
- **Remote access:** shelfkeeper is best run locally. If you give it web access, it is strongly recommended that you make sure it's protected: a VPN, or a reverse proxy with HTTPS and its own login in front, and shelfkeeper's login kept on. Never open port 8585 to the internet. See [Login and remote access](GUIDE.md#41-login-and-remote-access).
- **Waiting for review** on the Downloads (intake) page is where intake waits for you. With
  [notifications](GUIDE.md#14-notifications) set, you get a message when something lands there, and when a run
  logs an error.

## What next

Everything else is optional; add a section to the config when you want it. Each guide section has an example to copy:

- [Audio files](GUIDE.md#9-audio-files-merge-and-embed-metadata): merge multi-file books into one m4b, write metadata into the files' tags
- [Bulk import](GUIDE.md#79-bulk-import): bring in a folder of audiobooks that's already on disk
- [Missing books](GUIDE.md#15-missing-books-in-your-series): the books of your series you don't have yet
- [The wanted list and watching series and authors](GUIDE.md#17-the-wanted-list-and-watching-series-and-authors)
- [Notifications](GUIDE.md#14-notifications) and an [API for scripts](GUIDE.md#16-api-for-scripts)
