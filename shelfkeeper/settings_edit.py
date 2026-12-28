"""Edit the `settings:` section of config.yml from the web UI's Settings page, keeping the rest of the
file (comments, layout, the libraries) exactly as it is. Only the key being changed is rewritten."""
import re

import yaml

GENERAL_KEYS = ("dry_run", "schedule", "run_on_start", "request_timeout", "scan_watch", "store_banners")


class EditError(Exception):
    pass


def raw_settings(text):
    """settings: as written (no ${ENV} substitution), or {}."""
    data = yaml.safe_load(text) or {}
    s = data.get("settings") if isinstance(data, dict) else None
    return s if isinstance(s, dict) else {}


def _block(lines):
    """(start, end, indent) of the top-level `settings:` block: lines start+1 .. end-1 belong to it."""
    start = next((i for i, l in enumerate(lines) if re.match(r"^settings:\s*(#.*)?$", l)), None)
    if start is None:
        return None, None, "  "
    end = len(lines)
    for i in range(start + 1, len(lines)):
        l = lines[i]
        if l.strip() and not l.startswith((" ", "\t", "#")):
            end = i
            break
    while end > start + 1 and not lines[end - 1].strip():          # blank lines before the next section
        end -= 1
    indent = next((re.match(r"^(\s+)\S", l).group(1) for l in lines[start + 1:end]
                   if re.match(r"^\s+[A-Za-z_]", l)), "  ")
    return start, end, indent


def _dump(key, value, indent):
    """YAML lines for `key: value` at this indent."""
    if isinstance(value, list) and all(not isinstance(v, (dict, list)) for v in value):
        flow = yaml.safe_dump(value, default_flow_style=True, allow_unicode=True, width=1000).strip()
        return [f"{indent}{key}: {flow}"]
    if isinstance(value, (dict, list)) and value:
        body = yaml.safe_dump(value, sort_keys=False, allow_unicode=True, default_flow_style=False, width=1000)
        inner = indent * 2
        return [f"{indent}{key}:"] + [inner + l if l else l for l in body.rstrip("\n").split("\n")]
    flow = yaml.safe_dump({key: value}, default_flow_style=True, allow_unicode=True, width=1000).strip()
    return [f"{indent}{flow[1:-1]}"]          # {key: value} -> key: value


def set_setting(text, key, value, remove=False):
    """Return config text with settings.<key> set to value (or removed). Comments elsewhere are kept; a
    trailing comment on a one-line value is kept too."""
    lines = text.split("\n")
    start, end, indent = _block(lines)
    if start is None:
        if remove:
            return text
        new = ["settings:"] + _dump(key, value, "  ") + [""]
        return "\n".join(new + lines)
    key_re = re.compile(rf"^{re.escape(indent)}{re.escape(key)}:(\s.*)?$")
    at = next((i for i in range(start + 1, end) if key_re.match(lines[i])), None)
    if at is None:
        if remove:
            return text
        return "\n".join(lines[:end] + _dump(key, value, indent) + lines[end:])
    stop = at + 1                       # the key's own continuation lines (more indented, or blank between)
    while stop < end and (not lines[stop].strip() or len(lines[stop]) - len(lines[stop].lstrip()) > len(indent)):
        if not lines[stop].strip() and (stop + 1 >= end or not lines[stop + 1].startswith(indent + " ")):
            break
        stop += 1
    if remove:
        return "\n".join(lines[:at] + lines[stop:])
    new = _dump(key, value, indent)
    if len(new) == 1 and stop == at + 1:
        m = re.search(r"\s+(#[^'\"]*)$", lines[at])           # keep a trailing comment, at its column
        if m:
            col = m.start(1)
            new = [new[0] + " " * max(2, col - len(new[0])) + m.group(1)]
    return "\n".join(lines[:at] + new + lines[stop:])
