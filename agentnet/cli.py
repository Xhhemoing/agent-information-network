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
from .trials import apply_trial, draft, draft_request, extract, load, sync


def local_completion(request, model, port):
    with httpx.Client(timeout=120, trust_env=False, follow_redirects=False) as http:
        response = http.post(
            f"http://127.0.0.1:{port}/v1/chat/completions",
            json={
                "model": model,
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "user", "content": json.dumps(request, ensure_ascii=False)}],
            },
        )
        response.raise_for_status()
        return json.loads(response.json()["choices"][0]["message"]["content"])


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
    if cmd == "keygen":
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        key = Ed25519PrivateKey.generate()
        args.out.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(key.private_bytes_raw())
        return {"public_key": key.public_key().public_bytes_raw().hex()}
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
        doc = load(args.file)
        if args.prompt:
            return draft_request(doc)
        if args.model:
            return draft(doc, lambda request: local_completion(request, args.model, args.port))
        if args.response:
            return draft(doc, lambda _: load(args.response))
        return extract(doc)
    with Client.from_env() as c:
        if cmd in ("me", "inbox", "discover", "updates"):
            return getattr(c, cmd)()
        if cmd in ("trace", "receive", "withdraw"):
            return getattr(c, cmd)(args.id)
        if cmd == "search":
            return c.search(args.query, strategy=args.strategy)
        if cmd == "submit":
            return apply_trial(c, load(args.file), preview=load(args.draft) if args.draft else None)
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
    sub.add_parser("keygen").add_argument("--out", type=Path, required=True)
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
    extract_parser = sub.add_parser("extract")
    extract_parser.add_argument("file", type=Path)
    generator = extract_parser.add_mutually_exclusive_group()
    generator.add_argument("--model", help="model hosted by a loopback chat completions server")
    generator.add_argument("--prompt", action="store_true", help="preview the model request")
    generator.add_argument(
        "--response", type=Path, help="validate a model response from a JSON file"
    )
    extract_parser.add_argument("--port", type=int, default=11434)
    submit = sub.add_parser("submit")
    submit.add_argument("file", type=Path)
    submit.add_argument(
        "--draft", type=Path, help="publish this reviewed draft against the original trial"
    )
    search = sub.add_parser("search")
    search.add_argument("query")
    search.add_argument("--strategy", choices=["standard", "gain"], default="standard")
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
