"""Pinecone policy retrieval and thread-isolated semantic memory.
With LOCAL_MODE=true an in-memory keyword index stands in for Pinecone and Bedrock embeddings."""
import hashlib, json, time
from functools import lru_cache
from app.config import settings
from app import telemetry
DIM = 1024

@lru_cache(maxsize=1)
def client():
    from pinecone import Pinecone
    if not settings.pinecone_api_key:
        raise RuntimeError('PINECONE_API_KEY is required')
    return Pinecone(api_key=settings.pinecone_api_key)

def ensure_index():
    from pinecone import ServerlessSpec
    pc = client()
    if settings.pinecone_index not in pc.list_indexes().names():
        pc.create_index(name=settings.pinecone_index, dimension=DIM, metric='cosine',
                        spec=ServerlessSpec(cloud=settings.pinecone_cloud, region=settings.pinecone_region))
    for _ in range(60):
        info = pc.describe_index(settings.pinecone_index)
        if info.dimension != DIM:
            raise RuntimeError(f'Pinecone index has dimension {info.dimension}; expected {DIM}')
        if info.status.get('ready'):
            return pc.Index(settings.pinecone_index)
        time.sleep(2)
    raise RuntimeError('Pinecone index not ready within 120 seconds')

@lru_cache(maxsize=1)
def index():
    if settings.local_mode:
        from app.services.local_mode import LocalIndex
        return LocalIndex()
    return ensure_index()

def embedding(text):
    with telemetry.model_call(settings.bedrock_embed_model, 'embedding', 'embed') as call:
        if settings.local_mode:
            from app.services.local_mode import keyword_vector
            telemetry.estimate(call, text)
            return keyword_vector(text)
        from app.services.aws_client import bedrock_runtime_client
        body = json.dumps({'inputText': text, 'dimensions': DIM, 'normalize': True})
        r = bedrock_runtime_client().invoke_model(modelId=settings.bedrock_embed_model, body=body,
                                                   contentType='application/json', accept='application/json')
        payload = json.loads(r['body'].read())
        call['input_tokens'] = payload.get('inputTextTokenCount')
        call['output_tokens'] = 0
    vector = payload['embedding']
    if len(vector) != DIM:
        raise RuntimeError('Embedding dimension mismatch')
    return vector

def seed_policies(docs):
    idx = index()
    for doc in docs:
        content = f"{doc['title']}\n{doc['body']}"
        idx.upsert(vectors=[{'id': str(doc['id']), 'values': embedding(content),
                             'metadata': {'text': content, 'title': doc['title']}}], namespace='company-policy')
    return {'indexed': len(docs), 'namespace': 'company-policy'}

def search_policies(question, top_k=4):
    result = index().query(vector=embedding(question), top_k=top_k, include_metadata=True,
                           namespace='company-policy')
    return [m.metadata['text'] for m in result.matches if m.metadata and m.metadata.get('text')]

def upsert_fact(thread_id, key, value):
    """Stable vector ID overwrites old preference when updated; scoped by thread."""
    text = f'{key}: {value}'
    vector_id = hashlib.sha256(f'{thread_id}:{key}'.encode()).hexdigest()
    index().upsert(vectors=[{'id': vector_id, 'values': embedding(text),
                             'metadata': {'text': text, 'thread_id': thread_id, 'key': key}}],
                   namespace='customer-memory')

def search_memories(thread_id, question, top_k=5):
    result = index().query(vector=embedding(question), top_k=top_k, include_metadata=True,
                           namespace='customer-memory', filter={'thread_id': {'$eq': thread_id}})
    return [m.metadata['text'] for m in result.matches if m.metadata and m.metadata.get('text')]
