"""Blygger-spec ids and content hashes (protocol v0.3 §5.1)."""
from __future__ import annotations

import hashlib
import re
import secrets

# Crockford base32, lowercase: no i, l, o, u (spec §5.1).
ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"
ID_LEN = 26
ID_RE = re.compile("^[" + ALPHABET + "]{%d}$" % ID_LEN)


def new_id() -> str:
    """128 random bits as 26 lowercase Crockford-base32 chars (32^26 > 2^128)."""
    n = secrets.randbits(128)
    chars = []
    for _ in range(ID_LEN):
        chars.append(ALPHABET[n & 31])
        n >>= 5
    return "".join(chars)


def content_hash(content_md: str) -> str:
    """sha256 of content_md, spec format 'sha256:...'."""
    return "sha256:" + hashlib.sha256(content_md.encode("utf-8")).hexdigest()


def is_valid_id(value: str) -> bool:
    return bool(ID_RE.match(value or ""))
