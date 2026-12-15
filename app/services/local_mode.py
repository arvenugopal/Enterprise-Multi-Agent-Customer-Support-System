"""Local mode: run the full agent graph without AWS Bedrock or Pinecone.

Enabled with LOCAL_MODE=true. It is meant for local development, demos and CI.
Answers are deterministic and clearly labelled; they are not model output.
"""
import re
from collections import Counter
from types import SimpleNamespace

LABEL = '[local mode]'
_WORD = re.compile(r'[a-z0-9]+')
_STOP = {'the', 'a', 'an', 'is', 'are', 'of', 'to', 'and', 'or', 'for', 'in', 'on', 'my', 'i',
         'you', 'what', 'how', 'do', 'does', 'can', 'it', 'be', 'with', 'your', 'our', 'me'}


def keyword_vector(text):
    """A sparse bag-of-words 'embedding' used only by LocalIndex."""
    return Counter(w for w in _WORD.findall(text.lower()) if w not in _STOP)


def _score(a, b):
    # Cosine similarity over word counts, so long documents do not win by size alone.
    dot = sum(a[w] * b[w] for w in a.keys() & b.keys())
    if not dot:
        return 0.0
    norm = (sum(v * v for v in a.values()) * sum(v * v for v in b.values())) ** 0.5
    return dot / norm


def _matches_filter(metadata, flt):
    for key, cond in (flt or {}).items():
        expected = cond.get('$eq') if isinstance(cond, dict) else cond
        if metadata.get(key) != expected:
            return False
    return True


class LocalIndex:
    """In-memory stand-in for the subset of the Pinecone Index API this app uses."""

    def __init__(self):
        self._ns = {}

    def upsert(self, vectors, namespace=''):
        store = self._ns.setdefault(namespace, {})
        for v in vectors:
            store[v['id']] = (v['values'], v.get('metadata') or {})

    def query(self, vector, top_k=5, include_metadata=True, namespace='', filter=None):
        scored = []
        for vid, (values, meta) in self._ns.get(namespace, {}).items():
            if not _matches_filter(meta, filter):
                continue
            score = _score(vector, values)
            if score > 0:
                scored.append(SimpleNamespace(id=vid, score=score, metadata=meta))
        scored.sort(key=lambda m: m.score, reverse=True)
        return SimpleNamespace(matches=scored[:top_k])


def _section(text, start, end=None):
    if start not in text:
        return ''
    part = text.split(start, 1)[1]
    if end and end in part:
        part = part.split(end, 1)[0]
    return part.strip()


def mock_respond(system, question):
    """Deterministic reply built only from the context the agent passed in."""
    passages = _section(question, 'Policy passages:')
    if passages:
        first = passages.split('\n\n')[0].strip()
        return f'{LABEL} Based on company policy: {first}'
    facts = _section(question, 'Known facts:', 'Conversation:')
    if 'conversation facts' in system.lower():
        return f'{LABEL} Here is what I know: {facts}' if facts else f'{LABEL} I do not know that yet.'
    return f'{LABEL} Thanks for your message. I can check order status, explain policies and request refunds.'
