"""Take one reaction to an alert: check the token, spend the nonce, write the row, all in one write transaction.

A reply counts only when the alert exists, was pushed (it has a nonce), is not older than TOKEN_TTL and the token is the HMAC of this alert and this nonce.
The nonce is spent in the same transaction as the row, so a replay, or a second racing reply, finds nothing to use. Every refusal changes nothing."""
from datetime import UTC, datetime

from .store import Store, iso
from .tokens import MAX_ID, TOKEN_TTL, verify_token

REACTION_ACTIONS = ("useful", "not", "snooze")
_HEX = frozenset("0123456789abcdef")
OPEN_STATUSES = ("new", "pushed")  # `more` and `muted` alerts were never meant to be pushed, so no reply to them counts


class Rejected(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _created(text: object) -> datetime | None:
    try:
        return datetime.strptime(str(text), "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)
    except ValueError:
        return None


def react(store: Store, key: bytes, alert_id: object, action: object, token: object, now: datetime) -> int:
    """The alert id when the reply counted; else `Rejected(reason)` with reason one of malformed, unknown_alert, not_open, expired, bad_token."""
    if not isinstance(alert_id, int) or isinstance(alert_id, bool) or not 1 <= alert_id <= MAX_ID:
        raise Rejected("malformed")
    if not isinstance(action, str) or action not in REACTION_ACTIONS:
        raise Rejected("malformed")
    if not isinstance(token, str) or len(token) != 64 or not _HEX.issuperset(token):
        raise Rejected("malformed")
    with store.write_lock():
        alert = store.get_alert(alert_id)
        if alert is None:
            raise Rejected("unknown_alert")
        nonce = alert["nonce"]
        if not nonce or alert["status"] not in OPEN_STATUSES or store.get_reaction(alert_id) is not None:
            raise Rejected("not_open")
        created = _created(alert["created"])
        if created is None or now - created > TOKEN_TTL:  # an unreadable time fails closed
            raise Rejected("expired")
        if not verify_token(key, alert_id, nonce, token):
            raise Rejected("bad_token")
        if not store.add_reaction(alert_id, action, iso(now)):
            raise Rejected("not_open")
        store.spend_nonce(alert_id)
    return alert_id
