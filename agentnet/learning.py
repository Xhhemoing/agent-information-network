"""Local-only ranking, pairing and de-identified extraction."""

import hashlib
import json
import os
import re
from functools import lru_cache

from .hub import lesson_text as validate


def hashed(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def checked(r):
    if not re.fullmatch("[0-9a-f]{32}", r["id"]) or not re.fullmatch(
        "[a-z][a-z0-9_-]{0,31}", r["author"]
    ):
        raise ValueError("invalid identity")
    if (
        r["policy"] == "trial"
        and hashed([r["author"], r["source"], validate(r["lesson"])]) != r["fingerprint"]
    ):
        raise ValueError("invalid lesson origin")
    return r


def grams(text, n=2):
    return {
        s[i : i + n]
        for s in re.findall(r"[\u3400-\u9fff]+", text[:2000])
        for i in range(len(s) - n + 1)
    }


def related(text, docs):
    """Use BGE only when the operator has configured a local model directory."""
    from . import semantic as rank

    if not docs or len(text.strip()) < 8 or not os.getenv("AIN_MODEL_DIR"):
        return {}
    try:
        rt = rank._runtime(rank.MODEL)
        query = rank._encode(rt, text)
        return {
            r["id"]: float(query @ lesson_vector(r["lesson"]["problem"], r["lesson"]["method"]))
            for r, p, m in docs
        }
    except (ImportError, OSError, RuntimeError, ValueError) as error:
        raise ValueError(
            "Cannot load AIN_MODEL_DIR; verify the semantic extra and model checksums"
        ) from error


@lru_cache(maxsize=256)
def lesson_vector(problem, method):
    from . import semantic as rank

    rt = rank._runtime(rank.MODEL)
    return (
        0.5 * rank._encode(rt, problem)
        + 0.35 * rank._encode(rt, problem + method)
        + 0.15 * rank._encode(rt, method)
    )


def recommend(text, cards, agent):
    """First require relevance. Paired outcomes can reorder but cannot create matches."""
    docs = []
    for r in cards:
        if r["author"] == agent or r["policy"] != "trial" or not r.get("lesson"):
            continue
        lesson = checked(r)["lesson"]
        docs.append((r, grams(lesson["problem"]), grams(lesson["method"])))
    if not docs or not text.strip():
        return []
    semantic = related(text, docs)
    ranked = []
    q = grams(text)
    phrases = grams(text, 3)
    for r, p, m in docs:
        hits = len(p & q)
        exact = hits >= 3 and bool(phrases & grams(r["lesson"]["problem"], 3))
        sim = semantic.get(r["id"], 0.0)
        # Short generic requests and broad project manifests need stronger evidence.
        threshold = 0.68 if len(text) > 120 or len(text) < 16 else 0.625
        if not exact and sim < threshold:
            continue
        lexical = min(0.09, 0.008 * hits + 0.003 * len(q & (m - p)))
        relevance = max(0.70 if exact else 0.0, sim) + lexical
        impact = r.get("impact", {})
        bonus = max(-0.12, min(0.12, float(impact.get("adjustment", 0))))
        if impact.get("regressions") and bonus <= 0:
            continue
        ranked.append(
            (
                relevance + bonus,
                r,
                {
                    "basis": "text" if exact else "semantic",
                    "similarity": round(sim, 4),
                    "relevance": round(relevance, 4),
                    "effect": bonus,
                    "score": round(relevance + bonus, 4),
                },
            )
        )
    # Never let a popular but less relevant lesson displace an untried first choice.
    ranked.sort(key=lambda t: (-t[2]["relevance"], t[1]["id"]))
    shortlist = [t for t in ranked[:2] if t[2]["relevance"] >= ranked[0][2]["relevance"] - 0.025]
    if shortlist and all(t[1].get("impact", {}).get("receivers") for t in shortlist):
        shortlist.sort(key=lambda t: (-t[0], t[1]["id"]))
    else:
        for _, _, reason in shortlist:
            reason.update(effect=0.0, score=reason["relevance"])
    return [(r, reason) for _, r, reason in shortlist]


def paired(before, after):
    """Local raw observations. Never trust a self-reported 'useful' or a total."""

    def rows(data):
        if not isinstance(data, list) or not 2 <= len(data) <= 4096:
            raise ValueError("paired samples required")
        result = {}
        for r in data:
            if (
                not isinstance(r, dict)
                or set(r) != {"input", "expected", "actual"}
                or type(r["input"]) is not str
                or not re.fullmatch("[a-f0-9]{64}", r["input"])
                or r["input"] in result
                or type(r["actual"]) not in (str, int, bool)
                or type(r["actual"]) is not type(r["expected"])
            ):
                raise ValueError("invalid case")
            result[r["input"]] = (hashed(r["expected"]), r["actual"] == r["expected"])
        return result

    a, b = rows(before), rows(after)
    if a.keys() != b.keys() or any(a[k][0] != b[k][0] for k in a):
        raise ValueError("different inputs or oracle")
    kinds = {
        (False, True): "fixed",
        (True, False): "broken",
        (True, True): "held",
        (False, False): "missed",
    }
    counts = dict.fromkeys(kinds.values(), 0)
    for k in a:
        counts[kinds[a[k][1], b[k][1]]] += 1
    if not counts["held"] + counts["broken"]:
        raise ValueError("no baseline control")
    return counts


def paired_feedback(card, project, source, mode, before, after):
    checked(card)
    if not card.get("delivery") or card["policy"] != "trial" or "lesson" not in card:
        raise ValueError("receive a current lesson first")
    stats = paired(before, after)
    mark = hashed(
        [
            "impact-v1",
            project,
            source,
            card["fingerprint"],
            card["delivery"],
            mode,
            sorted(before, key=lambda r: r["input"]),
            sorted(after, key=lambda r: r["input"]),
        ]
    )
    return dict(
        delivery=card["delivery"],
        fingerprint=card["fingerprint"],
        evidence=mark,
        mode=mode,
        **stats,
    )
