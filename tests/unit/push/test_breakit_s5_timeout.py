"""Break-it S5 (nit): HubPusher accepts any positive finite timeout, then a huge one dies with OverflowError (not PushError) on the first push."""
import pytest

from lantern.push import HubPusher, PushError


def test_huge_timeout_is_refused_or_a_push_error():
    try:
        p = HubPusher(port=9, timeout=1e18)
    except (ValueError, PushError):
        return
    with pytest.raises(PushError):
        p({"alert_id": 1})


@pytest.mark.parametrize("bad", [0, -1, float("nan"), float("inf"), True, 601, 1e18])
def test_timeouts_out_of_range_are_refused(bad):
    with pytest.raises(ValueError):
        HubPusher(timeout=bad)
