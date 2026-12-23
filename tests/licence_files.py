"""Makes activation files like Keygen's "Checkout machine" does, with a key only the tests have."""

import base64
import json
from datetime import datetime, timedelta, timezone

from seiszone.core import ed25519

SECRET = bytes(range(32))
KEY = ed25519.public_key(SECRET).hex()
NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)


def _iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%S.000Z") if t else None


def make(pc_code, issued=NOW - timedelta(hours=1), expires=None, secret=SECRET, kind="machine",
         alg="base64+ed25519"):
    doc = {"data": {"type": kind + "s", "attributes": {"fingerprint": pc_code, "name": "Test PC"}},
           "meta": {"issued": _iso(issued), "expiry": _iso(expires), "ttl": None}}
    enc = base64.b64encode(json.dumps(doc).encode()).decode()
    sig = base64.b64encode(ed25519.sign(secret, f"{kind}/{enc}".encode())).decode()
    body = base64.b64encode(json.dumps({"enc": enc, "sig": sig, "alg": alg}).encode()).decode()
    lines = "\n".join(body[i:i + 60] for i in range(0, len(body), 60))
    return f"-----BEGIN {kind.upper()} FILE-----\n{lines}\n-----END {kind.upper()} FILE-----\n"
