"""An isolated end-to-end example using the real HTTP routes and a temporary SQLite store."""

import socket
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn

from .client import Client
from .hub import create_app, provision
from .learning import hashed
from .trials import extract


def observations():
    before = [
        {"input": hashed(k), "flag": True, "expected": k != "missing", "actual": True}
        for k in ("first", "second", "missing")
    ]
    after = [dict(r, actual=r["expected"]) for r in reversed(before)]
    return {"before": before, "after": after}


@contextmanager
def loopback(app):
    """Bind only a random local port and close it even when a client fails."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(
            uvicorn.Config(app, log_level="error", access_log=False, proxy_headers=False)
        )
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("local hub failed to start")
                time.sleep(0.02)
            yield "http://127.0.0.1:" + str(sock.getsockname()[1])
        finally:
            server.should_exit = True
            thread.join(timeout=10)


def demo():
    with TemporaryDirectory() as tmp:
        tokens = [provision(Path(tmp), name) for name in ("author", "reader")]
        app = create_app(tmp)
        with loopback(app) as url, Client(url, tokens[0]) as a, Client(url, tokens[1]) as b:
            trial = observations()
            lesson = extract(trial)
            item = a.publish(lesson, hashed(trial))
            hit = b.search("成功标志在正确与错误的样本里都为真，怎么验证？")[0]
            if hit["id"] != item["id"]:
                raise RuntimeError("unexpected match")
            mid = item["id"]
            b.receive(mid)
            # A second task with independently labelled observations.
            before = [
                {"input": hashed(k), "expected": k == "valid", "actual": True}
                for k in ("valid", "incomplete", "late")
            ]
            after = [dict(r, actual=r["expected"]) for r in before]
            result = b.feedback(mid, before, after)
            trace = a.trace(mid)
            if result["impact"]["counts"]["fixed"] != 2:
                raise RuntimeError("unexpected counters")
            return {
                "author": item["author"],
                "receiver": result["reviewer"],
                "lesson": lesson,
                "events": [e["kind"] for e in trace["events"]],
                "feedback": a.updates()[0]["impact"],
            }
