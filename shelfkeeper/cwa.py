"""Calibre-Web Automated (CWA): change a book's cover the way its web page does.

CWA has no cover-only endpoint: its book editor sends every field together, and a field left out is
cleared. So shelfkeeper does what your browser does when you open *Edit metadata*, pick a cover and
press *Save*: it reads the edit form, sends every field back exactly as CWA filled it in, and adds
the cover file. Nothing else about the book changes. CWA stays the only program that writes the
library. The CWA user needs the *Edit* permission.
"""
import html.parser
import logging
import re

import requests

log = logging.getLogger("shelfkeeper.artwork")


class CWAError(Exception):
    pass


class _Form(html.parser.HTMLParser):
    """The fields of one <form> (by id or action), as the browser would send them."""

    def __init__(self, want):
        super().__init__(convert_charrefs=True)
        self.want = want
        self.depth = 0                      # >0 while inside the wanted form
        self.fields = []                    # [(name, value)]
        self.files = []                     # names of file inputs
        self._select = None                 # (name, multiple, [selected values], first value)
        self._option = None
        self._textarea = None
        self.found = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            if self.depth:
                self.depth += 1
            elif self.want(a):
                self.depth, self.found = 1, True
            return
        if not self.depth:
            return
        name = a.get("name")
        if tag == "input" and name and "disabled" not in a:
            typ = (a.get("type") or "text").lower()
            if typ == "file":
                self.files.append(name)
            elif typ in ("checkbox", "radio"):
                if "checked" in a:
                    self.fields.append((name, a.get("value", "on")))
            elif typ not in ("submit", "button", "image", "reset"):
                self.fields.append((name, a.get("value", "")))
        elif tag == "textarea" and name and "disabled" not in a:
            self._textarea = [name, ""]
        elif tag == "select" and name and "disabled" not in a:
            self._select = [name, "multiple" in a, [], None]
        elif tag == "option" and self._select is not None:
            self._option = [a.get("value"), "selected" in a, ""]

    def handle_data(self, data):
        if self._textarea is not None:
            self._textarea[1] += data
        if self._option is not None:
            self._option[2] += data

    def handle_endtag(self, tag):
        if tag == "form" and self.depth:
            self.depth -= 1
        elif tag == "textarea" and self._textarea is not None:
            v = self._textarea[1]
            self.fields.append((self._textarea[0], v[1:] if v.startswith("\n") else v))   # browsers drop one leading newline
            self._textarea = None
        elif tag == "option" and self._option is not None:
            self._close_option()
        elif tag == "select" and self._select is not None:
            if self._option is not None:
                self._close_option()
            name, multiple, chosen, first = self._select
            if not chosen and not multiple and first is not None:
                chosen = [first]                    # a single select sends its first option when none is selected
            self.fields += [(name, v) for v in chosen]
            self._select = None

    def _close_option(self):
        value, selected, text = self._option
        value = text.strip() if value is None else value
        if self._select[3] is None:
            self._select[3] = value
        if selected:
            self._select[2].append(value)
        self._option = None


def _csrf(text):
    m = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', text) or re.search(r'value="([^"]+)"[^>]*name="csrf_token"', text)
    return m.group(1) if m else None


class CWA:
    def __init__(self, url, username, password, timeout=60, verify_ssl=True):
        if not (url and username and password):
            raise CWAError("ebooks.cwa_url, cwa_username and cwa_password are needed to change ebook covers")
        self.base = url.rstrip("/")
        self.s = requests.Session()
        self.s.verify = verify_ssl
        self.s.headers["User-Agent"] = "shelfkeeper"
        self.timeout = timeout
        self._login(username, password)

    def _get(self, path):
        try:
            r = self.s.get(self.base + path, timeout=self.timeout)
        except requests.RequestException as e:
            raise CWAError(f"CWA unreachable: {e}") from None
        return r

    def _login(self, username, password):
        r = self._get("/login")
        data = {"username": username, "password": password, "remember_me": "on", "submit": ""}
        tok = _csrf(r.text)
        if tok:
            data["csrf_token"] = tok
        try:
            r = self.s.post(self.base + "/login", data=data, timeout=self.timeout, allow_redirects=True,
                            headers={"Referer": self.base + "/login"})
        except requests.RequestException as e:
            raise CWAError(f"CWA unreachable: {e}") from None
        if r.status_code >= 400 or "/login" in r.url.split("?")[0][-7:] and 'name="password"' in r.text:
            raise CWAError("CWA login failed: check ebooks.cwa_username and cwa_password")

    def edit_form(self, book_id):
        """The edit form's fields [(name, value)] for a book, and its file inputs."""
        r = self._get(f"/admin/book/{int(book_id)}")
        if r.status_code == 404 or f"/admin/book/{int(book_id)}" not in r.url:
            raise CWAError(f"CWA has no editable book {book_id} (the CWA user needs the Edit permission)")
        p = _Form(lambda a: (a.get("action") or "").rstrip("/").endswith(f"/admin/book/{int(book_id)}")
                  or a.get("id") == "book_edit_frm")
        p.feed(r.text)
        if not p.found:
            raise CWAError(f"CWA's edit page for book {book_id} has no edit form (the CWA user needs the Edit permission)")
        if "btn-upload-cover" not in p.files:
            raise CWAError("CWA's edit form has no cover upload (the CWA user needs the Edit and Upload permissions)")
        if not any(n == "title" for n, _ in p.fields):
            raise CWAError(f"CWA's edit form for book {book_id} was not understood (no title field); nothing was sent")
        return p.fields

    def set_cover(self, book_id, data, filename="cover.jpg"):
        """Upload a new cover for a Calibre book, every other field sent back unchanged."""
        fields = self.edit_form(book_id)
        ctype = "image/png" if filename.lower().endswith(".png") else \
            "image/webp" if filename.lower().endswith(".webp") else "image/jpeg"
        try:
            r = self.s.post(f"{self.base}/admin/book/{int(book_id)}", data=fields,
                            files={"btn-upload-cover": (filename, data, ctype)},
                            headers={"Referer": f"{self.base}/admin/book/{int(book_id)}"},
                            timeout=self.timeout, allow_redirects=True)
        except requests.RequestException as e:
            raise CWAError(f"CWA unreachable: {e}") from None
        if r.status_code >= 400:
            raise CWAError(f"CWA refused the cover for book {book_id}: HTTP {r.status_code}")
        m = re.search(r'class="alert[^"]*alert-danger[^"]*"[^>]*>(.*?)</div>', r.text, re.S)
        if m:
            raise CWAError(f"CWA: {re.sub(r'<[^>]+>', '', m.group(1)).strip()[:200]}")
        return True
