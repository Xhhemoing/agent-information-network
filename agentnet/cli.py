"""Command line entry point. All machine-readable results are JSON."""

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

import httpx

from .client import Client
from .hub import create_app, provision
from .trials import apply_trial, extract, load, sync


def account(args):
    args.out.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as f:
        try:
            token = provision(args.data, args.name, rotate=args.rotate)
        except Exception:
            f.close()
            args.out.unlink()
            raise
        f.write(token + "\n")
    return {"account": args.name, "token_file": str(args.out)}


def run(args):
    cmd = args.command
    if cmd == "model":
        from .semantic import fetch

        return fetch(args.directory)
    if cmd == "account":
        return account(args)
    if cmd == "serve":
        import uvicorn

        server = uvicorn.Server(
            uvicorn.Config(
                create_app(args.data),
                host="127.0.0.1",
                port=args.port,
                proxy_headers=False,
                access_log=False,
            )
        )
        server.run()
        if not server.started:
            raise RuntimeError("server failed to start")
        return
    if cmd == "demo":
        from .demo import demo

        return demo()
    if cmd == "mcp":
        from .bridge import serve

        return serve()
    if cmd == "extract":
        return extract(load(args.file))
    with Client.from_env() as c:
        if cmd in ("me", "inbox", "discover", "updates"):
            return getattr(c, cmd)()
        if cmd in ("trace", "receive", "withdraw"):
            return getattr(c, cmd)(args.id)
        if cmd == "search":
            return c.search(args.query)
        if cmd == "submit":
            return apply_trial(c, load(args.file))
        if cmd == "sync":
            return sync(c, args.directory)
        if cmd == "forward":
            return c.forward(args.id, args.recipient)
        if cmd == "invalidate":
            return c.invalidate(args.id, args.evidence)


def main():
    ap = argparse.ArgumentParser(
        prog="ain", description="Exchange evidence-backed lessons with your agents."
    )
    sub = ap.add_subparsers(dest="command", required=True)
    models = sub.add_parser("model").add_subparsers(required=True)
    models.add_parser("fetch").add_argument(
        "--directory", type=Path, default=Path("~/.cache/ain/e5-small")
    )
    for name, desc in [
        ("demo", "Run a disposable two-agent exchange"),
        ("mcp", "Run stdio tools (install the mcp extra)"),
        ("me", "Show your authenticated identity"),
        ("discover", "List team lessons"),
        ("inbox", "Show deliveries"),
        ("updates", "Read feedback on your lessons"),
    ]:
        sub.add_parser(name, help=desc)
    for name in ("account", "serve"):
        p = sub.add_parser(name)
        p.add_argument("--data", type=Path, required=True, help="private hub directory")
        if name == "account":
            p.add_argument("name")
            p.add_argument("--out", required=True, type=Path, help="new file for the credential")
            p.add_argument("--rotate", action="store_true")
        else:
            p.add_argument("--port", type=int, default=8765)
    for name in ("trace", "receive", "forward", "withdraw", "invalidate"):
        p = sub.add_parser(name)
        p.add_argument("id")
        if name == "forward":
            p.add_argument("recipient")
        if name == "invalidate":
            p.add_argument("evidence")
    for name in ("extract", "submit"):
        sub.add_parser(name).add_argument("file", type=Path)
    sub.add_parser("search").add_argument("query")
    sub.add_parser("sync").add_argument("directory", type=Path)
    try:
        result = run(ap.parse_args())
        if result is not None:
            if hasattr(sys.stdout, "reconfigure"):
                sys.stdout.reconfigure(encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2))
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        RuntimeError,
        ImportError,
        sqlite3.Error,
        httpx.HTTPError,
    ) as exc:
        print(f"ain: {exc}", file=sys.stderr)
        return 1
    return 0
