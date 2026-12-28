"""The same cover without a store's banner ('Only from ...'). Nothing is painted: the publisher's own picture is looked up at
Apple Books and at Audible's other stores, and only used when it is the same picture everywhere outside the banner's corner."""
import io
import logging
import re

import requests

log = logging.getLogger(__name__)
STORES = ("uk", "au", "ca", "de", "us")
SAME = .985                 # how alike the two pictures must be outside the corner (1 = the same); another volume is below .9
SIDE = 64


def _points(im):
    """Brightness per color outside the bottom right corner, each color around its own average."""
    px = im.convert("RGB").resize((SIDE, SIDE)).load()
    rows = [px[x, y] for y in range(SIDE) for x in range(SIDE) if (x + y) / SIDE < 1.35]
    out = []
    for c in range(3):
        v = [p[c] for p in rows]
        mean = sum(v) / len(v)
        out += [x - mean for x in v]
    return out


def alike(a, b):
    a, b = _points(a), _points(b)
    size = (sum(x * x for x in a) * sum(x * x for x in b)) ** .5
    return sum(x * y for x, y in zip(a, b)) / size if size else 0.0


def _apple(title, author):
    from .onlineart import UA
    short = re.split(r"[:(\[]", title or "")[0].strip()
    r = requests.get("https://itunes.apple.com/search", timeout=20, headers=UA,
                     params={"media": "audiobook", "entity": "audiobook", "limit": 10, "term": f"{short} {author or ''}".strip()})
    r.raise_for_status()
    return [x["artworkUrl100"] for x in r.json().get("results") or [] if x.get("artworkUrl100")]


def _audible(asin, region):
    from .onlineart import UA
    tld = {"us": "com", "uk": "co.uk", "au": "com.au", "ca": "ca", "de": "de"}[region]
    r = requests.get(f"https://api.audible.{tld}/1.0/catalog/products/{asin}", timeout=20, headers=UA,
                     params={"response_groups": "media", "image_sizes": "2400,1024"})
    r.raise_for_status()
    pics = (r.json().get("product") or {}).get("product_images") or {}
    return [pics[k] for k in ("2400", "1024") if pics.get(k)][:1]


def original(data, title, author="", asin=""):
    """-> (the same cover without the banner as bytes, where it's from), or None: no banner on it, or no clean one found."""
    from PIL import Image
    from .onlineart import _get, best_link, has_banner
    mine = Image.open(io.BytesIO(data))
    if not has_banner(mine):
        return None
    places = [("Apple Books", lambda: _apple(title, author))]
    if re.fullmatch(r"[A-Z0-9]{10}", (asin or "").upper()):
        places += [(f"Audible {s}", lambda s=s: _audible(asin.upper(), s)) for s in STORES]
    seen = set()
    for name, find in places:
        try:
            links = find()
        except (requests.RequestException, ValueError, KeyError) as e:
            log.debug("store banner: %s: %s", name, e)
            continue
        for link in links:
            if link in seen:
                continue
            seen.add(link)
            try:
                small = _get(re.sub(r"/\d+x\d+\w*\.", "/600x600bb.", link))[0]
                im = Image.open(io.BytesIO(small))
                if has_banner(im) or alike(mine, im) < SAME:
                    continue
                full = _get(best_link(link))[0]
                pic = Image.open(io.BytesIO(full))
                if not has_banner(pic) and alike(mine, pic) >= SAME and min(pic.size) >= min(500, *mine.size):
                    return full, name
            except (requests.RequestException, ValueError, OSError) as e:
                log.debug("store banner: %s: %s", link, e)
    return None
