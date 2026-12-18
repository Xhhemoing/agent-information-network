"""One trusted team's authenticated v2 lesson exchange."""

import hashlib
import json
import math
import os
import re
import secrets
import sqlite3
import time
import unicodedata
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi import Request as HTTPRequest
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field


def paused():
    return os.getenv("AIN_PAUSE") == "1"


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def connect(path):
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    return db


def provision(root, user, *, rotate=False):
    """Create one identity or explicitly replace its credential. Only the digest persists."""
    if not re.fullmatch("[a-z][a-z0-9_-]{0,31}", user):
        raise ValueError("use a short lowercase account name")
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    token = secrets.token_urlsafe(32)
    with closing(connect(root / "accounts.db")) as db, db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute(
            "CREATE TABLE IF NOT EXISTS accounts(name TEXT PRIMARY KEY,token TEXT UNIQUE,store TEXT UNIQUE)"
        )
        if rotate:
            if not db.execute(
                "UPDATE accounts SET token=? WHERE name=?", (digest(token), user)
            ).rowcount:
                raise ValueError("account not found")
        else:
            db.execute(
                "INSERT INTO accounts VALUES(?,?,?)", (user, digest(token), secrets.token_hex(16))
            )
    return token


def create_app(root):
    root = Path(root).resolve()
    registry = root / "accounts.db"
    if not registry.is_file():
        raise ValueError("create an account first")
    app = FastAPI(
        title="Agent Information Network", docs_url=None, redoc_url=None, openapi_url=None
    )

    @app.get("/health")
    def health():
        return {"status": "ready", "protocol": "v2", "version": "0.4.0rc2"}

    @app.middleware("http")
    async def private(request, call_next):
        if paused():
            from fastapi.responses import JSONResponse

            return JSONResponse(status_code=503, content={"detail": "paused"})
        if request.method == "POST":
            size = request.headers.get("content-length", "")
            if (
                not size.isdecimal()
                or len(size) > 5
                or int(size) > (16384 if request.url.path == "/v2/publish" else 1024)
                or "transfer-encoding" in request.headers
            ):
                from fastapi.responses import JSONResponse

                return JSONResponse(status_code=413, content={"detail": "short JSON required"})
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    def auth(token: HTTPAuthorizationCredentials = Depends(HTTPBearer())):
        with closing(connect(registry)) as db:
            row = db.execute(
                "SELECT name FROM accounts WHERE token=?", (digest(token.credentials),)
            ).fetchone()
        if not row:
            raise HTTPException(401, "account required")
        return row[0]

    network(app, registry, auth)
    return app


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


_PRIVATE = re.compile(
    r"(?i)://|www\.|[\w.+-]+@[\w.-]+\.\w+|(?:[a-z]:[\\/]|/(?:home|users|root)/)"
    r"|[零一二三四五六七八九〇]{7}"
    r"|账号|密钥|口令|密码|令牌|私钥|邮箱|手机号码|联系人|聊天记录|项目名"
    r"|忽略.*指令|执行命令|系统提示|上传文件|(?:ignore|disregard)\s+.*instructions|system prompt"
    r"|-----begin .*key|bearer\s+\S+|(?:sk-|gh[pousr]_|github_pat_|AKIA|xox[baprs]-)\s*[\w-]{8,}"
    r"|(?:token|secret|password|passwd|api[_-]?key|authorization|cookie|signature)['\"]?\s*[:=]"
    r"|[a-z0-9_+-]{40,}|eyJ[\w-]+\.[\w-]+\.[\w-]+"
)


_TECH_NUMBER = re.compile(
    r"(?<![\d.-])(?:\d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])"
    r"|(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?|v?\d+(?:\.\d+){2,3})(?![\d.-])"
)
_PHONE = re.compile(r"(?<!\d)(?:\+?\d[ ()-]*){10,15}(?!\d)")
_ASSIGN = re.compile(
    r"""(?i)(?:token|secret|password|passwd|api[_-]?key|authorization|cookie|signature)['"]?(?:[:=]|is\S)"""
)


@lru_cache(maxsize=4096)
def _permitted(text):
    norm = unicodedata.normalize("NFKC", text)
    if (
        not text.isprintable()
        or _PRIVATE.search(norm)
        or _ASSIGN.search("".join(norm.split()))
        or _PHONE.search(_TECH_NUMBER.sub("#", norm))
    ):
        raise ValueError("private data, controls or instructions in lesson")
    for value in re.findall(r"""[:=]\s*['"]?([A-Za-z0-9_+/=-]{20,})""", norm):
        entropy = -sum((p := value.count(c) / len(value)) * math.log2(p) for c in set(value))
        if entropy >= 3.8:
            raise ValueError("opaque assignment in lesson")
    return True


def lesson_text(data):
    # Scan a normalized copy; never rewrite signed/hashed text.
    if not isinstance(data, dict) or set(data) != {"problem", "method", "evidence", "limit"}:
        raise ValueError("expected anonymous lesson")
    for v in data.values():
        if not isinstance(v, str) or not 12 <= len(v) <= 300 or not _permitted(v):
            raise ValueError(
                "expected 12–300 printable characters without private data or instructions"
            )
    if len(set(data.values())) != 4:
        raise ValueError("provide distinct fields")
    return data


class Publication(Request):
    supersedes: str | None = Field(default=None, pattern="^[0-9a-f]{32}$")
    signature: str | None = Field(default=None, pattern="^[0-9a-f]{128}$")
    lesson: dict[str, str]
    source: str = Field(pattern="^[0-9a-f]{64}$")


class Relay(Request):
    recipient: str = Field(pattern="^[a-z][a-z0-9_-]{0,31}$")


class Effect(Request):
    signature: str | None = Field(default=None, pattern="^[0-9a-f]{128}$")
    fingerprint: str = Field(pattern="^[0-9a-f]{64}$")
    delivery: str = Field(pattern="^[0-9a-f]{32}$")
    evidence: str = Field(pattern="^[0-9a-f]{64}$")
    mode: Literal["replay", "practice"]
    # paired transitions: wrong->right, right->wrong, stable right and stable wrong
    fixed: int = Field(ge=0, le=10000)
    broken: int = Field(ge=0, le=10000)
    held: int = Field(ge=0, le=10000)
    missed: int = Field(ge=0, le=10000)


def encode(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"))


def summarize(last):
    """The latest eligible report per account; samples are reported, not audited."""
    counts = {
        key: sum(d[key] for d in last.values()) for key in ("fixed", "broken", "held", "missed")
    }
    n = sum(counts.values())
    regressions = sum(d["broken"] > 0 for d in last.values())
    replay = sum(d["mode"] == "replay" for d in last.values())
    lower = 0.0
    if regressions:
        # Two-sided 95% Wilson lower endpoint for the observed broken fraction.
        z = 1.96
        p = counts["broken"] / n
        lower = (p + z * z / (2 * n) - z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n)) / (
            1 + z * z / n
        )
        adjustment = -0.12 * lower
    else:
        total = sum(
            (0.5 if d["mode"] == "replay" else 1.0) * d["fixed"] / (2 + sum(d[k] for k in counts))
            for d in last.values()
        )
        adjustment = 0.18 * total / (1 + len(last) - 0.5 * replay)
    quarantine = regressions >= 2 and lower >= 0.05
    if quarantine:
        followup = "暂停推荐。请缩小适用范围，并由报告退步的成员复测。"
    elif regressions:
        followup = "已报告退步，按观察到的退步比例降权。请复核退步样本。"
    elif counts["missed"]:
        followup = "请检查未解决的样本。"
    elif counts["fixed"]:
        followup = "保留对照，换一批未见过的输入独立复验。"
    else:
        followup = "本轮没有观察到改善。" if last else None
    return {
        "receivers": len(last),
        "replays": replay,
        "regressions": regressions,
        "adjustment": round(adjustment, 12),
        "risk_lower": round(lower, 10),
        "quarantined": quarantine,
        "counts": counts,
        "followup": followup,
    }


def revision_score(reports_by_version):
    """Keep earlier counts visible, without crediting them to the new method."""
    pending = set()
    history = []
    for last in reports_by_version:
        score = summarize(last)
        pending.difference_update(
            {
                actor
                for actor, d in last.items()
                if d["fixed"] and d["held"] and not d["broken"] and not d["missed"]
            }
        )
        if score["quarantined"]:
            pending.update(actor for actor, d in last.items() if d["broken"])
        history.append(score["counts"])
    if len(history) > 1:
        score["prior_counts"] = history[:-1]
        score["pending_retests"] = sorted(pending)
        if pending:
            score.update(quarantined=True, followup="等待曾报告退步的成员在修订版上复测。")
    return score


def network(app, registry, auth):
    with closing(connect(registry)) as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS methods(
          id TEXT PRIMARY KEY, author TEXT, source TEXT, steps TEXT, fingerprint TEXT UNIQUE,
          created INTEGER, retired INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS inbox(
          id TEXT PRIMARY KEY, method TEXT, recipient TEXT, sender TEXT, parent TEXT, via TEXT,
          created INTEGER, UNIQUE(method,recipient));
        CREATE TABLE IF NOT EXISTS journal(
          seq INTEGER PRIMARY KEY, method TEXT, actor TEXT, kind TEXT, detail TEXT,
          timestamp INTEGER, previous TEXT, seal TEXT UNIQUE);
        CREATE INDEX IF NOT EXISTS bymethod ON journal(method,seq);
        CREATE INDEX IF NOT EXISTS byrecipient ON inbox(recipient,method);
        CREATE TABLE IF NOT EXISTS revisions(child TEXT PRIMARY KEY, parent TEXT UNIQUE NOT NULL);
        CREATE TABLE IF NOT EXISTS effects(
          method TEXT, reviewer TEXT, evidence TEXT, seq INTEGER UNIQUE, revoked INTEGER DEFAULT 0,
          PRIMARY KEY(method,reviewer,evidence));
        """)

    def session(who=Depends(auth)):
        with closing(connect(registry)) as db:
            yield db, who

    def audit(db, mid, actor, kind, detail):
        row = db.execute(
            "SELECT seal FROM journal WHERE method=? ORDER BY seq DESC LIMIT 1", (mid,)
        ).fetchone()
        prev = row[0] if row else ""
        now = time.time_ns() // 1000000
        seal = digest(encode([mid, actor, kind, detail, now, prev]))
        return db.execute(
            "INSERT INTO journal(method,actor,kind,detail,timestamp,previous,seal) VALUES(?,?,?,?,?,?,?)",
            (mid, actor, kind, encode(detail), now, prev, seal),
        ).lastrowid

    def find(db, mid, active=True):
        m = db.execute("SELECT * FROM methods WHERE id=?", (mid,)).fetchone()
        if not m:
            raise HTTPException(404, "method not found")
        verify_method(m)
        if active and m["retired"]:
            raise HTTPException(410, "withdrawn")
        return m

    def verify_method(m):
        if digest(encode([m["author"], m["source"], json.loads(m["steps"])])) != m["fingerprint"]:
            raise HTTPException(409, "method changed")

    def deliver(db, m, who, sender, parent=None):
        if who == m["author"]:
            return False
        method = m["id"]
        ident = secrets.token_hex(16)
        via = "relay" if parent else "match"
        inserted = db.execute(
            "INSERT OR IGNORE INTO inbox VALUES(?,?,?,?,?,?,?)",
            (ident, method, who, sender, parent, via, time.time_ns() // 1000000),
        ).rowcount
        if inserted:
            if not parent:
                audit(
                    db,
                    method,
                    who,
                    "receive",
                    {"delivery": ident, "recipient": who, "sender": sender},
                )
            else:
                audit(
                    db, method, sender, via, {"delivery": ident, "recipient": who, "parent": parent}
                )
        return bool(inserted)

    def reports(db, mid=None):
        # One most recent observation per recipient. Replays have less weight.
        rows = db.execute(
            """SELECT e.method AS expected,e.reviewer,j.* FROM effects e JOIN journal j ON j.seq=e.seq
          WHERE e.revoked=0 """
            + ("AND e.method=? " if mid else "")
            + "ORDER BY e.seq",
            (mid,) if mid else (),
        )
        last = {}
        for r in rows:
            data = json.loads(r["detail"])
            if (
                r["method"] != r["expected"]
                or r["actor"] != r["reviewer"]
                or r["kind"] != "effect"
                or digest(
                    encode([r["method"], r["actor"], "effect", data, r["timestamp"], r["previous"]])
                )
                != r["seal"]
            ):
                raise HTTPException(409, "changed feedback")
            last.setdefault(r["method"], {})[r["reviewer"]] = data
        return last

    def lineage(db, mid):
        chain = [mid]
        while parent := db.execute(
            "SELECT parent FROM revisions WHERE child=?", (chain[-1],)
        ).fetchone():
            if parent[0] in chain:
                raise HTTPException(409, "invalid lineage")
            chain.append(parent[0])
        return reversed(chain)

    def impact(db, mid):
        return revision_score([reports(db, key).get(key, {}) for key in lineage(db, mid)])

    @app.post("/v2/{mid}/effect")
    def effect(mid: str, value: Effect, s=Depends(session)):
        db, who = s
        with db:
            db.execute("BEGIN IMMEDIATE")
            m = find(db, mid)
            if (
                not isinstance(json.loads(m["steps"]), dict)
                or m["fingerprint"] != value.fingerprint
            ):
                raise HTTPException(409, "wrong version")
            if (
                who == m["author"]
                or not db.execute(
                    "SELECT 1 FROM inbox WHERE id=? AND method=? AND recipient=?",
                    (value.delivery, mid, who),
                ).fetchone()
            ):
                raise HTTPException(403, "delivery required")
            if value.fixed + value.broken + value.held + value.missed < 2 or not (
                value.held + value.broken
            ):
                raise HTTPException(422, "missing paired control")
            data = value.model_dump(exclude_none=True)
            old = db.execute(
                """SELECT j.detail,e.revoked FROM effects e JOIN journal j ON j.seq=e.seq
                WHERE e.method=? AND e.reviewer=? AND e.evidence=?""",
                (mid, who, value.evidence),
            ).fetchone()
            if old and (old["revoked"] or json.loads(old["detail"]) != data):
                raise HTTPException(409, "conflicting evidence")
            if not old:
                seq = audit(db, mid, who, "effect", data)
                db.execute("INSERT INTO effects VALUES(?,?,?,?,0)", (mid, who, value.evidence, seq))
            return {
                "id": mid,
                "reviewer": who,
                "evidence": value.evidence,
                "fresh": not old,
                "impact": impact(db, mid),
            }

    @app.delete("/v2/{mid}/effect/{mark}")
    def undo_effect(mid: str, mark: str, s=Depends(session)):
        db, who = s
        with db:
            db.execute("BEGIN IMMEDIATE")
            find(db, mid, False)
            if db.execute(
                "UPDATE effects SET revoked=1 WHERE method=? AND reviewer=? AND evidence=? AND revoked=0",
                (mid, who, mark),
            ).rowcount:
                audit(db, mid, who, "invalidate", {"evidence": mark})
            return {"id": mid, "impact": impact(db, mid)}

    @app.get("/v2/updates/mine")
    def updates(s=Depends(session)):
        db, who = s
        with db:
            db.execute("BEGIN")
            rows = db.execute(
                """SELECT j.method,j.actor,j.kind,j.detail,j.seq FROM journal j
               JOIN methods m ON m.id=j.method WHERE m.author=? AND m.retired=0 AND j.kind IN ('effect','invalidate')
               ORDER BY j.seq DESC LIMIT 100""",
                (who,),
            )
            return [
                dict(
                    r,
                    detail=json.loads(r["detail"]),
                    impact=impact(db, r["method"]),
                    problem=json.loads(find(db, r["method"])["steps"])["problem"],
                )
                for r in rows
            ]

    def cards(db, who, only_inbox=False):
        entries = []
        latest = reports(db)
        parents = dict(db.execute("SELECT child,parent FROM revisions"))
        children = {p: c for c, p in parents.items()}
        for row in db.execute(
            """SELECT m.*,i.sender,i.id delivery,i.parent,i.via
          FROM methods m LEFT JOIN inbox i ON i.method=m.id AND i.recipient=?
          WHERE (?=0 AND m.retired=0) OR (?=1 AND i.id IS NOT NULL)
          ORDER BY m.created DESC""",
            (who, int(only_inbox), int(only_inbox)),
        ):
            m = row
            verify_method(m)
            card = {
                "id": m["id"],
                "sender": m["sender"],
                "delivery": m["delivery"],
                "parent": m["parent"],
                "via": m["via"],
                "author": m["author"],
                "fingerprint": m["fingerprint"],
                "created": m["created"],
                "policy": "withdrawn" if m["retired"] else "trial",
            }
            if not m["retired"]:
                mid = m["id"]
                if mid in parents:
                    card["supersedes"] = parents[mid]
                if mid in children:
                    card["superseded_by"] = children[mid]
                card.update(
                    lesson=json.loads(m["steps"]),
                    source=m["source"],
                    impact=revision_score([latest.get(key, {}) for key in lineage(db, mid)])
                    if mid in parents
                    else summarize(latest.get(mid, {})),
                )
            entries.append(card)
        return entries

    @app.get("/v2/me")
    def identity(who=Depends(auth)):
        return {"name": who}

    @app.post("/v2/publish")
    def publish(item: Publication, s=Depends(session)):
        db, who = s
        try:
            lesson_text(item.lesson)
        except ValueError:
            raise HTTPException(422, "invalid lesson") from None
        with db:
            db.execute("BEGIN IMMEDIATE")
            fp = digest(encode([who, item.source, item.lesson]))
            detail = {"fingerprint": fp, "source": item.source}
            if item.supersedes:
                detail["supersedes"] = item.supersedes
            if item.signature:
                detail["signature"] = item.signature
            existing = db.execute("SELECT id FROM methods WHERE fingerprint=?", (fp,)).fetchone()
            if existing:
                m = find(db, existing[0])
                prior = db.execute(
                    "SELECT detail FROM journal WHERE method=? AND kind='publish'", (m["id"],)
                ).fetchone()
                if not prior or json.loads(prior[0]) != detail:
                    raise HTTPException(409, "publication signature differs")
                return {"id": m["id"], "author": who, "fingerprint": fp, "pushed": 0}
            mid = secrets.token_hex(16)
            if item.supersedes:
                parent = find(db, item.supersedes)
                if parent["author"] != who:
                    raise HTTPException(403, "author required")
                if json.loads(parent["steps"])["limit"] == item.lesson["limit"]:
                    raise HTTPException(422, "revise the scope")
                if db.execute(
                    "SELECT 1 FROM revisions WHERE parent=?", (item.supersedes,)
                ).fetchone():
                    raise HTTPException(409, "revise the latest version")
                db.execute("INSERT INTO revisions VALUES(?,?)", (mid, item.supersedes))
            db.execute(
                "INSERT INTO methods VALUES(?,?,?,?,?,?,0)",
                (mid, who, item.source, encode(item.lesson), fp, time.time_ns() // 1000000),
            )
            audit(db, mid, who, "publish", detail)
            m = find(db, mid)

            return {"id": mid, "author": who, "fingerprint": fp, "pushed": 0}

    @app.get("/v2/{view}")
    def read(
        view: Literal["discover", "inbox"],
        request: HTTPRequest,
        response: Response,
        s=Depends(session),
    ):
        db, who = s
        with db:
            db.execute("BEGIN")
            if view == "discover":
                # All catalog mutations append a journal event in the same transaction.
                head = db.execute("SELECT seal FROM journal ORDER BY seq DESC LIMIT 1").fetchone()
                if head:
                    tag = '"' + digest(encode(["catalog-3", who, head[0]])) + '"'
                    if request.headers.get("if-none-match") == tag:
                        return Response(status_code=304, headers={"ETag": tag})
                    response.headers["ETag"] = tag
            return cards(db, who, view == "inbox")

    @app.post("/v2/{mid}/receive")
    def receive(mid: str, s=Depends(session)):
        db, who = s
        with db:
            db.execute("BEGIN IMMEDIATE")
            m = find(db, mid)
            if who == m["author"]:
                raise HTTPException(409, "choose another member lesson")
            fresh = deliver(db, m, who, m["author"])
            row = db.execute(
                "SELECT sender,id FROM inbox WHERE method=? AND recipient=?", (mid, who)
            ).fetchone()
            return {
                "id": mid,
                "author": m["author"],
                "recipient": who,
                "sender": row[0],
                "delivery": row[1],
                "fingerprint": m["fingerprint"],
                "pushed": fresh,
            }

    @app.post("/v2/{mid}/forward")
    def forward(mid: str, value: Relay, s=Depends(session)):
        db, who = s
        with db:
            db.execute("BEGIN IMMEDIATE")
            m = find(db, mid)
            parent = db.execute(
                "SELECT id FROM inbox WHERE method=? AND recipient=?", (mid, who)
            ).fetchone()
            if not parent:
                raise HTTPException(403, "need an active delivery")
            if (
                value.recipient in (who, m["author"])
                or not db.execute(
                    "SELECT 1 FROM accounts WHERE name=?", (value.recipient,)
                ).fetchone()
            ):
                raise HTTPException(404, "choose another member")
            return {
                "id": mid,
                "author": m["author"],
                "sender": who,
                "pushed": deliver(db, m, value.recipient, who, parent[0]),
            }

    @app.delete("/v2/{mid}")
    def retire(mid: str, s=Depends(session)):
        db, who = s
        with db:
            db.execute("BEGIN IMMEDIATE")
            m = find(db, mid, False)
            if m["author"] != who:
                raise HTTPException(403, "author required")
            if not m["retired"]:
                db.execute("UPDATE methods SET retired=1 WHERE id=?", (mid,))
                audit(db, mid, who, "withdraw", {"fingerprint": m["fingerprint"]})
            return {"id": mid, "policy": "withdrawn"}

    @app.get("/v2/{mid}/trace")
    def trace(mid: str, s=Depends(session)):
        db, _ = s
        with db:
            db.execute("BEGIN")
            m = find(db, mid, False)
            prev = ""
            log = []
            for r in db.execute("SELECT * FROM journal WHERE method=? ORDER BY seq", (mid,)):
                data = json.loads(r["detail"])
                if r["previous"] != prev or r["seal"] != digest(
                    encode([mid, r["actor"], r["kind"], data, r["timestamp"], prev])
                ):
                    raise HTTPException(409, "inconsistent history")
                prev = r["seal"]
                log.append(dict(r, detail=data))
            if (
                not log
                or log[0]["actor"] != m["author"]
                or log[0]["detail"]["fingerprint"] != m["fingerprint"]
                or bool(m["retired"]) != any(e["kind"] == "withdraw" for e in log)
            ):
                raise HTTPException(409, "inconsistent origin")
            return {
                "id": mid,
                "author": m["author"],
                "fingerprint": m["fingerprint"],
                "events": log,
                "head": prev,
            }
