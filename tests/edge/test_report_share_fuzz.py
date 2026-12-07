"""Edge set: a share below the whole is never printed as 100 %, and a full one always is (report.share)."""
import os

from hypothesis import given, settings
from hypothesis import strategies as st

from lantern.report import share

FUZZ = settings(max_examples=500 if os.environ.get("HUB_FUZZ_PROFILE") == "edge" else 60, deadline=None)


@FUZZ
@given(part=st.integers(min_value=0, max_value=10**7), whole=st.integers(min_value=1, max_value=10**7))
def test_below_the_whole_is_never_100(part: int, whole: int) -> None:
    text = str(share(part, whole))
    if part >= whole:
        assert text.startswith("100")
    else:
        assert not text.startswith("100"), (part, whole, text)
