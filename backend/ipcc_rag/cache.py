"""Four cache layers in Redis, all fail-open (if Redis is down the app runs uncached).

    L1 exact      same normalised question (+ agent model)             -> stored answer
    L2 semantic   question embedding close to a past one (cosine >= 0.96) and same key terms -> its L1 answer
    L3 retrieval  same search query + filters + k (+ embedding model)   -> ordered chunk ids and scores
    L4 llm        same full Claude request (model, prompt, tools, messages so far) -> stored response

Every key carries the corpus version (a hash of the loaded documents): reloading the reports makes old
entries unreachable, and the TTL removes them. Hit/miss counters live under ipcc:stats:*.

Keys:
    ipcc:{corpus}:{model}:q:{sha}       L1 JSON
    ipcc:{corpus}:{model}:sem:{sha}     L2 hash {vec, question, l1}  (Redis vector index, HNSW cosine)
    ipcc:{corpus}:{embed}:ret:{sha}     L3 JSON
    ipcc:{corpus}:llm:{sha}             L4 JSON (the request already contains the model)
"""
import hashlib
import json
import logging
import re
import time
import unicodedata

import numpy as np

log = logging.getLogger("ipcc_rag.cache")
LAYERS = ("exact", "semantic", "retrieval", "llm")


def normalise_question(q: str) -> str:
    q = unicodedata.normalize("NFKC", q).lower()
    q = re.sub(r"\s+", " ", q).strip()
    return q.rstrip(" ?!.")


# Terms that change the answer while barely moving the embedding: numbers/years/temperatures, scenario codes, reports.
KEY_TERM = re.compile(r"\b(?:ssp\d-?\d\.?\d|rcp\d\.?\d|c\d|wgiii|wgii|wgi|syr|spm|ar\d)\b|\d+(?:[.,]\d+)?", re.I)


def key_terms(q: str) -> frozenset:
    """{"ssp1-2.6", "2100", "1.5", "wgi", ...}: two questions can share an answer only if these are equal."""
    q = unicodedata.normalize("NFKC", q).lower().replace(",", ".")
    return frozenset(t.rstrip(".") for t in KEY_TERM.findall(q))


def sha(obj) -> str:
    data = obj if isinstance(obj, str) else json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(data.encode()).hexdigest()[:32]


def _safe(name):
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name)


class Cache:
    """`client` is a redis.Redis (decode_responses=False) or any object with the same few methods.

    A failed Redis call opens a circuit for `retry_after` seconds: requests then skip the cache
    instead of each waiting for a timeout.
    """

    def __init__(self, client, corpus_version: str, ttl_days: float = 30, semantic_threshold: float = 0.96,
                 dim: int = 1024, retry_after: float = 30):
        self.r, self.corpus = client, corpus_version
        self.ttl = int(ttl_days * 86400)
        self.threshold, self.dim, self.retry_after = semantic_threshold, dim, retry_after
        self._down_until = 0.0
        self._indexes: set[str] = set()
        self._vector_search = True             # False when the server has no FT.* commands (then brute force)
        # errors that mean "Redis is unreachable": caching pauses for retry_after seconds. Any other error
        # (a bad reply, a bug) only skips that one call, so it can never switch the whole cache off.
        self.down_errors: tuple = (ConnectionError, TimeoutError, OSError)

    @classmethod
    def from_url(cls, url: str | None, corpus_version: str, **kw):
        """None when caching is disabled (empty URL) or the redis package is missing."""
        if not url:
            return None
        try:
            import redis
        except ImportError:
            log.warning("redis package not installed: caching disabled")
            return None
        client = redis.Redis.from_url(url, socket_timeout=0.5, socket_connect_timeout=0.5)
        cache = cls(client, corpus_version, **kw)
        cache.down_errors += (redis.ConnectionError, redis.TimeoutError)
        return cache

    # --- plumbing ------------------------------------------------------------------------------------------
    def _call(self, fn, *args, default=None, **kw):
        if time.monotonic() < self._down_until:
            return default
        try:
            return fn(*args, **kw)
        except self.down_errors as e:                           # fail open
            log.warning("redis unavailable (%s): caching off for %ss", type(e).__name__, self.retry_after)
            self._down_until = time.monotonic() + self.retry_after
            return default
        except Exception:
            log.exception("cache call failed (skipped)")
            return default

    def _count(self, layer, hit: bool):
        self._call(self.r.incr, f"ipcc:stats:{layer}:{'hit' if hit else 'miss'}")

    def _get_json(self, key):
        raw = self._call(self.r.get, key)
        return json.loads(raw) if raw else None

    def _set_json(self, key, value):
        self._call(self.r.set, key, json.dumps(value, ensure_ascii=False, default=str), ex=self.ttl)

    def stats(self) -> dict:
        out = {}
        for layer in LAYERS:
            hit = int(self._call(self.r.get, f"ipcc:stats:{layer}:hit") or 0)
            miss = int(self._call(self.r.get, f"ipcc:stats:{layer}:miss") or 0)
            out[layer] = {"hit": hit, "miss": miss, "hit_rate": round(hit / (hit + miss), 3) if hit + miss else None}
        out["corpus_version"] = self.corpus
        out["available"] = time.monotonic() >= self._down_until
        return out

    # --- L1 exact -----------------------------------------------------------------------------------------
    def _l1_key(self, question, model):
        return f"ipcc:{self.corpus}:{_safe(model)}:q:{sha(normalise_question(question))}"

    def get_answer(self, question, model):
        value = self._get_json(self._l1_key(question, model))
        self._count("exact", value is not None)
        return value

    def put_answer(self, question, model, value: dict, qvec=None):
        key = self._l1_key(question, model)
        self._set_json(key, {**value, "question": question})
        if qvec is not None:
            self._put_semantic(question, model, qvec, key)

    # --- L2 semantic --------------------------------------------------------------------------------------
    def _sem_prefix(self, model):
        return f"ipcc:{self.corpus}:{_safe(model)}:sem:"

    def _ensure_index(self, model):
        name = f"idx:{self.corpus}:{_safe(model)}:sem"
        if name in self._indexes or not self._vector_search:
            return name
        try:
            self.r.execute_command("FT.CREATE", name, "ON", "HASH", "PREFIX", 1, self._sem_prefix(model), "SCHEMA",
                                   "vec", "VECTOR", "HNSW", 6, "TYPE", "FLOAT32", "DIM", self.dim, "DISTANCE_METRIC", "COSINE")
        except Exception as e:
            msg = str(e).lower()
            if "unknown command" in msg:
                self._vector_search = False                    # plain Redis/Valkey: fall back to a scan
            elif "already exists" not in msg:
                raise
        self._indexes.add(name)
        return name

    def _put_semantic(self, question, model, qvec, l1_key):
        key = self._sem_prefix(model) + sha(normalise_question(question))
        vec = np.asarray(qvec, dtype=np.float32).tobytes()

        def put():
            self._ensure_index(model)
            self.r.hset(key, mapping={"vec": vec, "question": question.encode(), "l1": l1_key.encode()})
            self.r.expire(key, self.ttl)
        self._call(put)

    def find_similar(self, qvec, model, n=3):
        """[(similarity, past question, its L1 key)] of the n closest past questions, best first."""
        q = np.asarray(qvec, dtype=np.float32)

        def search():
            name = self._ensure_index(model)
            if self._vector_search:
                res = self.r.execute_command("FT.SEARCH", name, f"*=>[KNN {n} @vec $v AS dist]", "SORTBY", "dist",
                                             "RETURN", 3, "dist", "question", "l1", "LIMIT", 0, n,
                                             "DIALECT", 2, "PARAMS", 2, "v", q.tobytes())
                return [(1 - float(d["dist"]), d["question"], d["l1"]) for d in _search_rows(res)]
            out = []                                            # brute force (tests, Redis without search)
            for key in self.r.scan_iter(match=self._sem_prefix(model) + "*"):
                h = self.r.hgetall(key)
                out.append((float(np.frombuffer(h[b"vec"], dtype=np.float32) @ q), _s(h[b"question"]), _s(h[b"l1"])))
            return sorted(out, reverse=True)[:n]
        return self._call(search, default=[])

    def get_similar_answer(self, question, qvec, model):
        """Answer of the closest past question with similarity >= threshold and the same key terms
        (numbers, years, °C, SSP codes, report names: e5 barely separates "SSP1-2.6" from "SSP5-8.5")."""
        terms, value = key_terms(question), None
        for sim, past, l1 in self.find_similar(qvec, model):
            if sim >= self.threshold and key_terms(past) == terms:
                value = self._get_json(l1)
                if value is not None:
                    value = {**value, "similarity": round(sim, 4)}
                    break
        self._count("semantic", value is not None)
        return value

    # --- L3 retrieval -------------------------------------------------------------------------------------
    def _ret_key(self, embed_model, query, reports, kinds, k):
        spec = {"q": query.strip(), "reports": sorted(reports or []), "kinds": sorted(kinds or []), "k": k}
        return f"ipcc:{self.corpus}:{_safe(embed_model)}:ret:{sha(spec)}"

    def get_retrieval(self, embed_model, query, reports, kinds, k):
        value = self._get_json(self._ret_key(embed_model, query, reports, kinds, k))
        self._count("retrieval", value is not None)
        return value

    def put_retrieval(self, embed_model, query, reports, kinds, k, hits: list[dict]):
        self._set_json(self._ret_key(embed_model, query, reports, kinds, k), hits)

    # --- L4 llm -------------------------------------------------------------------------------------------
    def _llm_key(self, params: dict):
        return f"ipcc:{self.corpus}:llm:{sha(params)}"

    def get_llm(self, params: dict):
        value = self._get_json(self._llm_key(params))
        self._count("llm", value is not None)
        return value

    def put_llm(self, params: dict, message: dict):
        self._set_json(self._llm_key(params), message)


def _search_rows(res) -> list[dict]:
    """FT.SEARCH documents as {field: value}, from either reply shape:
    RESP2 list [total, key1, [f, v, ...], key2, ...] or RESP3 dict {results: [{extra_attributes: {f: v}}]}
    (redis-py 8 speaks RESP3 by default)."""
    if isinstance(res, dict):
        res = {_s(k): v for k, v in res.items()}
        docs = [{_s(k): v for k, v in doc.items()} for doc in res.get("results", [])]
        return [{_s(k): _s(v) for k, v in (d.get("extra_attributes") or {}).items()} for d in docs]
    return [{_s(f[i]): _s(f[i + 1]) for i in range(0, len(f), 2)} for f in res[2::2]]


def _s(v):
    return v.decode() if isinstance(v, bytes) else v
