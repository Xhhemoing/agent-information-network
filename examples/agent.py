"""Run after configuring an author and a reader as described in the quickstart."""

import os
from pathlib import Path

from agentnet import Client, hashed
from agentnet.trials import apply_trial, load

# For the tutorial only. In deployment, give each process just its own token file.
directory = Path(os.environ["AIN_DEMO_DIR"]).expanduser()
url = os.environ.get("AIN_URL", "http://127.0.0.1:8765")
fixture = load(Path(__file__).with_name("sample.json"))
with Client(url, (directory / "author.token").read_text("ascii")) as author:
    posted = apply_trial(author, fixture)
    mid = posted["id"]
    with Client(url, (directory / "reader.token").read_text("ascii")) as reader:
        matches = reader.search("成功标志在正确与错误的样本里都为真，怎么验证？")
        if not any(hit["id"] == mid for hit in matches):
            raise RuntimeError("expected a match in a fresh hub")
        delivery = reader.receive(mid)
        before = [
            {"input": hashed(k), "expected": k == "ok", "actual": True}
            for k in ("ok", "partial", "timeout")
        ]
        after = [dict(r, actual=r["expected"]) for r in before]
        effect = reader.feedback(mid, before, after, mode="replay")
        print("Delivery:", delivery["delivery"], "New feedback:", effect["fresh"])
    print("Lesson:", mid)
    print("Events:", [e["kind"] for e in author.trace(mid)["events"]])
    print("Counters:", effect["impact"]["counts"])
