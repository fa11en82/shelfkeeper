"""Find cover artwork online, in the best resolution each place has, and save it in your artwork folder.

Places (PROVIDERS; adding one is a function that returns rows):
  archive   audiobookcovers.com, the archive of the community's covers from r/AudiobookCovers (original files)
  apple     the publisher's own cover, as Apple Books has it
  audible   Audible's cover for the edition
and any link you paste: an image, or a page that names its image (a publisher's book page, an image host).

Reddit itself isn't searched: it doesn't allow automated reading without a key it has approved.
"""
import html
import io
import ipaddress
import logging
import os
import re
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urljoin, urlparse

import requests

from .finish import MAX_IMAGE, image_ext
from .intake import AUDIBLE_HOSTS, _overlap, _same_title, norm_text, split_authors

log = logging.getLogger("shelfkeeper.onlineart")

UA = {"User-Agent": "shelfkeeper"}
ARCHIVE = "https://audiobookcovers.com"
ARCHIVE_IMG = "https://images.audiobookcovers.com"
HEAD = 400_000                                       # enough of a file to read its width and height
_cache, _lock = {}, threading.Lock()


# ------------------------------------------------------------ downloading --
def _public(url):
    """Raises ValueError unless url is http(s) on a public address: a pasted link must not reach your own network."""
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError("that isn't a web link")
    try:
        addrs = {i[4][0] for i in socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80))}
    except OSError:
        raise ValueError(f"can't find {u.hostname}") from None
    if not all(ipaddress.ip_address(a.split("%")[0]).is_global for a in addrs):
        raise ValueError("links to addresses on your own network aren't followed")


def _get(url, limit=MAX_IMAGE, partial=False):
    """(bytes, content type, final url). Each redirect is checked too."""
    for _ in range(6):
        _public(url)
        r = requests.get(url, headers={**UA, **({"Range": f"bytes=0-{limit - 1}"} if partial else {})}, timeout=25, stream=True,
                         allow_redirects=False)
        with r:
            if r.is_redirect:
                url = urljoin(url, r.headers["Location"])
                continue
            if r.status_code not in (200, 206):
                raise ValueError(f"{urlparse(url).hostname} answered {r.status_code}")
            data = b""
            for chunk in r.iter_content(1 << 16):
                data += chunk
                if len(data) >= limit:
                    if partial:
                        break
                    raise ValueError("the image is larger than 40 MB")
            total = r.headers.get("Content-Range", "").rpartition("/")[2] or r.headers.get("Content-Length") or ""
            return data, r.headers.get("Content-Type", ""), url, int(total) if total.isdigit() else len(data)
    raise ValueError("too many redirects")


def best_link(url):
    """The full-size address behind some hosts' preview links."""
    u = urlparse(url.strip())
    host = (u.hostname or "").lower()
    if host == "preview.redd.it":                              # Reddit's scaled preview -> the uploaded file
        return "https://i.redd.it/" + u.path.rsplit("-", 1)[-1].lstrip("/")
    if host.endswith("reddit.com") and u.path == "/media":
        return best_link(parse_qs(u.query).get("url", [""])[0])
    if host == "drive.google.com":
        m = re.search(r"/d/([\w-]+)", u.path) or re.search(r"id=([\w-]+)", u.query)
        if m:
            return f"https://drive.google.com/uc?export=download&id={m.group(1)}"
    if host.endswith("media-amazon.com"):                      # ..._SL500_.jpg -> the original
        return re.sub(r"\._[^/]*_(?=\.\w+$)", "", url)
    if host.endswith("mzstatic.com"):
        return re.sub(r"/\d+x\d+\w*(-\d+)?\.(\w+)$", r"/10000x10000bb.\2", url)
    return url.strip()


def fetch(url):
    """The image at a link, or the one a page names as its picture. -> bytes"""
    host = (urlparse(url).hostname or "").lower()
    m = re.match(rf"{re.escape(ARCHIVE)}/images/([0-9a-f-]{{36}})", url.strip())
    if m:
        for ext in ("png", "jpg", "jpeg", "webp"):
            try:
                return fetch(f"{ARCHIVE_IMG}/original/{m.group(1)}.{ext}")
            except ValueError:
                continue
    if host in ("reddit.com", "www.reddit.com", "old.reddit.com", "redd.it") and urlparse(url).path != "/media":
        raise ValueError("Reddit doesn't let programs read its pages. Open the post, then copy the image's own link "
                         "(or the full-resolution link in the post or its comments) and paste that")
    data, kind, final, _ = _get(best_link(url))
    if "html" in kind.lower():
        page = data.decode("utf-8", "replace")
        m = re.search(r'<meta[^>]+(?:property|name)=["\'](?:og:image(?::secure_url)?|twitter:image)["\'][^>]*content=["\']([^"\']+)', page, re.I) \
            or re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]*(?:property|name)=["\']og:image', page, re.I)
        if not m:
            raise ValueError("that page doesn't name an image; copy the image's own link")
        data, kind, _, _ = _get(best_link(urljoin(final, html.unescape(m.group(1)))))
    image_ext(data)
    return data


def has_banner(im):
    """A store's yellow banner ('Only from ...') across the bottom right corner: a diagonal strip, the artwork goes on
    on both sides of it."""
    s = im.convert("RGB").resize((100, 100))
    yellow = lambda x, y: (lambda r, g, b: r > 175 and g > 165 and b < 110 and abs(r - g) < 35)(*s.getpixel((x, y)))
    share = lambda lo, hi: (lambda v: sum(v) / len(v))([yellow(x, y) for y in range(58, 99) for x in range(58, 99) if lo <= x + y <= hi])
    return share(162, 176) > 0.45 and share(140, 154) < 0.35


def _tiny(data):
    from .artsources import _tiny as f
    return f(data)


def _alike(a, b, limit):
    from .artsources import _alike as f
    return f(a, b, limit)


def _facts(row):
    """Adds width, height, size and banner by reading the start of the full image; drops rows that can't be read."""
    from PIL import Image, ImageFile
    for url in row.pop("fulls"):
        try:
            data, _, final, size = _get(url, HEAD, partial=True)
            im = Image.open(io.BytesIO(data))
            row.update(url=url, width=im.width, height=im.height, size=size)
        except Exception:  # noqa: BLE001 - not there under this name, or not an image
            continue
        try:
            small, _, _, _ = _get(row["thumb"], 4 * 2**20)
            row["banner"] = has_banner(Image.open(io.BytesIO(small)))
            row["tiny"] = _tiny(small)
        except Exception:  # noqa: BLE001
            row["banner"] = False
        return row
    return None


# --------------------------------------------------------------- places --
def _this_book(name, title):
    """The same book, not another volume or a longer title: 'Dune' isn't 'Dune Messiah', 201 isn't 203."""
    from .editions import numbers
    name = re.sub(r"\s*[(\[]\s*(un)?abridged\s*[)\]]", "", name or "", flags=re.I)
    core = lambda s: norm_text(re.split(r"[:(\[]", s)[0])
    a, b = numbers(re.split(r"[:(\[]", name)[0]), numbers(re.split(r"[:(\[]", title)[0])
    return a == b and (norm_text(name) == norm_text(title) or core(name) == core(title)
                       or (_same_title(name, title) and abs(len(core(name)) - len(core(title))) <= 3))


def _archive(title, author, asin, region):
    r = requests.get(ARCHIVE + "/search", params={"title": title, "author": author}, headers=UA, timeout=25)
    r.raise_for_status()
    ids = list(dict.fromkeys(re.findall(r'href="/images/([0-9a-f-]{36})"', r.text)))[:18]
    return [{"title": title, "author": author, "page": f"{ARCHIVE}/images/{i}", "thumb": f"{ARCHIVE_IMG}/webp/320/{i}.webp",
             "fulls": [f"{ARCHIVE_IMG}/original/{i}.{e}" for e in ("png", "jpg", "jpeg", "webp")],
             "rank": n // 4} for n, i in enumerate(ids)]        # the archive has no titles, only its own order: best match first


def _apple(title, author, asin, region):
    r = requests.get("https://itunes.apple.com/search", params={"media": "audiobook", "entity": "audiobook", "limit": 12,
                                                                "term": f"{title} {author}".strip()}, headers=UA, timeout=25)
    r.raise_for_status()
    out = []
    for x in r.json().get("results") or []:
        name, art = x.get("collectionName") or "", x.get("artworkUrl100") or ""
        if not art or not _this_book(name, title):
            continue
        if author and not _overlap(split_authors(x.get("artistName")), split_authors(author)):
            continue
        full = re.sub(r"/\d+x\d+\w*\.(\w+)$", r"/10000x10000bb.\1", art)
        out.append({"title": name, "author": x.get("artistName"), "page": x.get("collectionViewUrl"),
                    "thumb": re.sub(r"/\d+x\d+\w*\.(\w+)$", r"/320x320bb.\1", art), "fulls": [full]})
    return out[:4]


def _audible(title, author, asin, region):
    base = f"https://{AUDIBLE_HOSTS.get(region or 'us', AUDIBLE_HOSTS['us'])}/1.0/catalog/products"
    p = {"response_groups": "media,product_desc,product_attrs,contributors", "image_sizes": "500,2400"}
    if asin:
        items = [requests.get(f"{base}/{asin}", params=p, headers=UA, timeout=25).json().get("product") or {}]
    else:
        items = requests.get(base, params={**p, "title": title, "author": author, "num_results": 5}, headers=UA, timeout=25).json().get("products") or []
    out = []
    for x in items:
        im = x.get("product_images") or {}
        if not im or not (asin or _this_book(x.get("title") or "", title)):
            continue
        big = im.get("2400") or im.get("500")
        out.append({"title": x.get("title"), "author": ", ".join(a["name"] for a in x.get("authors") or []), "page": None,
                    "thumb": im.get("500") or big, "fulls": [best_link(big), big],
                    "other_language": (region or "us") in ENGLISH and (x.get("language") or "english").lower() != "english"})
    return out[:3]


ENGLISH = ("us", "ca", "uk", "au", "in")
PROVIDERS = {"archive": ("r/AudiobookCovers (audiobookcovers.com)", _archive), "apple": ("Publisher's cover (Apple Books)", _apple),
             "audible": ("Audible", _audible)}


def search(title, author="", asin="", region="us"):
    """-> {images: [{provider, place, title, author, page, thumb, url, width, height, size, banner}], errors: [...]}.
    Order: without a store banner first, then your language, the archive's best matches, square ones, the largest."""
    title, author = " ".join(title.split()), " ".join(author.split())
    if len(norm_text(title)) < 2:
        raise ValueError("type a title")
    key = (title.lower(), author.lower(), asin, region)
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < 1800:
            return hit[1]
    rows, errors = [], []
    with ThreadPoolExecutor(6) as pool:
        jobs = {k: pool.submit(fn, title, author, asin, region) for k, (_, fn) in PROVIDERS.items()}
        for k, j in jobs.items():
            try:
                rows += [{**x, "provider": k, "place": PROVIDERS[k][0]} for x in j.result()]
            except Exception as e:  # noqa: BLE001 - one place down shouldn't hide the others
                errors.append(f"{PROVIDERS[k][0]}: no answer")
                log.warning("artwork search: %s: %s", PROVIDERS[k][0], e)
        rows = [x for x in pool.map(_facts, rows) if x]
    foreign = [x["tiny"] for x in rows if x.get("other_language")]     # Apple doesn't say the language: same picture, same language
    for x in rows:
        tiny = x.pop("tiny", None)
        x["other_language"] = bool(x.get("other_language") or any(_alike(tiny, f, 3.0) for f in foreign))
    rows.sort(key=lambda x: (x["banner"], x["other_language"], x.pop("rank", 0), abs(x["width"] / x["height"] - 1) > 0.03, -min(x["width"], x["height"])))
    out = {"images": rows, "errors": errors}
    with _lock:
        if len(_cache) > 200:
            _cache.clear()
        if not errors:
            _cache[key] = (time.time(), out)
    return out


# --------------------------------------------------------------- saving --
def replaces_banners(settings):
    """settings.store_banners: whether a new cover with a store's banner is replaced without asking."""
    v = settings.get("store_banners")
    return bool(settings.get("artwork_filter_url")) if v is None else v == "replace"


def without_banner(data, settings, title, author="", asin="", strict=False):
    """The same cover without a store's banner: the publisher's own picture (banner.py), else what settings.artwork_filter_url
    makes of it. The image as it came when there is neither."""
    from . import banner
    try:
        hit = banner.original(data, title, author, asin)
    except Exception as e:  # noqa: BLE001 - an odd image shouldn't stop an import
        if strict:
            raise ValueError(f"the cover can't be read ({e})") from None
        log.warning("store banner: %s: %s; the cover stays as it is", title, e)
        return data
    if hit:
        log.info("artwork: %s: the same cover without a banner found at %s", title, hit[1])
        return hit[0]
    return through_filter(data, settings, strict)


def through_filter(data, settings, strict=False):
    """settings.artwork_filter_url: a service of your own that may change an image before it's saved. It gets the image
    as the body of a POST and answers with an image (or 204: leave it). Any problem: the image is saved as it came
    (strict: ValueError)."""
    url = settings.get("artwork_filter_url")
    if not url:
        return data
    try:
        r = requests.post(url, data=data, headers={"Content-Type": "application/octet-stream"}, timeout=170)
        if r.status_code == 204:
            return data
        r.raise_for_status()
        image_ext(r.content)
        return r.content
    except (requests.RequestException, ValueError) as e:
        if strict:
            raise ValueError(f"the artwork filter didn't answer with an image ({e})") from None
        log.warning("artwork filter: %s; the image is saved as it came", e)
        return data


def save(settings, data, author, title, asin=""):
    """Put an image in the first artwork source that renames its images (in its pending folder, when it has one).
    -> (source name, path in it), or (None, None) without such a source."""
    from .artsources import book_file_name, sources_of
    src = next((s for s in sources_of(settings) if s.get("rename") and os.path.isdir(s["path"])), None)
    if not src:
        return None, None
    folder = os.path.join(src["path"], src["pending"]) if src.get("pending") else src["path"]
    os.makedirs(folder, exist_ok=True)
    stem, ext = book_file_name({"title": title, "authors": [author] if author else [], "asin": asin}), image_ext(data)
    path, n = os.path.join(folder, stem + ext), 2
    while os.path.exists(path):
        path = os.path.join(folder, f"{stem} ({n}){ext}")
        n += 1
    tmp = os.path.join(folder, f".{os.path.basename(path)}.tmp")
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)
    log.info("artwork: saved %s in '%s'", os.path.relpath(path, src["path"]), src["name"])
    return src["name"], os.path.relpath(path, src["path"])
