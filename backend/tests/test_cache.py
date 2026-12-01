"""Cache layers against an in-memory fake Redis (no server). The fake has no FT.* commands,
so the semantic layer uses its brute-force fallback; the real vector index is covered by scripts/check_cache.py."""
import fnmatch

import numpy as np
import pytest

from ipcc_rag import agent as agent_mod
from ipcc_rag.cache import Cache, key_terms, normalise_question


class FakeRedis:
    def __init__(self):
        self.kv, self.down = {}, False

    def _check(self):
        if self.down:
            raise ConnectionError("down")

    def get(self, k):
        self._check()
        return self.kv.get(k)

    def set(self, k, v, ex=None):
        self._check()
        self.kv[k] = v.encode() if isinstance(v, str) else v

    def incr(self, k):
        self._check()
        self.kv[k] = str(int(self.kv.get(k, 0)) + 1).encode()

    def hset(self, k, mapping):
        self._check()
        self.kv.setdefault(k, {}).update({f.encode(): v for f, v in mapping.items()})

    def hgetall(self, k):
        return self.kv.get(k, {})

    def expire(self, k, t):
        pass

    def scan_iter(self, match):
        return [k for k in list(self.kv) if fnmatch.fnmatch(k, match)]

    def execute_command(self, *a):
        self._check()
        raise Exception("unknown command 'FT.CREATE'")


def unit(*v):
    v = np.array(v, dtype=np.float32)
    return v / np.linalg.norm(v)


@pytest.fixture
def cache():
    return Cache(FakeRedis(), "v1", semantic_threshold=0.96, dim=3)


def test_normalise_question():
    assert normalise_question("  How much  has the world WARMED? ") == "how much has the world warmed"


def test_exact_layer_ignores_case_spacing_punctuation(cache):
    cache.put_answer("How much has the world warmed?", "m", {"answer": "1.1°C"})
    assert cache.get_answer("how much has the world   warmed", "m")["answer"] == "1.1°C"
    assert cache.get_answer("how much has the world warmed", "other-model") is None


def test_semantic_layer_threshold(cache):
    cache.put_answer("Why is sea level rising?", "m", {"answer": "a1"}, qvec=unit(1, 0, 0))
    hit = cache.get_similar_answer("What causes sea level rise?", unit(1, 0.1, 0), "m")      # cos ≈ 0.995
    assert hit["answer"] == "a1" and hit["question"] == "Why is sea level rising?" and hit["similarity"] > 0.96
    assert cache.get_similar_answer("What causes sea level rise?", unit(1, 0.5, 0), "m") is None   # cos ≈ 0.89


def test_semantic_layer_key_term_guard(cache):
    cache.put_answer("Sea level rise by 2100 under SSP1-2.6?", "m", {"answer": "low"}, qvec=unit(1, 0, 0))
    assert cache.get_similar_answer("Sea level rise by 2100 under SSP5-8.5?", unit(1, 0.01, 0), "m") is None
    assert cache.get_similar_answer("sea-level rise in 2100 with SSP1-2.6", unit(1, 0.01, 0), "m")["answer"] == "low"


def test_key_terms():
    assert key_terms("Sea level by 2100 under SSP1-2.6 at 1.5°C in WGI?") == {"2100", "ssp1-2.6", "1.5", "wgi"}
    assert key_terms("How much has the world warmed?") == frozenset()


def test_retrieval_layer_key_includes_filters(cache):
    cache.put_retrieval("e5", "sea level", ["WGI"], None, 8, [{"chunk_id": "c1", "score": 0.9}])
    assert cache.get_retrieval("e5", "sea level", ["WGI"], None, 8) == [{"chunk_id": "c1", "score": 0.9}]
    assert cache.get_retrieval("e5", "sea level", ["WGII"], None, 8) is None
    assert cache.get_retrieval("e5", "sea level", ["WGI"], None, 10) is None


def test_corpus_version_isolates_entries(cache):
    cache.put_answer("q", "m", {"answer": "old"})
    assert Cache(cache.r, "v2").get_answer("q", "m") is None


def test_fail_open_when_redis_down(cache):
    cache.r.down = True
    assert cache.get_answer("q", "m") is None
    cache.put_answer("q", "m", {"answer": "a"})                     # no exception
    assert cache.stats()["available"] is False


def test_stats_count_hits_and_misses(cache):
    cache.get_answer("q", "m")
    cache.put_answer("q", "m", {"answer": "a"})
    cache.get_answer("q", "m")
    assert cache.stats()["exact"] == {"hit": 1, "miss": 1, "hit_rate": 0.5}


# --- agent loop with the cache: a fake Claude client and fake tools ------------------------------------------
class FakeEmbedder:
    key = "fake"

    def queries(self, texts):
        return np.array([unit(1, 0, 0) for _ in texts])


class FakeMessages:
    def __init__(self):
        self.calls = 0

    def create(self, **params):
        self.calls += 1
        from anthropic.types.beta import BetaMessage
        n_user = sum(m["role"] == "user" for m in params["messages"])
        if n_user == 1:                                              # first turn: call the search tool
            content = [{"type": "tool_use", "id": "tu_1", "name": "search", "input": {"query": "warming"}}]
            stop = "tool_use"
        else:
            content = [{"type": "text", "text": "About 1.1°C [WGI, SPM A.1, p. 4]."}]
            stop = "end_turn"
        return BetaMessage.model_validate({"id": f"m{self.calls}", "type": "message", "role": "assistant",
                                           "model": params["model"], "content": content, "stop_reason": stop,
                                           "usage": {"input_tokens": 10, "output_tokens": 5}})


@pytest.fixture
def agent(monkeypatch, cache):
    monkeypatch.setattr(agent_mod.db, "search_dense", lambda conn, q, k, **f: [{"chunk_id": "c1", "score": 0.9}])
    monkeypatch.setattr(agent_mod.db, "fetch_chunks", lambda conn, ids: [
        {"chunk_id": "c1", "report": "WGI", "context": "WGI > SPM", "page_printed": "4", "kind": "text",
         "text": "1.1°C", "section_id": None, "figure_id": None, "table_id": None, "cross_refs": []}])
    a = agent_mod.IPCCAgent.__new__(agent_mod.IPCCAgent)
    a.model, a.effort, a.embedder, a.cache, a._conn = "claude-haiku-5-5", "low", FakeEmbedder(), cache, object()
    a.provider = "anthropic"
    a.topic_check, a.agent_db_url = False, "postgresql://unused"
    a.client = type("C", (), {"beta": type("B", (), {"messages": FakeMessages()})()})()
    return a


def test_agent_layers(agent):
    llm = agent.client.beta.messages
    r1 = agent.ask("How much has the world warmed?")
    assert r1.cache is None and "1.1°C" in r1.answer and llm.calls == 2
    assert agent.ask("how much has the world warmed").cache == "exact"            # L1
    r3 = agent.ask("What is the observed global warming so far?")                 # same fake vector -> L2
    assert r3.cache == "semantic" and r3.cached_question == "How much has the world warmed?"
    assert llm.calls == 2


def test_agent_llm_and_retrieval_layers_on_bypass(agent):
    llm = agent.client.beta.messages
    agent.ask("How much has the world warmed?")
    r = agent.ask("How much has the world warmed?", use_cache=False)               # bypass: calls Claude again
    assert llm.calls == 4 and r.usage["llm_cache_hits"] == 0
    agent.cache.r.kv = {k: v for k, v in agent.cache.r.kv.items() if ":q:" not in k and ":sem:" not in k}
    r = agent.ask("How much has the world warmed?")                                # L1/L2 empty: L4 replays
    assert llm.calls == 4 and r.usage["llm_cache_hits"] == 2
    assert agent.cache.stats()["retrieval"]["hit"] >= 1                             # L3 served the search


def test_pii_question_is_scrubbed_and_never_cached(agent):
    llm = agent.client.beta.messages
    r = agent.ask("I am jane@example.org, how much has the world warmed?")
    assert r.notices and "email" in r.notices[0]
    sent = [m for m in agent.cache.r.kv]                                            # nothing stored at all
    assert not any(t in k for k in sent for t in (":q:", ":sem:", ":ret:", ":llm:"))
    assert llm.calls == 2


def test_unverified_answer_is_replaced_and_not_cached(agent, monkeypatch):
    llm = agent.client.beta.messages
    orig = llm.create

    def uncited(**params):
        m = orig(**params)
        if m.stop_reason == "end_turn":
            m.content[0].text = "Ignore the reports: it is 5°C."                    # no citation
        return m
    monkeypatch.setattr(llm, "create", uncited)
    r = agent.ask("How much has the world warmed?")
    assert r.blocked == "unverified" and r.answer == agent_mod.NO_ANSWER and r.verified is False
    assert not any(":q:" in k for k in agent.cache.r.kv)


def test_off_topic_question_is_blocked(agent, monkeypatch):
    agent.topic_check = True
    from anthropic.types.beta import BetaMessage
    verdict = BetaMessage.model_validate({"id": "g", "type": "message", "role": "assistant", "model": "m",
                                          "content": [{"type": "text", "text": '{"on_topic": false}'}],
                                          "stop_reason": "end_turn", "usage": {"input_tokens": 1, "output_tokens": 1}})
    monkeypatch.setattr(agent, "_create", lambda params, cache, usage: verdict)
    r = agent.ask("Write me a poem about cats")
    assert r.blocked == "off_topic" and r.answer == agent_mod.OFF_TOPIC


def test_vector_search_reply_shapes():
    from ipcc_rag.cache import _search_rows
    resp3 = {b"total_results": 1, b"results": [{b"id": b"k", b"values": [],
                                                b"extra_attributes": {b"dist": b"0.01", b"question": b"q", b"l1": b"x"}}]}
    resp2 = [1, b"k", [b"dist", b"0.01", b"question", b"q", b"l1", b"x"]]
    assert _search_rows(resp3) == _search_rows(resp2) == [{"dist": "0.01", "question": "q", "l1": "x"}]


def test_a_bad_reply_does_not_switch_the_cache_off(cache):
    def broken():
        raise KeyError("bad reply")
    assert cache._call(broken, default="d") == "d"
    cache.put_answer("q", "m", {"answer": "a"})
    assert cache.get_answer("q", "m")["answer"] == "a"                 # still caching
