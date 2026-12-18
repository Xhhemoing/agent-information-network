"""Optional pinned BGE Chinese encoder; no network or automatic model downloads."""

import hashlib
import os
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

MODEL = Path(os.environ.get("AIN_MODEL_DIR", ".")).expanduser()
VERSION = "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc"
VOCAB = "45bbac6b341c319adc98a532532882e91a9cefc0329aa57bac9ae761c27b291c"


def _pieces(text, vocab):
    text = unicodedata.normalize("NFKC", text).casefold()
    for word in re.findall(r"[a-z0-9]+|[^\s\x00-\x1f]", text):
        start, ids = 0, []
        while start < len(word):
            for end in range(min(len(word), start + 100), start, -1):
                piece = ("##" if start else "") + word[start:end]
                if piece in vocab:
                    ids.append(vocab[piece])
                    start = end
                    break
            else:
                ids = [vocab["[UNK]"]]
                break
        yield from ids


@lru_cache(maxsize=1)
def _runtime(folder):
    model = (folder / "model_quantized.onnx").read_bytes()
    vocab = (folder / "vocab.txt").read_bytes()
    if hashlib.sha256(model).hexdigest() != VERSION or hashlib.sha256(vocab).hexdigest() != VOCAB:
        raise ValueError("unexpected retrieval model")
    import numpy as np
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(model, options, providers=["CPUExecutionProvider"])
    return np, session, {w: i for i, w in enumerate(vocab.decode().split("\n"))}


def _encode(runtime, text):
    np, session, vocab = runtime
    tokens = list(_pieces(text[:1000], vocab))[:190]
    ids = np.array([[vocab["[CLS]"], *tokens, vocab["[SEP]"]]], dtype=np.int64)
    vec = session.run(
        None,
        {
            "input_ids": ids,
            "attention_mask": np.ones_like(ids),
            "token_type_ids": np.zeros_like(ids),
        },
    )[0][0, 0].copy()
    return vec / max(float(np.linalg.norm(vec)), 1e-9)
