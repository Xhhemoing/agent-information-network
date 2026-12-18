"""Local trials: keep raw observations here, publish only a lesson or derived counts."""

import json
import os
import tempfile
from pathlib import Path

from .learning import hashed, paired, validate


def load(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 2_097_152:
        raise ValueError("expected a regular JSON file of at most 2 MiB")
    return json.loads(path.read_text("utf-8-sig"))


def extract(doc):
    """Infer when a true flag cannot distinguish correct from incorrect outputs."""

    def phase(name):
        return [{k: r[k] for k in ("input", "expected", "actual")} for r in doc[name]]

    a, b = phase("before"), phase("after")
    counts = paired(a, b)
    if counts["fixed"] < 1 or counts["held"] < 2 or counts["broken"] or counts["missed"]:
        raise ValueError("need a repair, two stable controls and no remaining errors")
    if {r["expected"] == r["actual"] for r in doc["before"] if r.get("flag") is True} != {
        True,
        False,
    }:
        raise ValueError("no ambiguous success flag")

    def digits(n):
        z = "零一二三四五六七八九"
        if n < 10:
            return z[n]
        for k, u in ((1000, "千"), (100, "百"), (10, "十")):
            if n < k:
                continue
            a, b = divmod(n, k)
            return (
                ("" if n < 20 else z[a])
                + u
                + ("零" if 0 < b < k // 10 else "")
                + (digits(b) if b else "")
            )

    lesson = validate(
        {
            "problem": "同一个成功标志在正确与错误的样本里都为真，怎样识别被掩盖的错误？",
            "method": "把同一标志下的样本按结果是否符合预期分开。按输入逐条核对改动前后的实际结果，保留原来正确的对照。",
            "evidence": "本地对照共"
            + digits(len(a))
            + "组。结果偏离预期的样本从"
            + digits(counts["fixed"])
            + "组降到零，原先正确的样本均保留。",
            "limit": "结果只覆盖本批输入。成功标志不能代替结果核对，预期本身也需独立检查。",
        }
    )
    return lesson


def draft_request(doc):
    """Only share an explicitly authored context and locally computed totals."""
    from .hub import _permitted

    context = doc["context"]
    if not isinstance(context, str) or not 12 <= len(context) <= 300:
        raise ValueError("supply a short, sanitized context")
    _permitted(context)
    stats = paired(doc["before"], doc["after"])
    evidence = (
        f"配对 {sum(stats.values())} 项：修正 {stats['fixed']}，退步 {stats['broken']}，"
        f"保持正确 {stats['held']}，仍未解决 {stats['missed']}。"
    )
    return {
        "instruction": "根据 context 提炼一条可复验的经验。只返回 JSON 对象，键为 problem, method, evidence, limit。每项 12 至 300 字，evidence 必须逐字复制。不要推断未测试的结论。",
        "context": context,
        "evidence": evidence,
    }


def draft(doc, generate):
    request = draft_request(doc)
    lesson = validate(generate(dict(request)))
    if lesson["evidence"] != request["evidence"]:
        raise ValueError("model changed measured outcomes")
    return {"trial": hashed(doc), "lesson": lesson, "commitment": hashed([doc, lesson])}


def reviewed(doc, preview):
    if preview["trial"] != hashed(doc) or preview.get("commitment") != hashed(
        [doc, preview["lesson"]]
    ):
        raise ValueError("draft belongs to another trial")
    return draft(doc, lambda _: preview["lesson"])["lesson"]


def apply_trial(client, doc, *, preview=None):
    if preview is not None:
        if "id" in doc or "lesson" in doc:
            raise ValueError("expected an unpublished trial")
        lesson = reviewed(doc, preview)
        return client.publish(
            lesson, hashed([doc["before"], doc["after"]]), supersedes=doc.get("supersedes")
        )
    if "id" in doc:
        return client.feedback(
            doc["id"], doc["before"], doc["after"], mode=doc.get("mode", "replay")
        )
    if "lesson" in doc:
        # Authored lessons must include local controls but can describe any domain.
        paired(doc["before"], doc["after"])
        lesson = doc["lesson"]
    else:
        lesson = extract(doc)
    return client.publish(
        lesson, hashed([doc["before"], doc["after"]]), supersedes=doc.get("supersedes")
    )


def sync(client, directory):
    """Reconcile one private outbox. Each filename and its observations are immutable."""
    directory = Path(directory).resolve(strict=True)
    state = directory / ".ain-state"
    owner = hashed([str(client.http.base_url), client.me()])
    history = load(state) if state.exists() else {"owner": owner, "entries": {}}
    if history["owner"] != owner:
        raise ValueError("outbox belongs to another account or hub")
    entries = history["entries"]

    def save():
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as f:
            f.write(json.dumps(history).encode())
        os.replace(f.name, state)

    files = {p.name: p for p in directory.iterdir() if p.name.endswith(".trial.json")}
    changes = []
    invalid = []
    for name, entry in entries.items():
        if entry.get("revoked"):
            if name in files:
                invalid.append(name)
            continue
        try:
            if name in files and hashed(load(files[name])) == entry["digest"]:
                continue
        except ValueError:
            pass
        if entry.get("evidence"):
            client.invalidate(entry["id"], entry["evidence"])
        else:
            client.withdraw(entry["id"])
        entry["revoked"] = True
        save()
        changes.append({"name": name, "action": "revoked"})
        if name in files:
            invalid.append(name)
    for name in sorted(files.keys() - entries.keys()):
        doc = load(files[name])
        result = apply_trial(client, doc)
        entries[name] = {
            "digest": hashed(doc),
            "id": result["id"],
            "evidence": result.get("evidence"),
        }
        save()
        changes.append(
            {"name": name, "action": "feedback" if "id" in doc else "published", "id": result["id"]}
        )
    if invalid:
        raise ValueError(
            "revoked changed files; move corrections to new filenames: " + ", ".join(invalid)
        )
    return changes
