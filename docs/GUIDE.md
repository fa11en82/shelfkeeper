# shelfkeeper guide

How each feature works and every option. **Setting up for the first time? Follow the [setup guide](SETUP.md) first**: it goes through everything in order. The [README](../README.md) has the short version.

**How to read this guide.** You don't have to read it from start to finish: look up the part you want to use. Each section starts with **In short**, in plain words; the details below it are for when you need them. A number such as *1.24.0* in brackets is the version that added something. Boxes with settings (`metadata:`, `intake:` and so on) go in the config file, which you edit in your browser under **Settings → Config file**; keep the spaces at the start of each line as in the example. Every grey box has a **copy button** in its top right corner.

**Contents**

1. [Before you start](#1-before-you-start)
2. [Install](#2-install)
3. [First run (dry run)](#3-first-run-dry-run)
4. [The web UI](#4-the-web-ui) ([4.1 Login and remote access](#41-login-and-remote-access))
5. [Going live](#5-going-live)
6. [Metadata](#6-metadata)
7. [Intake: importing downloads](#7-intake-importing-downloads)
8. [Folder correction](#8-folder-correction)
9. [Audio files: merge and embed metadata](#9-audio-files-merge-and-embed-metadata)
10. [Collections](#10-collections)
11. [Covers, artwork and overlays](#11-covers-artwork-and-overlays)
12. [Undo and recovery](#12-undo-and-recovery)
13. [Troubleshooting](#13-troubleshooting)
14. [Notifications](#14-notifications)
15. [Suggestions and missing books in your series](#15-suggestions-and-missing-books-in-your-series)
16. [API for scripts](#16-api-for-scripts)
17. [The wanted list and watching series and authors](#17-the-wanted-list-and-watching-series-and-authors)
18. [Ebooks (Calibre-Web Automated)](#18-ebooks-calibre-web-automated)

---

## 1. Before you start

#### Required

These are all shelfkeeper needs to run. Everything else is optional.

| What | Why | Notes |
|---|---|---|
| **Audiobookshelf** (ABS) with at least one book library | shelfkeeper works through ABS's API: it reads books, updates metadata, uploads covers, starts scans | Any current 2.x release. shelfkeeper must reach ABS's URL (`ABS_URL`) over the network |
| **An ABS API key** (`ABS_TOKEN`) | Logs shelfkeeper in to ABS | **Settings → API Keys** (older versions: **Settings → Users → (user) → API Token**). The user needs update, upload and delete permissions. Use an **admin**'s key if you use the audio-file tools (section 9) or remove copies in conflict review (section 8): ABS only lets admins do those |
| **Docker** with the Compose plugin | Runs the image (`fa11en82/shelfkeeper`, amd64 and arm64) | The same machine as ABS is easiest, but any machine that can reach ABS works |
| **A config folder** mounted at `/config` | `config.yml`, state, logs, overlays | Writable by the container's `user:` |
| **The library folder** mounted at the **same path ABS uses** | Folder correction, intake, bulk import and conflict review read and write the book folders | Writable by the container's `user:`. If the paths have to differ, set `folders.path_map` |

Included in the image, nothing to install: ffmpeg and ffprobe (one-m4b conversion, comparing copies), Python and its libraries, the web UI.

#### Optional

None of these are needed for shelfkeeper to run. Each adds a feature; leave it out and that feature is simply off.

| Service | What it adds | Needs |
|---|---|---|
| **A download client**: qBittorrent, Transmission, Deluge, rTorrent/ruTorrent, SABnzbd or NZBGet | Intake: finished downloads go into the library on their own (section 7). With qBittorrent it can also move the download to another category and add tags afterwards (`after_import`) | The client's URL and login (qBittorrent 5.2+: an API key), a category or label for audiobooks, and the download folder mounted into shelfkeeper (read-only is fine). Without a client, a plain **watch folder** works too (`type: folder`) |
| **A sync tool** (Syncthing, rsync, Resilio…) | Intake from a seedbox: the client runs remotely, the files are synced home | The synced folder mounted into shelfkeeper; `path_map` from the client's path to it |
| **Audible's public catalog** | Confirms authors and series at intake; chapter lists for conversion (through ABS) | Internet access. No account. `audible_region`, `convert.regions` |
| **ABS's metadata providers** (Audible, Google Books, Open Library, iTunes…) | Matching books (section 6) | Set in the config (`metadata.match.providers`); no accounts |
| **Hardcover** | Fills in what Audible doesn't have: descriptions, genres, series (section 6.1) | A free API token (`HARDCOVER_TOKEN`, scope read:catalog) |
| **Open Library** | The same, as a second source | Internet access; no account |
| **Notifications**: Discord, email (SMTP), Gotify, LunaSea, ntfy, Pushbullet, Pushover, Slack, Telegram, any webhook, or Apprise | Messages about imports, reviews, errors, runs and new books in your series (section 14) | The agent's webhook, token or SMTP server; set up in **Settings → Notifications** |
| **A reverse proxy** (SWAG, Traefik, Caddy, nginx…) | HTTPS and a name for the web UI | Point it at port 8585 and keep shelfkeeper's login on; best with a login of its own in front (4.1) |

Not used and not needed: Prowlarr and indexers (removed in 1.7.0, see 17.3), and MyAnonamouse (removed in 1.6.0).

Nothing is changed until you switch off dry-run mode (step 5).

#### Words used in this guide

| Word | Meaning |
|---|---|
| **ABS** | Audiobookshelf, the server your audiobooks are in |
| **Config** (`config.yml`) | The text file with your settings. Lines that start with `#` are notes or examples that are switched off |
| **Dry run** | It shows what it would do and changes nothing. **Live** is the opposite |
| **Step** | One part of a run: intake, metadata, folders, files, collections, covers, missing or search |
| **Metadata** | The details of a book: title, author, narrator, series, year, description |
| **Match** | Look a book up in a catalog and take over its details |
| **ASIN**, **ISBN** | The number that identifies a book at Audible/Amazon (ASIN), or a printed book or ebook (ISBN) |
| **m4b** | An audiobook file: the whole book in one file, with chapters |
| **Container**, **host** | shelfkeeper runs in its own box in Docker (the container) on your computer or server (the host) |
| **Mount**, **volume** | A folder of the host that the container may use. You list it in `docker-compose.yml` as `folder on the host:folder in the container` |
| **Path** | Where a folder or file is, such as `/srv/media/audiobooks` |
| **Hardlink** | A second name for the same file. It takes no extra space, and both names must be on the same disk |
| **Category**, **label** | How a download client sorts its downloads |
| **Seeding** | A torrent that is finished and keeps sharing with others |
| **API**, **API key**, **token** | How programs talk to each other, and the long password they use |
| **State** (`config/state/`) | Where shelfkeeper remembers what it did. You normally don't touch it |

Never typed commands on a server? Start with [these basics](https://github.com/fa11en82/helpful-scripts/blob/main/BASICS.md).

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
   To update later (your `config/` folder is kept):
   ```bash
   docker compose pull && docker compose up -d
   ```
5. Open `http://<docker-host>:8585`. The first time, it asks you to create the login account (username and password); after that it shows the login page (4.1).

> **shelfkeeper is best run locally**, on your home network. If you give it web access, it is strongly recommended that you make sure it's protected: see [4.1 Login and remote access](#41-login-and-remote-access).

On first start, shelfkeeper writes an example `config/config.yml` with `dry_run: true`.

## 3. First run (dry run)

> **In short:** tell shelfkeeper the name of your library, click **Run**, and read what it would do. It can't change anything yet.

1. Go to **Settings → Config file** (the Config tab before 1.21.0).
2. Under `libraries:`, change `Audiobooks` to the exact name of your library in ABS. Add more libraries the same way if you have them.
3. Delete or comment out the examples you don't want: collections, overlays, cleanup rules.
4. Click **Validate**. It checks the config without saving and names the setting that has a problem.
5. Click **Save**. The previous version is kept as `config.yml.bak`.
6. Open **Runs & jobs**, leave **Dry run** (top bar) ticked, and click **Run**.
7. Read the **Log**. Every change it would make is listed as `[dry-run] ...`. Nothing in ABS or on disk has changed.

Repeat until the log shows what you want.

## 4. The web UI

> **In short:** you control shelfkeeper from your browser, at port 8585. **Overview** shows whether all is well: green is good, red needs a look, grey isn't set up.

**Login** (1.28.0): a login page (or the browser's pop-up) set up in **Settings → General → Security**, with *Remember me* and a log-out button in the top bar (4.1).

A menu on the left opens a page per function (1.13.0). Each page has its own address (`/#metadata`), so it can be bookmarked. The **Dry run** switch in the top bar is `settings.dry_run` itself (1.24.1): it applies to everything, the scheduled runs, the download check and every action you start in the web UI (Run, Update, Move, Apply, Undo…). Switching it saves the setting in config.yml straight away (turning it off asks first); **Settings → General** shows the same switch. Bulk import has its own **Dry run** tick that starts as the setting says, to preview or import one batch either way.

**What waits for you comes first** (1.39.0). When something needs your answer, its list moves to the top of its page, with a coloured edge and the number waiting. The menu shows the same number next to the page's name. Once you've answered everything, the list goes back to its usual place or disappears. This is so for downloads and the artwork question (Downloads), match suggestions (Metadata), the review folder (Folders), matched artwork (Covers) and ebook downloads (Ebooks). Suggestions for new books or collections are only ideas, so they don't count as waiting.

**Overview**: the status of everything at a glance.
- **Waiting for you** (1.39.0): shown only while something needs your answer. Click a line to open that page.
- **Audiobookshelf** (reachable or not, checked once a minute), **Config** (valid, dry run or live) and **Now** (what's running, or the next scheduled run).
- A card per function: **green** when it works and has had no error in the last 24 hours, **red** when it has (with the latest error), **grey** when it isn't set up. Counts show what's waiting for you: downloads to review, match suggestions, books in the review folder, wanted books… Click a card to open its page.
- Counters for collections, covers, matches, folder moves and imported downloads.

Every function page starts with the same status line, the function's errors from the last 24 hours with **Clear errors** (it turns green again until the next error; errors stay in the log and in `config/state/errors.json` for 7 days), and **Run … now** for steps that run on their own.

**Downloads (intake)**: **Pending downloads** (1.16.0), what your download client has in the intake category that isn't in the library yet, updated every 15 seconds while the page is open:
- **downloading** with its progress, speed and time left; **stalled** (no peers sending) or **error** (the client reports one, such as missing files) when it's stuck;
- **waiting** once it's finished but can't go in yet: not in the download folder here yet (your sync hasn't brought it), still syncing, or files changed in the last few minutes (`settle_minutes`);
- **ready**: goes in on the next download check (every `interval_minutes`; **Run intake now** checks at once).

It reads the client named in `intake.client` (qBittorrent, Transmission, Deluge, rTorrent, SABnzbd, NZBGet; SABnzbd and NZBGet show their queue too). With a watch folder there's no progress to show, only waiting and ready. Downloads already imported, sent to review or ignored aren't listed.

Above it, only while something needs your answer: **Add your artwork?** (finished downloads waiting for a cover) and **Waiting for review** (downloads intake left for you), both described in 7.6. Below it: **Downloads**, every download it looked at, what it decided and where the book went.

**Calendar** (1.18.0): the wanted list on a release calendar, with **Week**, **Month** (the default) and **Year** views, colour-coded like Sonarr's and Radarr's: not out yet, out but not in the library, in the library, skipped. See 17.4.

**Metadata**: **Match suggestions** (see 6), **Fix metadata** (matching and cleanup for the books you list, one folder per line, relative to the library folder like `Frank Herbert/Dune` or as a full path; **Missing details** lists the books missing an ASIN, or whatever `when_missing` lists, and those matched to an edition of the wrong length; **Author fixes** the books your `authors` rules would change, see 6.3; **Preview** writes what would change to the log, **Update** does it) and **No match found**.

**Folders**: **Review folder**, the books waiting in `_unorganized` with **Fix folder…**, **Compare…** and **Dismiss** (see 8); **Fix folders** (the folders you list, one per line; **No author folder** fills in the book folders that sit straight in the library folder; **Preview** / **Move**); **Folder moves**, every move from → to; **Undo last folder moves**.

**Files**, **Collections** (your collections: imported from ABS, hand-picked or rule-based, see 10.2; suggested universe collections; every collection in ABS), **Covers & artwork** (artwork sources, matched artwork, audiobooks without your own artwork, match by hand and **Restore original covers**; see 11.1), **Ebooks** (section 18) and **Suggestions** (1.19.0, replaces Missing books: the next books of your series, books listeners pair with yours, and more from your authors, each with **Want** and **Dismiss**; see 15).

**Wanted**: **Find a book** (search Audible by title, author or series and choose what to add, or **Want series** on a book to add its whole series; **Library** picks which of your libraries the book is for) and the books you want, from that search, missing books, watched series and authors, or added by hand, with **Skip** and **Remove** (see 17). **Bulk import**: import from a folder (see 7.9). Notifications are under **Settings** (1.14.2); the dot next to **Settings** in the menu shows their status.

**Statistics** (1.29.0, under System): what's in your libraries and how they're used, read from Audiobookshelf and Calibre's database (nothing is changed).
- **Each audiobook library**: books, authors, narrators, series, genres, total listening length, size on disk, average book length and audio files; how many books are one audio file (the rest can be merged, see 9.1), matched to Audible (ASIN) and have a cover; books added per month (two years); top authors, narrators, series and genres; publication decades, languages, and the longest and largest books.
- **Listening** (needs an admin API key): hours listened in total and in the last 30 days, listening per day, the most listened books, and a row per user (all time, last 30 days, books finished, last seen).
- **Podcast libraries**: shows, episodes, length and size.
- **Ebooks** (with `ebooks:` set up): books, authors, series, publishers, files and size; formats and the space each takes; covers, ISBNs and ratings; books added per month; top authors, series and tags; publication decades and languages.
- **Disk space** of the disks the libraries are on (two folders on one disk show as one row), and what shelfkeeper has done: books merged, imports, the wanted list, followed series and managed collections.

<p align="center"><img src="screenshots/statistics.png" alt="The Statistics page: an audiobook library" width="48%"> <img src="screenshots/statistics-listening.png" alt="The Statistics page: listening and ebooks" width="48%"></p>

The numbers are read in the background (a big library takes a few seconds) and kept for 30 minutes; **Refresh** reads them again. Each bar shows its value when you point at it, and each chart over time has a **Table** under it.

**Runs & jobs**
- **Now**: what's running, the last run and its result, the next scheduled run, the mode, Audiobookshelf and the config.
- **Run now**: choose steps and a library, then **Run**. Steps that run on command only (**metadata** and **folders**, unless you changed them) start unticked; those only touch the books and folders you point them at (the Metadata and Folders pages). Only one run happens at a time.
- **Jobs**: every scheduled job: the main run, steps on their own schedule (`step_schedules` below), steps that run on command only and the download check. Each shows when it runs, its next and last run, **Run now** and **Pause** (on-command jobs have only **Run now**). A paused job skips its schedule until you resume it, also after a restart (kept in `config/state/jobs.json`).

**Log**: streams live. Untick **Follow** to scroll back. Type in the filter box, or pick **Warnings and errors** or **Errors only**, to show only matching lines; **Search all logs** (or Enter) searches the log files too, back to before the last restart, and **Back to live log** returns.

**Settings → Config file** (1.21.0; was the Config tab): edit `config.yml` in the browser. Ctrl+S saves. A saved config applies on the next run, and schedule changes apply straight away.

**Settings** (1.10.0) has six sections along the top:
- **General**: **Dry run**, **Run times**, **Run on start** and the ABS request timeout, as switches and fields. **Save changes** writes them into `settings:` in config.yml; the rest of the file, comments included, is left as it is, and the previous version goes to `config.yml.bak`. Below them, **Appearance** sets the theme: **Light**, **Dark** or **Match system** (the default), saved in your browser; the sun/moon button at the top right switches too.
- **Notifications**: one page per agent (Discord, Email, Gotify, LunaSea, ntfy, Pushbullet, Pushover, Slack, Telegram, Webhook, Apprise). Each has **Enable agent**, its settings, the **Notification types** it gets, **Save changes**, **Test** (sends a test with what's in the form, before saving) and **Remove**. A green dot in the list marks an enabled agent, orange a disabled one. **Test all saved agents** sends one message to every enabled agent in config.yml. See 14.
- **Connections** (1.17.0; was API tokens): the apps that connect to shelfkeeper (Homepage, Home Assistant, Uptime Kuma, a calendar app, your scripts), each with its own key, when it last connected, and **Remove**. Adding one shows a ready-to-paste example for that app. Below it, the **API** card: how to send the key and the main endpoints (see 16). `/#connections` opens it.
- **Backups** (1.21.0): **Back up now**, **Download config.yml** and **Download config.yml.bak** (the config before the last save from the web UI). **Automatic backups**: off, every day, every week (a weekday) or every month (a day, 1 to 28), at a time, keeping the newest N (default 14); a scheduled backup is skipped when `config.yml` hasn't changed since the newest one. **Restore** lists `config.yml.bak` and the backups (`config/backups/`), each with **Download**, **Restore** and **Delete**, and **Restore from a file…** takes a file from your computer. A restore checks the file first, backs up the current config, and is used from the next run. API keys can't reach backups, only the password can. The schedule is in `config/state/backups.json`.
- **Config file** (1.21.0; was the Config tab): the whole `config.yml` (see above).
- **About**: the version, the config file in use, **This version** (the What's new window again), and links to the wiki, changelog, source and image.

**What's new** (1.21.0): the first time you open the web UI after an update, a window shows what changed since the version that browser last saw (each browser keeps its own; a new browser starts at the current version).

Libraries, intake, authors and the other per-library settings stay in **Settings → Config file**.

### 4.1 Login and remote access

<p align="center"><img src="screenshots/login.png" alt="The login page" width="48%"> <img src="screenshots/security.png" alt="Settings, General, Security" width="48%"></p>

> **shelfkeeper is best run locally**, on your home network, where only your own devices can reach it. It can
> rename and move your library's folders, change metadata, delete collections and read your download client and
> Audiobookshelf keys, so treat it like the *arr apps. **If you give it web access** (a reverse proxy, a tunnel or an
> open port), **it is strongly recommended that you make sure it's protected**: keep its login on, put it behind
> HTTPS, and preferably add a second layer in front of it (a VPN, or your proxy's or tunnel's own login).

#### The login (1.28.0)

The web UI asks for a username and password. Set it up in **Settings → General → Security**:

| Setting | Choices |
|---|---|
| **Authentication** | **Forms (login page)**: a login page, then a session cookie. *Remember me* keeps you logged in for 30 days on that browser; the log-out button is in the top bar. **Basic (browser pop-up)**: the browser's own login box (close the browser to log out). **None (external)**: no login, only for when something in front of shelfkeeper already asks for one. |
| **Authentication required** | **Enabled**: every request needs the login. **Disabled for local addresses**: devices on your own network (private, loopback and link-local addresses) get in without logging in. |
| **Username / password** | One account. Saving any change here needs your current password. Changing the password logs out every other browser. |

**The first start** asks you to create the account before anything else. Older setups with
`WEBUI_USER` and `WEBUI_PASSWORD` in the environment keep working: that's the account until you save the Security
settings once, which moves it into shelfkeeper. After that the environment variables are no longer used.

**How the password is kept:** only as a salted hash (scrypt or PBKDF2) in `config/state/auth.json`, readable only by
the container's user. The session cookie is signed with a random key in `config/state/session.key`, is HttpOnly and
SameSite=Lax. Back both files up with the rest of `config/`; deleting `auth.json` brings back the first-start screen
(how to reset a forgotten password: stop the container, delete the file, start it, create the account again).

**Failed logins are slowed down:** after 5 wrong passwords in a row from one address, that address has to wait 30
seconds, then twice as long after each further 5 (at most 15 minutes). Each failure is logged with the address.

**API tokens** (Settings → Connections, see section 16) work instead of the login for scripts and apps,
whatever the Authentication setting. A token can't change the login, connections or backups.

#### "Disabled for local addresses" behind a reverse proxy

Through a reverse proxy every request comes from the proxy's own address, which is local. So shelfkeeper treats a
request as local only when the proxy's address **and every address in `X-Forwarded-For`** are local. Visitors from
the internet still have to log in, as long as your proxy passes the visitor's address on (SWAG, Nginx Proxy Manager,
Traefik, Caddy and Cloudflare Tunnel do by default). If your proxy doesn't, keep **Enabled**.

#### Giving it web access

If you need shelfkeeper away from home, in order of preference:

1. **A VPN** (WireGuard, Tailscale and the like) to your home network: nothing is exposed to the internet, and
   shelfkeeper stays a local app.
2. **A reverse proxy or tunnel with its own login in front**, for example SWAG or Nginx Proxy Manager with basic auth
   or Authelia/Authentik, or Cloudflare Tunnel with Cloudflare Access. Keep shelfkeeper's own login on as well, set to
   **Enabled**, not *Disabled for local addresses*.
3. **A reverse proxy with HTTPS and shelfkeeper's own login (Forms)** only. It works, but it's the least protection:
   a single password between the internet and your library.

Whichever you choose:

- **Never publish port 8585 straight to the internet** (no router port forward to it); without HTTPS the password
  and session cookie cross the network readable.
- **Don't choose Authentication: None** unless something in front of shelfkeeper asks for a login for every request.
- Use a **long, unique password**, not one you use for Audiobookshelf or anything else.
- Give scripts and dashboards an **API token** (read-only where they only read) instead of your password.
- Keep shelfkeeper **up to date**.

## 5. Going live

> **In short:** until now it only showed what it would do. Switch **Dry run** off and it does it, every night at 03:00.

1. In the config, set `dry_run: false` and save.
2. Scheduled runs (`settings.schedule`, default `03:00`) now make real changes. With `run_on_start: true`, a run also happens when the container starts (except the very first start, when the example config has just been written: then nothing runs until you click **Run**).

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
3. To try one live run first, untick **Dry run** in the top bar and click **Run** on **Runs & jobs**.

Each run goes through the steps in this order: **intake → metadata → folders → files → collections → covers → missing → search**. A step runs only if its section is in the config. Intake also runs on its own every few minutes (see 7).

## 6. Metadata

> **In short:** fixes the details of your books (title, author, genres, year and more). It only touches the books you point it at.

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

1. On the **Metadata** page, under **Fix metadata**, list the book folders, one per line: relative to the library folder (`Frank Herbert/Dune`) or a full path. A folder can hold many books (`Frank Herbert` updates every book inside it). **Missing details** lists every book missing a field in `when_missing` (an ASIN by default) and every book matched to an Audible edition whose length is more than 5 minutes from its files.
2. Click **Preview** and read the log: which books would be matched, and through which provider.
3. Click **Update**. Each run does at most `max_per_run` books; click again for the next batch.

From the command line (add `--dry-run` at the end to preview):
```bash
docker compose run --rm shelfkeeper --run --book "Frank Herbert/Dune"
```
Over the API: `POST /api/run` with `{"action": "run", "books": ["..."]}`; `GET /api/metadata/needs-match` lists the books missing details.

New books that intake files or you import aren't matched on their own any more: click **Missing details** now and then to pick them up (they lack an ASIN), or set `scope: library`.

To check **every** book instead, as before 1.5.0, set `metadata.scope: library`. It then runs on command (the **Metadata** job, or `--only metadata`), or in the main run with `settings.step_schedules: { metadata: run }` (see 5).

- **Matching** runs ABS's own quick match, the same as the Match button. It tries each provider in order until one matches.
  - **A book is only matched again when its match is wrong or missing** (since 1.11.0, `length_check`). Shelfkeeper compares the length Audible gives for the book's ASIN with the length of its files:
    - within `tolerance_minutes` (5): the match is right and the book is left alone, even when you point at it;
    - further off: **nothing is changed on its own.** The Audible edition whose length fits is saved as a suggestion and shown on the **Metadata** page under **Match suggestions** (book, current edition and length, suggested edition, narrators and length). **Apply** a suggestion, or select several and **Apply selected**, to match the book to that edition: its details are then replaced by the edition's, as the current ones belong to another edition. **Dismiss** keeps the current match and stops suggesting it (pointing Fix metadata at the book suggests again). Suggestions are found on a dry run too: finding one changes nothing. If no edition fits, the book is left as it is and only the log says so. That's often a sign the files themselves are incomplete or doubled;
    - no ASIN, or one Audible doesn't know in any region: it counts as not matched. The book gets an ASIN only when an Audible edition is as long as its files (within `tolerance_minutes`). If none is, it stays without one (since 1.40.0), because the first book a title search finds is often another edition, such as the abridged one. Other providers in your list, such as `google`, are still asked. This is normal for recordings Audible doesn't sell: you can leave the book as it is, or match it by hand in Audiobookshelf.

    Lengths come from Audible's public catalog, 50 books a request, and are kept for 30 days in `state/runtimes.json`. `length_check: false` turns this off: then a book you point at is matched even if nothing is missing.

    ```yaml
    match:
      length_check:
        tolerance_minutes: 5
        regions: [us, ca, uk, au]     # Audible stores to look an ASIN up in, in order
    ```
  - With `scope: library`, books missing a field in `when_missing` and books whose length is off are matched; a matched book isn't matched again (unless its length is off), and books with no match, or no edition of the right length, are retried after `retry_unmatched_days`.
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

- **isbn**: a print edition's ISBN-13 (the audiobook itself usually has none), **only for books with no ASIN**: an ASIN already identifies the book. `isbn_with_asin: true` looks one up for every book. An English book only gets an English-language ISBN (978-0, 978-1, 979-8), never a translation's.
- **original_year**: when the book first came out. By default it's added as a tag, `First published 1839` (`original_year_tag`), so ABS's year stays the audiobook's; `original_year: year` replaces the year instead. Nothing is added when it's the same year as the audiobook.
- **series**: only for books with no series.
- A result is used only when its title and an author agree with the book: `Aftermath` for `Aftermath: Star Wars`, but not `Star Wars: Die letzte Prophezeiung` for `Star Wars: New Jedi Order: Edge of Victory II: Rebirth`. For an English book, results that only list other languages' ISBNs (translations) are skipped, and a book by the author comes before a retelling that credits them further down. A "series" named after the book itself (`David Copperfield #1`) isn't used.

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
      anthology: { min_authors: 5, folder: Anthologies }
      unclear: review                 # no co-author stands out: review (wait in _unorganized) or first
      keep_current: true              # a book already in one of its authors' folders stays there (default)
      franchises:                     # folders for one franchise, whoever wrote the book (1.15.0)
        Star Wars Saga: [Star Wars]
        Marvel Graphic Audio: [Marvel]
```

What each rule does, in the order they're applied:

1. **`franchises`** (1.15.0): folders that hold one franchise, whoever wrote each book, like their own anthology folder. The name is the folder (as it's called in your library), the list holds words for new books.
   - A book **in** a franchise folder stays exactly where it is: the folder step never moves it out, nor reorganizes it inside the folder (its own layout, flat or not, is kept), and it never waits for review. Its author list in ABS is still tidied (roles dropped, main author first).
   - A **new** book (intake, bulk import) goes to the franchise folder when one of its series names or titles contains one of the words (`Star Wars` matches *Star Wars: Thrawn Ascendancy* and *Star Wars - Lost Stars*, as whole words), or when one of its authors is one of them (`Marvel`). `[]` keeps the folder's books in place without sending new books there.
   - A book you've filed in an author's folder stays there (Timothy Zahn's *Thrawn*): the words only decide where new books go.
2. **`drop_roles`**: providers often list contributors as `Ingrid Wolf - translator` or `Neil Gaiman - foreword`. Names with one of these roles are taken out of the author list (`editor/translator` counts when any part is listed). A book never ends up with no author: if every name has a role, they all stay. Leave `editor` out of the list if your anthologies are filed by their editor.
3. **`teams`**: when a book's authors are exactly a team, it goes in the team's shared folder (`Sharon Lee & Steve Miller`, joined with `team_join`). The author list in ABS keeps both names.
4. **`anthology`**: a book with at least `min_authors` authors (after roles are dropped) goes in the anthology folder (`Anthologies`) instead of a folder named after seven people.
5. **`primary`**: `Terry Maggert: J.N. Chaney` means: when both are listed, J.N. Chaney leads, whatever the order, and the book goes in J.N. Chaney's folder.
6. **`keep_current`** (on by default, 1.9.2): a book that's already in the folder of one of its authors keeps that author as the lead and stays where it is. A book in a folder named for all its authors (`Ewan McGregor, Charley Boorman`, `Sara Quin & Tegan Quin`) stays there too. A book folder sitting straight in the library folder and named after one of its authors counts the same way: *Last Chance to See* (Mark Carwardine, Douglas Adams) in a folder called `Douglas Adams` goes to `Douglas Adams/Last Chance to See` instead of waiting for review. Where you've already filed a book is the best evidence of who it belongs to, so a prolific co-author doesn't pull books out of the folder you chose (an *Auburn Tempest* book co-written with Michael Anderle stays with Auburn Tempest). It only looks at **author** folders: a series or franchise folder (`Star Wars Saga`, `Warhammer 40k The Horus Heresy`) isn't an author, so books in it are filed by the rules (novels to their author, collections to `Anthologies`) unless you list it under `franchises` (rule 1), which keeps them all where they are. `never_main` still wins, and `primary` and the rules above it come first. New books (intake, bulk import) have no current folder, so it doesn't apply to them. `keep_current: false` turns it off.
7. **`main_author: library`**: otherwise the co-author you collect most leads: first one with a folder of their own in your library, then the one with the most books. A book's current folder doesn't count as evidence for itself. **`never_main`** names never lead when someone else is listed (with `main_author: first` it still applies).
8. **`unclear`**: with `main_author: library`, when no co-author stands out (both or neither have a folder, and as many books) and no rule above applies, the book isn't guessed: `review` sends it to the review folder (`_unorganized`, see 8) until you decide; `first` uses the first-listed author.

**Folder spelling.** A book always goes into the author folder you already have, however it's spelled: when ABS says `J.N. Chaney` and your folder is `J. N. Chaney` (or `Chugong` / `Chu-Gong`, `Mojikakiya` / `MOJIKAKIYA`), the book goes into `J. N. Chaney` instead of a second folder for the same person. This applies to folder correction with or without an `authors` section (1.9.2).

**Choosing `min_authors`.** Books with a handful of co-writers are often one author's book (Brandon Sanderson's *Shadows Beneath* lists four), while collections usually list five or more. 5 is a good start; look at the Anthologies rows in **Author fixes** before moving.

To see what the rules would change, click **Author fixes** in the **Fix metadata** box (Metadata page): it fills in every book whose author list would change, or that the rules would move to another folder (books that stay where they are with the same authors aren't listed). **Preview** shows the new author lists; the same paths in **Fix folders** preview the moves. `GET /api/authors/changes` gives the same list. A full library scan suits this because it's read-only; nothing changes until you click **Update** or **Move**.

## 7. Intake: importing downloads

> **In short:** when a download is finished, shelfkeeper puts the book in the right folder of your library. You give your audiobook downloads one category in your download client, and it watches that category.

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

#### Setting up the categories in your download client

Intake works on its own once every audiobook download lands in **one category** (or label) that nothing else uses. You need two:

| Category | What it's for | Save path (example) |
|---|---|---|
| `audiobooks` | Intake watches this one: every new audiobook download goes here | `/data/downloads/audiobooks` |
| `seeding` | Intake moves a download here after importing it (`after_import.category`), so it's never looked at twice | `/data/downloads/seeding` |

The names are up to you; `category:` and `after_import.category` in the config must match them exactly, capitals included. Keep both save paths on the **same disk as the library**, inside the one folder you mount into shelfkeeper and ABS (section 7.5): then hardlinks work, and moving a download to `seeding` is an instant rename that keeps the library's hardlinked copy intact.

**qBittorrent**
1. In the left sidebar under **Categories**, right-click → **Add category…**. Name `audiobooks`, save path `/data/downloads/audiobooks`. Do the same for `seeding` (`/data/downloads/seeding`).
2. **Tools → Options → Downloads**: set **Default Torrent Management Mode** to **Automatic**, and **When Category Save Path changed** to **Relocate torrent**. Automatic mode is what puts a torrent in its category's folder, and moves it when intake changes the category.
3. When you add a torrent, pick `audiobooks` under **Category** in the add dialog. For RSS: **View → RSS Reader → RSS Downloader**, edit the rule and set **Assign Category** to `audiobooks`.

**Transmission**
- Transmission has no categories. Use a download folder of its own: when you add a torrent, set **Destination folder** to `/data/downloads/audiobooks`, and set `category: audiobooks` (the last folder name). Transmission 4 also has labels (torrent **Properties**); a label named `audiobooks` works too.
- `after_import.category` swaps the label; it doesn't move files.

**Deluge**
1. **Preferences → Plugins**: tick **Label** (web UI: the same, then reload the page).
2. In the sidebar under **Labels**, right-click → **Add Label** `audiobooks`, then **Label Options → Folders**: tick **Apply folder settings** and set the download folder (and optionally **Move completed to**). Add `seeding` the same way.
3. A label is set after adding a torrent (right-click → **Label**). To make it automatic, in **Label Options → Trackers** list the trackers whose torrents should get the label.

**rTorrent / ruTorrent**
1. When adding a torrent, type `audiobooks` in the **Label** field (or right-click a torrent → **Labels → New label**).
2. Optional: the **autotools** plugin (**Settings → Autotools**) can move finished torrents by label, and its watch-folder option can give everything dropped in a folder a label.

**SABnzbd**
1. **Config → Categories**: add `audiobooks`, with **Folder/Path** `audiobooks` (relative to the completed folder) or a full path; add `seeding` if you like (finished jobs can't be changed, so `after_import` does nothing here).
2. When adding an NZB, pick the category, or map your indexers' audiobook category to it under **Config → Categories → Indexer Categories / Groups** (e.g. `audio.audiobook`).

**NZBGet**
1. **Settings → Categories**: set **Category1.Name** to `audiobooks` and **Category1.DestDir** to the folder; add a second category `seeding` the same way. **Save all changes** and reload.
2. Pick the category when adding an NZB, or set it in the tool that sends NZBs.

**Anything else** (aria2, JDownloader, a manual copy...): use `type: folder` and make the downloader save finished books into that folder.

**Making it automatic.** Whatever adds the downloads has to set the category: an RSS rule, autobrr (the **Category** field of a filter's action), a browser extension's "add with category" setting, or the client's own watch folder (qBittorrent: **Options → Downloads → Monitored folder**, with the download path set to the category's folder). shelfkeeper itself never adds downloads (section 17.3); it imports whatever finishes in the category.

**For existing users** (a client full of audiobooks already):
1. Create the two categories as above.
2. Downloads that are **already in your library**: put them in `seeding`, not `audiobooks`. In `audiobooks`, intake would find them already in the library and list each under **Needs review** (nothing is overwritten, but it's noise).
3. Downloads **not yet in the library**: set them to `audiobooks`. Intake imports them on its next check.
4. With qBittorrent in Automatic mode, changing the category moves the files to the category's folder. If they're on another disk, that's a slow copy, and existing hardlinks to them become separate copies. Pick save paths on the same disk to avoid that.
5. Set `category:` / `after_import.category` and `path_map` (the client's save path → the same folder inside shelfkeeper) in the config, then try it with a dry run (section 7.8) before turning intake on for real.

### 7.3 Finding the author

Intake reconciles two sources:

| Source | What it gives | Setting |
|---|---|---|
| **Audible** | Official author spelling and series, by ASIN or by title | `audible_region: us` (default; `null` turns it off) |
| **The download** | An `.opf` or `metadata.json`, then the audio tags (album artist, then artist without the narrators) | always on |

- **MyAnonamouse isn't used** (removed in 1.6.0). MAM's rule 1.7 doesn't allow tools written with AI help to use its site or API, and shelfkeeper is one. A config with `intake.mam` is refused with a message saying so: delete it, and `MAM_ID` from `.env`. For the same reason shelfkeeper no longer searches any indexer at all (see 17.3).
- **Audible** is only trusted when the title matches and it shares an author with the other sources, so a wrong search result can't win.
- **Choosing the folder:** if any source names an author folder that already exists, that folder is used. Otherwise a new folder gets Audible's spelling, then the files'. As a last resort, the download name is matched against your existing author folders.
- **Co-authors** follow the library's `authors` rules (see 6.3): roles dropped, main author first, team and anthology folders. When the lead is unclear (`unclear: review`), the book goes to the review folder.
- If nothing works, the book goes to `unknown_author_folder` (default `_unorganized`) for you to sort.

The **History** tab shows what each source said for every download.

#### The right Audible edition (1.36.0)

The same book can be on Audible several times: other recordings, other stores, other volumes with nearly the same name. Before the import, shelfkeeper looks for the edition that is the same recording as your files:

1. It searches the US store, then Canada, the UK and Australia, and stops at the first edition that fits.
2. An edition fits when the title and author are right, the volume number isn't a different one, and the length is within 5 minutes of your files. When the length on the book's page is off, its chapter list is checked as well.
3. When nothing fits, the closest edition is shown in the note, but its ASIN isn't used.

After Audiobookshelf has scanned the new book, shelfkeeper fills in:

- the **ASIN** (Audible's id for that edition), if the book has none. Audiobookshelf uses it to find the right details.
- the **chapter names**, if the chapters only count (`001`, `Chapter 12`). The times stay as they are in your file.

This is on by default. These are the settings, with their defaults:

```yaml
    intake:
      match:                        # match: false turns it off
        regions: [us, ca, uk, au]   # the Audible stores to look in, in this order
        tolerance_minutes: 5        # how far the lengths may differ
        asin: true                  # fill in the ASIN
        chapters: true              # fill in chapter names
```

To see what it would find for the books you imported in the last 7 days (this changes nothing):

```bash
docker compose run --rm shelfkeeper --check-imports 7
```

Add `--title "part of the name"` for one book, and `--apply` to set the ASINs and chapter names shown.

### 7.4 Where the book goes

`<library>/<Author>/<download name>`, following the style your library already uses:

- **Existing author folders are reused** when the name matches loosely: `J.N. Chaney`, `J. N. Chaney` and `jn chaney` are the same author, and so are `A, B` and `B, A`.
- **New author folders copy your library's habits**, learned from the folders already there:
  - several authors: `A, B` together or the first author only (`multi_author: auto | combined | first`);
  - initials: `J.R.R.` or `J. R. R.` (`initials: auto | compact | spaced | keep`);
  - characters that can't be used in folder names (`replace`, default `:` → `꞉` and `?` → `_`).
- **Book folder name** (`folder_name: title`, the default from 1.9.6): the new folder is named after the book's title: Audible's title when the book was found there, else the files' album tag, else the download's name without the author, `[ASIN]`, bitrate and similar. `Blessed by Death_ An Archmage's Second Life [B0HBHZX2QN].m4b` becomes `Euterpe/Blessed by Death꞉ An Archmage's Second Life`. `folder_name: download` keeps the download's own name, as before.
- **The download is never touched.** Only the new folder in the library gets the clean name: the download keeps its name, files and tags, so it keeps seeding as it is. With `mode: hardlink` the library files are hardlinks of the download's files in the new folder (the folder and links are new; the download's own names stay); conversion writes a new file; and embedding metadata skips books whose files are still linked to a download (see 9). You can mount the download folder read-only (`:ro`) to be sure.
- **Series folders**: if the author folder already has a folder for the book's series, the book goes inside it (`nest_series: true`). A folder that is itself a book isn't used for this (1.39.1): the first book of a series often has the same name as the series, and a book inside another book's folder would become part of it in Audiobookshelf. The new book then gets its own folder next to it.

### 7.5 Copy, hardlink or move

| `mode` | What happens |
|---|---|
| `hardlink` (default) | Links the files instead of copying them: the book appears in the library and the download keeps seeding, with no extra disk space. Only possible when the download folder and the library are on the same file system and inside one container mount; otherwise it copies and says so once in the log. |
| `copy` | Copies the files. Seeding and syncing are not affected, but the book takes its space twice. |
| `move` | Moves the files. A torrent client can no longer seed them. With a watch folder, this empties it. |

Files are placed under a hidden temporary `.<name>.shelfkeeper-partial` name (ABS ignores hidden folders, 1.24.1); each file's size is checked before the folder gets its real name, so ABS never sees half a book.

**Why hardlink is the default (1.8.0).** A hardlink is a second name for the same file on disk. The library gets the book at once, the torrent keeps seeding from the original name, and nothing is stored twice; when the client later deletes the download, the library copy stays. Moving or renaming the library folder (folder correction) doesn't affect the download either.

**What not to do with hardlinked books.** Both names share one file, so anything that writes *into* the file changes the download too, and the torrent then fails its check:
- **ABS's Embed metadata** writes the new tags into the existing file. shelfkeeper's own embed step skips books that are still linked (`skip_hardlinked`, section 9.2) and embeds them once the download is gone. Don't use **Embed metadata** in ABS's own menus on a book that's still seeding.
- **Merging into one m4b** is fine: it writes a new file and only takes the originals out of the library folder.
- Covers, `metadata.json`/`.opf` and folder moves are separate files or renames, so they're fine too.

**Converting to one m4b (1.9.0).** A download that isn't a single `.m4b` (mp3s, several m4b or m4a files, one mp3, flac, opus...) is built into **one new `.m4b` with chapters** in the library; see **One m4b with chapters** below. Its other files (cover, `.opf`...) are linked or copied as above. The download's own audio files are left as they are, so it keeps seeding; the m4b is a new file and takes its own space. A single `.m4b` download is linked as it is.

For hardlinks to work in Docker, the download folder and the library must be inside the **same container mount** (for example `- /srv/media:/srv/media`, holding both). Two separate mounts count as two file systems even on the same disk, and intake then copies (the log says so once). Set `mode: copy` to always copy.

#### One m4b with chapters

```yaml
      convert:                      # on by default; convert: false imports the files as they are
        chapters: files             # files: keep the release's chapters, else Audible's | audible: Audible's first
        regions: [us, ca, uk, au]   # Audible regions to try for chapters, like ABS's region picker
        tolerance_seconds: 30       # Audible's runtime must match the audio this closely
        bitrate: 128k               # the most to encode at (the source's bitrate if lower)
        timeout_minutes: 240
```

What happens to each download that isn't already one `.m4b`:

1. **Order.** Files go in disc/track order when every file has those tags, otherwise in natural name order (`2` before `10`, `CD1/` before `CD2/`).
2. **Audio.** AAC files (m4b, m4a, aac) with the same sample rate and channels are joined **without re-encoding**: no quality loss, and it takes seconds. Anything else (mp3, flac, opus...) is encoded to AAC with ffmpeg at the source's bitrate, at most `bitrate`; a 10-hour mp3 book takes a few minutes.
3. **Chapters**, with the default `chapters: files`:
   - the release's own chapters when it has real ones (a file with two or more), each file's chapters shifted by the length of the files before it;
   - otherwise **Audible's chapters** for the book's ASIN (when intake found the book on Audible, 7.3). They're fetched through Audiobookshelf's own chapter lookup, the same as **Lookup** in ABS's chapter editor, trying each of `regions` in turn. They're used only when Audible's runtime matches the audio within `tolerance_seconds`; a release with Audible's "This is Audible" intro and outro cut off is matched too, with the chapters shifted to fit. When several regions match, the closest wins;
   - otherwise one chapter per file, named from the file's title tag (or its name).
   With `chapters: audible`, Audible's chapters are tried first, then the release's.
4. **Tags and cover.** The m4b gets the title, author(s), and the cover (a `cover.jpg`/`folder.jpg` in the download, or the first file's embedded picture). ABS reads them on its scan.
5. **Check.** The m4b is written under a temporary name, its length is checked against the files', and only then does the book folder get its real name. There must be free space for it first.

If anything goes wrong (a damaged file, no ffmpeg, a timeout), the book is imported **as it is**, and the log, the Downloads page and the notification say why. Nothing is lost; ABS's **merge into one m4b** (section 9.1) can still do it later.

The log shows what was done, e.g.:
```
[Audiobooks] intake: 'Some Book': converting 12 mp3 files -> one m4b (AAC 64k), 38 chapters from Audible us, runtime within 1s, Audible branding trimmed
```
A dry run shows the same line as `would convert: ...` without writing anything.

### 7.6 After the import, and reviews

```yaml
      after_import:
        category: seeding                       # move the download to this category
        tags: []                                # tags to add to every imported download
        tracker_tags: { example-tracker.org: EX }   # add a tag when the tracker matches
```

After a book is safely in the library, the download gets its tags and moves to `category`, as far as the client supports it (see the table in 7.2; what a client can't do is skipped with a note in the log). With qBittorrent's Automatic Torrent Management on, the category change also moves its files to that category's folder, which takes them out of the synced download folder. If the client can't be reached, this is retried on the next check.

**Needs review.** Intake never overwrites anything. A download waits on the **Downloads (intake)** page under **Waiting for review** when:

- the book is already in the library: the target folder exists, or a folder with the same name is anywhere in that author's folder;
- the download has no audio files.

Nothing is copied, and the download stays in its category, untouched. Choose one:

| Button | Effect |
|---|---|
| **Keep library copy** | The book in the library is right. The download gets its tags and category (`after_import`). |
| **Check again** | Look at it again on the next check, for example after you removed or renamed the library copy. |
| **Ignore** | Leave the download alone and stop asking. |

#### Your own artwork before the import (1.36.0)

Turn this on to be asked for a cover before each book is imported:

```yaml
    intake:
      ask_artwork: true             # or { wait_hours: 24 }: import without artwork after a day
```

A finished download then waits on the **Downloads** page under **Add your artwork?**. Choose one:

| Button | Effect |
|---|---|
| **Upload image…** | Use an image from your computer or phone. |
| **Find online…** | Search for covers and click one, or paste a link (see [11.2](#112-find-artwork-online-1360)). |
| **Pick from my artwork…** | Use an image from your artwork sources (see 11.1). |
| **No custom artwork** | Import the book with its own cover. |
| **Import all without custom artwork** | The same, for every download that's waiting. |

The import starts right after your choice, or when the current run is done. Until then the book is listed under **Pending downloads**. Your image becomes the cover, and is protected: see [Changing a custom cover](#113-changing-a-custom-cover-1360). With `ask_artwork: true` a download waits until you answer.

### 7.7 Timing and notifications

- Intake checks every `interval_minutes` (default 10), and at the start of every scheduled run.
- A download is only taken when it's finished in the client **and** complete in the download folder: total size reached, no temporary sync files, and nothing changed for `settle_minutes` (default 5).
- Each download is handled once. This is remembered in `config/state/state.json` under `intake`.
- Messages for imports and reviews: see [Notifications](#14-notifications). The older `discord_webhook` under `intake:` still works and posts both.

### 7.8 Trying it

1. Uncomment the `intake:` section in the config and fill it in. Keep `dry_run: true`.
2. On **Runs & jobs**, tick only **intake** and click **Run** (or **Run intake now** on the Downloads page).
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
2. On the **Bulk import** page, pick the library, type the folder (`/import`) and click **Scan**.
3. Each book gets a row: where it would go and why (the same author matching and folder naming as intake, using the library's `intake:` settings, or intake's defaults when the library has none, and its `authors` rules). The book folder keeps its name, except that a leading author name is dropped because the book already goes into that author's folder: `Martha Wells - All Systems Red` becomes `Martha Wells/All Systems Red`. Books already in the library, under either name, can't be ticked.
   The scan also looks for the right Audible edition of each book, exactly as for downloads (see [The right Audible edition](#the-right-audible-edition-1360)): title, author, volume number and length have to fit, and the US, Canadian, UK and Australian stores are tried in turn. The row shows what it found (1.38.0):

   | Mark | Meaning | Ticked at first? |
   |---|---|---|
   | ✅ | This edition is the same recording. Its ASIN and chapter names are filled in after the import. | Yes |
   | ⚠️ closest is … but the lengths differ | Audible has the book, but not in the length of your files. It may be another recording, or files may be missing. Check it, then tick it if you want it. Its ASIN isn't used. | No |
   | ⚠️ no Audible edition found | Audible doesn't have it. The author and title come from your files. | Yes |

   This takes a few seconds per book. The page shows how many are done.
4. To give a book your own cover, click **Artwork…** in its row (optional, see [below](#your-own-artwork-in-the-bulk-import-1370)).
5. Tick the books you want, pick **Hardlink** (the default, see 7.5), **Copy** or **Move**, and click **Import ticked books**. **Dry run** (ticked at first) only writes to the log. When it's done, ABS scans the library.
   **Convert to one m4b** (ticked at first) does what intake does (7.5, **One m4b with chapters**): each ticked book that isn't one `.m4b` becomes one m4b with chapters, using the library's `intake.convert` settings (chapters, regions, bitrate) or their defaults. The folder you imported from keeps its files. The rows say `→ one m4b` for the books it applies to; a dry run logs what each conversion would do. An mp3 book takes a few minutes, so a big import runs for a while (watch the log). If a conversion fails, that book is imported as it is and the reason is logged.

#### Your own artwork in the bulk import (1.37.0)

1. Click **Artwork…** in the book's row. Under it you see the cover the book has now, and the buttons to choose another.
2. Choose one:

   | Button | Effect |
   |---|---|
   | **Upload image…** | Use an image from your computer or phone (JPG, PNG or WebP). |
   | **Find online…** | Search for covers and click one, or paste a link (see [11.2](#112-find-artwork-online-1360)). |
   | **Pick from my artwork…** | Use an image from your artwork sources (see 11.1). |

3. The row now shows your image, and the book is ticked. To choose again, click **Change artwork…**. To go back to the book's own cover, click **Change artwork…**, then **Remove my artwork**.
4. Click **Import ticked books**. Audiobookshelf first has to scan the new books, so your covers appear a little later, usually within three minutes. If its scan takes longer, the next run sets them.

A book without your artwork is imported with the cover it has. Your choices are kept if you scan the folder again. Your image is protected: see [Changing a custom cover](#113-changing-a-custom-cover-1360).

What counts as a book: a folder with audio files in it, or a folder whose audio is only in disc folders (`CD1`, `Disc 2`, `Part 3`). Loose audio files right in the scanned folder are a book each. Up to 1000 books per scan.

After the import, shelfkeeper waits up to three minutes for Audiobookshelf's scan, then fills in ASINs and chapter names and sets your covers. Books that aren't scanned by then are finished in the next run. The stores to search, the allowed difference in length and what is filled in are set under `match:` in the library's `intake:` section; without one, the defaults are used.

Imports show on the **History** tab with the intake ones, and are sent as `import` notifications. The scan and import run like a run, so they wait for any run in progress, and runs wait for them.

## 8. Folder correction

> **In short:** renames book folders so that they all follow one pattern, such as `Author/Series/01 - Title`. It only touches the folders you list, and you can undo it.

Renames book folders into one layout, by default `Author/Series/01 - Title`. **It only touches the folders you point it at**: renaming books already in your library changes paths that other tools (players, backups, scripts) may rely on, so nothing is renamed on a schedule or across the whole library unless you choose that.

1. Mount the library into shelfkeeper with **the same host folder and the same container path** as in your ABS container. If the paths differ, set `folders.path_map` (`ABS path: container path`).
2. On the **Folders** page, under **Fix folders**, list the folders to fix, one per line: relative to the library folder (`Wicked [B002V8N45C]`) or a full path. A folder can hold many books (`Star Wars Saga` fixes every book inside it). **No author folder** fills in every book folder that sits straight in the library folder, with no author folder above it.
3. Click **Preview** and read the `move A -> B` lines in the log. Remove any folder you want left alone.
4. Click **Move**. Each run moves at most `max_moves_per_run` folders; click again for the next batch.

From the command line (add `--dry-run` at the end to preview):
```bash
docker compose run --rm shelfkeeper --run --folder "Wicked [B002V8N45C]" --folder "Star Wars Saga"
```
Over the API: `POST /api/run` with `{"action": "run", "folders": ["..."]}`.

To check **every** book instead, as before 1.4.0, set `folders.scope: library`. It then runs on command (the **Folders** job, or `--only folders`), or on a schedule with `settings.step_schedules: { folders: run }` (see 5).

Books with more than one author go under the first author Audiobookshelf lists, unless the library has `authors` rules (see 6.3): then they decide, the same way intake does.

**The review folder.** Some books can't be filed without you. They go to `review_folder` (default `_unorganized`, the same folder intake uses for unknown authors) and show up on the **Folders** page under **Review folder**, with the reason:

- **no author**: the book has no author in Audiobookshelf;
- **co-authors: unclear which one leads** (see 6.3, `unclear: review`);
- **target taken**: another book already has the folder this one should go to. Instead of skipping it, it waits in the review folder; nothing is merged or overwritten.

On the review list, **Fix folder…** puts the book's path in the **Fix folders** box: fix its author in Audiobookshelf (or add an `authors` rule, or rename the other book), then **Preview** and **Move**, and it leaves the review list. **Dismiss** takes it off the list and leaves it where it is. A book already in the review folder whose target is still taken stays put.

How it works:
- **Renamed, never copied.** Folders are renamed on the same disk. A renamed folder keeps its inode, and ABS uses that to recognise the book, so progress, bookmarks and collections stay. Moves across disks are refused.
- **Nothing is merged.** If the target exists, the book goes to the review folder instead (see above) and is logged as a conflict. See *Two copies of the same book* below to keep the better one. Loose single-file books in the library root are left alone. Empty folders left behind are removed.
- **ABS catches up, and it's checked.** After moving, shelfkeeper starts a library scan, waits for it to finish, then checks every moved book in ABS: normally it's the same entry at its new folder (progress kept). If ABS instead added the book again and left the old entry as "missing", the old entry is removed once the new one is confirmed (files are never touched; listening progress on the old entry doesn't carry over, and the log says which book). A book that isn't at its new folder yet is only reported, nothing is removed. Other missing books in the library are left alone. `verify_minutes` (default 30) is the longest it waits; the log ends with `N of N moved book(s) confirmed in ABS`. (`scan_wait_seconds` from before 1.9.3 is no longer used.)
- **A book folder named after its author** (`Douglas Adams`, holding *Last Chance to See*) moves into a new folder of the same name (`Douglas Adams/Last Chance to See`) (1.9.4). Only its own files move; sub-folders stay put. Sub-folders there are usually other books ABS couldn't see (a folder with audio in it is one book to ABS), and they show up as books of their own after the move. ABS adds the moved book as a new entry, so its listening progress doesn't carry over.
- **Undoable.** Every move is written to `config/state/moves.jsonl`, and **Undo last folder moves** reverses the most recent run's moves.
- **Templates** use the overlay variables plus `{series_sequence_padded}` (`1` → `01`).
- **Permissions.** The container's `user:` must be allowed to rename folders in the library.

#### Two copies of the same book (conflicts)

When a book's folder is already taken (`John Grisham/The Reckoning` exists, and a second copy of *The Reckoning* wants to go there), the second copy waits in the review folder and **Needs review** shows a **Compare…** button. It reads both copies and shows them side by side:

| | Copy in the review folder | Library copy |
|---|---|---|
| Length, bitrate, codec | 17h 37m · 63 kbps aac · stereo | 17h 37m · 34 kbps aac · mono |
| Files, size | 55 files m4b, 510 MB | 1 file m4b, 256 MB |

It suggests one: when one copy is more than 3% shorter it looks incomplete and the longer one is suggested; otherwise the higher bitrate. You decide:

- **Keep this copy**: the library copy's ABS entry and files are removed, the review copy is renamed into its folder, and the move is checked in ABS.
- **Keep library copy**: the review copy's ABS entry and files are removed.
- **Dismiss**: keep both, as they are.

Listening progress belongs to an ABS entry, so it goes with the copy that's removed. With `dry_run` on, the buttons only log what they would do.

From the command line:

List them, with the comparison and a suggestion:
```bash
docker exec shelfkeeper python -m shelfkeeper --conflicts
```

Settle one, keeping the copy in the review folder:
```bash
docker exec shelfkeeper python -m shelfkeeper --resolve-conflict "_unorganized/The Reckoning [B07D7JMB27]" --keep new
```

`--keep new` keeps the copy in the review folder, `--keep old` keeps the library copy. The path can be the review-folder path or the library folder it wanted; `--dry-run` shows what would happen.

## 9. Audio files: merge and embed metadata

> **In short:** joins a book of many files into one file with chapters, and writes the book's details into the audio files. Both are off until you add them to the config.

The `files` step does two things: merging (Audiobookshelf's tool, or shelfkeeper's own ffmpeg with `method: local`) and embedding metadata (Audiobookshelf's tool, an item's **Manage** menu). Both need an admin API key. Merging runs first.

### 9.1 Merge into one m4b

Turns a book made of many audio files (MP3 parts, CD rips) into a single `.m4b` with chapters, cover and metadata.
There are two ways to do it (`method`):

- **`local`** (1.29.0, recommended for big libraries): shelfkeeper's own ffmpeg does the work in its container, the
  same converter intake uses. Books that are already AAC (m4a/m4b parts) are joined **without re-encoding**, in a
  minute or two however long the book; anything else (MP3...) is encoded to AAC at the source's bitrate, capped at
  `bitrate`. Audiobookshelf only rescans the result, so it isn't busy and its cache doesn't grow. Needs the library
  mounted in shelfkeeper's container at the same path as in ABS (or `folders.path_map`).
- **`abs`** (the default): Audiobookshelf's own **Merge into M4B** tool, with ABS's bundled ffmpeg. It always
  re-encodes, and ABS keeps every original in its cache (see below).

```yaml
    files:
      merge_m4b:
        method: local         # local (shelfkeeper's ffmpeg) | abs (Audiobookshelf's tool, the default)
        originals: delete     # local only: delete (default) | a folder to move them to, e.g. /originals
        min_files: 2          # books with at least this many audio files
        bitrate: 128k         # local: the most it encodes at (never above the source); abs: passed to ABS
        codec: aac            # abs only; aac 128k stereo is ABS's default
        channels: 2           # abs only
        max_per_run: 1        # books per run
        parallel: 1           # local only: books merged at once (1-8); 2 on a 4-core machine is about twice as fast
        timeout_minutes: 180
        rescan_wait_minutes: 10   # how long to wait for ABS's rescan of the merged book before checking it
        retry_failed_days: 7
        # filter: { genre: Fantasy }
```

`merge_m4b: true` uses those defaults. To work through a big library without holding up the rest, give the files
step its own times (`settings.step_schedules: { files: ["02:40", "06:00"] }`) and raise `max_per_run`.

How it works:
- **One at a time, or a few at once.** With `method: abs` each book is merged and checked before the next. With
  `method: local`, `parallel` books are merged at once (1.30.0): ffmpeg's AAC encoder uses about one CPU core, so on
  a 4-core machine `parallel: 2` is about twice as fast and leaves room for everything else. Each book is checked on
  its own. The run (and the 10-minute intake check) waits meanwhile, so with many books give the files step its own
  schedule, at night.
- **local: nothing changes until the new file is checked.** The m4b is built under a hidden name in the book's folder
  (Audiobookshelf skips hidden files), its length is compared with the originals, and only then is it put in place
  and the original audio files removed (`originals: delete`) or moved to the `originals` folder, keeping the
  author/book folders. Other files in the book's folder (cover, ebook, notes) stay; emptied disc folders (CD1, CD2)
  go. Tracks keep the order Audiobookshelf plays them in. Chapters are Audiobookshelf's own when they cover the book
  (Audible's included, if you matched them), otherwise the files' chapters, otherwise one per file. If anything fails,
  the book is left as it was.
- **Checked by ABS too.** After the merge, ABS must see exactly one audio file, and its length must match the
  originals (within 0.5%, at least 5 seconds). Otherwise the book is logged as an error (and sent as an `error`
  notification) and not tried again for `retry_failed_days`.
- **Merge watch list** (1.34.0). A book whose merge failed goes on the merge watch list (Statistics → shelfkeeper:
  book, when, how many tries, why). Every run looks at the list first: a book that ABS now shows as one audio file was
  merged after all (usually ABS's rescan was still running when the merge was checked) and is cleared from the list;
  the others are tried again before any new book once `retry_failed_days` has passed.
- **Originals with `abs`:** ABS moves them into its `metadata/cache/items/<item id>` folder and keeps them there
  until you purge ABS's cache (**Settings → Purge cache**). With many books that's a second copy of all of them on
  the disk ABS's metadata is on: check a few merged books, then purge.
- **Originals with `local` and `delete`:** they're gone once the new file is checked. If your library is on a share
  with a recycle bin (Samba's `vfs_recycle`, a NAS recycle bin), the deleted files land there; otherwise use
  `originals: /some/folder` until you trust it.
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
        skip_hardlinked: true # leave books whose files are hardlinked to a download alone (see below)
        # filter: { genre: Fantasy }
```

`embed_metadata: true` uses those defaults.

**Hardlinked books are skipped.** ABS writes the new tags into the existing audio file. For a book that intake or bulk import hardlinked (the default since 1.8.0, section 7.5), that file is also the download your client is seeding, so embedding would change it and the torrent would fail its check. So a book is skipped while any of its files has another link, and embedded on a later run once the download is gone. shelfkeeper checks the files through the library mount (with `folders.path_map` when the paths differ). When it can't see the library, it goes by what intake and bulk import recorded at import time; then those books are skipped until you mount the library. `skip_hardlinked: false` turns this off; only do that if you don't seed the downloads.

How it works:
- **Only changed books.** shelfkeeper remembers a fingerprint of each book's metadata. The first run only notes how every book is now. After that, a book is embedded again whenever its metadata changes, for example after a match or a cleanup rule in the same run. To do the whole library once, set `embed_existing: true` before the first run.
- **In the background.** ABS queues the books and writes the files after the run; watch its **Tasks** panel. A book ABS is already busy with is tried again next run.
- **Backups take space.** With `backup: true`, ABS keeps the original files in its cache until you purge it (**Settings → Purge cache**). Turn it off once you trust it.
- **Dry run** lists the books it would embed.

## 10. Collections

> **In short:** a collection is a group of books in Audiobookshelf. You describe which books belong in it, and shelfkeeper keeps it up to date. You can do this in the browser ([10.2](#102-your-collections-made-in-the-web-ui-1240)) or in the config.

- **`collections:`**: one collection per rule, built from a `filter` and a `sort`, with optional `limit`, `description` and `minimum_items`.
- **`dynamic_collections:`**: one collection per author, series, narrator, decade, genre and so on, for groups with at least `min_items` books.
- **`sync_mode: sync`** (default) makes the collection exactly match its filter; **`append`** only adds books, and a book it added that you remove in Audiobookshelf stays out (1.26.0).
- **Ownership**: shelfkeeper remembers the collections it created. A collection that already existed with the same name is *adopted*: its books are synced but it's never deleted. Created collections removed from the config are deleted (`delete_removed_collections`).

Filters, sort keys and template variables are listed at the end of `config/config.yml`. New in 1.26.0: `finished` (true/false, listening progress of the API token's Audiobookshelf user), `series_number`, `series_number_min`, `series_number_max` and `added_after` (a date).

## 11. Covers, artwork and overlays

> **In short:** use your own cover images, and draw small labels on covers (an overlay), such as the number in the series. The original covers are kept.

**Custom covers**: put images in `config/assets/<Library name>/` (or `config/assets/`), named by ASIN, ISBN, ABS item id, `Author - Title` or `Title`. Overlays are drawn on custom covers too. The covers step applies them on its own. To choose covers yourself from a folder of artwork, for audiobooks and ebooks, use the artwork sources on the **Covers & artwork** page (11.1).

**Overlays**: text badges (series number, NEW, runtime, ABRIDGED) or your own PNGs, placed on the cover. Each is drawn on the saved original, so they never stack.
- If a book stops matching every overlay, its original cover is restored.
- If you change a cover in ABS yourself, your new cover becomes the original.
- Originals are kept in `config/state/originals/`.

### 11.1 Artwork sources (1.23.0)

The **Covers & artwork** page lets you pick covers from folders of images, for the books in your Audiobookshelf libraries and in your ebook library (section 18). Nothing is applied on its own: you choose each cover, or a selection.

**Sources.** A source is a folder the container can see. Mount it in `docker-compose.yml` first:

```yaml
    volumes:
      - /mnt/nas/artwork:/artwork:ro     # read-only is enough (read-write for Rename on apply)
```

A folder on another computer or NAS is mounted on the host (NFS or SMB, for example in `/etc/fstab`) and then passed in the same way. Then add it on the page (**Add source**: a name and the folder as the container sees it), or in the config:

```yaml
settings:
  artwork_sources:
    - { name: NAS posters, path: /artwork }
    - { name: Downloads, path: /downloads/covers }
```

**Scan sources** lists every image (`.jpg`, `.jpeg`, `.png`, `.webp`, in subfolders too) and matches it to your books:

1. An ASIN (`B0…`) or ISBN in the file or folder name: that book, in every library that has it. One image can match the audiobook and the ebook of the same book.
2. Otherwise the title and author: `Author - Title.jpg`, `Title - Author.jpg`, `Author - Series 02 - Title.jpg`, or `Title.jpg` (only when one book has that title). A generic file name (`cover.jpg`, `poster.png`, `folder.jpg`) is named by its folders: `Author/Title/cover.jpg`. Years and tags in brackets (`(2019)`, `[HQ]`) are ignored.

**Matched artwork** shows each match with the book's title on top, then the cover now and the proposed image (click it for full size), how it matched, and **Set cover** or **Dismiss**. The two images sit side by side, each with its pixel size and file size underneath (`1500×1500 · 687 KB`) and the larger pixel size in green, so you can see whether the proposed image is a better copy. The proposed image's file name is under the author line. Filter by audiobooks or ebooks, by title, and by state (to review, in use, set, dismissed); **Select all shown** and **Set selected covers** do many at once.

The scan also compares each matched image with the book's current cover:
- **In use**: the image already is the cover: the same file, or the same picture saved again at the same size (for example a cover you uploaded in Audiobookshelf or CWA yourself). It isn't offered for review.
- **The same picture at another size**: offered for review, marked *the same picture as now, at another size*: usually a larger copy of the cover you have.
- **Alternate**: another image matches a book whose cover already is one of the source's images. It's offered for review, marked *alternate to* the image in use, so a new or better image added to the folder later shows up for you to compare.

**Match by hand**: pick an image on the left (those nothing matched come first; search by file name for any other) and a book on the right (search by title, author, ASIN or ISBN), then **Set cover** (both sizes are shown here too).

**What Set cover does:**
- **Audiobook**: the image is copied into the asset folder (`assets/<Library>/` if that folder exists, otherwise `assets/`), named by the book's ASIN, or its item id if it has none, and the cover is updated at once, with your overlays. From then on the covers step keeps it, like any custom cover. An asset of the same name that was already there is set aside in `state/artwork-replaced/`, not deleted.
- **Ebook**: the cover is changed through CWA, the way its *Edit metadata* page does it: shelfkeeper opens the book's edit form, sends every field back as CWA filled it in, and adds the image. Nothing else about the book changes (CWA's form has no time of day for the publication date, so a stored time becomes midnight, as when you press Save in CWA yourself). The cover from before is kept in `state/originals/ebooks/`. This needs a CWA user with the *Edit* permission:

```yaml
ebooks:
  cwa_url: https://books.example.com
  cwa_username: shelfkeeper         # a CWA user with Edit (and Upload) permission
  cwa_password: "${CWA_PASSWORD}"
  # cwa_verify_ssl: false           # only for a self-signed certificate
```

**Rename on apply** (1.31.0, per source, off by default): when you set an image as an audiobook's cover, the image in the source folder is renamed to its book, so the folder stays tidy and the next scan matches it exactly:
- The name is `Author - Title [ASIN].ext` (`Author - Title.ext` for a book without an ASIN), in the same folder.
- If the folder already has an image of that name: the same picture (identical bytes) stays and the one you applied is set aside; a different picture keeps its name and yours becomes `Author - Title [ASIN] (2).ext`.
- Exact copies of the applied image elsewhere in the source (any name, same bytes) are set aside too, so the same artwork isn't offered twice.
- Set aside means moved to the source's `_duplicates` folder, keeping their subfolders; scans skip it, and you can empty it when you like. Nothing is deleted.
- Ebook covers don't rename anything (the image keeps the name its audiobook gave it). Dry run renames nothing.

Turn it on with the **Rename on apply** box when adding a source or in the sources table, or with `rename: true` in the config. The folder must be mounted read-write (no `:ro`); on a read-only folder the cover is still set and the log says it couldn't rename.

```yaml
settings:
  artwork_sources:
    - { name: NAS posters, path: /artwork, rename: true }
```

**Pending folder** (1.33.0, per source, with Rename on apply): a subfolder of the source for images that don't have a book yet. Drop new artwork there; it's scanned and matched like the rest. Once an image is assigned, it's renamed to its book and moves up into the source folder itself, so the pending folder only holds what's still waiting:
- **Set cover** on the Covers page assigns it.
- So does setting it as the cover yourself, in Audiobookshelf or CWA: the next scan sees that the image already is the book's cover (see *In use* above) and moves it.
- The folder is made at the next scan if it doesn't exist. Dry run only logs what would move.

Set it in the **Pending folder** box when adding a source or in the sources table, or with `pending:` in the config (one subfolder name):

```yaml
settings:
  artwork_sources:
    - { name: NAS posters, path: /artwork, rename: true, pending: Pending }
```

**Covers set here** lists what you set from the page; **Remove** puts back the cover from before (the audiobook's image leaves the asset folder and its original returns, with overlays; the ebook's earlier cover is sent back through CWA).

### 11.2 Find artwork online (1.36.0)

You need one artwork source with **Rename on apply** turned on (11.1): that's the folder the images are saved in.

1. On the **Covers & artwork** page, go to **Match by hand** and click a book on the right. (For a book you are still importing, use **Find online…** on the Downloads or Bulk import page.)
2. Click **Find artwork online**. After a few seconds you see the covers found, each with its size in pixels and where it's from.
3. Check that the image is your book. The community archive has no titles, so it can show another book by the same author.
4. Click the image. The full-size file is saved in your artwork folder, named after the book, and set as its cover.

The places searched:

| Place | What it has |
|---|---|
| r/AudiobookCovers | Covers made by readers, through the archive audiobookcovers.com. Often the largest. |
| Apple Books | The publisher's own cover. |
| Audible | The store's cover. |

Covers with a store's banner across the corner are listed last.

**Pasting a link.** Paste the address of an image, or of a page that shows one, into **Or paste a link to an image** and click **Use link**. Reddit doesn't let programs open its pages: open the post, open the image itself, and copy that address (it starts with `https://i.redd.it/`). Links to addresses in your own network aren't followed.

**Store banners (1.40.0).** Some stores print a yellow banner across the corner of their covers. Often the same cover exists without it, at Apple Books or in one of Audible's other stores. You choose what happens with **Store banners on new covers**, on the **Covers & artwork** page under **Audiobooks without your own artwork**:

| Choice | What happens |
|---|---|
| **Leave them on** (the default) | Every cover stays as it came. |
| **Use the cover without a banner, if there is one** | shelfkeeper looks for the same picture without the banner, for covers that come with a download and covers you pick online. |

An image you upload yourself is never changed. It's saved as `store_banners: keep` or `store_banners: replace` under `settings:` in `config.yml`.

**What to expect:** you get the publisher's own picture, not a retouched one. It's only used when it's the same picture everywhere outside the banner's corner, so another volume or a different edition's cover isn't taken. Not every book has one: in a test with 30 books, 11 did. The others keep their cover with the banner. For those, try **Find online…**, or upload an image of your own.

**Using your own image service (advanced).** Set `artwork_filter_url` under `settings:` to a web service of your own. When there's no cover without a banner, the image is sent to it (`POST`, the image as the body). It answers with the changed image, or with status 204 to leave it as it is. When it doesn't answer, the image is saved unchanged. With this set and no `store_banners` line, `replace` is used.

**Warning:** a cover that had its banner painted out by an image service may keep a faint blur where the banner was. Look over the result; **Remove** under **Covers set here** puts the old cover back.

### 11.3 Changing a custom cover (1.36.0)

A custom cover is protected: when something replaces it, the next run puts it back. You can still change it yourself, in either place:

- **In Audiobookshelf**: change the cover as usual. At the next run shelfkeeper sees that you picked another picture, keeps it, and protects that one from then on. The earlier image moves to `config/state/artwork-replaced/`.
- **In shelfkeeper**: set another image on the Covers page, or click **Remove** under **Covers set here** to go back to the book's original cover.

How it tells you apart from a program: a match in Audiobookshelf brings the store's cover, and a scan brings the one inside the audio files. Those two are undone. Any other picture is one you picked. So if you do want the store's cover, use **Remove** on the Covers page first. For a book without an ASIN the store's cover can't be looked up, so there any new picture except the one in the files counts as yours.

This is for covers set through shelfkeeper. An image you put in the asset folder yourself always wins; replace the file to change that cover.

Dry run is followed: with it on, Set cover and Remove only log what they would do. Scans and changes are logged under the **covers** function on the Overview page.

### 11.4 Audiobooks without your own artwork (1.39.0)

This list on the **Covers & artwork** page shows every audiobook that still has the cover it came with, or one from a store. The newest books are first. Type a title, an author or an ASIN in the box to find one.

**To give a book your own cover**, use one of its buttons:

| Button | What happens |
|---|---|
| **Upload image…** | Pick an image file on your computer or phone. |
| **Find online…** | Searches the places in 11.2. Check that the image is your book, then click it. |
| **Pick from my artwork…** | Shows the images in your artwork folders (11.1). Scan the sources first. |

You should then see **✅ Set as the cover and protected**. The book leaves the list the next time it's loaded, and is listed under **Covers set here**. **Remove** there puts the old cover back.

If a run is busy, the card says so. You don't have to wait: the cover is set when the run is done.

**Store banners.** Some stores put a banner across the corner of their covers. Click **Look for store banners** to find them. The first time takes a few minutes for a large library, because every cover is looked at; after that only new and changed covers are. Then **Only with a store banner** shows just those books. It's a check by color and shape, so now and then it can be wrong.

**Covers you already have (1.40.0).** After **Look for store banners**, books with a banner get two more buttons. They work whatever you chose for new covers:

- **Remove banner** on a book looks for the same cover without the banner. When there is one, it becomes the cover and is protected, like one you chose. When there isn't, the cover stays as it is and the card says so.
- **Remove the banner from all …** does that for every book found with a banner. It can take a while; the Log page shows each book.

To go back, click **Remove** under **Covers set here**.

**Warning:** if you use your own image service (11.2), some cleaned images may keep a faint blur left over from the banner.

With **Dry run** on, nothing is changed.

## 12. Undo and recovery

> **In short:** covers and folder moves can be put back with one click.

| To | Do |
|---|---|
| Reverse the last folder moves | Folders page: **Undo last folder moves** (live mode), or the first command below. Repeat to go further back. |
| Put every original cover back | Covers page: **Restore original covers**, or the second command below |
| Re-check a download intake already handled | Needs review: **Check again**; for other downloads, remove its entry from `intake` in `config/state/state.json` while the container is stopped |
| Go back to the previous config | `config/config.yml.bak` |

Reverse the last folder moves:
```bash
docker compose run --rm shelfkeeper --undo-moves
```

Put every original cover back:
```bash
docker compose run --rm shelfkeeper --reset-covers
```

Back up the whole `config/` folder. It holds your rules, the state and the cover originals.

### 10.1 Universe collections and the collections in Audiobookshelf (1.20.0)

The Collections page lists **every collection in Audiobookshelf** for the libraries in your config, with its books, who made it (shelfkeeper, adopted by shelfkeeper, you and kept on the Your collections card (10.2), or you alone) and the rule behind it, with a filter. Since 1.24.0 your own collections are imported to edit (10.2); one you **Forget** there is never changed again.

**Suggested collections** are series universes: an Audible series (or a series in your books' own metadata) that takes in two or more of your series, like *The Cosmere* for *Mistborn* and *The Stormlight Archive*. **Create collection** (you can rename it) keeps a collection of every book of those series, oldest first. Books that arrive later join it, and so do other series of the universe found later. It's made by the next collections step (not in dry run); **Remove** under **Universe collections you made** stops keeping it (with `delete_removed_collections`, the step then deletes it from ABS; the books stay). A `collections:` rule of the same name wins. Universes are found when suggestions are built (15): each of your series is looked up on Audible once (up to 150 a day, kept in `state.json`), so a big library's list fills in over a few days. Kept in `state.json` under `universes`.


### 10.2 Your collections, made in the web UI (1.24.0)

The **Your collections** card on the **Collections** page keeps collections without editing the config:

- **Hand-picked collections** hold the books you put in them. **New collection** makes one: a name, a description, and books found by searching your library (title, author, series or ASIN). In the editor you add, remove and reorder books, and rename it.
- **Your Audiobookshelf collections are imported** as hand-picked collections by the collections step (or straight away with **Import from Audiobookshelf**): every ABS collection that no rule (config, dynamic, universe or web-UI rule) makes. Changes made in Audiobookshelf still count: each sync compares both sides with the last sync, takes over books added or removed in ABS, then sends your edits.
- **+ Collection** on the **Wanted** list and on **Suggestions** adds that book to a hand-picked collection (or a new one). A book that isn't in the library yet **waits** and joins once a book with its ASIN, or its title by the same author, is in the library (checked by every collections step).
- **Rule collections** (**New rule collection**) fill themselves from conditions, like a `collections:` rule in config.yml: author, narrator, series, genre, tag, title, publisher, language, decade (is, is not, contains, doesn't contain, regex; several values with `|`), year, length, added or published within, in a series, abridged, explicit, has a cover; all or any of them; sort, at most, at least, and whether books that stop matching leave. **Preview** shows what matches. They're made by the collections step, exactly like config rules; a config rule of the same name wins.
- **Rule groups (1.26.0)**, like qui's: each group matches books that meet **all**, **any** or **none** of its conditions, and **+ Group** puts a group inside a group. New conditions: **Book number in series** (is, is at least, is at most), **Finished listening** (yes/no: the Audiobookshelf user whose API token shelfkeeper uses; collections are shared, so they follow that one account) and **Added on or after (date)**. Example, first books and standalones from now on: *all* of (added on or after 2026-12-17, *any* of (book number in series is 1, is in a series: no)).
- **Turn into a rule collection… (1.26.0)** in a hand-picked collection's editor: set the rules, **Preview**, save. The same Audiobookshelf collection carries on, filled by the rules; with *Books that stop matching: stay in it* the books already in it stay. One you made in Audiobookshelf stays adopted, so deleting the rule later leaves it in Audiobookshelf. In *stay in it* mode a book the rule added that you remove in Audiobookshelf stays out.
- **Delete** deletes the collection from Audiobookshelf (the books stay). **Forget** stops keeping a hand-picked collection here and leaves it in Audiobookshelf as it is; it isn't imported again unless you click **keep again**.
- Changes go to Audiobookshelf straight away, as a short job. With **dry run** on, your edits are kept but Audiobookshelf isn't changed: the collection shows **changes not sent** until a collections step runs without dry run.

Kept in `state/state.json` (`lists`, `ui_rules`, `lists_forgotten`), so they're in the backups.

## 13. Troubleshooting

> **In short:** find the message from the log in the left column. Click **Log** in the menu to see the log; pick **Errors only** to find problems faster.

| Log message | Cause and fix |
|---|---|
| `config error: ...` | The config has a mistake. **Validate** under **Settings → Config file** shows where. |
| `library 'X' not found in Audiobookshelf (have: ...)` | The name under `libraries:` must match ABS exactly, including capitals. |
| `Audiobookshelf refused the API key (... HTTP 401)` | Wrong or expired `ABS_TOKEN`. |
| `can't reach Audiobookshelf at ...` | `ABS_URL` is wrong, ABS isn't running, or the container can't reach it (on the same Docker network, use `http://audiobookshelf:80`). |
| `Audiobookshelf didn't allow this (... HTTP 403)` | The API key's user can't see that library, or the change needs an admin account. |
| `Audiobookshelf at ... didn't answer within N seconds` | ABS is busy (for example scanning). Raise `settings.request_timeout`. |
| `can't see '...' inside the container` | Folder correction: the library isn't mounted at the path ABS uses. Fix the volume or `folders.path_map`. |
| `can't move ...: source and target are on different filesystems` | Folder correction only renames within one disk. Change the template so books stay on their disk. |
| `intake: library folder '...' isn't visible in the container` | Mount the library, or set `intake.library_path`. |
| `intake: <client> unreachable` / `refused the request (HTTP 401/403 ...)` | Check `client.url` and the API key or username and password. The client's own reason is shown in brackets (SABnzbd: `Hostname verification failed` → see 7.2). |
| `intake: qBittorrent login failed` | Wrong username or password, or too many failed logins (qBittorrent then blocks the address for a while). |
| `waiting for '...': not in the download folder yet` | The sync hasn't started yet, or `path_map` is wrong: check the path in the log. On a network share, new files can show up late; shelfkeeper looks again on every check (1.35.1). |
| `waiting for '...': still syncing (...)` | Normal: it's imported once the sync is complete. |
| `intake.mam: MyAnonamouse support was removed` | Delete `mam:` under `intake:` (and `MAM_ID` from `.env`); see 7.3. |
| `can't hardlink into ..., copying instead` | The download and library are on different file systems; `mode: hardlink` copies there. |
| `web UI login is off` | Settings → General → Security has Authentication: None, so anyone who can reach the web UI can use it. Choose Forms unless a proxy in front asks for a login (4.1). |
| `web UI: no login account yet` | Open the web UI and create the account. |
| `Too many failed logins` | 5 wrong passwords in a row from that address: wait the time shown. Forgot the password? Stop the container, delete `config/state/auth.json`, start it and create the account again. |
| `failed web UI login from <address>` | A wrong username or password. Many of them from an address you don't know: someone is trying to get in (4.1). |
| `merge m4b: ... can't see ... here` | `method: local` needs the library mounted in shelfkeeper's container at the same path as in ABS, or `folders.path_map`. |
| A web UI action says `a run is in progress` | Wait for the run to finish and try again. |
| `embed metadata into '...' failed: ... HTTP 403` | `ABS_TOKEN` isn't an admin's API key. ABS only lets admins use its file tools. |
| `merge m4b: '...': the merged file is ... min long` | The merge lost audio. Play the book, and if it's wrong, put the originals back from ABS's `metadata/cache/items/<id>` folder. |
| `merge m4b: '...': still running after ... minutes` | Raise `timeout_minutes`. ABS keeps going; the next run checks the book again. |
| `merge m4b: '...': ABS still sees 0 audio files ... min after the merge` | ABS's rescan of the book hadn't finished (a busy ABS, a slow disk). Look at the book in ABS: one m4b of the right length means it worked. Raise `rescan_wait_minutes`. |
| `bulk import: ... that folder is inside the library already` | Scan a folder outside the library. To tidy books that are already in the library, use folder correction. |
| `notification to <target> failed: HTTP 401/403` | Wrong token or key for that target. `ConnectionError`: the URL isn't reachable from the container. |

## 14. Notifications

> **In short:** get a message on your phone or in Discord when a book is added, when something needs you, or when something goes wrong.

shelfkeeper can tell you when something happens. The easiest way to set it up is **Settings → Notifications** in the web UI: pick an agent, switch on **Enable agent**, fill in its settings, tick the **Notification types**, click **Test**, then **Save changes**. It's saved under `settings.notifications` in config.yml, where you can also write it by hand.

**Notification types** (`events:`):

| Type | Sent when |
|---|---|
| `import` | Intake put a download in the library (one message per check, listing every book). |
| `review` | A download, or a book in the review folder, is waiting for review (Downloads or Folders page). |
| `error` | A run, or the intake check, logged an error. The message holds the first 10 error lines. A config that stops loading is reported too, to the agents of the last config that worked. |
| `run` | A run finished, with how long it took and its result. Not sent for the 10-minute intake check. |
| `missing` | A book you don't have appeared in one of your series (see 15). Not sent for what the first check finds. |
| `unreadable` | Audiobookshelf couldn't read a file (1.27.0): see *Files ABS can't read* below. A second message follows once it can. |

Without `events:`, an agent gets `import`, `review`, `error`, `missing` and `unreadable`. An agent with its own `events:` list gets `unreadable` only once it's added there (tick it in Settings → Notifications). (`grab` was for Prowlarr grabs, removed in 1.7.0; it's accepted and ignored.) Dry runs send nothing.

**Files ABS can't read** (1.27.0, `settings.scan_watch`, default on; *Unreadable-file alerts* in Settings → General).
When Audiobookshelf's scanner can't read an audio file (a damaged download, or a tag its ffmpeg rejects, such as an
empty tag or a broken chapter list), it logs an error and leaves the book out of the library, or the file out of the
book's tracks, and tells no one. On every run, the 10-minute download check included, shelfkeeper reads Audiobookshelf's
log of the day and sends an `unreadable` notification the first time a file is reported: its name, library, path and
Audiobookshelf's reason. It's sent once per file, not on every hourly scan. When a later scan of that library no longer
reports it and the file is a track of a book in the library, or it's gone from the library folder (moved, renamed or
deleted), a follow-up says so. A file still unreadable after 30 days is no longer followed. Reading the log needs an
**admin** API key (the key shelfkeeper uses for everything else); with another key the check logs a warning and stays
off. The first run after the update only learns what's in the log, without notifying. Files are kept in `state.json`
under `scan_watch`. Fixing the file is up to you (for example remux it with ffmpeg); shelfkeeper doesn't touch it. Files that aren't there any more aren't reported (1.34.0): the original files of a book
shelfkeeper merged (ABS may log them as "No such file or directory" while it rescans), and any file ABS reports
that way that isn't there (moved, renamed or deleted). That includes old podcast episodes Audiobookshelf deletes itself
to keep only the newest ones, even when shelfkeeper can't see the podcast folder (1.35.2). Reports like that from before
the update are dropped quietly.

**Agents** (the ones the *arr apps and Seerr offer, plus Apprise). Required settings in bold:

| Agent (`type:`) | Settings | Notes |
|---|---|---|
| Discord (`discord`) | **`webhook`**, `username`, `avatar_url`, `embed`, `webhook_import`, `webhook_review`, `webhook_error`, `webhook_run`, `webhook_missing`, `webhook_unreadable` | `embed: true` sends a coloured card (green import, orange review, red error) instead of text. Without `avatar_url` the bot shows the shelfkeeper icon (1.25.0). `webhook_<type>` sends that notification type to another channel (1.25.0); a type without one uses `webhook` |
| Email (`email`) | **`host`**, `port`, `security` (`starttls` default, `ssl`, `none`), `username`, `password`, **`from`**, `sender_name`, **`to`** (one or more) | Plain text and HTML. Gmail and similar need an app password |
| Gotify (`gotify`) | **`url`**, **`token`** (an application token), `priority` | Markdown; errors priority 8, the rest 5 |
| LunaSea (`lunasea`) | **`webhook`** (a device or user webhook), `profile` | |
| ntfy (`ntfy`) | **`topic`**, `url` (default ntfy.sh), `token` or `username`/`password`, `priority`, `tags` | Errors priority 4 |
| Pushbullet (`pushbullet`) | **`access_token`**, `channel_tag` | |
| Pushover (`pushover`) | **`app_token`**, **`user_key`**, `priority`, `device`, `sound` | HTML; errors priority 1 |
| Slack (`slack`) | **`webhook`** (an Incoming Webhook) | |
| Telegram (`telegram`) | **`bot_token`** (from @BotFather), **`chat_id`**, `thread_id` (a topic in a group), `silent` | |
| Webhook (`webhook`) | **`url`**, `auth_header`, `payload`, `headers` | See below |
| Apprise (`apprise`) | **`url`** (an Apprise API server), `key` or `urls`, `tag`, `token` | Reaches 100+ more services |

Every agent also takes `enabled: false` (keep it, send nothing; the **Enable agent** switch), `name:` (a label in the log) and `events:`. An agent can be listed more than once (two Discord channels, say); the Settings page edits the first of each type and leaves the others as they are.

**Discord: a channel per notification type (1.25.0).** One Discord agent can post each type to its own channel; the
types still have to be in `events:`. In **Settings → Notifications** these are the *Webhook for …* fields, and **Test**
sends one message to each webhook:

```yaml
    - type: discord
      webhook: ${DISCORD_WEBHOOK}                  # errors and everything without its own webhook
      webhook_import: ${DISCORD_IMPORT_WEBHOOK}    # Imported
      webhook_review: ${DISCORD_IMPORT_WEBHOOK}    # Needs review
      events: [import, review, error]
```

**Webhook payload.** Without `payload`, the webhook gets `{"event", "title", "lines", "text"}`. With it, you write the JSON yourself, and `{{event}}`, `{{subject}}`, `{{message}}` and `{{lines}}` (a JSON list) are filled in, the way Seerr's webhook works:

```yaml
    - type: webhook
      url: https://example.local/hook
      auth_header: Bearer ${HOOK_TOKEN}
      payload: '{"app": "shelfkeeper", "type": "{{event}}", "title": "{{subject}}", "body": "{{message}}"}'
```

Written by hand:

```yaml
settings:
  notifications:
    - type: discord
      webhook: ${DISCORD_WEBHOOK}
      embed: true
    - type: telegram
      bot_token: ${TELEGRAM_BOT_TOKEN}
      chat_id: "123456789"
      events: [import, review, error]
    - type: email
      host: smtp.gmail.com
      username: me@gmail.com
      password: ${SMTP_PASSWORD}
      from: me@gmail.com
      to: [me@gmail.com]
      events: [error]
    - type: ntfy
      topic: shelfkeeper
      enabled: false
```

- Keep tokens and passwords in `.env` and write `${VAR}`, like the ABS token; the Settings page shows `${VAR}` as it is, never the value. Failed sends are logged without the URL, because it usually holds a token.
- Discord, ntfy, Gotify and Apprise get Markdown; Pushover, Telegram and email get HTML; Slack gets its own bold; LunaSea, Pushbullet and webhooks get plain text.

Logs are on the **Log** page, in `config/logs/shelfkeeper.log`, and here (Ctrl+C to stop looking):
```bash
docker compose logs -f shelfkeeper
```
For more detail, tick **Verbose** on the Log page (1.20.0): debug lines (every catalog request and decision, shown grey) go to the log and its files until you untick it, or for 24 hours at most; it lasts over a restart (`config/state/logging.json`). **Without debug lines** in the level menu hides them again. A command-line run takes `--debug` instead.

## 15. Suggestions and missing books in your series

> **In short:** shows which books of your series you don't have, and other books you may like.

The **Suggestions** page (1.19.0; it replaces the Missing books page, and `/#missing` still opens it) suggests what to get next, from Audible's public catalog. Pick the library at the top if you have more than one. Every suggestion has **Want** (onto the wanted list, source `suggestion`) and **Dismiss** (never suggested again; **Show N dismissed again** brings them back). Books you have or have on the wanted list are never suggested; nor are other languages, podcasts or abridged editions.

- **Continue your series**: the next books of your series you don't have and haven't listed (the missing-books report below, for libraries with a `missing:` section), with **Want all** per series.
- **Listeners also enjoyed**: Audible's "listeners also enjoyed" titles for up to 24 of your books: your most recent downloads first (intake's history), then your newest books. Each is scored by how many of your books point to it (downloads from the last 90 days count three times, other downloads and books added in that time twice), plus a bonus when it's in your top genres (from your books' genres, weighted the same way) or by an author you have. It shows the genres that matched and which of your books it came from. The top 12 are shown; **Show all** shows up to 40.
- **More from your authors**: for the 10 authors you have the most books by, their other books, newest first (from Audible's "by the same author"). Anthologies they only contributed to, and books where they're only credited for an introduction or translation, are left out. **Want all** per author.

Suggestions are rebuilt by the **missing** step of a run at most once a day (about 35 catalog requests per library), also in dry run, since they only read Audible's catalog; **Rebuild suggestions** does it at once. They're kept in `state.json` under `suggestions`.

### 15.1 Missing books in your series

Lists the books of your series that aren't in the library yet, including ones that are announced but not out, using Audible's public catalog. It's part of the missing step of a run, and the list is under **Continue your series** on the Suggestions page, with a link to each book on Audible.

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

> **In short:** for connecting other apps, such as a dashboard, and for people who write scripts. You can skip this section otherwise.

Everything the web UI does goes through a small JSON API under `/api/`, so scripts, cron jobs, dashboards and home automation can use it too.

1. Open **Settings → Connections**, pick the app (**Homepage**, **Home Assistant**, **Uptime Kuma**, **Calendar app**, or **Script or other app**), give it a name and click **Add connection**. **Read-only** is ticked for dashboards and monitors; untick it for a script that starts runs. Copy the key: it's shown once. Only a hash of it is kept (`config/state/tokens.json`).
   - For Homepage, Home Assistant and Uptime Kuma, the page then shows a ready-to-paste example with your address and the key: a Homepage `customapi` widget, a Home Assistant `rest` sensor, or an Uptime Kuma JSON-query monitor that goes down when shelfkeeper reports a problem.
   - **Calendar app** (1.18.0): the page shows a subscription address for the release calendar, with the key in it (17.4).
   - Homepage, Home Assistant and Uptime Kuma read `GET /api/summary`: `status` (ok, running or problem), `problems` and `problem_list`, `abs`, `mode` (dry run or live), `version`, `running`, and the counts `downloads_to_review`, `match_suggestions`, `unmatched`, `review_folder`, `wanted`, `not_out_yet`, `series_with_missing_books`.
2. Send it as a bearer token:

   Read the status:
   ```bash
   curl -H "Authorization: Bearer sk_..." http://shelfkeeper:8585/api/status
   ```

   Start a run:
   ```bash
   curl -X POST -H "Authorization: Bearer sk_..." -H "Content-Type: application/json" \
        -d '{"only": ["missing"], "dry_run": false}' http://shelfkeeper:8585/api/run
   ```

A key works only on `/api/` and can't add or remove connections. A **Calendar app** key is always read-only and works only for the release calendar (`/api/wanted/calendar.ics`), the one address where a key may also go in the address as `?key=`, because calendar apps can't send headers. A read-only key can only `GET`. Runs started with a key show up as `api (<name>): ...`. **Remove** a connection under Settings → Connections and its key stops working at once. With the login off (Authentication: None) the API is open to anyone who can reach port 8585, token or not.

| Endpoint | What it does |
|---|---|
| `GET /api/summary` | Status, problems and counts as flat values, for dashboards and monitors (see above). |
| `GET /api/status` | Version, current and last run, next scheduled run, config state. |
| `POST /api/run` | Start a run. Body: `only` (list of steps), `library`, `dry_run`, `folders` (folders to fix: implies `only: ["folders"]`), `books` (book folders whose metadata to update: implies `only: ["metadata"]`); or `action`: `undo_moves` / `reset_covers`. 409 while a run is going. |
| `GET /api/jobs` | Scheduled jobs with next and last run. |
| `GET /api/folders/no-author` | Book folders straight in the library folder, with no author folder above them (`?library=` for one library). |
| `GET /api/authors/changes` | Books whose author list or author folder the `authors` rules would change, with the new list and folder (`?library=`). |
| `POST /api/folders/review/dismiss` | Take a book off the review list (`{"id": "..."}`); it stays where it is. |
| `POST /api/metadata/suggestions/apply` | Match books to their suggested Audible edition (details replaced): `{"ids": ["<item id>", ...]}` or `{"ids": "all"}`, optional `"dry_run"`. Runs in the background like a run. The suggestions are in `GET /api/state` (`match_suggestions`). |
| `POST /api/metadata/suggestions/dismiss` | Keep the current match and stop suggesting: `{"ids": [...]}` or `"all"`. |
| `GET /api/metadata/needs-match` | Books missing what `metadata.match.when_missing` lists (an ASIN by default), and books whose Audible length is more than `length_check.tolerance_minutes` from their files (`why`), with their folder paths (`?library=` for one library). |
| `POST /api/jobs/<id>/run`, `/pause`, `/resume` | Run a job now, or pause or resume its schedule. Ids: `run`, a step name, `intake`. |
| `GET /api/state` | History: imports, folder moves, unmatched books, collections, missing books. |
| `GET /api/overview` | The Overview page: per function `status` (`ok`, `bad`, `off`, `run`), a one-line summary, counts of what's waiting, and its errors from the last 24 hours; `waiting` lists what needs your answer (`id` of the page, `n`, `what`); also Audiobookshelf and config status. |
| `POST /api/overview/clear` | `{"id": "<function>"}`: mark its errors as seen (green until the next error). |
| `GET /api/logs?after=<seq>` | Recent log lines after a sequence number. |
| `GET /api/logs/search?q=&level=&limit=` | Search the log files. `level`: `WARNING` or `ERROR`. |
| `GET /api/config`, `PUT /api/config`, `POST /api/config/validate` | Read, save (checked first) or check `config.yml` as `{"text": "..."}`. |
| `POST /api/intake/resolve` | Settle a download that needs review: `{"hash": ..., "action": "keep" / "retry" / "ignore"}`. |
| `GET /api/import`, `POST /api/import/scan`, `POST /api/import/run` | Bulk import: the last scan, scan `{"library", "path"}`, import `{"ids", "mode", "dry_run", "convert"}` (`convert`: true = one m4b, as the **Convert to one m4b** box). |
| `POST /api/notify/test` | Send a test message to every enabled agent; with `{"target": {...}}`, to that one agent only (unsaved, as the Settings page's **Test**). |
| `GET /api/settings` | The Settings page's data: general settings and notification agents as written in config.yml (`${VAR}` shown as written), the agents' fields, the notification types. |
| `PUT /api/settings/general` | Save `dry_run`, `schedule` (list or comma-separated), `run_on_start`, `store_banners` (`keep` or `replace`), `request_timeout`, `scan_watch` into config.yml. |
| `PUT /api/settings/notifications` | Save one agent: `{"type": "telegram", "target": {...}}` replaces the first agent of that type (or adds it); `{"type": ..., "remove": true}` removes it. |
| `GET /api/folders/conflicts/compare?id=` | Compare the two copies of a book whose folder was taken (length, bitrate, codec, files, size) with a suggestion. |
| `POST /api/folders/conflicts/resolve` | `{"id": ..., "keep": "new" / "old"}`: keep the review copy (replacing the library copy) or the library copy. |
| `GET /api/wanted` | The wanted list. |
| `GET /api/wanted/search?library=&by=&q=` | Search Audible's catalog for the wanted list: `by` is `title`, `author` or `series`. Each result has `asin`, `title`, `authors`, `narrators`, `series`, `sequence`, `series_asin`, `series_list` (every series the book is in: `title`, `asin`, `sequence`), `release_date`, `runtime` (minutes), `url`, `in_library`, `on_list`, `upcoming`. `by=series&series=<series ASIN>&q=<name>` lists that one series (**Want series**). |
| `GET /api/suggestions` | The Suggestions page: `libraries` (per library `built`, `genres`, `authors_top`, `seeds`, `because`, `authors`, `dismissed`) and `series` (missing books not on the wanted list). |
| `GET /api/collections/abs` | Every collection in ABS for your libraries: `library`, `name`, `books`, `description`, `made_by`, `rule`, `updated`. |
| `GET /api/lists?library=` | Your collections: hand-picked `lists` (items, pending, imported, in_abs, unsynced) and web-UI `rules`. |
| `GET /api/lists/books?library=&q=` | Search the library for books to add. |
| `POST /api/lists/save` | `{"library", "kind": "list"\|"rule", "name", "old_name", "description", "books" or "spec"}`: create, rename or change. |
| `POST /api/lists/add` | `{"library", "name", "books": [{"item_id"} or {"asin", "title", "authors"}], "source"}`: books not in the library wait. |
| `POST /api/lists/edit` | `{"library", "name", "remove": [ids], "remove_pending": [i], "move": {"id", "by"}}`. |
| `POST /api/lists/delete` | `{"library", "name", "kind", "mode": "delete"\|"forget"}`. |
| `POST /api/lists/import` | Import your ABS collections now; `{"again": [names]}` imports forgotten ones again. |
| `POST /api/collections/preview` | `{"library", "name", "spec"}`: the books a rule would hold. |
| `POST /api/collections/universe`, `/remove` | `{"library", "name", "series": [...], "asin"}`: keep a universe collection; `remove` `{"library", "name"}`. |
| `POST /api/follow`, `/api/follow/remove` | `{"library", "asin", "title"}`: follow an Audible series (its future releases go on the wanted list), optionally `"unnumbered": false` to leave out its books without a number; `remove` `{"library", "asin"}`. `GET /api/wanted` also returns `follow` and the config's `watched` series. |
| `GET /api/backups`, `POST /api/backups` | The backups, the schedule and `config.yml.bak`; `POST` makes one now. Password only (API keys get 403), like every `/api/backups` address. |
| `PUT /api/backups/settings` | `{"schedule": "off\|daily\|weekly\|monthly", "time": "03:00", "weekday": 0, "day": 1, "keep": 14}` |
| `GET /api/backups/download?name=` | A backup, `config.yml.bak` or `config.yml`, as a file. |
| `POST /api/backups/restore`, `/delete` | `{"name"}` (a backup or `config.yml.bak`) or `{"text"}` (a file's contents): replaces `config.yml` after checking it; `delete` `{"name"}`. |
| `GET /api/changelog` | `CHANGELOG.md` as `sections` (`version`, `date`, `body`), newest first, and the running `version`. |
| `GET /api/logging`, `POST /api/logging` | Verbose logging: `{"verbose": true}` turns it on for 24 hours, `false` off. |
| `POST /api/suggestions/refresh` | Rebuild one library's suggestions now: `{"library"}` (about half a minute). |
| `POST /api/suggestions/dismiss`, `/undismiss` | `{"library", "asin"}` (or `"asins": [...]`): never suggest it again; `undismiss` `{"library"}` brings every dismissed one back. |
| `GET /api/wanted/calendar.ics` | The release calendar as an iCalendar feed: one all-day event per wanted book with a release date (not out yet, out, in the library; skipped ones left out). With a Calendar app key: `?key=sk_...`. |
| `GET /api/intake/pending` | Downloads in the intake category not in the library yet: `downloads` (`name`, `library`, `client`, `size`, `progress` 0–1, `speed`, `eta`, `status`: downloading, stalled, error, waiting or ready, `detail`), `errors` (a client that didn't answer), `every` (minutes between download checks). |
| `POST /api/wanted` | Add a book: `{"library", "book": {"title", "authors", "asin", "series", "sequence", "release_date"}}`, or several: `{"library", "books": [...]}` (answers `added`). Optional `source` (default "added by hand"). |
| `POST /api/wanted/skip`, `/unskip`, `/remove` | Change one entry: `{"library", "key"}` (`key` from `GET /api/wanted`). |
| `GET /api/stats` | The Statistics page (1.29.0): `data` (`libraries`, `listening`, `ebooks`, `disks`, `shelfkeeper`, `errors`, `at`), `building` while it's being read (call again in a few seconds), `error`. `?refresh=1` reads everything again. |
| `GET /api/ebooks` | The Ebooks page: `configured`, `library`, `checks` (the last library check: `books`, `authors`, `formats`, `counts` and up to 500 rows per list: `dead`, `missing_files`, `unlisted`, `duplicates`, `no_author`, `junk_titles`) and `downloads` (ebook intake). |
| `GET /api/ebooks/pending` | Downloads in the ebook category not handed to CWA yet. |
| `GET /api/artwork` | The artwork part of the Covers page: `sources` (`name`, `path`, `visible`, `images`), the last scan (`at`, `images`, `matches`: `src`, `rel`, `target`, `kind`, `library`, `id`, `title`, `authors`, `how`, `status` new/applied/dismissed; `unmatched` images) and `applied`. |
| `GET /api/intake/artwork` | Downloads waiting for your artwork (1.36.0). `POST` answers: `{"ids": [...] or "all"}` imports them without custom artwork; `{"id", "src", "rel"}` uses an image from an artwork source. `POST /api/intake/artwork/upload?id=` takes an image as the body. Since 1.37.0 `id` can also be the `key` of a book from `GET /api/import`; `{"ids": [key]}` then removes your image. |
| `GET /api/artwork/online?title=&author=` | Covers found online: `images` (`url`, `width`, `height`, `place`, `banner`), `errors`. `POST {"target" or "id", "url"}` saves one and sets it (`target`: a book, `id`: a waiting download, or a `key` from `GET /api/import`). |
| `GET /api/artwork/plain` | Audiobooks without custom artwork (1.39.0): `books` (`target`, `title`, `authors`, `asin`, `has_cover`, `banner`), `total`, `without`, `looked`, `banners`, `filter` (whether `artwork_filter_url` is set). `?q=` words, `banner=1` only with a store banner, `offset`, `limit` (24, at most 200), `fresh=1` reads the library again. |
| `POST /api/artwork/upload?target=` | The image file is the request's body (at most 40 MB): save it and set it as that audiobook's cover. |
| `POST /api/artwork/banners` | Look at the covers for a store's banner (a background job). |
| `POST /api/artwork/clean` | `{"targets": [...]}` or `{"all": true}`: replace these covers by the same cover without a store's banner, where there is one. `started: false` in the answer: it runs when the current run is done. |
| `POST /api/artwork/scan` | Scan the sources and match them to your books (a background job). |
| `POST /api/artwork/apply` | Set covers: `{"pairs": [{"src", "rel", "target"}], "dry_run"}` (`target` from a match, or `GET /api/artwork/books`). |
| `POST /api/artwork/remove` | `{"targets": [...]}`: put back the covers from before. |
| `POST /api/artwork/dismiss` | `{"pairs": [...], "undo": false}`. |
| `GET /api/artwork/books?q=`, `GET /api/artwork/images?q=` | Search the books and the source images of the last scan. |
| `GET /api/artwork/image?src=&rel=&w=` | A source image (a thumbnail `w` pixels wide; `full=1` for the file). `GET /api/artwork/cover/audio/<item id>`, `/cover/ebook/<book id>`: the cover now. |
| `PUT /api/artwork/sources` | `{"sources": [{"name", "path", "rename"}]}`: set `settings.artwork_sources` (`rename`: rename images to their book when applied, 1.31.0). |
| `POST /api/ebooks/resolve` | An ebook download waiting for review: `{"hash", "action"}` with `keep`, `retry` or `ignore`. |

## 17. The wanted list and watching series and authors

> **In short:** a list of books you want. Follow a series and its new books are added by themselves. shelfkeeper doesn't download them.

The **Wanted** page lists the books you want, so you can get them however you like. shelfkeeper doesn't search for or download them (see 17.3 for why). Books get on the list from the page's **Find a book** search (below), with **Want** on the Suggestions page, or with `want_missing: true` (every missing book). Watched series and authors (17.2) add theirs too.

**Find a book** searches Audible's public catalog. Nothing is added until you choose:

- **Library**: the shelfkeeper library the book is for. The list holds the libraries in your config (`libraries:`), so with one library it has one entry. The library decides which books count as already in the library, and which Audible region and language are searched: `audible_region` and `language` from the library's `watch:` or `missing:` section, otherwise `us` and English.
- **Title**, **Author** or **Series**, then the search words and **Search** (or Enter):
  - **Title**: Audible's title search, best match first.
  - **Author**: the author's books, newest first. Audible mixes every language into an author's books; only the library's language is shown.
  - **Series**: the series whose name matches (up to 3; "The Mistborn Saga" is found by "Mistborn"), every book of each in series order.
- Each result shows its author, series and number, narrator, release date and length, and links to the book on Audible. Podcasts, other languages and abridged editions (when the unabridged one is there) are left out.
- A book you have shows **in the library**, one already listed shows **on the wanted list**; **Hide books I have** (on by default) hides the first kind.
- **Want** puts one book on the list; **Want all shown** puts every shown book you don't have and haven't listed (after a confirmation). Books not out yet go on as **not out yet**.
- **Want series** (1.18.0), next to a book's series: lists every book of that series in order, and a bar above them offers **Want N book(s)** (the ones you don't have and haven't listed) with **Also add future releases automatically** ticked: that follows the series (17.5). A book in several series (Audible files *The Final Empire* under both *The Mistborn Saga* and *The Cosmere*) has one button per series, named after it. **Back to results** returns to your search.
- **Not on Audible? Add a book by hand** opens the old form: title and author, an ASIN if you have one.

The **search** step runs last in each run (or on its own times with `settings.step_schedules: { search: "04:00" }`). Despite its name it searches nothing: it adds watched books and (with `want_missing`) missing books to the list, and keeps each entry's status up to date:

- A book that isn't out yet waits as **not out yet**, and becomes **wanted** on its release date.
- A book that turns up in the library (same ASIN, or same title and author) is marked **in the library**, however it got there.
- **Skip** keeps a book on the list without counting it as wanted; **Want again** undoes that; **Remove** takes it off.

```yaml
    search:
      want_missing: false           # true = every missing book (missing:) goes on the wanted list
```

### 17.2 Watching series and authors

New books of the series and authors you watch go on the wanted list, from Audible's catalog. The search step checks them every `refresh_days`.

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

### 17.5 Following series (1.20.0)

Following a series puts its **future** releases on the wanted list by themselves: books released on or after the day you followed it, and announced ones (as *not out yet*). Books already out stay as they are; use **Want series** or Continue your series for those. Follow a series with **Want series** (17, the **Also add future releases automatically** box) or **Follow** under **Follow your series** on the Suggestions page, which lists your series that are still going (a book out in the last 4 years, or one announced; up to 25 checked per build, the ones you added lately first, re-releases not counted).

The followed series are under **Series you follow** on the Wanted page, with **Stop following** (books already listed stay). Books Audible lists in the series without a number are added too (1.35.0), so a series that isn't numbered, such as a shared universe, works as well; untick **Books without a number too** for a series to get only its numbered books. An unnumbered title is added once it has a release date (Audible keeps undated placeholders for old books), and only once, whichever edition Audible lists first; a number you already have counts as owned, whichever edition; box sets (`1-3`) are still skipped. The search step checks each one every 3 days (up to 400 series per run, with a short pause between lookups), also in dry run (where it only logs what it would add), and new books are notified like missing books (`missing` event). They're kept in `state.json` under `follow`. Series under `watch:` in the config (17.2) are listed there too; they add every book you don't have, old ones included.

### 17.3 Why Prowlarr search was removed (1.7.0)

Up to 1.6.0, shelfkeeper could search your Prowlarr indexers for missing and wanted books and send a release to your download client (**Search** and **Grab**, `settings.prowlarr`, `search.auto_grab`). That was removed in 1.7.0.

shelfkeeper was written with AI help. Some private trackers now forbid AI-written tools from touching their sites in any way: MyAnonamouse's rule 1.7, for example, bans them outright, including indirect use, and accounts that break it are banned permanently. Prowlarr search reached every indexer you had set up, so shelfkeeper could have run searches and fetched .torrent files on such a site on your behalf, under your account. Skipping known sites isn't a safe enough guarantee: tracker rules change, and a site can be added to Prowlarr under any name. So shelfkeeper no longer talks to Prowlarr, indexers or trackers at all, and never adds downloads to your client. Intake still files whatever your client finishes, however you got it.

What changed for you:
- A config with `settings.prowlarr`, or with the old scoring and grab settings under `search:` (`prefer_formats`, `prefer_protocol`, `min_seeders`, `reject_words`, `min_size_mb`, `auto_grab`, `min_score`, `max_searches_per_run`, `max_grabs_per_run`, `grab_timeout_days`), is refused with a message saying so. Delete them, and `PROWLARR_URL` / `PROWLARR_API_KEY` from `.env` and `docker-compose.yml`. Only `want_missing` is left under `search:`.
- The **Search** and **Grab** buttons, the **Prowlarr** card on the Settings tab and **Sent to download** on the History tab are gone, and so are `/api/prowlarr/*` and `POST /api/wanted/search`.
- The wanted list, watching, and missing books all stay; they only read Audible's public catalog. Books that were *downloading* (grabbed) become *wanted* again, and are marked *in the library* once intake files them.
- The `grab` notification is no longer sent; an `events:` list that still names it is accepted.
- shelfkeeper never adds downloads to a client any more: it only reads the intake category and, after an import, tags or moves the download.

If you want automatic searching, use a tool that you have checked against your trackers' rules yourself, and point its downloads at the intake category: intake files them as before.

### 17.4 Release calendar (1.18.0)

The **Calendar** page, under Downloads in the menu, shows every book on the wanted list on its release day (Audible's date), coloured the way Sonarr and Radarr colour episodes and films:

| Colour | Means |
|---|---|
| blue | not out yet |
| red | out, but not in the library yet |
| green | in the library |
| grey, struck through | skipped |

- **Month** (the default) shows the month as a grid of weeks; **Week** shows one week with each book's author, series and status; **Year** shows twelve small months with each release day coloured (red wins over blue, blue over green), and clicking a month opens it. **‹** and **›** step through the weeks, months or years and **Today** goes back. The view you pick is remembered in your browser.
- The line above the calendar counts the period's books by status and names the next book to come out.
- On a phone, the week and month are shown as a list of days.
- Books without a release date (added by hand, for example) aren't on the calendar.

**In your phone's calendar.** Under **Settings → Connections**, add a **Calendar app** connection and subscribe to the address it shows (`…/api/wanted/calendar.ics?key=sk_...`): Google Calendar (*Other calendars → From URL*), Apple Calendar (*File → New Calendar Subscription*), Outlook (*Add calendar → Subscribe from web*), Thunderbird (*New Calendar → On the Network*). Each book is an all-day event on its release day; books out but not in the library yet start with ●, books in the library with ✓, and skipped books are left out. Calendar apps fetch it every few hours. Google and Outlook fetch it from their own servers, so they need the address shelfkeeper has on the internet (through your reverse proxy); Apple Calendar and Thunderbird can use your home address while you're at home. The key in the address only opens this feed and can't change anything; **Remove** the connection to cut it off.


---

## 18. Ebooks (Calibre-Web Automated)

> **In short:** checks an ebook library for problems, and passes finished ebook downloads on to it. Skip this if you only have audiobooks.

shelfkeeper can look after an ebook library too: a **Calibre library run by [Calibre-Web Automated](https://github.com/crocodilestick/Calibre-Web-Automated) (CWA)**. Audiobookshelf isn't involved, so this is its own section of the config, `ebooks:`, beside `libraries:`.

**CWA stays the only program that writes the library.** shelfkeeper reads `metadata.db` (once per run, read-only, into memory) and never writes to the library folder; mount it read-only. Downloads go to CWA through its **ingest folder**, the way you would add a book by hand, and CWA imports, converts and fixes them with its own settings.

```yaml
ebooks:
  library: /ebooks                  # the Calibre library folder (the one with metadata.db), mounted read-only
  ingest_folder: /cwa-ingest        # CWA's ingest folder (only needed for intake)
  cwa_url: https://books.example.com   # optional: links the books on the Ebooks page to CWA
  checks: true                      # the library checks (default true); or { ignore_folders: [Comics] }
  intake:
    client: { type: qbittorrent, url: "${CLIENT_URL}", api_key: "${CLIENT_API_KEY}" }
    category: ebooks                # the download client's category for ebooks (default ebooks)
    path_map: { /data/torrents: /downloads }
    mode: hardlink                  # hardlink (default; copies across file systems) or copy
    formats: [epub, kepub, azw3, mobi, azw, pdf, fb2, cbz, cbr, docx, rtf, txt]  # preferred first
    add_formats: true               # a book you have gets a format it lacks (an EPUB for a PDF-only book)
    settle_minutes: 5
    interval_minutes: 10
    max_per_run: 20
    after_import: { category: seeding, tags: [shelfkeeper] }
```

In `docker-compose.yml`, mount the library read-only, and the ingest folder (the host folder CWA has as `/cwa-book-ingest`):

```yaml
    volumes:
      - /srv/books:/ebooks:ro                # CWA's /calibre-library
      - /srv/data:/data                      # holds both downloads/ and cwa-ingest/
```

with `ingest_folder: /data/cwa-ingest` and `path_map: { /data/torrents: /data/downloads }` (your client's path on the left). Hardlinks only work inside a single mount, so mount one parent folder that holds both the downloads and the ingest folder; with two separate mounts every book is copied instead (that works too, it just uses the space twice until CWA deletes its copy, which is a moment later).

### 18.1 The Ebooks page and the library checks

The **ebooks** step runs in the scheduled run (or on its own times with `settings.step_schedules: { ebooks: "05:00" }`), and **Check library now** on the Ebooks page runs it on its own. It only reads. The page shows the books, authors and formats, and these lists:

- **Dead entries**: Calibre lists the book, but none of its files are on disk.
- **Missing formats**: one of a book's formats is gone; the others are there.
- **Files not in Calibre**: book files in the library folder that Calibre doesn't list (left behind by a delete, or copied in by hand). Put them in CWA's ingest folder to add them, or delete them. Folders starting with a dot and `ignore_folders` are skipped.
- **Duplicates**: books with the same title and first author (initials and order don't matter: *Tolkien, J.R.R.* = *J. R. R. Tolkien*). Merge them in CWA if they're the same book.
- **No author**: no author, or *Unknown*.
- **File-name titles**: titles that look like a file name (underscores, `.pdf`, `%20`, *Microsoft Word - …*).

Fix what they find in CWA; the lists update on the next check. With `cwa_url`, each book links to its page in CWA.

### 18.2 Ebook downloads (intake)

Downloads that need your answer are at the top of the Ebooks page, under **Waiting for review** (1.39.0).

Ebook downloads go in their own category (`ebooks` by default), checked with the audiobook downloads (the shorter `interval_minutes` wins). A download is taken once the client says it's finished, the files are complete and nothing changed for `settle_minutes`, as in section 7. Then, for each book in it (one file per book: the first of `formats` it has):

1. **Who and what**: the title and author come from the EPUB's own metadata, otherwise from the file name: *Author - Title*, *Author - Series 02 - Title* or *Title - Author* (the side that is an author in your library, or looks like a name, is the author).
2. **Already in the library?** Same title, and an author in common.
   - Not there: the file goes to CWA as a new book.
   - There, and the download has a format the book lacks (with `add_formats`): it is added to that book, through CWA's own *add format* instruction (a `.cwa.json` file beside it).
   - There, with nothing new: nothing is handed over, and the download **waits for review** on the Ebooks page: **Keep library copy** (finish the download with `after_import`), **Check again**, or **Ignore**.
3. **Into the ingest folder**: hardlinked (or copied) as `<name>.part`, checked, then renamed, so CWA never picks up half a file. CWA imports it and deletes its own copy; your download, still seeding, is never touched (CWA converts and fixes books in its own temporary folder).
4. **Finish the download**: `after_import` tags and category, as in section 7.

The Ebooks page lists **Pending ebook downloads** and every **Ebook download** with what became of each book. Imports and reviews are notified like audiobook ones. In dry run nothing is handed over; the log says what would be.

Notes:
- CWA decides the final title, author and format (its own conversion and metadata settings, and its Hardcover lookups). What shelfkeeper read is only used to spot books you already have.
- The ingest folder must be the one CWA watches. Hardlinking needs it in the same mount as the downloads (see above); otherwise each book is copied.
- shelfkeeper never searches for or downloads books, never logs in to a store and never removes DRM.
- Ebook covers can be chosen from your artwork folders on the Covers & artwork page (11.1); they are changed through CWA.
