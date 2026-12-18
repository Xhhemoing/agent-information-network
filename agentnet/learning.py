"""Local-only ranking, pairing and de-identified extraction."""

import hashlib
import json
import math
import os
import re
import unicodedata
from collections import Counter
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


_STOP = {
    "is",
    "are",
    "was",
    "when",
    "at",
    "or",
    "and",
    "then",
    "how",
    "do",
    "can",
    "should",
    "you",
    "the",
    "this",
    "that",
    "what",
    "my",
    "with",
    "for",
    "in",
    "of",
    "from",
    "but",
    "to",
    "it",
    "on",
    "if",
    "an",
    "not",
    "why",
    "does",
}
# Small bilingual bridges for frequent engineering terms; not general translation.
_CONCEPTS = {
    "success": r"成功|\b(?:success(?:ful(?:ly)?)?|succeeded|passed)\b",
    "wrong": r"错误|错的|不正确|不对|有误|\b(?:wrong|incorrect|false|invalid|errors?)\b",
    "output": r"结果|输出|\b(?:results?|outputs?)\b",
    "timeout": r"超时|\b(?:timeout|timed out)\b",
    "retry": r"重试|\b(?:retry|retries)\b",
    "limit": r"限流|\brate limit(?:ed|ing)?\b",
}


def terms(text):
    text = unicodedata.normalize("NFKC", text)
    tokens = Counter()
    for word in re.findall(r"[a-zA-Z0-9]+(?:[._-][a-zA-Z0-9]+)*", text):
        parts = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", word)
        for t in {word.lower(), *re.split(r"[ ._-]", parts.lower())} - _STOP:
            if len(t) >= 2:
                tokens[t] += 1
    for s in re.findall(r"[\u3400-\u9fff]+", text):
        for n in (2, 3):
            tokens.update(s[i : i + n] for i in range(len(s) - n + 1))
    for name, pattern in _CONCEPTS.items():
        if re.search(pattern, text, re.I):
            tokens["@" + name] = 1
    return tokens


document_terms = lru_cache(maxsize=4096)(terms)


def related(text, docs):
    """Use BGE only when the operator has configured a local model directory."""
    from . import semantic as rank

    if not docs or len(text.strip()) < 8 or not os.getenv("AIN_MODEL_DIR"):
        return {}
    try:
        folder = rank.folder()
        rt = rank._runtime(folder)
        query = rank._encode(rt, text, query=True)
        multilingual = not isinstance(rt[2], dict)
        scores = {
            r["id"]: float(
                query @ lesson_vector(folder, r["lesson"]["problem"], r["lesson"]["method"])
            )
            for r, _, _ in docs
        }
        if not multilingual:
            return scores
        # E5 cosines cluster high. Require a clear winner for weaker cross-language hits.
        top = sorted(scores.values(), reverse=True)[:2]

        def passes(row):
            sim = scores[row["id"]]
            chinese = r"[\u3400-\u9fff]"
            cross = bool(re.search(chinese, text)) != bool(
                re.search(chinese, row["lesson"]["problem"])
            )
            return sim >= 0.885 or (
                cross and sim >= 0.80 and sim == top[0] and len(top) == 2 and sim - top[1] >= 0.015
            )

        return {r["id"]: scores[r["id"]] for r, _, _ in docs if passes(r)}
    except (ImportError, OSError, RuntimeError, ValueError) as error:
        raise ValueError(
            "Cannot load AIN_MODEL_DIR; verify the semantic extra and model checksums"
        ) from error


@lru_cache(maxsize=256)
def lesson_vector(folder, problem, method):
    from . import semantic as rank

    rt = rank._runtime(folder)
    if not isinstance(rt[2], dict):
        return rank._encode(rt, problem + " " + method)
    return (
        0.5 * rank._encode(rt, problem)
        + 0.35 * rank._encode(rt, problem + method)
        + 0.15 * rank._encode(rt, method)
    )


def recommend(text, cards, agent):
    return rank_index(text, build_index(cards, agent))


def build_index(cards, agent):
    docs = []
    postings = {}
    for r in cards:
        checked(r)
        if r["author"] == agent or r["policy"] != "trial" or not r.get("lesson"):
            continue
        lesson = r["lesson"]
        p, m = document_terms(lesson["problem"]), document_terms(lesson["method"])
        for term in p.keys() | m.keys():
            postings.setdefault(term, []).append(len(docs))
        docs.append((r, p, m))
    avg = sum(p.total() + m.total() for _, p, m in docs) / max(1, len(docs)) or 1
    return docs, postings, avg


_GENERIC = frozenset(
    [
        "only",
        "different",
        "same",
        "even",
        "before",
        "after",
        "when",
        "under",
        "over",
        "from",
        "between",
        "during",
        "through",
        "other",
        "keep",
        "rather",
        "than",
        "about",
        "using",
        "without",
        "into",
        "with",
        "then",
        "should",
        "where",
        "across",
        "each",
        "already",
    ]
)


def _select_by_gain(candidates, *, budget=600):
    """Greedy marginal utility in paired-outcome units, not a calibrated probability."""
    pool = []
    for r, reason in candidates:
        counts = r.get("impact", {}).get("counts", {})
        fixed, broken, held, missed = (
            counts.get(k, 0) for k in ("fixed", "broken", "held", "missed")
        )
        # A weak prior keeps new lessons eligible. One regression costs two fixes.
        # Stable controls inform risk, not the chance of repairing a failing case.
        benefit = (1 + fixed) / (4 + fixed + missed) - 2 * broken / (4 + broken + held)
        cost = sum(len(v) for v in r["lesson"].values())
        features = set(document_terms(r["lesson"]["method"]))
        pool.append((r, reason, benefit, cost, features))
    selected = []
    covered = set()
    while pool and len(selected) < 3:
        best = None
        threshold = 0.0
        for i, (_, reason, benefit, cost, features) in enumerate(pool):
            if cost > budget or not features:
                continue
            novelty = len(features - covered) / len(features)
            gain = benefit * reason["relevance"] * novelty - 0.06 - 0.00015 * cost
            if gain > threshold:
                best, threshold = i, gain
        if best is None:
            break
        r, reason, _, cost, features = pool.pop(best)
        selected.append(
            (r, dict(reason, score=round(threshold, 6), strategy="gain", characters=cost))
        )
        covered.update(features)
        budget -= cost
    return selected


def rank_index(text, index, *, verify=None, strategy="standard", local=False):
    """Field-weighted BM25. Feedback never creates a lexical or semantic hit."""
    if strategy not in ("standard", "gain"):
        raise ValueError("unknown retrieval strategy")
    docs, postings, avg = index
    if not docs or not text.strip():
        return []
    semantic = related(text, docs)
    matches = {}
    for term in terms(text[:2000]):
        for i in postings.get(term, ()):
            matches.setdefault(i, set()).add(term)
    if semantic:
        for i, (r, _, _) in enumerate(docs):
            if r["id"] in semantic:
                matches.setdefault(i, set())
    # With one private draft, every token otherwise looks ubiquitous.
    size = max(2, len(docs)) if local and strategy == "gain" else len(docs)
    ranked = []
    for i, hits in matches.items():
        r, p, m = docs[i]
        words = {w for w in hits if w.isascii() and not w.startswith("@")}
        concepts = sum(w.startswith("@") for w in hits)
        lexical = bool(words or concepts >= 2 or len(hits) >= 3)
        sim = semantic.get(r["id"], 0.0)
        threshold = 0.68 if len(text) > 120 or len(text) < 16 else 0.625
        if not lexical and sim < threshold:
            continue
        if strategy == "gain" and sim < threshold:
            # A common word in the method alone is insufficient to transfer advice.
            anchors = {t for t in hits if t in p and t not in _GENERIC and not t.startswith("@")}
            specific = any(
                t.isdigit() or any(c in t for c in "._-") or len(t) >= 10 for t in anchors
            )
            if not specific and len(anchors) < 2 and concepts < 2:
                continue
        if r.get("superseded_by"):
            continue
        norm = 1.2 * (0.25 + 0.75 * (p.total() + m.total()) / avg)
        score = 0.0
        for term in sorted(hits):
            freq = 2 * p[term] + m[term]
            df = len(postings[term])
            idf = math.log1p((size - df + 0.5) / (df + 0.5))
            score += idf * freq * 2.2 / (freq + norm)
        relevance = max(sim, score / (score + 2))
        reason = {
            "basis": "bm25" if lexical else "semantic",
            "similarity": round(sim, 4),
            "relevance": round(relevance, 6),
        }
        ranked.append((r, reason))
    # Preserve exploration: no popularity boost over an unmeasured close match.
    # Random IDs change across imports. Break ties by content before identity.
    ranked.sort(
        key=lambda t: (
            -t[1]["relevance"],
            t[0]["lesson"]["problem"],
            t[0]["lesson"]["method"],
            t[0]["author"],
            t[0]["id"],
        )
    )
    candidates = []
    for r, reason in ranked:
        if (
            strategy == "standard"
            and candidates
            and reason["relevance"] < candidates[0][1]["relevance"] - 0.12
        ):
            break
        if strategy == "gain" and (reason["relevance"] < 0.25 or len(candidates) >= 12):
            break
        if verify is not None:
            r = verify(r)
            if r is None:
                continue
        impact = r.get("impact", {})
        reports = impact.get("regressions", 0)
        if impact.get("quarantined", reports >= 2):
            continue
        if strategy == "standard":
            reason["effect"] = max(-0.12, min(0.12, impact.get("adjustment", 0)))
        if reports:
            reason["warning"] = "regression_reported"
        candidates.append((r, reason))
    if strategy == "gain":
        return _select_by_gain(candidates)
    measured = all(r.get("impact", {}).get("receivers") for r, _ in candidates)
    for _, reason in candidates:
        if not measured and reason["effect"] > 0:
            reason["effect"] = 0.0
        reason["score"] = round(reason["relevance"] + reason["effect"], 6)
    return sorted(candidates, key=lambda t: -t[1]["score"])[:3]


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
