"""Synchronous client for a single team identity."""

import json
import os
import re
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .hub import revision_score
from .learning import build_index, checked, hashed, paired_feedback, rank_index, validate


def ident(value):
    if not re.fullmatch("[a-f0-9]{32}", value):
        raise ValueError("expected 32 hex digits for lesson ID")
    return value


def signed_bytes(actor, kind, mid, detail):
    # A publication has no server ID until after signing. The fingerprint binds its content.
    scope = mid if kind == "effect" else None
    return bytes.fromhex(hashed(["ain-ed25519-v1", actor, kind, scope, detail]))


def verify_events(events, keys):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    verified = {}
    unverified = 0
    for event in events:
        kind = event["kind"]
        if kind == "invalidate":
            verified.pop((event["actor"], event["detail"]["evidence"]), None)
            continue
        if kind not in ("publish", "effect"):
            continue
        actor = event["actor"]
        detail = dict(event["detail"])
        signature = detail.pop("signature", None)
        if not signature or actor not in keys:
            if kind == "effect":
                unverified += 1
                event["verification"] = "unverified"
                continue
            raise ValueError("missing signature or unpinned account")
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(keys[actor]))
        try:
            key.verify(bytes.fromhex(signature), signed_bytes(actor, kind, event["method"], detail))
        except InvalidSignature as exc:
            raise ValueError("invalid event signature") from exc
        event["verification"] = "verified"
        if kind == "effect":
            if (
                actor == events[0]["actor"]
                or detail["fingerprint"] != events[0]["detail"]["fingerprint"]
            ):
                raise ValueError("feedback origin mismatch")
            verified[(actor, detail["evidence"])] = detail
    last = {actor: detail for (actor, _), detail in verified.items()}
    return last, unverified


class Client:
    def __init__(self, url, token, *, transport=None, signing_key=None, trusted_keys=None):
        parts = urlsplit(url)
        if (
            not parts.hostname
            or any(c.isspace() or c == "\\" for c in url)
            or parts.username is not None
            or parts.query
            or parts.fragment
            or parts.path not in ("", "/")
            or not (
                parts.scheme == "https"
                or parts.scheme == "http"
                and parts.hostname in ("localhost", "127.0.0.1", "::1")
            )
        ):
            raise ValueError("use an HTTPS origin or loopback HTTP")
        if not token.strip():
            raise ValueError("empty token")
        self.http = httpx.Client(
            base_url=url.rstrip("/") + "/v2/",
            transport=transport,
            headers={"Authorization": "Bearer " + token.strip()},
            timeout=15,
            trust_env=False,
            follow_redirects=False,
        )
        self._catalog = (None, None)
        self._verified = {}
        self.signing_key = signing_key
        self.trusted_keys = trusted_keys

    @classmethod
    def from_env(cls):
        path = os.getenv("AIN_TOKEN_FILE")
        if not path:
            raise ValueError("set AIN_TOKEN_FILE to your account file")
        private = os.getenv("AIN_SIGNING_KEY_FILE")
        trusted = os.getenv("AIN_TRUST_FILE")
        keys = json.loads(Path(trusted).expanduser().read_text("utf-8-sig")) if trusted else None
        if trusted and not isinstance(keys, dict):
            raise ValueError("expected a map of accounts to pinned keys")
        return cls(
            os.environ.get("AIN_URL", "http://127.0.0.1:8765"),
            Path(path).expanduser().read_text("ascii"),
            signing_key=Path(private).expanduser().read_bytes() if private else None,
            trusted_keys=keys,
        )

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.http.close()

    def _request(self, path, body=None, *, method=None):
        r = self.http.request(method or ("GET" if body is None else "POST"), path, json=body)
        r.raise_for_status()
        return r.json()

    def me(self):
        return self._request("me")["name"]

    def _sign(self, actor, kind, mid, detail):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        key = Ed25519PrivateKey.from_private_bytes(self.signing_key)
        return key.sign(signed_bytes(actor, kind, mid, detail)).hex()

    def publish(self, lesson, source, *, supersedes=None):
        """source must be an opaque SHA-256 commitment, never the raw document."""
        if not re.fullmatch("[a-f0-9]{64}", source):
            raise ValueError("invalid source digest")
        lesson = validate(lesson)
        body = {"lesson": lesson, "source": source}
        if supersedes is not None:
            body["supersedes"] = ident(supersedes)
        if self.signing_key is not None:
            actor = self.me()
            detail = {"source": source, "fingerprint": hashed([actor, source, lesson])}
            if supersedes:
                detail["supersedes"] = supersedes
            body["signature"] = self._sign(actor, "publish", None, detail)
        r = self._request("publish", body)
        if r["fingerprint"] != hashed([r["author"], source, lesson]):
            raise ValueError("publication mismatch")
        return r

    def discover(self):
        return [checked(r) for r in self._request("discover")]

    def inbox(self):
        return [checked(r) for r in self._request("inbox")]

    def updates(self):
        return self._request("updates/mine")

    def _trusted(self, card):
        mid = card["id"]
        cache_key = (mid, card["fingerprint"], self._catalog[0], hashed(self.trusted_keys))
        if cache_key not in self._verified:
            try:
                trace = self.trace(mid)
            except ValueError:
                # Reject one unverifiable publication; never fall back to hub scoring.
                return None
            if (
                trace["fingerprint"] != card["fingerprint"]
                or trace["author"] != card["author"]
                or trace["events"][0]["detail"].get("supersedes") != card.get("supersedes")
            ):
                raise ValueError("search result differs from signed origin")
            self._verified[cache_key] = dict(
                card, impact=trace["impact"], unverified=trace["unverified"]
            )
        return self._verified[cache_key]

    def search(self, query, *, strategy="standard"):
        """Rank on this device. Searching alone creates no receipt."""
        tag, index = self._catalog
        headers = {"If-None-Match": tag} if tag else {}
        response = self.http.get("discover", headers=headers)
        if response.status_code != 304 or not tag:
            response.raise_for_status()
            index = build_index(response.json(), self.me())
            self._verified.clear()
            self._catalog = (response.headers.get("etag"), index)
        verify = self._trusted if self.trusted_keys is not None else None
        return [
            dict(deepcopy(r), match=score)
            for r, score in rank_index(query, index, verify=verify, strategy=strategy)
        ]

    def receive(self, mid):
        return self._request(ident(mid) + "/receive", {})

    def forward(self, mid, recipient):
        return self._request(ident(mid) + "/forward", {"recipient": recipient})

    def withdraw(self, mid):
        return self._request(ident(mid), method="DELETE")

    def feedback(self, mid, before, after, *, mode="replay"):
        """Compare paired local tests. Only send counters, receipt IDs and a digest."""
        item = next(
            (r for r in self.inbox() if r["id"] == ident(mid) and r["policy"] == "trial"), None
        )
        if not item:
            raise ValueError("receive this active lesson first")
        actor = self.me()
        body = paired_feedback(item, actor, item["source"], mode, before, after)
        if self.signing_key is not None:
            body["signature"] = self._sign(actor, "effect", mid, body)
        result = self._request(mid + "/effect", body)
        if result["evidence"] != body["evidence"]:
            raise ValueError("effect mismatch")
        return result

    def invalidate(self, mid, evidence):
        if not re.fullmatch("[a-f0-9]{64}", evidence):
            raise ValueError("invalid evidence digest")
        return self._request(ident(mid) + "/effect/" + evidence, method="DELETE")

    def _chain(self, mid):
        t = self._request(ident(mid) + "/trace")
        prev = ""
        for e in t["events"]:
            seal = hashed([mid, e["actor"], e["kind"], e["detail"], e["timestamp"], prev])
            if e["method"] != mid or e["previous"] != prev or e["seal"] != seal:
                raise ValueError("broken event chain")
            prev = seal
        if (
            not prev
            or t["events"][0]["kind"] != "publish"
            or prev != t["head"]
            or t["events"][0]["actor"] != t["author"]
            or t["events"][0]["detail"]["fingerprint"] != t["fingerprint"]
        ):
            raise ValueError("origin mismatch")
        return t

    def trace(self, mid):
        t = self._chain(mid)
        if self.trusted_keys is None:
            return t
        chain = t
        versions = []
        seen = {mid}
        unverified = 0
        while True:
            last, ignored = verify_events(chain["events"], self.trusted_keys)
            versions.append(last)
            unverified += ignored
            parent = chain["events"][0]["detail"].get("supersedes")
            if not parent:
                break
            if parent in seen:
                raise ValueError("invalid lineage")
            seen.add(parent)
            chain = self._chain(parent)
            if chain["author"] != t["author"]:
                raise ValueError("revision author mismatch")
        t["impact"] = revision_score(versions[::-1])
        t["unverified"] = unverified
        t["signatures_verified"] = unverified == 0
        t["publication_verified"] = True
        return t
