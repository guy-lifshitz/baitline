"""Account key shared by the router log and the owners snapshots.

sub_hash turns an account identifier (the JWT sub claim or an e-mail address) into a short stable key, so that the
log and the owners files can be compared without holding the identifier itself.
"""
import hashlib


def sub_hash(sub):
    """First 12 hex characters of sha256("sub|" + sub); "" for an empty or non-string value."""
    if not isinstance(sub, str) or not sub:
        return ""
    return hashlib.sha256(("sub|" + sub).encode()).hexdigest()[:12]
