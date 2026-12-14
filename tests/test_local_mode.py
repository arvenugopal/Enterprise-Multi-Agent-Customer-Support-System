"""Unit tests for the local-mode stand-ins for Pinecone and Bedrock."""
from app.services.local_mode import LocalIndex, keyword_vector, mock_respond, LABEL


def _add(idx, vid, text, ns='ns', **meta):
    idx.upsert(vectors=[{'id': vid, 'values': keyword_vector(text), 'metadata': {'text': text, **meta}}], namespace=ns)


def test_ranks_most_relevant_document_first():
    idx = LocalIndex()
    _add(idx, 'returns', 'Delivered items may be returned within 30 days')
    _add(idx, 'shipping', 'Processing orders have not shipped yet')
    hits = idx.query(keyword_vector('how many days to return delivered items'), top_k=2, namespace='ns').matches
    assert hits[0].id == 'returns'


def test_filter_keeps_threads_apart():
    idx = LocalIndex()
    _add(idx, 'a', 'name: Priya', ns='mem', thread_id='t1')
    _add(idx, 'b', 'name: Arun', ns='mem', thread_id='t2')
    hits = idx.query(keyword_vector('name'), namespace='mem', filter={'thread_id': {'$eq': 't1'}}).matches
    assert [h.id for h in hits] == ['a']


def test_upsert_with_same_id_overwrites():
    idx = LocalIndex()
    _add(idx, 'pref', 'language: python')
    _add(idx, 'pref', 'language: rust')
    hits = idx.query(keyword_vector('language'), namespace='ns').matches
    assert len(hits) == 1 and 'rust' in hits[0].metadata['text']


def test_unrelated_query_finds_nothing():
    idx = LocalIndex()
    _add(idx, 'x', 'refund policy text')
    assert idx.query(keyword_vector('weather forecast'), namespace='ns').matches == []


def test_mock_reply_is_labelled_and_grounded():
    reply = mock_respond('policy agent', 'Question: q\nPolicy passages:\nReturns within 30 days\n\nOther text')
    assert reply.startswith(LABEL) and '30 days' in reply and 'Other text' not in reply
    assert mock_respond('Answer using only the provided conversation facts', 'Question: q\nKnown facts:\n\nConversation:\n').endswith('I do not know that yet.')
