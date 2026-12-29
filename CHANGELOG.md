# Changelog

## 1.40.0 (not released yet)

- **Covers without a store's banner.** Some stores print a yellow banner across the corner of their covers. shelfkeeper can now look for the same cover without it, at Apple Books and in Audible's other stores. You get the publisher's own picture, not a retouched one, and only when it's the same picture. Without one, the cover stays as it is.
- **You choose.** **Store banners on new covers** on the Covers page: **Leave them on** (the default) or **Use the cover without a banner, if there is one**. An image you upload is never changed. (`store_banners:` under `settings:`, `keep` or `replace`.)
- **Remove banner** and **Remove the banner from all …** do it for covers you already have. **Remove** under **Covers set here** puts the old cover back. You no longer need an image service of your own (`artwork_filter_url`) for this; with one set, it's only used when no cover without a banner exists.
- **No ASIN is better than a wrong one.** **Fix metadata** used to let Audiobookshelf search by title when no Audible edition was as long as your files, and that took the first result: often the abridged edition, sometimes another book. Now such a book stays without an ASIN. (With `length_check: false`, or for a book whose length isn't known, nothing changes.)
- **Two books of one franchise are no longer mixed up.** *Star Wars: Choices of One* could be taken for *Star Wars: Specter of the Past*, because both start with "Star Wars" and are about equally long. What comes after the colon now has to fit too, for downloads, the bulk import and Fix metadata.

## 1.39.2 (2026-12-27)

- **A `primary` pair decides the folder of a new book too.** With `Terry Maggert: J.N. Chaney`, a new download or bulk import by both now goes in J.N. Chaney's folder. Until now the pair only set the order of the authors, and the book could get a folder named for both. **Fix folders** already did it right.

## 1.39.1 (2026-12-27)

- **A book is never put inside another book's folder.** When the first book of a series has the same name as the series, its folder looked like the series folder, and the second book was planned inside it. Audiobookshelf would then show the two as one book. A folder with audio files right in it now counts as a book, and the new book gets its own folder next to it. This goes for downloads and for the bulk import.

## 1.39.0 (2026-12-27)

- **Audiobooks without your own artwork**, a new list on the Covers page: every audiobook that still has the cover that came with it or from a store, newest first, with a search box. **Upload image…**, **Find online…** and **Pick from my artwork…** work as they do for a new download. Your image becomes the cover and is protected.
- **Look for store banners** checks each of those covers for a store's banner across the corner and lists the ones that have it. After the first time only new and changed covers are looked at.
- **Clean cover** and **Clean all with a banner** send the cover a book has now through your own image service (`settings.artwork_filter_url`) and set the result as a protected cover. The buttons only show when that setting is there. A cover the service leaves as it is isn't touched, and **Remove** puts the old cover back.
- **What waits for you is at the top, on every page.** Downloads, Metadata, Folders, Covers and Ebooks move the list that needs your answer to the top of the page and show how many are waiting. The Overview page starts with **Waiting for you**, and the menu shows the number next to each page.
- Ebook downloads that need your answer have their own **Waiting for review** list on the Ebooks page.
- Setting a cover while a run is busy no longer fails: it's done when the run is finished.
- Pages fit a phone screen again: a long path or button no longer makes the Overview, Downloads, Covers and Runs pages wider than the screen.

## 1.38.0 (2026-12-27)

- **The bulk import finds the right Audible edition too.** Each book in the scanned folder gets the same check as a download: title, author, volume number and length have to fit, and the stores of the US, Canada, the UK and Australia are tried in turn. Until now a book could be filed under another book's title because only the author matched.
- **You see the result before you import.** Each row shows ✅ with the edition and its store, or ⚠️ when none fits. A book whose closest edition has another length isn't ticked by itself.
- **ASIN and chapter names after a bulk import**, as for downloads. What a book already has is left alone.
- The scan shows how many books it has checked. It uses the library's `match:` settings under `intake:`, or their defaults.

## 1.37.1 (2026-12-27)

- **What waits for you is at the top of the Downloads page.** **Add your artwork?** and **Waiting for review** now come first, and each is shown only while something waits for your answer. Once you've answered the artwork question, the book moves to **Pending downloads** until it's imported.

## 1.37.0 (2026-12-27)

- **Your own artwork in the bulk import.** Each book found has an **Artwork…** button with the same choices as the Downloads page: upload an image, find one online, or pick one from your artwork folders. The row shows the image you chose, and you can change or remove it until you import the book. Once Audiobookshelf has scanned the new book, your image becomes its cover and is protected.

## 1.36.0 (2026-12-27)

- **Imports find the right Audible edition.** Before a download is imported, its length is compared with Audible's. When the US store has no edition of that length, the stores of Canada, the UK and Australia are checked too. An edition is only used when title, author, volume number and length all fit. (New `match:` under `intake:`, on by default.)
- **ASIN and chapter names after the import.** Once Audiobookshelf has scanned the new book, it gets the edition's ASIN, and chapters that only count (`001`, `Chapter 12`) get their real names. The chapter times stay as they are in your file. An ASIN or chapter names a book already has are left alone.
- **The volume number counts.** A title search could file `Some Series 201` as `Some Series 303`. An edition with another volume number is now refused.
- **Add your artwork before the import.** With `ask_artwork: true` a finished download waits on the Downloads page until you upload an image, find one online, pick one from your artwork folders or choose **No custom artwork**. Your image becomes the cover and is protected.
- **Find artwork online**, on the Downloads page and under Match by hand on the Covers page: covers made by the r/AudiobookCovers community (through audiobookcovers.com), the publisher's cover from Apple Books, and Audible, with their real sizes. Click one and the full-size image is saved in your artwork folder and set as the cover. You can also paste a link to an image.
- **You can change a custom cover in Audiobookshelf.** Until now the next run put the earlier custom cover back. Now a cover you pick there is kept, and protected from then on. A cover that a match (the store's) or a scan (the one in the audio files) brings in is still undone.
- **`--check-imports DAYS`** shows which edition and chapter names fit the books you imported lately. It changes nothing unless you add `--apply`.
- `settings.artwork_filter_url`: an optional service of your own that may change each downloaded image before it's saved.

## 1.35.2 (2026-12-27)

- **No more false `ABS can't read` alerts for podcasts.** When Audiobookshelf deletes an old podcast episode to make room for a new one, its scan can log that file as missing. shelfkeeper left such files out only if it could see the podcast folder itself. Now it leaves them out either way. Damaged files are still reported.

## 1.35.1 (2026-12-27)

- **Finished downloads on a network share are no longer missed.** Sometimes a server keeps an old view of a shared folder and doesn't see a download that has just arrived, so it stayed at `not in the download folder yet` for a long time. shelfkeeper now lists the folder again before it says that, which makes the new files show up. This works for audiobooks and ebooks.

## 1.35.0 (2026-12-27)

- **Follow books without a number.** A followed series adds only numbered books, so new books Audible lists without one were missed, and a series with no numbers at all (such as a shared universe) never added anything. Those are now added too, for every followed series, once they have a release date. To get only the numbered books of a series, untick **Books without a number too** for it under **Series you follow** on the Wanted page.
- **No more other editions of books you have.** A followed series no longer puts a book on the wanted list when you own that number of the series, or the same book under a longer or shorter title (`Dark Journey` and `Dark Journey: Legends (Unabridged)`).
- **Following hundreds of series is gentle on Audible.** The search step pauses between lookups, checks up to 400 followed series per run (the longest unchecked first; the rest on the next run), and stops early when Audible doesn't answer.

## 1.34.1 (2026-12-24)

- **Clearer Audiobookshelf errors.** Instead of raw connection messages, the log says what to check: `can't reach Audiobookshelf at ...` (the address), `Audiobookshelf refused the API key` (the token), `didn't allow this` (the user's access) or `didn't answer within N seconds` (the timeout).
- **No run on the very first start.** When shelfkeeper has just written the example config, it waits for you to set it up and click **Run**, instead of starting a run that can only fail. Later starts follow `run_on_start` as before.
- **Login passwords need at least 8 characters** (was 6) when you create or change one. Existing passwords keep working.
- Releases are published only after the smoke test passes (a fresh-install start, the login account and the example config).

## 1.34.0 (2026-12-22)

- **Merge watch list.** A book whose m4b merge failed goes on a watch list, shown on the Statistics page (book, when, tries, why). Every run looks at it first: a book that Audiobookshelf now shows as one audio file was merged after all and is cleared; the others are tried again before new books once `retry_failed_days` has passed.
- **Scan watch: no more alerts for files that are gone.** The original files of a book shelfkeeper just merged were reported as "ABS can't read" ("No such file or directory") while ABS rescanned. Those are now left out, and so is any such report for a file that's no longer in its library folder. Open reports like that are dropped quietly.

## 1.33.1 (2026-12-21)

- **Covers page: the book's title is above its images** (Matched artwork and Match by hand), so it's clear at a glance which book an image is for. Titles take two lines at most (the full title on hover), so the images still line up across a row.

## 1.33.0 (2026-12-21)

- **Pending folder for artwork sources** (`pending:`, with Rename on apply; also on the Covers page). A subfolder for images waiting for a book: they're scanned and matched as usual, and once one is assigned it's renamed to its book (`Author - Title [ASIN]`) and moved up into the source folder. Set cover assigns it, and so does setting it as the cover by hand in Audiobookshelf or CWA: the next scan notices and moves it. The folder is made at the next scan if it's missing.

## 1.32.1 (2026-12-21)

- **Covers page: current and proposed images line up.** The proposed image's file name moved from under the image to below the book's title and author (Matched artwork and Match by hand), so a long name no longer pushes one image lower than the other.

## 1.32.0 (2026-12-21)

- **Compare the cover you have with the proposed one.** Matched artwork shows the pixel size and file size of both the current cover and the proposed image, the larger marked in green (Match by hand too). The scan compares each matched image with the book's cover: one that already is the cover (the same file, or the same picture saved again, such as a cover uploaded in Audiobookshelf or CWA by hand) goes under the new **In use** filter instead of To review; the same picture at another size, and any other image for a book whose cover is already from the source (an **alternate**), are offered for review with a note, so a better image added later can be compared side by side.

## 1.31.0 (2026-12-21)

- **Rename artwork to its book when applied** (per artwork source: **Rename on apply** on the Covers & artwork page, or `rename: true`). When you set an image as an audiobook's cover, by hand or from the matches, the image in the source folder is renamed to `Author - Title [ASIN]` (`Author - Title` without an ASIN), so the next scan matches it exactly. Exact copies of it (same bytes, any name, including one already under that name) are moved to the source's `_duplicates` folder, which scans skip, so the same artwork isn't offered twice; a different image already under the name is kept and the new one gets ` (2)`. Nothing is deleted. Needs the folder mounted read-write; on a read-only one the cover is still set and the log says so.

## 1.30.0 (2026-12-21)

- **Merge several books at once** (`files.merge_m4b.parallel`, with `method: local`). ffmpeg's AAC encoder uses about one CPU core, so merging one book at a time left most of the machine idle. `parallel: 2` merges two books side by side (about twice as fast on a 4-core machine); up to 8. Each book is still built, checked and recorded on its own, and a failed book doesn't stop the others. The default stays 1.

## 1.29.0 (2026-12-21)

- **Statistics page** (in the menu under System): each Audiobookshelf library's books, authors, narrators, series, genres, length and size, how many books are one file, matched and with a cover, books added per month, top authors, narrators, series and genres, the longest and largest books; listening across every user (per day for the last 30 days, the most listened books, a row per user); podcast libraries; the ebook library (formats and their size, covers, ISBNs, ratings, top authors, series and tags); disk space; and what shelfkeeper has done. Read in the background and kept for 30 minutes. `GET /api/stats` for scripts.
- **Merge to m4b with shelfkeeper's own ffmpeg** (`files.merge_m4b.method: local`). Audiobookshelf's Merge into M4B always re-encodes and keeps every original in its cache, which on a big library is slow and fills the disk ABS's metadata is on. With `method: local` shelfkeeper does the merge itself, with the converter intake already uses: books that are already AAC are joined without re-encoding (a minute or two instead of a full encode), the rest are encoded to AAC at the source's bitrate (capped at `bitrate`), and ABS only rescans the result. Tracks keep ABS's order, chapters are ABS's own when they cover the book, and the cover and tags come from ABS. Nothing in the book's folder changes until the new file has been built under a hidden name and its length checked; then the original audio files are deleted (`originals: delete`, the default) or moved to a folder you name (`originals: /some/folder`). ABS's rescan is checked afterwards as before. `method: abs` stays the default.

## 1.28.0 (2026-12-21)

- **A login for the web UI.** The web UI now has a login page with **Remember me** (30 days) and a log-out button, set up in the new **Settings → General → Security**: *Authentication* Forms (login page), Basic (browser pop-up) or None (external, for when a proxy in front already asks for a login), and *Authentication required* Enabled or **Disabled for local addresses** (devices on your own network get in without logging in; through a reverse proxy every forwarded address must be local too, so the internet never counts). The username and password are set there (saving needs your current password); the password is kept only as a salted hash in `config/state/auth.json`, and changing it logs out every other browser. On first start the web UI asks you to create the account. After 5 failed logins in a row an address has to wait (30 seconds, doubling, at most 15 minutes), and failed logins are logged.
- **Existing setups keep working:** `WEBUI_USER` and `WEBUI_PASSWORD` stay the account, now with the login page instead of the browser pop-up, until you save the Security settings once, which moves the account into shelfkeeper. New setups don't need them.
- **Screenshots** of the web UI in the README and on the wiki's home page, taken from a demo library of public-domain classics.
- **Docs:** a new *Security and remote access* page (wiki, and section 4.1 of the guide). shelfkeeper is best run locally; if you give it web access, it is strongly recommended that you protect it (a VPN, or a reverse proxy with HTTPS and its own login, with shelfkeeper's login kept on).

## 1.27.0 (2026-12-21)

- **Alerts for files Audiobookshelf can't read.** When Audiobookshelf's scanner can't read an audio file (a damaged download, or a tag its ffmpeg rejects, such as an empty tag or a broken chapter list), it logs an error and leaves the book out of the library without telling anyone. Every run, the 10-minute download check included, now reads Audiobookshelf's log and sends a new notification type, **ABS can't read a file** (`unreadable`), the first time a file is reported, with its path and Audiobookshelf's reason, and a follow-up once Audiobookshelf reads it or the file is gone. It's on for agents without their own `events:` list; tick it for the others in Settings → Notifications (on Discord it can have its own channel, `webhook_unreadable`). Switch it off with *Unreadable-file alerts* in Settings → General (`settings.scan_watch`). It needs an admin API key.

## 1.26.2 (2026-12-18)

- **Your collections lists universe collections too**, as a third kind (*Universe*, by series) beside hand-picked and rule collections, with their book count and **Delete** (stop keeping it; the collections step removes it from Audiobookshelf). They're still made from the universe section below and filled by their series.
- **Merge to m4b waits for Audiobookshelf's rescan before checking the result.** After a merge, Audiobookshelf rescans the book and, while it does, reports no audio files; shelfkeeper checked straight away, so a good merge could be logged as "ABS still sees 0 audio files after the merge" and marked failed. It now checks every 10 seconds until Audiobookshelf sees one file, for up to `rescan_wait_minutes` (default 10), and only then compares the number of files and the length.

## 1.26.1 (2026-12-18)

- **Series names with a comma stay whole.** Audiobookshelf sends a book's series as one line ("Warhammer 40,000 #3, Ciaphas Cain #1"), and shelfkeeper split it at every comma, so "Warhammer 40,000" became "Warhammer 40" and "000", and "Memory, Sorrow & Thorn" became "Memory" and "Sorrow & Thorn". The line is now split against Audiobookshelf's own list of series names (without it, a comma between digits is kept as a thousands comma). This fixes universe suggestions, collection rules, folder names and everything else that reads a book's series.
- **Universe collections that overlap are joined into one.** One that's part of a bigger one ("Discworld: For Kids" in Discworld) or the same one under another name ("Dune Saga" and "The Dune Sequence", "Realm" and "Realms of the Elderlings") is folded into the one with more series (then the older); its series go to the one kept and its Audiobookshelf collection is removed. Suggestions no longer offer one that's already part of a collection you made, or that has the name of one of your own collections.
- **The Overview showed Collections as Off** when all your collections were made on the Collections page (hand-picked, rule and universe collections) and config.yml had no `collections:` or `dynamic_collections:` rules, though the collections step ran and kept them. It now shows the step's real state.
- **A universe collection takes in the series it's named after** (the Sword of Truth books in *Sword of Truth*, not only Chainfire and Richard and Kahlan), as its suggestion already counted.

## 1.26.0 (2026-12-16)

- **Rule groups, like qui's.** The rule editor on the Collections page builds groups that match **all**, **any** or **none** of their conditions, with groups inside groups (stored as `all`, `any` and `not: {any: …}`).
- **New rule types:** `finished` (true/false: listened to the end by the Audiobookshelf user of shelfkeeper's API token), `series_number`, `series_number_min`, `series_number_max` (the book's number in any of its series) and `added_after` (a date: added to the library on or after that day).
- **Turn a hand-picked collection into a rule collection** (Edit → *Turn into a rule collection…*): the same Audiobookshelf collection carries on, filled by the rules. One you made in Audiobookshelf stays adopted, so removing the rule never deletes it.
- Buttons never wrap onto several lines (the universe collections' **Remove** button was squeezed to two letters a line).
- **`sync_mode: append` remembers what it added:** a book the rule put in that you remove in Audiobookshelf stays out (before, it was added back on the next run).

## 1.25.0 (2026-12-16)

- **Discord: each notification type can go to its own channel.** The Discord agent takes `webhook_import`, `webhook_review`, `webhook_error`, `webhook_run` and `webhook_missing` (the *Webhook for …* fields in Settings → Notifications); a type without one uses `webhook`. **Test** sends one message to each webhook.
- **Discord's bot shows the shelfkeeper icon** when no `avatar_url` is set (`docs/icon-256.png`).

## 1.24.1 (2026-12-16)

- **The Dry run switch in the top bar now switches dry run for everything**: scheduled runs, the download check and every action in the web UI. It's `settings.dry_run` itself, saved in config.yml at once (turning it off asks first), and **Settings → General** shows the same switch. Before, it only covered actions started in the web UI and wasn't saved, so it looked off while scheduled runs stayed in dry run. Bulk import's own Dry run tick starts as the setting says.
- **Intake: a book is no longer refused when Audiobookshelf touches it mid-copy.** The temporary folder a book is copied into is now hidden (`.<name>.shelfkeeper-partial`), so Audiobookshelf's scanner doesn't take it for a new book (it ignores dot folders), and the check compares each copied file with its source, so a file something else adds (a cover) doesn't fail the copy. Before, Audiobookshelf could add a cover to the half-copied folder, the size check failed, and an entry for the temporary folder was left behind as missing.

## 1.24.0 (2026-12-16)

- **Your collections** on the **Collections** page: keep collections from the web UI, not only in config.yml. See the guide, section 10.2.
  - **Your Audiobookshelf collections are imported** to edit here (every one no rule makes). Changes made in ABS still count: both sides are merged at each sync.
  - **New collection**: hand-picked books, found by searching your library; add, remove, reorder, rename.
  - **New rule collection**: conditions (author, series, genre, narrator, length, year, added… is / is not / contains / regex), all or any, sort, limits; **Preview** before saving. Made by the collections step like config rules.
  - **+ Collection** on the **Wanted** list and **Suggestions**: books not in the library yet wait and join when they arrive.
  - **Delete** (from ABS too) or **Forget** (leave it in ABS, stop keeping it here).
- The collections step syncs your collections after the rule collections.
- API: `/api/lists`, `/api/lists/books`, `/save`, `/add`, `/edit`, `/delete`, `/import`, `/api/collections/preview`.

## 1.23.0 (2026-12-16)

- **Artwork sources** on the **Covers & artwork** page (was Covers): folders of cover images (a local disk, or a NAS share mounted on the host) to choose covers from, for your audiobooks **and your ebooks**. Add them on the page or under `settings.artwork_sources`. See the guide, section 11.1.
  - **Scan sources** matches every image to your books: by ASIN or ISBN in the name, otherwise by title and author (`Author - Title`, `Title - Author`, `Author/Title/cover.jpg`).
  - **Matched artwork**: the cover now next to the proposed one, with **Set cover**, **Dismiss** and **Set selected covers**; filters for audiobooks/ebooks, title and state.
  - **Match by hand**: pick any image and any book.
  - **Covers set here**, with **Remove** to put back the cover from before.
  - Audiobook covers go into the asset folder (so the covers step keeps them, with overlays). Ebook covers are changed through CWA (new `ebooks.cwa_username` / `cwa_password`), every other field sent back unchanged; the earlier cover is kept.
- Nothing changes for existing setups: without `artwork_sources` the page shows only how to add one.
- API: `/api/artwork`, `/api/artwork/scan`, `/apply`, `/remove`, `/dismiss`, `/books`, `/images`, `/image`, `/cover/...`, `PUT /api/artwork/sources`.

## 1.22.0 (2026-12-16)

- **Ebooks**: a new `ebooks:` section for a Calibre library run by Calibre-Web Automated (CWA), and an **Ebooks** page. CWA stays the only writer of the library: shelfkeeper reads `metadata.db` read-only. See the guide, section 18.
  - **Library checks** (the new **ebooks** step, in the scheduled run or **Check library now**): dead entries, missing formats, book files Calibre doesn't list, duplicates, books without an author, and titles that are file names.
  - **Ebook downloads**: a download client category (`ebooks`) handed to CWA's ingest folder, hardlinked under a temporary name and then renamed. A book you have gets a format it lacks (through CWA's add-format instruction); a book you have with nothing new waits for review (**Keep library copy**, **Check again**, **Ignore**). Notified like audiobook imports.
  - The Overview page has an **Ebooks** row.
- API: `GET /api/ebooks`, `GET /api/ebooks/pending`, `POST /api/ebooks/resolve`.

## 1.21.0 (2026-12-14)

- **Settings → Backups**: back up `config.yml` now, download it or `config.yml.bak`, automatic backups every day, week or month at your time (keeping the newest N, skipped when nothing changed), and restore from a backup or a file (checked first; the current config is backed up before).
- **The Config tab moved** to **Settings → Config file**; the menu no longer has it (old `#config` links still open it).
- **What's new**: after an update, the web UI shows what changed since you last opened it (also under Settings → About → This version).
- Follow your series: books Audible lists as 2200-01-01 show as *announced, no date yet* and stay off the calendar.
- Suggested collections: a part of a bigger universe (Discworld: For Kids) is no longer suggested on its own, the same series in another order (Pern [chronological order]) counts once, and universes you already have a collection for in Audiobookshelf aren't suggested.

## 1.20.0 (2026-12-14)

- **Follow a series**: its future releases go on the wanted list by themselves (released on or after the day you followed it, or announced), checked every 3 days and notified. **Want series** now shows a bar with **Also add future releases automatically**; the Wanted page lists **Series you follow** with **Stop following**.
- **Suggestions → Follow your series**: your series that are still going (a book in the last 4 years, or one announced), with **Follow** and **Dismiss**.
- **Collections page**:
  - **Suggested collections**: series universes, like The Cosmere for Mistborn and The Stormlight Archive. **Create collection** keeps a collection of every book of those series, and it takes in new books and series of the universe by itself.
  - **Collections in Audiobookshelf**: every collection in your libraries, including your own, with who made it and a filter.
- **Search bars** have a clear (×) button inside, on the right (Escape clears too).
- **Log page → Verbose**: debug logging from the web UI, for troubleshooting; turns itself off after 24 hours.

## 1.19.0 (2026-12-14)

- **Suggestions page** replaces Missing books (`/#missing` still opens it), with **Want** and **Dismiss** on every book:
  - **Continue your series**: the next books of your series you don't have and haven't put on the wanted list, with **Want all** per series.
  - **Listeners also enjoyed**: Audible's similar titles for your recent downloads and newest books, ranked by how many of your books point to them (recent downloads count most) and by your top genres and authors. Each shows the genres that matched and which of your books it came from.
  - **More from your authors**: the authors you have the most books by, and their books you don't have yet (anthologies and introduction credits left out), with **Want all** per author.
  - Rebuilt once a day by the missing step (also in dry run: it only reads Audible's catalog), or with **Rebuild suggestions**. Dismissed books stay away until **Show dismissed again**.
- API: `GET /api/suggestions`, `POST /api/suggestions/refresh`, `/dismiss`, `/undismiss`.

## 1.18.0 (2026-12-14)

- **Calendar page** (in the menu under Downloads): the wanted list on a release calendar, like Sonarr's and Radarr's.
  - **Week**, **Month** (the default) and **Year** views; **‹ ›** and **Today** to move; the view you pick is remembered. In the year view a click on a month opens it. On a phone, week and month become a list of days.
  - Colour-coded: **blue** not out yet, **red** out but not in the library, **green** in the library, **grey** skipped. A line above counts the period's books and names the next one out.
- **The calendar in your phone's calendar app**: a new **Calendar app** type under **Settings → Connections** gives a subscription address (`/api/wanted/calendar.ics?key=…`) for Google Calendar, Apple Calendar, Outlook or Thunderbird. Each wanted book is an all-day event on its release day (✓ in the library, ● out but not in the library yet). A calendar key is always read-only and works only for this feed.
- **Want series** in **Find a book**: a book that's part of a series gets a button that lists the whole series and offers the books you don't have and haven't listed, after a confirmation. A book in several series (such as *The Mistborn Saga* and *The Cosmere*) has one button per series; **Back to results** returns to the search.
- API: `GET /api/wanted/calendar.ics`; `GET /api/wanted/search` results have `series_asin` and `series_list`, and `by=series&series=<ASIN>` lists one series.

## 1.17.0 (2026-12-13)

- **Settings → Connections** replaces the API tokens tab: the apps that connect to shelfkeeper, each with its own key, an app type, and when it last connected (green dot: in the last day); **Remove** cuts one off.
  - Adding a **Homepage**, **Home Assistant** or **Uptime Kuma** connection shows a ready-to-paste example with your address and the key (a customapi widget, a rest sensor, a JSON-query monitor). Read-only is ticked for them.
  - The **API** card below lists how to send the key and the main endpoints. `/#connections` opens the tab.
  - New `GET /api/summary`: status, problems and counts as flat values, for dashboards and monitors.

## 1.16.0 (2026-12-13)

- **Downloads page: Pending downloads.** What your download client has in the intake category that isn't in the library yet, updated every 15 seconds: progress, speed and time left while it downloads; **stalled** or **error** when it's stuck; **waiting** (not synced here yet, still syncing, settling) and **ready** (goes in on the next download check) once it's finished.
  - Works with every client: qBittorrent, Transmission, Deluge and rTorrent report progress, state and time left; SABnzbd and NZBGet now show their queue as well as their history.
  - API: `GET /api/intake/pending`.

## 1.15.0 (2026-12-13)

- **Franchise folders** (`authors.franchises`): a folder that holds one franchise, whoever wrote each book (`Star Wars Saga`, `Marvel Graphic Audio`), works like its own anthology folder.
  - Its books are never moved out of it, nor reorganized inside it, and never wait for review. Before, the author rules filed them by author: on a real library, **Author fixes** wanted to take 25 books out of two franchise folders, and the folder step would have taken all 168 out if pointed at them.
  - New downloads (intake, bulk import) go there when their series or title contains one of the franchise's words, or an author is one: `Star Wars Saga: [Star Wars]`. Books already in an author's folder stay there.
  - Author lists in Audiobookshelf are still tidied for these books.

## 1.14.2 (2026-12-13)

- **Notifications** is no longer in the menu twice: it's only under **Settings** (Settings → Notifications). Its green/red dot is now next to **Settings**, and the Overview card still opens it.

## 1.14.1 (2026-12-13)

- **Find a book**, series search: a book in two matching series (such as a series and its dramatized edition) is listed once.

## 1.14.0 (2026-12-13)

- **Wanted page: Find a book.** Search Audible's catalog by **title**, **author** or **series**, see what you already have and what's already listed, and choose what goes on the wanted list: **Want** for one book, **Want all shown** for the rest of a series or an author's books. Nothing is added until you choose. The old title/author form is still there, folded under **Not on Audible? Add a book by hand**.
  - Searches the library's Audible region and language (`audible_region` and `language` from its `watch:` or `missing:` section; default `us`, English). Podcasts, translations and abridged editions with an unabridged one are left out.
  - The **Library** list (which of your configured libraries the book is for) now has a label and is explained on the page and in the guide.
- API: `GET /api/wanted/search`; `POST /api/wanted` also takes `{"books": [...]}` to add several at once.

## 1.13.1 (2026-12-13)

- **Match suggestions only offer an edition in the book's language** (English when Audiobookshelf has none). Audible's UK store also sells German, Italian and Spanish editions of English books, and 4 of 42 suggestions on a real library were translations.

## 1.13.0 (2026-12-13)

- **New web UI layout: a menu on the left with a page per function**: Downloads (intake), Metadata, Folders, Files, Collections, Covers, Missing books, Wanted, Bulk import, Notifications, then Runs & jobs, Log, Config and Settings. Each page has its own address (`/#metadata`).
- **The Overview page** (the new start page) shows only status:
  - Audiobookshelf (reachable or not), the config (valid, dry run or live), and what's running.
  - A card per function: **green** when it works with no error in the last 24 hours, **red** when it has one (with the latest error), **grey** when it isn't set up. Counts show what's waiting for you (downloads to review, match suggestions, books in the review folder, wanted books…). Click a card to open its page.
  - The same coloured dots in the menu.
- Each function page starts with its status, its recent errors with **Clear errors**, and **Run … now** for steps that run on their own. What was on the Dashboard and the History tab moved to the page it belongs to: Needs review is split into **Waiting for review** (Downloads) and **Review folder** (Folders); Match suggestions, Fix metadata and No match found are on Metadata; Fix folders, Folder moves and Undo moves on Folders; and so on.
- The **Dry run** switch moved to the top bar and applies to every manual action.
- Errors are kept per function in `config/state/errors.json` for 7 days. API: `GET /api/overview`, `POST /api/overview/clear`.

## 1.12.0 (2026-12-13)

- **A wrong match is only suggested, never replaced on its own** (changes 1.11.0). When a book's Audible length is more than 5 minutes from its files, the edition that fits is saved as a suggestion and shown on the Dashboard under **Match suggestions**: book, the current edition and its length, the suggested edition with its narrators and length. **Apply** or **Dismiss** each one, or select several (or all) and apply or dismiss them together. Applying matches the book to that edition with its details replaced; it follows the Dry run switch. Dismissed suggestions aren't made again until you point Fix metadata at the book.
- Suggestions are kept in `state/match-suggestions.json` and are found on a dry run too (finding one changes nothing in Audiobookshelf).
- API: `POST /api/metadata/suggestions/apply` and `/dismiss` (`{"ids": [...]}` or `"all"`); `GET /api/state` lists `match_suggestions`.

## 1.11.0 (2026-12-13)

- **Matching only corrects a match that's wrong or missing** (`metadata.match.length_check`, on by default). Shelfkeeper compares the length Audible gives for a book's ASIN with the length of its files. Within 5 minutes (`tolerance_minutes`) the match is right and the book is left alone, even when you point at it. Further off, it's matched to the Audible edition whose length fits, or left as it is when none does. A book with no ASIN, or one no Audible region knows, counts as not matched. Lengths come from Audible's public catalog, 50 books a request, cached 30 days in `state/runtimes.json`.
- **Missing details** also lists books matched to an edition of the wrong length.
- **Enrich looks up an ISBN only for books with no ASIN** (`isbn_with_asin: true` for every book).
- Enrich matching is stricter:
  - A result must be the same book, not one sharing the part before a colon. `Star Wars: Die letzte Prophezeiung` was taken for `Star Wars: New Jedi Order: Edge of Victory II: Rebirth`.
  - An English book never gets a translation (a result listing only other languages' ISBNs) or a non-English ISBN.
  - The author's own book comes before a retelling crediting them further down (Wishbone's *Legend of Sleepy Hollow*).
  - A series named after the book itself (`David Copperfield #1`) isn't used.
- Audible search results now carry the edition's length.

## 1.10.0 (2026-12-13)

- **New notification agents**, matching the ones Seerr and the *arr apps offer: **Email** (SMTP with STARTTLS, SSL or none), **Gotify**, **LunaSea**, **Pushbullet**, **Slack** and **Telegram** (with topics and silent sends), next to Discord, ntfy, Pushover, Apprise and webhooks. Discord can send embeds with an avatar; webhooks take an `auth_header` and a JSON `payload` template (`{{event}}`, `{{subject}}`, `{{message}}`, `{{lines}}`). Every agent can be switched off with `enabled: false` and keeps its settings.
- **A new Settings page** with four sections, in the style of Seerr's settings:
  - **General**: dry run, run times, run on start and the ABS timeout as switches and fields, saved into `settings:` in config.yml without touching the rest of the file (comments included; previous version in `config.yml.bak`). Appearance is here too.
  - **Notifications**: a page per agent with an **Enable agent** switch, its settings, the notification types it gets, **Save changes**, **Test** (before saving) and **Remove**; **Test all saved agents** below.
  - **API tokens** and **About** (version, config file, links).
- API: `GET /api/settings`, `PUT /api/settings/general`, `PUT /api/settings/notifications`, and `POST /api/notify/test` takes an unsaved `{target}`.
- Test-all only counts enabled agents.

## 1.9.8 (2026-12-13)

- Documentation: **what's required and what's optional**. The guide's *Before you start* lists everything shelfkeeper needs to run (Audiobookshelf 2.x and an API key, Docker, the config and library folders) and every optional service with what it adds and what it needs (download clients or a watch folder, sync tools, Audible's catalog, ABS's metadata providers, Hardcover, Open Library, notifications, a reverse proxy). Short version in the README.
- Intake was tested live end to end with qBittorrent on a seedbox, synced home: title-named folders, the download untouched, the torrent moved to another category with its tags kept.

## 1.9.7 (2026-12-13)

- Intake book folder names drop `(Unabridged)`, `(Abridged)` and `[ASIN]` from the title (`Dirk Gently's Holistic Detective Agency꞉ Dirk Gently, Book 1`, not `… (Unabridged)`).

## 1.9.6 (2026-12-13)

- **Intake names the book's folder after its title** (`intake.folder_name: title`, the new default): Audible's title, else the files' album tag, else the download name cleaned of the author, `[ASIN]`, bitrate and the like. `Blessed by Death_ An Archmage's Second Life [B0HBHZX2QN].m4b` → `Euterpe/Blessed by Death꞉ An Archmage's Second Life`. Only the library folder is named this way; the download is never renamed or changed. `folder_name: download` keeps the old behaviour. Bulk import uses the same naming.

## 1.9.5 (2026-12-13)

- **Fix (1.9.4): moving a book folder named after its author** (`Douglas Adams` → `Douglas Adams/Last Chance to See`) moved the folder's sub-folders too. Now only the book's own files move; sub-folders stay where they are. Those sub-folders are usually other books, which ABS doesn't see while they sit inside a book's folder: after the move they show up in ABS as books of their own.

## 1.9.4 (2026-12-13)

- **Conflict review: keep the better copy.** When folder correction finds a book's folder already taken, the second copy waits in the review folder as before; **Needs review** now has **Compare…**, which shows both copies (length, bitrate, codec, channels, files, size) with a suggestion (a much shorter copy looks incomplete; otherwise the higher bitrate). **Keep this copy** replaces the library copy; **Keep library copy** removes the review copy (ABS entry and files). Command line: `--conflicts` and `--resolve-conflict PATH --keep new|old`. API: `GET /api/folders/conflicts/compare?id=`, `POST /api/folders/conflicts/resolve`.
- **Fix: a book folder named after its author** (`Douglas Adams`, holding *Last Chance to See*) is now moved into `Douglas Adams/Last Chance to See` instead of being skipped ("target is inside the current folder"). Undo handles it too.

## 1.9.3 (2026-12-13)

- **Folder moves are checked in ABS.** After moving folders, shelfkeeper waits for ABS's library scan to finish (instead of a fixed 60 seconds), checks that every moved book is at its new folder, and removes the old entry when ABS left one behind as "missing" next to a re-added copy (files untouched). Books not confirmed are reported and left alone; other missing books aren't touched. Works the same from the Dashboard's **Fix folders** and `--folder`. New `folders.verify_minutes` (default 30); `scan_wait_seconds` is no longer used and can be removed.

## 1.9.2 (2026-12-12)

- **Books keep the author folder you filed them under** (`authors.keep_current`, on by default): a co-authored book that's already in one of its authors' folders (or a folder named for all of them) keeps that author as the lead and stays put, instead of moving to the co-author with the most books. A book folder straight in the library folder that's named after one of its authors counts too (`Douglas Adams` holding *Last Chance to See* → `Douglas Adams/Last Chance to See`). Series and franchise folders aren't author folders, so their books are still filed by the rules. `never_main` and `primary` still win.
- **Fix: folder correction reuses the author folder you already have**, whatever its spelling (`J. N. Chaney` vs `J.N. Chaney`, `Chugong` vs `Chu-Gong`), instead of making a second folder for the same person. This applied without an `authors` section too.
- **Author fixes** lists only real changes: books whose authors stay the same and that stay in their folder are no longer listed.
- The example's anthology threshold is now 5 authors (4 caught one author's books with a few co-writers).

## 1.9.1 (2026-12-12)

- **Bulk import can convert to one m4b** too: **Convert to one m4b** on the Import tab (ticked at first), or `"convert": true` in `POST /api/import/run`. It works like intake's conversion, with the library's `intake.convert` settings; rows that would be converted say `→ one m4b`.

## 1.9.0 (2026-12-12)

**Intake converts to one m4b with chapters** (`intake.convert`, on by default; guide 7.5, **One m4b with chapters**)
- A download that isn't a single `.m4b` (several mp3/m4b/m4a files, one mp3, flac, opus...) becomes one new `.m4b` in the library. AAC sources are joined without re-encoding; others are encoded to AAC at the source's bitrate (at most `bitrate`, default 128k).
- Chapters: the release's own (shifted across files), else Audible's for the book's ASIN through ABS's chapter lookup, trying `regions` (default us, ca, uk, au) and only when the runtime matches within `tolerance_seconds` (also with Audible's intro/outro branding trimmed), else one per file. `chapters: audible` prefers Audible's.
- Title, authors and cover are written into the m4b; its length is checked before the book appears. On any failure the book is imported as it is, with the reason in the log, History and notification.
- The download's own files are untouched, so it keeps seeding. A single `.m4b` download is still hardlinked.
- The image now includes ffmpeg (Debian's package), so it's larger: about 210 MB to download instead of about 50 MB.

**Docs:** step-by-step category setup for every download client, how to make downloads land in the category automatically, and what existing users should do with the downloads they already have (guide 7.2).

**Upgrading:** intake now converts by default. Set `intake.convert: false` to keep importing the files as they are.

## 1.8.0 (2026-12-12)

**Hardlink is the default for intake and bulk import** (guide 7.5)
- `intake.mode` now defaults to `hardlink` (was `copy`), and bulk import's **Hardlink** option is selected first. The library gets the book, the download keeps seeding, and nothing is stored twice. Where a link isn't possible (different file systems or separate container mounts), it copies, as before, and says so once in the log.
- Each import records whether it was linked (`linked` in the import history).

**Embedding skips hardlinked books** (`files.embed_metadata.skip_hardlinked`, default `true`; guide 9.2)
- ABS's Embed metadata writes the new tags into the existing file, which for a hardlinked book is also the seeding download: the torrent would fail its check. shelfkeeper now skips such books while any file still has another link, and embeds them once the download is gone. Without the library mounted, it goes by what intake recorded.

**Upgrading:** a config that sets `mode:` keeps it. Without `mode:`, new imports are hardlinked: put the download folder and the library in one container mount (guide 7.5), or set `mode: copy` to keep copying. Don't use ABS's own **Embed metadata** on books that are still seeding.

## 1.7.0 (2026-12-12)

**Prowlarr search and grabbing removed**

shelfkeeper was written with AI help. Some private trackers now forbid AI-written tools from touching their sites in any way: MyAnonamouse's rule 1.7, for example, bans them outright, including indirect use, and accounts that break it are banned permanently. Prowlarr search reached every indexer you had set up, so shelfkeeper could have run searches and fetched .torrent files on such a site on your behalf, under your account. Skipping known sites isn't a safe enough guarantee: tracker rules change, and a site can be added to Prowlarr under any name. So shelfkeeper no longer talks to Prowlarr, indexers or trackers at all, and never adds downloads to your client. Intake still files whatever your client finishes, however you got it.

- Gone: `settings.prowlarr`; the **Search** and **Grab** buttons (History and Wanted tabs) and the search window; the **Prowlarr** card (Settings tab); **Sent to download** (History tab); `/api/prowlarr/test`, `/api/prowlarr/search`, `/api/prowlarr/grab` and `POST /api/wanted/search`; the `grab` notification; adding downloads to a download client.
- Kept: the wanted list, watching series and authors, missing books (Audible's public catalog only), and intake, which still files whatever lands in its category.
- The search step now only keeps the wanted list up to date. Books that were *downloading* go back to *wanted*.

**Upgrading:** a config with `settings.prowlarr`, or with `search:` settings other than `want_missing` (`prefer_formats`, `prefer_protocol`, `min_seeders`, `reject_words`, `min_size_mb`, `auto_grab`, `min_score`, `max_searches_per_run`, `max_grabs_per_run`, `grab_timeout_days`), is refused with a message explaining why: delete them, and `PROWLARR_URL` / `PROWLARR_API_KEY` from `.env` and `docker-compose.yml`. `grab` in a notification's `events:` is accepted and ignored. See guide 17.3.

## 1.6.0 (2026-12-12)

**Filling in what Audible doesn't have** (`metadata.enrich`, guide 6.1)
- ISBN (a print edition's ISBN-13, English editions first for English books), original publication year (as a `First published YYYY` tag by default, or as the year) and series (only for books with none), from **Hardcover** (your own token, scope `read:catalog`) and **Open Library** (needs `contact_email`; only for books you point at). Only empty fields are filled, and only when the title and an author agree.
- Each source is used within its own rules: rate limits, identification, no bulk downloads. Google Books (its terms forbid keeping copies) and Goodreads (no API) aren't offered.

**Square covers** (`metadata.match.square_covers`, guide 6.2)
- A cover a match brings in that isn't square is made square: the whole cover on a blurred, darkened copy of itself (`pad`, default), the centre square (`crop`), or left alone (`false`). Covers a match didn't change are never touched.

**Co-author rules** (`libraries.<name>.authors`, guide 6.3)
- `drop_roles`: take translators, illustrators, foreword writers and the like out of the author list.
- `main_author: library`: the co-author with a folder of their own / the most books leads, not whoever is listed first. `never_main` for adapters and the like.
- `primary`: pairs such as `Terry Maggert: J.N. Chaney` (when both are listed, the second leads).
- `teams`: regular teams share one folder (`Sharon Lee & Steve Miller`).
- `anthology`: books with many authors go in one folder (`Anthologies`).
- `unclear: review`: when no co-author stands out, the book waits in the review folder instead of being guessed.
- The same rules apply to the author list in ABS (metadata cleanup), the author folder (folder correction), and intake / bulk import. Without an `authors` section nothing changes.
- Dashboard **Fix metadata → Author fixes** (and `GET /api/authors/changes`) lists every book the rules would change.

**Review folder** (`folders.review_folder`, default `_unorganized`; guide 8)
- Folder correction no longer skips or guesses when it needs you: books with no author, an unclear co-author lead, or a target folder another book already has go to the review folder and are listed under Dashboard **Needs review** (**Fix folder…**, **Dismiss**; `POST /api/folders/review/dismiss`). Nothing is merged or overwritten.
- Books with no author went to an `Unknown Author` folder before; they now go to the review folder.

**MyAnonamouse support removed**
- MAM's rule 1.7 doesn't allow tools written with AI help to use its site or API, and shelfkeeper is one. Intake no longer reads authors from MAM, and Prowlarr searches skip a MyAnonamouse indexer (in 1.7.0 Prowlarr search was removed altogether).
- **Upgrading:** a config with `intake.mam` is refused with a message: delete it (and `MAM_ID` from `.env`). Intake keeps using Audible and the files' own tags.

## 1.5.0 (2026-12-12)

**Metadata only for the books you point it at.** Matching and cleanup no longer run on every book on a schedule.

- New `metadata.scope`: `selected` (default) updates only the books you name; `library` checks every book, as before.
- Dashboard **Fix metadata**: list book folders, **Preview**, then **Update**. **Missing details** fills in the books missing what `when_missing` lists (an ASIN by default).
- `--book PATH` on the command line (repeatable, implies `--only metadata`).
- API: `books` in `POST /api/run`, and `GET /api/metadata/needs-match`.
- A book you point at is matched even if nothing is missing or it was matched before. `override_details` / `override_cover` still decide what may be replaced.
- `settings.step_schedules` now defaults to `{ metadata: manual, folders: manual }`.

**Upgrading:** nothing to change in the config. Books that intake files are no longer matched on their own: use **Missing details** now and then, or set `metadata.scope: library` (plus `step_schedules: { metadata: run }` to keep it in the main run).

## 1.4.0 (2026-12-12)

**Folder correction only for the folders you point it at.**

- New `folders.scope`: `selected` (default) or `library` (every book, as before).
- Dashboard **Fix folders** with **No author folder**, `--folder PATH`, `folders` in `POST /api/run`, `GET /api/folders/no-author`.
- `settings.step_schedules` accepts `manual` (only when you start it) and `run` (stays in the main run); folders is `manual` by default.

## 1.3.0 (2026-12-11)

Notifications, audio file tools (merge into m4b, embed metadata), bulk import, missing books in your series, the Jobs list, API tokens, Prowlarr search and the wanted list, watching series and authors.

## 1.2.0 and earlier

See the [git history](https://github.com/fa11en82/shelfkeeper/commits/main).
