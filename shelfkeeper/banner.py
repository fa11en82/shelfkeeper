"""Removes a store's yellow banner ('Only from ...') from the bottom right corner of a cover. The strip is painted over
with what is around it. Every other pixel stays as it was. What the banner hid isn't in the image, so letters under it are gone."""
import io


def _strip(a):
    """(lo, hi): the banner's edges as x/width + y/height, or None. It's a diagonal strip, so that sum is the same all
    along an edge; the edges have no letters on them and are nearly all yellow."""
    import numpy as np
    h, w = a.shape[:2]
    top, left = int(.55 * h), int(.55 * w)
    ys, xs = np.mgrid[top:h, left:w]
    r, g, b = (a[top:, left:, i].astype(np.int16) for i in range(3))
    yellow = ((r > 165) & (g > 155) & (b < 125) & (np.abs(r - g) < 40)).ravel()
    step, first = .004, 1.40
    bins = ((xs / w + ys / h - first) / step).astype(int).ravel()
    ok = (bins >= 0) & (bins < 140)
    n = np.bincount(bins[ok], minlength=140)
    share = np.bincount(bins[ok], weights=yellow[ok], minlength=140) / np.maximum(n, 1)
    on = np.where(share > .8)[0]
    if len(on) < 4:
        return None
    lo, hi = first + on[0] * step, first + (on[-1] + 1) * step
    return (lo, hi) if lo > 1.45 and .08 < hi - lo < .45 and share[on[0]:on[-1] + 1].mean() > .4 else None


def remove(data):
    """The image without the banner, in the same format, or None when it has none."""
    import cv2
    import numpy as np
    from PIL import Image
    im = Image.open(io.BytesIO(data))
    fmt = im.format
    if im.mode == "P" and "transparency" in im.info:
        im = im.convert("RGBA")
    a = np.array(im.convert("RGB"))
    edge = _strip(a)
    if not edge:
        return None
    h, w = a.shape[:2]
    top, left = int(.42 * h), int(.42 * w)
    ys, xs = np.mgrid[top:h, left:w]
    s, pad = xs / w + ys / h, max(.016, 4 / w)               # a sliver of yellow left over would be smeared out
    mask = ((s > edge[0] - pad) & (s < edge[1] + pad)).astype(np.uint8)
    part = a[top:, left:]
    k = min(1.0, 500 / max(part.shape[:2]))                    # small: faster, and a wide strip fills more evenly
    size = (max(1, round(part.shape[1] * k)), max(1, round(part.shape[0] * k)))
    small = cv2.resize(part, size, interpolation=cv2.INTER_AREA)
    m = cv2.dilate(cv2.resize(mask, size, interpolation=cv2.INTER_NEAREST), np.ones((3, 3), np.uint8))
    fill = cv2.resize(cv2.inpaint(small, m, 6, cv2.INPAINT_TELEA), (part.shape[1], part.shape[0]), interpolation=cv2.INTER_CUBIC)
    a[top:, left:] = np.where(mask[..., None] > 0, fill, part)
    out, new = io.BytesIO(), Image.fromarray(a)
    keep = {k_: im.info[k_] for k_ in ("icc_profile", "dpi") if im.info.get(k_)}
    if fmt == "PNG":
        new.save(out, "PNG", **keep)
    elif fmt == "WEBP":
        new.save(out, "WEBP", quality=95, **keep)
    else:
        new.save(out, "JPEG", quality=95, subsampling=0, **keep)
    return out.getvalue()
