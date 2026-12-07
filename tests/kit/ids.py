"""Parametrize ids that stay the same on every collection.

pytest escapes an explicit id that holds a backslash, a control character or a non-ASCII letter, and does it again
each time the same module is collected in one interpreter (mutation testing collects once to warm up, then once per
mutant), so such an id changes and the run asking for it finds nothing. `plain` keeps printable ASCII and writes
everything else as %xx or %uxxxx, with no backslash."""


def plain(text: object, limit: int = 30) -> str:
    out = []
    for ch in repr(text):
        n = ord(ch)
        if 32 <= n < 127 and ch not in "\\%":
            out.append(ch)
        elif n < 256:
            out.append(f"%{n:02x}")
        else:
            out.append(f"%u{n:04x}")
    return "".join(out)[:limit]
