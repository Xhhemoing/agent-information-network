"""Synchronous client for a single team identity."""

import os
import re
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .learning import build_index, checked, hashed, paired_feedback, rank_index, validate


def ident(value):
    if not re.fullmatch("[a-f0-9]{32}", value):
        raise ValueError("expected 32 hex digits for lesson ID")
    return value


class Client:
    def __init__(self, url, token, *, transport=None):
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

    @classmethod
    def from_env(cls):
        path = os.getenv("AIN_TOKEN_FILE")
        if not path:
            raise ValueError("set AIN_TOKEN_FILE to your account file")
        return cls(
            os.environ.get("AIN_URL", "http://127.0.0.1:8765"),
            Path(path).expanduser().read_text("ascii"),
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

    def publish(self, lesson, source):
        """source must be an opaque SHA-256 commitment, never the raw document."""
        if not re.fullmatch("[a-f0-9]{64}", source):
            raise ValueError("invalid source digest")
        lesson = validate(lesson)
        r = self._request("publish", {"lesson": lesson, "source": source})
        if r["fingerprint"] != hashed([r["author"], source, lesson]):
            raise ValueError("publication mismatch")
        return r

    def discover(self):
        return [checked(r) for r in self._request("discover")]

    def inbox(self):
        return [checked(r) for r in self._request("inbox")]

    def updates(self):
        return self._request("updates/mine")

    def search(self, query):
        """Rank on this device. Searching alone creates no receipt."""
        tag, index = self._catalog
        headers = {"If-None-Match": tag} if tag else {}
        response = self.http.get("discover", headers=headers)
        if response.status_code != 304 or not tag:
            response.raise_for_status()
            index = build_index(response.json(), self.me())
            self._catalog = (response.headers.get("etag"), index)
        return [dict(deepcopy(r), match=score) for r, score in rank_index(query, index)]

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
        body = paired_feedback(item, self.me(), item["source"], mode, before, after)
        result = self._request(mid + "/effect", body)
        if result["evidence"] != body["evidence"]:
            raise ValueError("effect mismatch")
        return result

    def invalidate(self, mid, evidence):
        if not re.fullmatch("[a-f0-9]{64}", evidence):
            raise ValueError("invalid evidence digest")
        return self._request(ident(mid) + "/effect/" + evidence, method="DELETE")

    def trace(self, mid):
        t = self._request(ident(mid) + "/trace")
        prev = ""
        for e in t["events"]:
            seal = hashed([mid, e["actor"], e["kind"], e["detail"], e["timestamp"], prev])
            if e["method"] != mid or e["previous"] != prev or e["seal"] != seal:
                raise ValueError("broken event chain")
            prev = seal
        if (
            not prev
            or prev != t["head"]
            or t["events"][0]["actor"] != t["author"]
            or t["events"][0]["detail"]["fingerprint"] != t["fingerprint"]
        ):
            raise ValueError("origin mismatch")
        return t
