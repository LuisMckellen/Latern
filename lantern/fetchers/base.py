"""What every fetcher shares: a no-data verdict and one feed entry."""
from dataclasses import dataclass


class NoData(Exception):
    """The source gave nothing usable this time. The run records it as a no-data row with the code; it is never an alert."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class Entry:
    key: str  # what makes it the same entry next time (guid, entry id, arXiv id without the version, link, title)
    title: str
    url: str
    text: str
    size_gb: float | None = None  # a model file: GB it needs on the card (file + headroom); None for everything else
