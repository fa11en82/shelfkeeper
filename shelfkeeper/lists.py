"""Collections you keep from the web UI (Collections page), next to the rule collections in config.yml.

Hand-picked lists - state.json: lists -> library -> name ->
    {"id": ABS collection id or None, "description": str, "items": [item ids, in order],
     "base": [item ids at the last sync], "pending": [{"asin", "title", "authors", "source", "added"}],
     "imported": bool, "created": epoch}

  * Your collections in Audiobookshelf that no rule makes are imported as lists by the collections step
    (and with **Import from Audiobookshelf**), so you can edit them here. Changes made in ABS still count:
    each sync merges both ways against the last sync (books added or removed in ABS since then are taken
    over, then your edits here are sent).
  * A book that isn't in the library yet (from the Wanted list or Suggestions) waits as pending and is
    added once a book with its ASIN, or its title by the same author, is in the library.
  * Delete removes the collection from Audiobookshelf; Forget stops keeping it here and leaves it in ABS
    (and it isn't imported again).

Rule collections made in the web UI - state.json: ui_rules -> library -> name -> the same keys as a
collection in config.yml (filter, sort, limit, description, minimum_items, sync_mode). They are built
with the config's (a config collection of the same name wins).
"""
import logging
import time

from .api import ABSError
from .intake import norm_text
from .wanted import norm_person

log = logging.getLogger("shelfkeeper.collections")

RULE_KEYS = {"filter", "sort", "limit", "description", "minimum_items", "sync_mode"}


def lists(state_data, lib):
    return state_data.setdefault("lists", {}).setdefault(lib, {})


def ui_rules(state_data, lib):
    return (state_data.get("ui_rules") or {}).get(lib) or {}


def forgotten(state_data, lib):
    return state_data.setdefault("lists_forgotten", {}).setdefault(lib, [])


def new_list(description="", imported=False):
    return {"id": None, "description": description or "", "items": [], "base": [], "pending": [],
            "imported": imported, "created": time.time()}


def check_rule(name, spec, config_error):
    """Validate a rule collection made in the web UI, as config.yml's are."""
    from .config import _check_common
    if not str(name or "").strip():
        raise config_error("give the collection a name")
    if not isinstance(spec, dict):
        raise config_error("expected the collection's settings")
    extra = set(spec) - RULE_KEYS
    if extra:
        raise config_error(f"unknown key(s) {sorted(extra)}; allowed: {sorted(RULE_KEYS)}")
    if not spec.get("filter"):
        raise config_error("a rule collection needs at least one filter")
    _check_common(spec, f"collection '{name}'")
    for k in ("limit", "minimum_items"):
        if spec.get(k) not in (None, "") and (not str(spec[k]).isdigit()):
            raise config_error(f"{k} must be a whole number")


# --------------------------------------------------------------- pending --
def _owned(books):
    asins = {}
    titles = {}
    for b in books:
        if b.asin:
            asins.setdefault(b.asin.upper(), b.id)
        titles.setdefault(norm_text(b.title), []).append((b.id, {norm_person(a) for a in b.authors}))
    return asins, titles


def find_book(entry, owned):
    """The library item id of a pending book, or None."""
    asins, titles = owned[0], owned[1]
    if entry.get("asin") and entry["asin"].upper() in asins:
        return asins[entry["asin"].upper()]
    want = {norm_person(a) for a in entry.get("authors") or []}
    for item_id, by in titles.get(norm_text(entry.get("title") or ""), []):
        if not want or by & want:
            return item_id
    return None


def add_books(lst, books_in, owned):
    """Add books to a list: library items by id, or {asin, title, authors} (pending until they arrive).
    -> (added to items, added as pending)."""
    added = pend = 0
    for b in books_in:
        item_id = b.get("item_id") or find_book(b, owned)
        if item_id:
            if item_id not in lst["items"]:
                lst["items"].append(item_id)
                added += 1
            continue
        key = (b.get("asin") or "").upper() or norm_text(b.get("title") or "")
        if not key or any(((p.get("asin") or "").upper() or norm_text(p.get("title") or "")) == key for p in lst["pending"]):
            continue
        lst["pending"].append({"asin": b.get("asin") or "", "title": b.get("title") or "", "authors": list(b.get("authors") or []),
                               "source": b.get("source") or "", "added": time.time()})
        pend += 1
    return added, pend


def resolve_pending(lib, name, lst, owned):
    still = []
    for p in lst["pending"]:
        item_id = find_book(p, owned)
        if item_id:
            if item_id not in lst["items"]:
                lst["items"].append(item_id)
            log.info("[%s] collection '%s': '%s' is in the library now, added", lib, name, p.get("title"))
        else:
            still.append(p)
    lst["pending"] = still


# ------------------------------------------------------------------ sync --
def _ids(col):
    return [b["id"] if isinstance(b, dict) else b for b in (col or {}).get("books") or []]


def sync_list(api, library, name, lst, existing, owned, dry):
    """Bring one list and its ABS collection together. existing: {name: ABS collection}."""
    lib_id, lib = library["id"], library["name"]
    resolve_pending(lib, name, lst, owned)
    valid = set(owned[2]) if len(owned) > 2 else None
    col = None
    if lst.get("id"):
        col = next((c for c in existing.values() if c["id"] == lst["id"]), None)
    if col is None and name in existing and lst.get("id") is None:
        col = existing[name]                    # made in ABS meanwhile with this name: take it over
    if col is None and lst.get("id"):
        log.warning("[%s] collection '%s' was deleted in Audiobookshelf; it's made again", lib, name)
        lst["id"], lst["base"] = None, []
    mine = [i for i in lst["items"] if valid is None or i in valid]     # books gone from the library drop out
    if col is None:
        lst["items"] = mine
        if not mine:
            return "empty"
        created = api.create_collection(lib_id, name, lst.get("description") or None, mine)
        if not dry:
            lst["id"], lst["base"] = created["id"], list(mine)
        log.info("[%s] %s collection '%s' (%d books)", lib, "would create" if dry else "created", name, len(mine))
        return "created"
    if not dry:
        lst["id"] = col["id"]
    cur = _ids(col)
    base = set(lst.get("base") or [])
    cur_set = set(cur)
    gone_in_abs = base - cur_set
    new_in_abs = [i for i in cur if i not in base]
    final = [i for i in mine if i not in gone_in_abs]
    final += [i for i in new_in_abs if i not in final]
    lst["items"] = final
    to_add = [i for i in final if i not in cur_set]
    fs = set(final)
    to_remove = [i for i in cur if i not in fs]
    changed = False
    if col.get("name") != name:
        api.update_collection(col["id"], col.get("name") or name, new_name=name)
        log.info("[%s] collection '%s' renamed to '%s'", lib, col.get("name"), name)
        changed = True
    if to_add:
        api.add_books(col["id"], name, to_add)
    if to_remove:
        api.remove_books(col["id"], name, to_remove)
    after = [i for i in cur if i in fs] + to_add
    desc = lst.get("description") or ""
    new_desc = desc if desc != (col.get("description") or "") else None
    if after != final or new_desc is not None:
        api.update_collection(col["id"], name, books=final if after != final else None, description=new_desc)
    if to_add or to_remove or after != final or new_desc is not None or changed:
        log.info("[%s] collection '%s': +%d -%d%s%s%s", lib, name, len(to_add), len(to_remove),
                 ", reordered" if after != final else "", ", description" if new_desc is not None else "",
                 " (dry run: not sent)" if dry else "")
        changed = True
    if not dry:
        lst["base"] = list(final)
    return "updated" if changed else "unchanged"


def import_abs(api, library, state_data, rule_names, managed, existing=None):
    """Your ABS collections that no rule makes become lists. -> names imported."""
    lib = library["name"]
    have = lists(state_data, lib)
    skip = set(forgotten(state_data, lib))
    taken = {v.get("id") for v in have.values()}
    out = []
    for c in (existing if existing is not None else {x["name"]: x for x in api.collections(library["id"])}).values():
        n = c.get("name") or ""
        if not n or n in have or n in rule_names or n in skip or c["id"] in taken \
                or (n in managed and not managed[n].get("adopted")):
            continue
        lst = new_list(c.get("description") or "", imported=True)
        lst.update(id=c["id"], items=_ids(c), base=_ids(c))
        have[n] = lst
        managed.pop(n, None)                    # an old adoption by a rule that left the config
        out.append(n)
    if out:
        log.info("[%s] imported %d collection(s) from Audiobookshelf to edit here: %s", lib, len(out), ", ".join(out))
    return out


def sync_lists(api, library, books, state, rule_names, dry, only=None):
    """Import, then sync every list (or the names in `only`) of one library."""
    lib = library["name"]
    managed = state.collections(library["id"])
    existing = {}
    for c in api.collections(library["id"]):
        existing.setdefault(c["name"], c)
    imported = import_abs(api, library, state.data, rule_names, managed, existing)
    if imported and dry:                        # importing changes nothing in ABS: keep it even in dry run
        from .state import State
        fresh = State(state.dir)
        for n in imported:
            lists(fresh.data, lib)[n] = dict(lists(state.data, lib)[n])
            fresh.collections(library["id"]).pop(n, None)
        fresh.save()
    owned = (*_owned(books), {b.id for b in books})
    stats = {}
    for name, lst in list(lists(state.data, lib).items()):
        if only is not None and name not in only:
            continue
        if name in rule_names:
            log.warning("[%s] collection '%s' is also a rule collection; the rule wins, the list is left alone", lib, name)
            continue
        try:
            r = sync_list(api, library, name, lst, existing, owned, dry)
            stats[r] = stats.get(r, 0) + 1
        except ABSError as e:
            log.error("[%s] collection '%s': %s", lib, name, e)
            stats["errors"] = stats.get("errors", 0) + 1
    if stats:
        log.info("[%s] your collections: %s", lib, ", ".join(f"{k} {v}" for k, v in sorted(stats.items())))
    return stats
