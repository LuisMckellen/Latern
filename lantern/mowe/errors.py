"""What Möwe says when it will not, or cannot, fetch. Every error has a short code, a detail with no secret in it, and the evidence row that logs it."""

CODES = ("scheme", "url", "ip_literal", "host_not_allowed", "port", "private_address", "dns", "redirect_limit", "redirect_host", "robots",
         "secret", "rate_limit", "too_large", "content_type", "login", "http", "network", "deadline")


class MoweError(Exception):
    def __init__(self, code: str, detail: str, evidence_id: int | None = None):
        detail = detail[:300]
        super().__init__(f"{code}: {detail}")
        self.code, self.detail = code, detail
        self.evidence_id = evidence_id


class Refused(MoweError):
    """Möwe would not go: the request breaks a rule (address, host, port, secret, robots, login, size, type)."""


class FetchFailed(MoweError):
    """Möwe went and it did not work: DNS, the network, an HTTP error status or the deadline."""
