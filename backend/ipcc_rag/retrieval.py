"""Dense embeddings shared by the Postgres loader, evaluation and the agent.

Retrieval is dense-only: e5-large was the best model on the SYR evaluation (MRR@10 0.596).
Vectors are cached on disk per (model, text), so re-running never re-embeds unchanged chunks.
"""
import hashlib
import threading
from pathlib import Path

import numpy as np

DENSE_MODELS = {
    "e5-base": dict(name="intfloat/multilingual-e5-base", pooling="mean", q="query: ", d="passage: ", dim=768),
    "e5-large": dict(name="intfloat/multilingual-e5-large", pooling="mean", q="query: ", d="passage: ", dim=1024),
    "bge-base-en": dict(name="BAAI/bge-base-en-v1.5", pooling="cls",
                        q="Represent this sentence for searching relevant passages: ", d="", dim=768),
}


class Embedder:
    """Dense encoder with an on-disk cache {sha1(model + prefix + text): vector} for documents.

    The document cache is loaded on first use of docs(): the API only encodes queries and never loads it.
    Encoding is serialised with a lock so one instance can be shared by the API's worker threads.
    """

    def __init__(self, key, cache_dir: Path | None = None, threads=16):
        import torch
        from transformers import AutoModel, AutoTokenizer
        torch.set_num_threads(threads)
        self.torch, self.key, self.cfg = torch, key, DENSE_MODELS[key]
        self.tok = AutoTokenizer.from_pretrained(self.cfg["name"])
        self.model = AutoModel.from_pretrained(self.cfg["name"]).eval()
        self.cache_path = Path(cache_dir) / f"emb_cache_{key}.npz" if cache_dir else None
        self._cache = None
        self._lock = threading.Lock()

    @property
    def cache(self):
        if self._cache is None:
            self._cache = {}
            if self.cache_path and self.cache_path.exists():
                z = np.load(self.cache_path)
                self._cache = dict(zip(z["keys"], z["vecs"], strict=True))
        return self._cache

    def _key(self, text):
        return hashlib.sha1((self.key + "\x00" + text).encode()).hexdigest()

    def _encode(self, texts, batch_size=16):
        """Texts are encoded sorted by length (much less padding), then put back in input order."""
        with self._lock:
            return self._encode_unlocked(texts, batch_size)

    def _encode_unlocked(self, texts, batch_size):
        torch, out = self.torch, []
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        sorted_texts = [texts[i] for i in order]
        with torch.inference_mode():
            for i in range(0, len(sorted_texts), batch_size):
                enc = self.tok(sorted_texts[i:i + batch_size], padding=True, truncation=True, max_length=512, return_tensors="pt")
                hidden = self.model(**enc).last_hidden_state
                if self.cfg["pooling"] == "cls":
                    v = hidden[:, 0]
                else:
                    mask = enc["attention_mask"].unsqueeze(-1).float()
                    v = (hidden * mask).sum(1) / mask.sum(1)
                out.append(torch.nn.functional.normalize(v, dim=-1).numpy())
        if not out:
            return np.zeros((0, self.cfg["dim"]), dtype=np.float32)
        vecs = np.vstack(out)
        result = np.empty_like(vecs)
        result[order] = vecs
        return result

    def docs(self, texts, save=True):
        texts = [self.cfg["d"] + t for t in texts]
        keys = [self._key(t) for t in texts]
        missing = [i for i, k in enumerate(keys) if k not in self.cache]
        if missing:
            vecs = self._encode([texts[i] for i in missing])
            for i, v in zip(missing, vecs, strict=True):
                self.cache[keys[i]] = v
            if save and self.cache_path:
                self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                np.savez(self.cache_path, keys=np.array(list(self.cache)), vecs=np.stack(list(self.cache.values())))
        return np.stack([self.cache[k] for k in keys]).astype(np.float32)

    def queries(self, texts):
        return self._encode([self.cfg["q"] + t for t in texts])

    def n_truncated(self, texts):
        return sum(len(ids) > 512 for ids in self.tok([self.cfg["d"] + t for t in texts])["input_ids"])

