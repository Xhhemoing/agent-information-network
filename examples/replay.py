"""Offline SDK example: a project runs its own named checks, before and after repair."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from agentnet.trials import from_checks, recall, remember, verify


def run(request):
    # The project, not the lesson, owns the assertions and the trusted runner.
    suite = json.loads(Path(request["suite"]).read_text())
    candidate = json.loads(Path(request["candidate"]).read_text())
    results, details = {}, {}
    for name in request["names"]:
        want, got = suite[name], candidate[name]
        results[name] = want == got
        if not results[name]:
            details[name] = f"expected {want}, got {got}"
    return {"nonce": request["nonce"], "results": results, "details": details}


def summary(prompt):
    # Fixed response for an offline example. Replace with a local model for real work.
    return {
        "problem": "History deletion can discard valid duplicates during reload.",
        "method": "Keep all rows until deletion. Then remove every row with the deleted ID.",
        "limit": "Only for a history that permits repeated IDs.",
        "evidence": prompt["evidence"],
    }


def demo(folder):
    db, suite, candidate = (
        folder / name for name in ("local.sqlite", "expected.json", "actual.json")
    )
    expected = {"count before deletion": 3, "count after deletion": 0, "neighbor count": 1}
    suite.write_text(json.dumps(expected))
    before = {name: name != "count before deletion" for name in expected}
    trial = from_checks("History deletion", before, dict.fromkeys(expected, True))
    remember(trial, summary, db, suite=suite)
    hit = recall("History deletion duplicates reload", db)[0]
    for count in (1, 3):
        candidate.write_text(json.dumps({**expected, "count before deletion": count}))
        receipt = verify(hit["trial"], db, suite, candidate, run)
        print(json.dumps(receipt, indent=2))
        if receipt["passed"] != (count == 3):
            raise RuntimeError("incorrect result")


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        demo(Path(directory))
