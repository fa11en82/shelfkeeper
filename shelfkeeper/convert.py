"""Intake: turn a download's audio into one .m4b with chapters (intake.convert).

A download that is already one .m4b is left alone (it can still be hardlinked and seed).
Anything else (mp3s, several m4b/m4a files, a single mp3, flac, opus...) is built into one
new .m4b in the library; the original files stay in the download, so seeding isn't affected.

Audio: AAC sources (m4b, m4a, aac) with matching sample rate and channels are joined without
re-encoding (no quality loss, fast). Anything else is encoded to AAC with ffmpeg at the
source's bitrate, capped at `bitrate` (default 128k).

Chapters (chapters: files, the default, keeps what the release has):
  1. the files' own chapters, when there are real ones (a file with two or more), each
     file's chapters offset by the files before it;
  2. otherwise Audible's chapters for the book's ASIN, fetched through Audiobookshelf's own
     chapter lookup (the same as "Lookup" in ABS's chapter editor), trying each of `regions`
     like ABS's region picker. They're used only when Audible's runtime matches the audio
     within `tolerance_seconds`, also with Audible's intro/outro branding taken off;
  3. otherwise one chapter per file (named from its title tag or file name).
chapters: audible tries Audible first, then the files' chapters.

The result is checked: its length must match the source's. If anything fails, intake places
the download as it is and says why, so a book is never lost.
"""
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile

log = logging.getLogger("shelfkeeper.convert")

CONVERT_KEYS = {"enabled", "bitrate", "chapters", "regions", "tolerance_seconds", "timeout_minutes"}
REGIONS = ("us", "ca", "uk", "au", "fr", "de", "jp", "it", "in", "es")      # ABS's chapter lookup regions
DEFAULTS = {"enabled": True, "bitrate": "128k", "chapters": "files", "regions": ["us", "ca", "uk", "au"],
            "tolerance_seconds": 30, "timeout_minutes": 240}
AAC_CODECS = {"aac"}
COVER_NAMES = ("cover", "folder", "front", "poster")
IMAGE_EXT = (".jpg", ".jpeg", ".png")


class ConvertError(Exception):
    pass


def settings(cc):
    if cc is None or cc is True:
        return dict(DEFAULTS)
    if cc is False:
        return {**DEFAULTS, "enabled": False}
    return {**DEFAULTS, **cc}


def check_config(cc, where, config_error):
    if cc is None or isinstance(cc, bool):
        return
    if not isinstance(cc, dict):
        raise config_error(f"{where}: expected true, false or a mapping")
    extra = set(cc) - CONVERT_KEYS
    if extra:
        raise config_error(f"{where}: unknown key(s) {sorted(extra)}; allowed: {sorted(CONVERT_KEYS)}")
    if "bitrate" in cc and _kbps(cc["bitrate"]) is None:
        raise config_error(f"{where}.bitrate: e.g. 64k, 128k (the most to encode at)")
    if cc.get("chapters", "files") not in ("files", "audible"):
        raise config_error(f"{where}.chapters: 'files' (keep the release's chapters, then Audible's) "
                           "or 'audible' (Audible's first)")
    regs = cc.get("regions", DEFAULTS["regions"])
    if not isinstance(regs, list) or not regs or any(r not in REGIONS for r in regs):
        raise config_error(f"{where}.regions: a list of {', '.join(REGIONS)}")
    for k in ("tolerance_seconds", "timeout_minutes"):
        if k in cc and (not isinstance(cc[k], (int, float)) or cc[k] <= 0):
            raise config_error(f"{where}.{k} must be a number above 0")


def _kbps(v):
    m = re.fullmatch(r"\s*(\d+)\s*k?\s*", str(v), re.I)
    return int(m.group(1)) if m and 16 <= int(m.group(1)) <= 512 else None


def available():
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def needed(audio_files):
    """Everything except a download that is already one .m4b."""
    return not (len(audio_files) == 1 and audio_files[0].lower().endswith(".m4b"))


# ------------------------------------------------------------------ probing --
def probe(path):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams",
                            "-show_chapters", path], capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        raise ConvertError(f"ffprobe timed out on {os.path.basename(path)}") from None
    if r.returncode != 0:
        raise ConvertError(f"can't read {os.path.basename(path)}: {r.stderr.strip()[-200:]}")
    d = json.loads(r.stdout or "{}")
    fmt = d.get("format") or {}
    audio = next((s for s in d.get("streams") or [] if s.get("codec_type") == "audio"), None)
    if not audio:
        raise ConvertError(f"{os.path.basename(path)} has no audio")
    tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    dur = float(fmt.get("duration") or audio.get("duration") or 0)
    if dur <= 0:
        raise ConvertError(f"{os.path.basename(path)}: no duration")
    return {"path": path, "duration": dur, "codec": audio.get("codec_name") or "",
            "sample_rate": audio.get("sample_rate"), "channels": audio.get("channels") or 2,
            "bitrate": int(audio.get("bit_rate") or fmt.get("bit_rate") or 0),
            "art": any(s.get("codec_type") == "video" for s in d.get("streams") or []),
            "chapters": [(float(c["start_time"]), (c.get("tags") or {}).get("title") or "")
                         for c in d.get("chapters") or []],
            "tags": tags}


def _num(v):
    m = re.match(r"\s*(\d+)", str(v or ""))
    return int(m.group(1)) if m else None


def _natural(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def order(probes, root):
    """Disc/track tags when every file has a distinct pair, otherwise natural path order."""
    keys = [(_num(p["tags"].get("disc")) or 0, _num(p["tags"].get("track"))) for p in probes]
    if all(t is not None for _, t in keys) and len(set(keys)) == len(keys):
        return [p for _, p in sorted(zip(keys, probes), key=lambda kp: kp[0])]
    return sorted(probes, key=lambda p: _natural(os.path.relpath(p["path"], root)))


# ----------------------------------------------------------------- chapters --
def file_chapters(probes):
    """-> (chapters [(start seconds, title)], real?) from the files themselves."""
    out, offset = [], 0.0
    titles = [p["tags"].get("title") or "" for p in probes]
    distinct = len(set(t for t in titles if t)) == len(probes)
    real = any(len(p["chapters"]) >= 2 for p in probes)
    for i, p in enumerate(probes, 1):
        if real and p["chapters"]:
            for start, title in p["chapters"]:
                out.append((offset + start, title or f"Chapter {len(out) + 1}"))
        else:
            name = titles[i - 1] if distinct else re.sub(r"[_]+", " ", os.path.splitext(os.path.basename(p["path"]))[0])
            out.append((offset, name.strip() or f"Chapter {i}"))
        offset += p["duration"]
    return _tidy(out, offset), real


def _tidy(chs, total):
    """Sorted, starting at 0, nothing at or past the end. When two start at the same point (e.g. Audible's
    'Opening Credits' once the branding is trimmed), the later one is the one that really starts there."""
    out = []
    for start, title in sorted(chs, key=lambda c: c[0]):
        start = max(0.0, start)
        if start >= total - 0.5:
            continue
        if out and start - out[-1][0] < 0.5:
            out[-1] = (out[-1][0], title)
            continue
        out.append((start, title))
    if out:
        out[0] = (0.0, out[0][1])
    return out


def audible_chapters(api, asin, total, regions, tolerance):
    """Audible's chapters (through ABS) when its runtime matches. -> (chapters, region, note) or None."""
    best = None
    for region in regions:
        try:
            d = api.get("/api/search/chapters", params={"asin": asin, "region": region}) or {}
        except Exception as e:                       # noqa: BLE001 - ABS down or old: no Audible chapters
            log.debug("chapter lookup %s/%s failed: %s", asin, region, e)
            continue
        chs = d.get("chapters") or []
        if d.get("error") or not chs:
            continue
        runtime = float(d.get("runtimeLengthMs") or 0) / 1000 or sum(c.get("lengthMs", 0) for c in chs) / 1000
        intro = float(d.get("brandIntroDurationMs") or 0) / 1000
        outro = float(d.get("brandOutroDurationMs") or 0) / 1000
        for shift, length, note in ((0.0, runtime, ""), (intro, runtime - intro - outro, ", Audible branding trimmed")):
            diff = abs(length - total)
            if diff <= tolerance and (best is None or diff < best[0]):
                cl = [(float(c.get("startOffsetMs") or 0) / 1000 - shift, c.get("title") or "") for c in chs]
                best = (diff, _tidy(cl, total), region, f"Audible {region}, runtime within {diff:.0f}s{note}")
        if best and best[0] <= 2:
            break
    return (best[1], best[2], best[3]) if best and best[1] else None


# ------------------------------------------------------------------- build --
def _esc(v):
    return re.sub(r"([=;#\\\n])", r"\\\1", str(v))


def _ffmetadata(meta, chapters, total):
    lines = [";FFMETADATA1"]
    for k in ("title", "artist", "album_artist", "album", "composer", "date", "comment"):
        if meta.get(k):
            lines.append(f"{k}={_esc(meta[k])}")
    lines.append("genre=Audiobook")
    for i, (start, title) in enumerate(chapters):
        end = chapters[i + 1][0] if i + 1 < len(chapters) else total
        lines += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={int(start * 1000)}", f"END={int(end * 1000)}",
                  f"title={_esc(title)}"]
    return "\n".join(lines) + "\n"


def find_cover(src):
    if not os.path.isdir(src):
        return None
    imgs = []
    for d, _, files in os.walk(src):
        imgs += [os.path.join(d, f) for f in files if f.lower().endswith(IMAGE_EXT)]
    named = [p for p in imgs if os.path.splitext(os.path.basename(p))[0].lower() in COVER_NAMES]
    return (named or (imgs if len(imgs) == 1 else [None]))[0]


def _run(cmd, timeout):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ConvertError(f"ffmpeg took longer than {timeout // 60} minutes") from None
    if r.returncode != 0:
        raise ConvertError("ffmpeg: " + (r.stderr.strip().splitlines() or ["failed"])[-1][-300:])


def plan(src, audio_files, cc, api=None, asin=None, ordered=False):
    """Probe and work out chapters and encoding. -> dict (no files written). ordered: keep audio_files' order
    (a library book: the track order Audiobookshelf already plays)."""
    probes = [probe(f) for f in audio_files]
    if not ordered:
        probes = order(probes, src if os.path.isdir(src) else os.path.dirname(src))
    total = sum(p["duration"] for p in probes)
    fch, real = file_chapters(probes)
    aud = None
    if api is not None and asin and (cc["chapters"] == "audible" or not real):
        aud = audible_chapters(api, asin, total, cc["regions"], float(cc["tolerance_seconds"]))
    if cc["chapters"] == "audible" and aud:
        chapters, how = aud[0], aud[2]
    elif real:
        chapters, how = fch, "the files' own chapters"
    elif aud:
        chapters, how = aud[0], aud[2]
    else:
        chapters, how = fch, ("one chapter per file" if len(probes) > 1 else "one chapter")
    first = probes[0]
    copy = all(p["codec"] in AAC_CODECS and p["sample_rate"] == first["sample_rate"]
               and p["channels"] == first["channels"] for p in probes)
    cap = _kbps(cc["bitrate"]) or 128
    src_kbps = max((p["bitrate"] for p in probes), default=0) // 1000
    kbps = min(cap, src_kbps) if src_kbps >= 24 else cap
    codecs = sorted({p["codec"] for p in probes})
    return {"probes": probes, "total": total, "chapters": chapters, "chapters_from": how, "copy": copy,
            "kbps": kbps, "codecs": codecs,
            "summary": (f"{len(probes)} {'/'.join(codecs)} file{'s' if len(probes) != 1 else ''} -> one m4b "
                        f"({'no re-encode' if copy else f'AAC {kbps}k'}), {len(chapters)} chapters from {how}")}


def build(pl, out_path, meta, cover=None, timeout_minutes=240):
    """Write the m4b at out_path (through a temporary name) and check its length."""
    probes, total = pl["probes"], pl["total"]
    work = tempfile.mkdtemp(prefix="shelfkeeper-m4b-")
    tmp_out = out_path + ".part.m4b"
    try:
        free = shutil.disk_usage(os.path.dirname(out_path)).free
        need = sum(os.path.getsize(p["path"]) for p in probes) * 1.1
        if free < need:
            raise ConvertError(f"not enough free space ({free // 2**20} MB free, about {int(need) // 2**20} MB needed)")
        meta_file = os.path.join(work, "meta.txt")
        with open(meta_file, "w", encoding="utf-8") as f:
            f.write(_ffmetadata(meta, pl["chapters"], total))
        if not cover and probes[0]["art"]:
            art = os.path.join(work, "art.jpg")
            try:
                _run(["ffmpeg", "-v", "error", "-y", "-i", probes[0]["path"], "-an", "-frames:v", "1", "-c:v", "copy",
                      art], 120)
                cover = art if os.path.getsize(art) > 0 else None
            except (ConvertError, OSError):
                cover = None
        same_codec = len(pl["codecs"]) == 1
        cmd = ["ffmpeg", "-v", "error", "-y", "-nostdin"]
        if same_codec:
            lst = os.path.join(work, "files.txt")
            with open(lst, "w", encoding="utf-8") as f:
                for p in probes:
                    f.write("file '" + p["path"].replace("'", "'\\''") + "'\n")
            cmd += ["-f", "concat", "-safe", "0", "-i", lst]
            audio_map = ["-map", "0:a"]
            n_in = 1
        else:                                         # mixed formats: decode each and join
            for p in probes:
                cmd += ["-i", p["path"]]
            n_in = len(probes)
            cmd += ["-filter_complex", "".join(f"[{i}:a]" for i in range(n_in)) + f"concat=n={n_in}:v=0:a=1[a]"]
            audio_map = ["-map", "[a]"]
        cmd += ["-i", meta_file]
        if cover:
            cmd += ["-i", cover]
        cmd += audio_map + ["-map_metadata", str(n_in), "-map_chapters", str(n_in)]
        if cover:
            cmd += ["-map", f"{n_in + 1}:v", "-c:v", "copy", "-disposition:v:0", "attached_pic"]
        if pl["copy"] and same_codec:
            cmd += ["-c:a", "copy"]
        else:
            cmd += ["-c:a", "aac", "-b:a", f"{pl['kbps']}k"]
        cmd += ["-movflags", "+faststart", "-f", "mp4", tmp_out]
        try:
            _run(cmd, int(timeout_minutes * 60))
        except ConvertError:
            if not cover:
                raise
            log.info("convert: retrying without the cover image")
            return build(pl, out_path, meta, None, timeout_minutes)
        got = probe(tmp_out)
        if abs(got["duration"] - total) > max(2.0, total * 0.005):
            raise ConvertError(f"the m4b is {got['duration'] / 60:.1f} min long, the files were {total / 60:.1f} min")
        os.rename(tmp_out, out_path)
        return got
    finally:
        shutil.rmtree(work, ignore_errors=True)
        if os.path.exists(tmp_out):
            os.remove(tmp_out)
