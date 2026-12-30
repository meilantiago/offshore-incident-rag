"""AC-003-05, AC-003-06: how `offshore-rag search` combines both searches and orders the results.

The query of the ranking corpus is close to three chunks in meaning and shares words with two, so that each search
finds something the other does not. The candidate lists are as long as SEARCH_CANDIDATES or the limit, whichever is
larger; tests set both, so that the semantic list does not hold the whole corpus.
"""

from __future__ import annotations

import pytest

from tests.support.ingest import EXIT_OK, assert_exit
from tests.support.models import RERANKING
from tests.support.retrieval import (
    RetrievalEnv,
    assert_notice_in_text,
    found_by,
    notice_codes,
    result_ids,
)

pytestmark = pytest.mark.integration

QUERY = "G04421 rigging parted"
# Inserted in this order, so that neither ranking is the insertion order. Semantic ranking: BOTH, PARAPHRASE, NEAR and
# then the rest, all tied. Lexical ranking: BOTH (three words of the query), IDENTIFIER (one).
CORPUS = {
    "NEAR": "Loads near the crane were moved using one strap.",
    "PARAPHRASE": "The strap came loose while personnel stood nearby.",
    "OTHER_1": "Statements were taken from personnel aboard.",
    "IDENTIFIER": "Lease G04421 is operated by Example Offshore.",
    "OTHER_2": "The platform was evacuated for two days.",
    "BOTH": "On lease G04421 the rigging parted.",
}


def _ranking_corpus(env: RetrievalEnv) -> dict[str, int]:
    ids = dict(zip(CORPUS, env.add_document("a", list(CORPUS.values())), strict=True))
    assert_exit(env.embed(), EXIT_OK)
    return ids


def _candidates(env: RetrievalEnv, n: int) -> tuple[str, str]:
    env.setenv("SEARCH_CANDIDATES", n)
    return ("--limit", str(n))


def test_ac_003_05_each_search_contributes_what_only_it_can_find(env: RetrievalEnv) -> None:
    """AC-003-05: without reranking, a chunk with only the identifier and one with no word of the query are both in the
    results, marked with the search that found them; the chunk ranked first by both searches is first."""
    ids = _ranking_corpus(env)
    env.setenv("SEARCH_RERANK", "false")

    payload = env.search_json(QUERY, *_candidates(env, 3))

    by = found_by(payload)
    assert by[ids["IDENTIFIER"]] == {"lexical"}
    assert by[ids["PARAPHRASE"]] == {"semantic"}
    assert result_ids(payload)[0] == ids["BOTH"]
    assert by[ids["BOTH"]] == {"lexical", "semantic"}


def test_ac_003_06_reranking_model_decides_the_order_by_default(env: RetrievalEnv) -> None:
    """AC-003-06: with the default configuration, results follow the reranking model, over chunks that lexical or
    semantic search found."""
    ids = _ranking_corpus(env)
    env.setenv("SEARCH_RERANK", "false")
    fused = env.search_json(QUERY)
    env.monkeypatch.delenv("SEARCH_RERANK")
    first, second = ids["IDENTIFIER"], ids["OTHER_2"]
    assert result_ids(fused)[0] not in (first, second)
    env.models.preferred = (CORPUS["IDENTIFIER"], CORPUS["OTHER_2"])

    payload = env.search_json(QUERY)

    assert payload["reranked"] is True and "rerank_off" not in notice_codes(payload)
    rest = [i for i in result_ids(fused) if i not in (first, second)]
    assert result_ids(payload) == [first, second, *rest], "the model's order; what it ties keeps the fusion order"
    assert found_by(payload) == found_by(fused)
    assert all(found_by(payload).values()), "every result was found by lexical or semantic search"


def test_ac_003_06_reranking_off_gives_the_fusion_order_and_says_so(env: RetrievalEnv) -> None:
    """AC-003-06: with reranking off, the results follow the fusion order and the output says it is off."""
    ids = _ranking_corpus(env)
    env.setenv("SEARCH_RERANK", "false")
    env.models.preferred = (CORPUS["NEAR"],)  # would change the order if the model were used
    limit = _candidates(env, 4)

    payload = env.search_json(QUERY, *limit)
    assert RERANKING not in env.models.loaded
    run = env.search(QUERY, *limit)

    # 1/(60+rank) summed over both lists: BOTH 1/61 + 1/61; PARAPHRASE and IDENTIFIER 1/62 each, tied; NEAR 1/63.
    expected = [ids[name] for name in ("BOTH", "PARAPHRASE", "IDENTIFIER", "NEAR")]
    assert result_ids(payload) == expected
    assert payload["reranked"] is False
    assert payload["durations_ms"]["reranking"] is None
    assert_exit(run, EXIT_OK)
    assert_notice_in_text(run, payload, "rerank_off")


@pytest.mark.parametrize("rerank", ["true", "false"])
def test_ac_003_06_same_query_gives_the_same_results_with_ties(env: RetrievalEnv, rerank: str) -> None:
    """AC-003-06: chunks tied in every ranking come back in the same order each time, however Postgres stores them."""
    ids = [env.add_document(f"doc-{i}", ["The crane load shifted."])[0] for i in range(12)]
    assert_exit(env.embed(), EXIT_OK)
    env.setenv("SEARCH_RERANK", rerank)
    limit = _candidates(env, 5)

    first = env.search_json("crane", *limit)
    # Same corpus, rows moved: an update writes a new version of the row at the end of the table.
    env.db.conn.execute("UPDATE chunks SET ordinal = ordinal WHERE id = ANY(%s)", (ids[:4],))
    env.db.conn.execute("UPDATE chunk_embeddings SET truncated = truncated WHERE chunk_id = ANY(%s)", (ids[:4],))
    second = env.search_json("crane", *limit)

    assert second["results"] == first["results"]
    assert result_ids(first) == ids[:5], "ties are broken by chunk id"
