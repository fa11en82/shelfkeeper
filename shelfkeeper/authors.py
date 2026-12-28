"""Author rules for books with more than one author (libraries.<name>.authors).

One set of rules, used in three places:
  - metadata cleanup: the author list in Audiobookshelf (roles taken out, main author first)
  - folder correction: which author folder a book goes in ({author} in the templates)
  - intake and bulk import: where a new book is filed

    authors:
      drop_roles: [translator, illustrator, foreword, introduction, afterword, editor]  # "Ingrid Wolf - translator"
      main_author: library          # first: as listed; library: the co-author you collect most
      never_main: [Dirk Maggs]      # adapters, illustrators... never the main author when others are listed
      primary: { Terry Maggert: J.N. Chaney }   # when both are listed, the second one leads
      teams:                        # these authors together get one shared folder
        - [Sharon Lee, Steve Miller]
      team_join: " & "              # "Sharon Lee & Steve Miller"
      anthology: { min_authors: 5, folder: Anthologies }
      unclear: review               # main_author: library and no co-author stands out: review (the
                                    # _unorganized folder, until you decide) or first (first-listed)
      keep_current: true            # a book already in one of its authors' folders (or in a folder named
                                    # for all of them) keeps that author as the lead and stays there
      franchises:                   # folders that hold one franchise, whoever wrote the book (1.15.0):
        Star Wars Saga: [Star Wars] #   a book in the folder is never moved out of it (nor inside it); a new
        Marvel Graphic Audio: []    #   download (intake, bulk import) goes there when its series or title
                                    #   has one of the words, or an author is one ('Marvel')

Order of the rules: a franchise folder, then a team's folder, then the anthology folder, then primary pairs, then the folder
the book is in now (keep_current), then main_author / never_main. never_main always applies.
"""
import re
from collections import Counter

ROLE_RE = re.compile(r"\s+[-–—]\s+([A-Za-z][A-Za-z /&,]*)$")
KNOWN_ROLES = ("translator", "illustrator", "foreword", "introduction", "afterword", "editor", "producer",
               "adaptation", "adapter", "creator", "contributor", "narrator", "editor introduction")
DEFAULT_ANTHOLOGY_FOLDER = "Anthologies"
FOLDER_SPLIT = re.compile(r"\s*(?:,|&|\band\b|;)\s*", re.I)


def folder_key(name):
    """Spelling-proof key for a folder name: 'J. N. Chaney' = 'J.N. Chaney', 'Chugong' = 'Chu-Gong'."""
    from .intake import _fold
    return re.sub(r"[^a-z0-9]", "", _fold(str(name or "")).lower())


def existing_tops(books):
    """The library's author folders as they are spelled now, by folder_key."""
    tops = {}
    for b in books or []:
        top = _top(getattr(b, "rel_path", ""))
        if top:
            tops.setdefault(folder_key(top), top)
    return tops


def _key(name):
    from .intake import norm_person          # late import: intake imports a lot
    return norm_person(name)


def _top(rel_path):
    """The author folder of a book's relative path, or None when it sits straight in the library folder."""
    p = (rel_path or "").strip("/")
    return p.split("/")[0] if "/" in p else None


def role_of(name):
    """'Ingrid Wolf - translator' -> ('Ingrid Wolf', 'translator'); 'Neil Gaiman' -> ('Neil Gaiman', None)"""
    m = ROLE_RE.search(name or "")
    if not m:
        return name, None
    return name[:m.start()].strip(), m.group(1).strip().lower()


class AuthorRules:
    def __init__(self, cfg, books=None, folders=None):
        """books: every book of the library (counts how often each person appears and which people
        have a folder of their own); folders: names of existing author folders (intake/bulk)."""
        cfg = cfg or {}
        self.cfg = cfg
        self.drop_roles = {str(r).lower() for r in cfg.get("drop_roles") or []}
        self.main = cfg.get("main_author", "first")
        self.never = {_key(n) for n in cfg.get("never_main") or []}
        self.primary = {_key(k): _key(v) for k, v in (cfg.get("primary") or {}).items()}
        self.teams = [[str(n) for n in t] for t in cfg.get("teams") or []]
        self.team_keys = [frozenset(_key(n) for n in t) for t in self.teams]
        self.join = str(cfg.get("team_join", " & "))
        a = cfg.get("anthology")
        self.anthology = None
        if a:
            a = a if isinstance(a, dict) else {}
            self.anthology = (int(a.get("min_authors", 4)), str(a.get("folder", DEFAULT_ANTHOLOGY_FOLDER)))
        self.unclear_mode = cfg.get("unclear", "review")
        self.keep_current = bool(cfg.get("keep_current", True))
        self.franchises = {}            # folder_key -> (folder name, [matcher words])
        for folder, words in (cfg.get("franchises") or {}).items():
            self.franchises[folder_key(folder)] = (str(folder), [str(w) for w in words or []])
        self.count = Counter()
        self.own = Counter({_key(f): 1 for f in folders or []})   # person -> books in a folder of their own
        for b in books or []:
            for n in self.strip(b.authors):
                self.count[_key(role_of(n)[0])] += 1
            top = _top(b.rel_path)
            if top:
                self.own[_key(top)] += 1
        self.tops = existing_tops(books)
        self.here = None                # the folder of the book being looked at (doesn't count for itself)
        self.here_name = None

    @property
    def active(self):
        return bool(self.drop_roles or self.main == "library" or self.never or self.primary
                    or self.teams or self.anthology or self.franchises)

    # --------------------------------------------------------- franchises --
    def franchise_of(self, book):
        """The franchise folder a library book sits in (as the library spells it), or None. Such a book
        stays where it is: the folder step doesn't move it, and it never waits for review."""
        top = _top(getattr(book, "rel_path", ""))
        if not top or folder_key(top) not in self.franchises:
            return None
        return top

    def franchise_for(self, authors=(), series=(), titles=()):
        """The franchise folder a NEW book (intake, bulk import) goes to: one of its series names or
        titles has one of the franchise's words, or one of its authors is one. Existing tops keep
        their spelling. None when no franchise fits."""
        people = {_key(role_of(a)[0]) for a in authors or [] if a}
        texts = [str(t) for t in list(series or []) + list(titles or []) if t]
        for fk, (folder, words) in self.franchises.items():
            for w in words:
                pat = re.compile(r"(?<![A-Za-z0-9])" + re.escape(w) + r"(?![A-Za-z0-9])", re.I)
                if _key(w) in people or any(pat.search(t) for t in texts):
                    return self.tops.get(fk, folder)
        return None

    # -------------------------------------------------------------- list --
    def strip(self, names):
        """Names without the roles in drop_roles ('X - translator' goes; 'X - editor' stays unless listed)."""
        out = []
        for n in names or []:
            base, role = role_of(n)
            # 'editor/translator', 'editor & translator': dropped when any part is a role to drop
            if role and set(re.split(r"\s*[/&,]\s*", role)) & self.drop_roles:
                continue
            out.append(n)
        return out or list(names or [])          # never leave a book with no author at all

    def _score(self, name):
        k = _key(role_of(name)[0])
        own = self.own[k] - (1 if self.here is not None and k == self.here else 0)
        return (k not in self.never, role_of(name)[1] is None, own > 0, self.count[k])

    def for_book(self, book):
        """Judge this book without counting the folder it sits in now as evidence."""
        top = _top(getattr(book, "rel_path", ""))
        self.here = _key(top) if top else None
        rel = (getattr(book, "rel_path", "") or "").strip("/")
        # keep_current looks at the author folder, or, for a book folder straight in the library
        # folder, at its own name ('Douglas Adams' holding Last Chance to See)
        self.here_name = top or (rel if rel and "/" not in rel else None)
        return self

    def _current(self, names):
        """keep_current: -> ('one', index) when the book sits in the folder of one of these authors,
        ('all', folder) when the folder names all of them ('A, B' / 'A & B'), else None."""
        if not self.keep_current or not self.here_name or len(names) < 2:
            return None
        keys = [_key(role_of(n)[0]) for n in names]
        hk = _key(self.here_name)
        if hk in keys:
            i = keys.index(hk)
            if keys[i] in self.never and any(k not in self.never for k in keys):
                return None                                   # never_main still wins
            return "one", i
        parts = {_key(p) for p in FOLDER_SPLIT.split(self.here_name) if p.strip()}
        if len(parts) >= 2 and parts == set(keys):
            return "all", self.here_name
        return None

    def _primary_lead(self, keys):
        for k in keys:                                        # primary: { minor: main }
            target = self.primary.get(k)
            if target and target in keys:
                return keys.index(target)
        return None

    def unclear(self, names):
        """True when main_author is 'library' and no co-author stands out: no primary rule, team or
        anthology applies, and the top two have the same standing (both or neither have a folder of
        their own, and as many books). With unclear: review the book waits in the review folder."""
        if self.main != "library" or self.unclear_mode != "review":
            return False
        if self.here is not None and folder_key(self.here_name or "") in self.franchises:
            return False                                      # a franchise book is never unclear
        names = self.strip(names)
        if len(names) < 2 or self.special_folder(names):
            return False
        keys = [_key(role_of(n)[0]) for n in names]
        if self._primary_lead(keys) is not None or self._current(names):
            return False
        scores = sorted((self._score(n) for n in names), reverse=True)
        return scores[0] == scores[1]

    def order(self, names):
        """The author list as it should be: roles dropped, main author first. Others keep their order.
        An unclear lead (see unclear()) keeps the order as listed."""
        names = self.strip(names)
        if len(names) < 2 or self.unclear(names):
            return names
        keys = [_key(role_of(n)[0]) for n in names]
        lead = self._primary_lead(keys)
        cur = self._current(names) if lead is None else None
        if cur and cur[0] == "one":
            lead = cur[1]
        elif cur:
            return names                                      # a folder for all of them: as listed
        if lead is None and (self.main == "library" or self.never):
            best = max(range(len(names)), key=lambda i: (self._score(names[i]), -i))
            if self.main == "library":
                lead = best if self._score(names[best]) > self._score(names[0]) else 0
            elif keys[0] in self.never:                       # only never_main: first one not in it
                lead = next((i for i, k in enumerate(keys) if k not in self.never), 0)
        if not lead:
            return names
        return [names[lead]] + names[:lead] + names[lead + 1:]

    # ------------------------------------------------------------ folder --
    def special_folder(self, names):
        """A team's shared folder or the anthology folder for this author list, else None."""
        names = self.strip(names)
        keys = frozenset(_key(role_of(n)[0]) for n in names)
        for team, tk in zip(self.teams, self.team_keys):
            if keys == tk:
                return self.join.join(team)
        if self.anthology and len(names) >= self.anthology[0]:
            return self.anthology[1]
        return None

    def pair_lead(self, names):
        """The author a primary pair puts in the lead for this author list, else None."""
        names = self.strip(names)
        lead = self._primary_lead([_key(role_of(n)[0]) for n in names])
        return None if lead is None else role_of(names[lead])[0]

    def folder_author(self, names):
        """What {author} is in a folder template for a book with these authors; None when the lead
        is unclear (the book goes to the review folder)."""
        if self.here_name and folder_key(self.here_name) in self.franchises and self.here is not None:
            return self.here_name                             # for_book() of a book in a franchise folder
        special = self.special_folder(names)
        if special:
            return special
        if self._primary_lead([_key(role_of(n)[0]) for n in self.strip(names)]) is None:
            cur = self._current(self.strip(names))
            if cur and cur[0] == "all":
                return cur[1]
        if self.unclear(names):
            return None
        ordered = self.order(names)
        return role_of(ordered[0])[0] if ordered else ""


def check(cfg, where):
    """Config validation for libraries.<name>.authors; raises ValueError with a message."""
    allowed = {"drop_roles", "main_author", "never_main", "primary", "teams", "team_join", "anthology", "unclear",
               "keep_current", "franchises"}
    bad = set(cfg) - allowed
    if bad:
        raise ValueError(f"{where}: unknown key(s) {', '.join(sorted(bad))} (use {' '.join(sorted(allowed))})")
    if cfg.get("main_author", "first") not in ("first", "library"):
        raise ValueError(f"{where}.main_author: 'first' (as listed) or 'library' (the co-author you collect most)")
    if cfg.get("unclear", "review") not in ("review", "first"):
        raise ValueError(f"{where}.unclear: 'review' (wait in the review folder) or 'first' (first-listed author)")
    if cfg.get("primary") is not None and not isinstance(cfg["primary"], dict):
        raise ValueError(f"{where}.primary: pairs like 'Terry Maggert: J.N. Chaney'")
    for t in cfg.get("teams") or []:
        if not isinstance(t, list) or len(t) < 2:
            raise ValueError(f"{where}.teams: each team is a list of 2 or more names")
    fr = cfg.get("franchises")
    if fr is not None and (not isinstance(fr, dict) or not all(isinstance(v, list) or v is None for v in fr.values())):
        raise ValueError(f"{where}.franchises: folder names with a list of words, like 'Star Wars Saga: [Star Wars]'")
    if "keep_current" in cfg and not isinstance(cfg["keep_current"], bool):
        raise ValueError(f"{where}.keep_current: true or false")
    a = cfg.get("anthology")
    if a not in (None, False, True) and not (isinstance(a, dict) and set(a) <= {"min_authors", "folder"}):
        raise ValueError(f"{where}.anthology: true, or {{ min_authors: 4, folder: Anthologies }}")
    if isinstance(a, dict) and int(a.get("min_authors", 4)) < 2:
        raise ValueError(f"{where}.anthology.min_authors: 2 or more")
