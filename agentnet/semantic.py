"""Pinned local encoders. Only an explicit fetch contacts the model host."""

import hashlib
import os
import re
import tempfile
import unicodedata
from functools import lru_cache
from pathlib import Path


def folder():
    return Path(os.environ["AIN_MODEL_DIR"]).expanduser().resolve()


REVISION = "761b726dd34fb83930e26aab4e9ac3899aa1fa78"
FILES = {
    "tokenizer.json": (
        17082730,
        "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
    ),
    "onnx/model_quantized.onnx": (
        118308185,
        "f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193",
    ),
}


def fetch(destination):
    import httpx

    dest = destination.expanduser().absolute()
    if dest.exists():
        for name, (size, checksum) in FILES.items():
            path = dest / Path(name).name
            if (
                not path.is_file()
                or path.stat().st_size != size
                or hashlib.sha256(path.read_bytes()).hexdigest() != checksum
            ):
                raise ValueError("use a new directory for the retrieval model")
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            staging = Path(tmp) / "verified"
            staging.mkdir()
            for name, (size, checksum) in FILES.items():
                url = (
                    f"https://huggingface.co/Xenova/multilingual-e5-small/resolve/{REVISION}/{name}"
                )
                digest = hashlib.sha256()
                with httpx.stream("GET", url, follow_redirects=True, timeout=60) as response:
                    response.raise_for_status()
                    with (staging / Path(name).name).open("xb") as output:
                        for chunk in response.iter_bytes():
                            if output.tell() + len(chunk) > size:
                                raise ValueError("oversized retrieval model")
                            digest.update(chunk)
                            output.write(chunk)
                        if output.tell() != size or digest.hexdigest() != checksum:
                            raise ValueError("retrieval model checksum mismatch")
            staging.rename(dest)
    return {"AIN_MODEL_DIR": str(dest), "revision": REVISION}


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
    if hashlib.sha256(model).hexdigest() == FILES["onnx/model_quantized.onnx"][1]:
        from tokenizers import Tokenizer

        raw = (folder / "tokenizer.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != FILES["tokenizer.json"][1]:
            raise ValueError("unexpected tokenizer")
        encoder = Tokenizer.from_buffer(raw)
        encoder.enable_truncation(max_length=256)
    else:
        vocab = (folder / "vocab.txt").read_bytes()
        if (
            hashlib.sha256(model).hexdigest() != VERSION
            or hashlib.sha256(vocab).hexdigest() != VOCAB
        ):
            raise ValueError("unexpected retrieval model")
        encoder = {w: i for i, w in enumerate(vocab.decode().split("\n"))}
    import numpy as np
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(model, options, providers=["CPUExecutionProvider"])
    return np, session, encoder


def _encode(runtime, text, *, query=False):
    np, session, vocab = runtime
    if not isinstance(vocab, dict):
        prefix = "query: " if query else "passage: "
        ids = np.array([vocab.encode(prefix + text[:1000]).ids], dtype=np.int64)
        inputs = {
            "input_ids": ids,
            "attention_mask": np.ones_like(ids),
            "token_type_ids": np.zeros_like(ids),
        }
        vec = session.run(None, {v.name: inputs[v.name] for v in session.get_inputs()})[0][0].mean(
            axis=0
        )
        return vec / max(float(np.linalg.norm(vec)), 1e-9)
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
