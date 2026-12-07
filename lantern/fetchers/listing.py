"""A Hugging Face file listing (`/api/models/<repo>/tree/main`, JSON) -> one entry per model file, tagged by how well it fits the cards.

Units are GB = 10^9 bytes (what the site shows). The size a rule sees through `size_gb()` is the file plus the recipe's headroom, counted once; the tag uses
the same number: `fits now` when it is at most `fits_now_gb`, `fits later` up to `fits_later_gb`, else `too big` (both limits inclusive). A model split into
shards (`-00001-of-00003.gguf`) is one entry with the summed size, and only when every shard is listed. The body is untrusted: a file with a size that is not a
plain positive whole number is skipped, never guessed."""
import json
import re
from urllib.parse import quote

from .base import Entry, NoData
from .noise import tidy

GB = 10**9
MAX_FILES = 500
MAX_NAME = 200
MAX_BYTES = 10**13
SOURCE_DEFAULTS = {"headroom_gb": 1.0, "fits_now_gb": 8.0, "fits_later_gb": 16.0}
_SHARD = re.compile(r"(?P<stem>.+)-(?P<n>\d{5})-of-(?P<total>\d{5})\.gguf", re.IGNORECASE)


def listing_url(source: dict) -> str:
    return f"https://huggingface.co/api/models/{source['repo']}/tree/main"


def fit_tag(needed_gb: float, fits_now_gb: float, fits_later_gb: float) -> str:
    needed = round(needed_gb, 6)
    if needed <= fits_now_gb:
        return "fits now"
    return "fits later" if needed <= fits_later_gb else "too big"


def _bytes(item: dict) -> int | None:
    lfs = item.get("lfs")
    for raw in ((lfs.get("size") if isinstance(lfs, dict) else None), item.get("size")):
        if isinstance(raw, int) and not isinstance(raw, bool):
            return raw if 0 < raw <= MAX_BYTES else None
    return None


def _setting(source: dict, key: str) -> float:
    v = source.get(key, SOURCE_DEFAULTS[key])
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else SOURCE_DEFAULTS[key]


def parse_listing(body: str, source: dict) -> list[Entry]:
    if not isinstance(body, str) or not body.strip():
        raise NoData("not_a_listing", "the body is empty")
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        raise NoData("not_a_listing", "the body is not JSON") from None
    if not isinstance(data, list):
        raise NoData("not_a_listing", "the body is not a list of files")
    headroom, now_gb, later_gb = (_setting(source, k) for k in ("headroom_gb", "fits_now_gb", "fits_later_gb"))
    repo = str(source.get("repo", ""))
    models: dict[str, list] = {}  # stem -> [bytes, shards seen (set), shard total or 0]
    for item in data[: MAX_FILES * 4]:
        if not isinstance(item, dict) or item.get("type") != "file":
            continue
        path = item.get("path")
        size = _bytes(item)
        if not isinstance(path, str) or size is None or "/" in path or len(path) > MAX_NAME:
            continue
        name = tidy(path, MAX_NAME)
        if not name.lower().endswith(".gguf") or len(name) <= len(".gguf"):
            continue
        m = _SHARD.fullmatch(name)
        stem, part, total = (m["stem"], int(m["n"]), int(m["total"])) if m else (name[:-5], 0, 0)
        row = models.setdefault(stem, [0, set(), total])
        if row[2] != total or part in row[1]:
            row[2] = -1  # two shard layouts or the same shard twice: not a clean set
        row[0] += size
        row[1].add(part)
        if len(models) >= MAX_FILES:
            break
    entries: list[Entry] = []
    for stem, (size, parts, total) in models.items():
        if total == -1 or (total and parts != set(range(1, total + 1))):
            continue
        file_gb = size / GB
        needed = file_gb + headroom
        name = f"{stem}-00001-of-{total:05d}.gguf" if total else f"{stem}.gguf"
        entries.append(Entry(key=f"{stem}.gguf", title=f"{stem.replace(',', ';')}, {file_gb:.1f} GB, {fit_tag(needed, now_gb, later_gb)}",
                             url=f"https://huggingface.co/{repo}/blob/main/{quote(name)}", text=repo, size_gb=needed))
    if not entries:
        raise NoData("no_gguf", "the listing has no complete .gguf model file")
    return entries
