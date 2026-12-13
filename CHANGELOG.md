# Changelog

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
- MAM's rule 1.7 doesn't allow tools written with AI help to use its site or API, and shelfkeeper is one. Intake no longer reads authors from MAM, and Prowlarr searches skip a MyAnonamouse indexer.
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
