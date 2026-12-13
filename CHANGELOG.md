# Changelog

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
