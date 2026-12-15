"""Traces, model token counts and cost.

Every API request becomes a trace. Inside it, each agent step, guardrail check and model call is
a span with its timing; model calls also carry input and output tokens and their cost in USD.
Spans are stored in PostgreSQL (`trace_spans`) for the admin dashboard. With METRICS_EMF=true the
same numbers are printed as CloudWatch Embedded Metric Format lines, which CloudWatch Logs turns
into metrics without an agent or extra API calls.

No message text is stored here: only names, models, counts, timings and outcomes.
In LOCAL_MODE there is no real model, so token counts are estimated from text length and marked
`estimated`; their cost shows what the same traffic would cost on Bedrock.
"""
import contextvars
import functools
import json
import logging
import math
import sys
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from app.config import settings

log = logging.getLogger(__name__)

SCHEMA = '''
CREATE TABLE IF NOT EXISTS trace_spans(
  id UUID PRIMARY KEY,
  trace_id UUID NOT NULL,
  parent_id UUID,
  thread_id TEXT,
  name TEXT NOT NULL,
  kind TEXT NOT NULL,
  agent TEXT,
  started_at TIMESTAMPTZ NOT NULL,
  duration_ms DOUBLE PRECISION NOT NULL,
  status TEXT NOT NULL,
  model TEXT,
  input_tokens INT,
  output_tokens INT,
  cost_usd NUMERIC(16,8),
  estimated BOOLEAN NOT NULL DEFAULT FALSE,
  attrs JSONB NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS trace_spans_trace_idx ON trace_spans(trace_id);
CREATE INDEX IF NOT EXISTS trace_spans_started_idx ON trace_spans(started_at);
CREATE INDEX IF NOT EXISTS trace_spans_thread_idx ON trace_spans(thread_id);
'''

MODEL_KINDS = ('llm', 'embedding')

# USD per 1,000 tokens, Bedrock on-demand in us-east-1. Prices change and differ by region:
# check the Bedrock pricing page and override with MODEL_PRICES_JSON, for example
#   MODEL_PRICES_JSON={"amazon.nova-lite-v1:0": {"input": 0.00006, "output": 0.00024}}
DEFAULT_PRICES = {
    'amazon.nova-micro-v1:0': {'input': 0.000035, 'output': 0.00014},
    'amazon.nova-lite-v1:0': {'input': 0.00006, 'output': 0.00024},
    'amazon.nova-pro-v1:0': {'input': 0.0008, 'output': 0.0032},
    'amazon.titan-embed-text-v2:0': {'input': 0.00002, 'output': 0.0},
}
_PROFILE_PREFIXES = ('us.', 'eu.', 'apac.', 'global.')

_current = contextvars.ContextVar('trace_span', default=None)


# ---------------- prices ----------------

def prices():
    table = dict(DEFAULT_PRICES)
    if settings.model_prices_json:
        try:
            extra = json.loads(settings.model_prices_json)
            table.update({k: {'input': float(v.get('input', 0)), 'output': float(v.get('output', 0))}
                          for k, v in extra.items()})
        except (ValueError, AttributeError, TypeError):
            log.warning('MODEL_PRICES_JSON is not valid JSON of {model: {input, output}}; using defaults')
    return table


def price_for(model):
    table = prices()
    if model in table:
        return table[model]
    for prefix in _PROFILE_PREFIXES:  # cross-region inference profiles, e.g. us.amazon.nova-lite-v1:0
        if model and model.startswith(prefix) and model[len(prefix):] in table:
            return table[model[len(prefix):]]
    return None


def cost(model, input_tokens, output_tokens):
    p = price_for(model)
    if p is None:
        return None
    return round(((input_tokens or 0) * p['input'] + (output_tokens or 0) * p['output']) / 1000, 8)


def estimate_tokens(text):
    """Rough count for local mode: about four characters per token."""
    return max(1, math.ceil(len(text or '') / 4))


# ---------------- storage ----------------

def init(conn=None):
    from app.db import connect
    if conn is not None:
        conn.execute(SCHEMA)
        return
    with connect() as c:
        c.execute(SCHEMA)
    purge(settings.trace_retention_days)


def purge(days):
    if not days or days <= 0:
        return 0
    from app.db import connect
    with connect() as c:
        return c.execute("DELETE FROM trace_spans WHERE started_at < now() - make_interval(days => %s)",
                         (int(days),)).rowcount


def _store(row):
    if not settings.tracing_enabled:
        return
    from app.db import connect
    try:
        with connect() as c:
            c.execute('INSERT INTO trace_spans(id,trace_id,parent_id,thread_id,name,kind,agent,started_at,duration_ms,status,'
                      'model,input_tokens,output_tokens,cost_usd,estimated,attrs) '
                      'VALUES(%(id)s,%(trace_id)s,%(parent_id)s,%(thread_id)s,%(name)s,%(kind)s,%(agent)s,%(started_at)s,'
                      '%(duration_ms)s,%(status)s,%(model)s,%(input_tokens)s,%(output_tokens)s,%(cost_usd)s,%(estimated)s,'
                      '%(attrs)s::jsonb)', dict(row, attrs=json.dumps(row['attrs'], default=str)))
    except Exception:  # tracing must never break a request
        log.warning('Could not store trace span %s', row.get('name'), exc_info=True)


# ---------------- CloudWatch metrics (Embedded Metric Format) ----------------

def _emit(dimensions, metrics, values):
    if not settings.metrics_emf:
        return
    doc = {'_aws': {'Timestamp': int(time.time() * 1000), 'CloudWatchMetrics': [{
        'Namespace': settings.metrics_namespace,
        'Dimensions': [list(dimensions), []] if dimensions else [[]],
        'Metrics': [{'Name': n, 'Unit': u} for n, u in metrics]}]}}
    doc.update(dimensions)
    doc.update(values)
    sys.stdout.write(json.dumps(doc) + '\n')
    sys.stdout.flush()


def count(metric, **dimensions):
    """A one-off counter, for example GuardrailBlocks."""
    _emit(dimensions, [(metric, 'Count')], {metric: 1})


def _emit_span(row):
    if row['kind'] in MODEL_KINDS:
        _emit({'Model': row['model'] or 'unknown'},
              [('ModelCalls', 'Count'), ('ModelErrors', 'Count'), ('InputTokens', 'Count'), ('OutputTokens', 'Count'),
               ('ModelCostUSD', 'None'), ('ModelLatency', 'Milliseconds')],
              {'ModelCalls': 1, 'ModelErrors': int(row['status'] == 'error'),
               'InputTokens': row['input_tokens'] or 0, 'OutputTokens': row['output_tokens'] or 0,
               'ModelCostUSD': float(row['cost_usd'] or 0), 'ModelLatency': row['duration_ms']})
    elif row['kind'] == 'request':
        _emit({'Endpoint': row['name']}, [('Requests', 'Count'), ('RequestErrors', 'Count'), ('RequestLatency', 'Milliseconds')],
              {'Requests': 1, 'RequestErrors': int(row['status'] == 'error'), 'RequestLatency': row['duration_ms']})
    elif row['kind'] == 'agent':
        _emit({'Agent': row['name']}, [('AgentLatency', 'Milliseconds')], {'AgentLatency': row['duration_ms']})


# ---------------- spans ----------------

def _status_for(exc):
    name = type(exc).__name__
    if name in ('GraphInterrupt', 'NodeInterrupt'):
        return 'paused'  # waiting for a human, not a failure
    code = getattr(exc, 'status_code', None)
    if isinstance(code, int) and code < 500:
        return 'rejected'
    return 'error'


@contextmanager
def span(name, kind='step', thread_id=None, **attrs):
    """Time a block. Nested spans join the same trace. Yields a dict the block may fill in:
    thread_id, model, input_tokens, output_tokens, estimated and attrs."""
    parent = _current.get()
    me = {
        'id': uuid.uuid4(),
        'trace_id': parent['trace_id'] if parent else uuid.uuid4(),
        'parent_id': parent['id'] if parent else None,
        'thread_id': thread_id or (parent['thread_id'] if parent else None),
        'agent': name if kind == 'agent' else (parent['agent'] if parent else None),
        'name': name, 'kind': kind, 'model': None, 'input_tokens': None, 'output_tokens': None,
        'estimated': False, 'attrs': dict(attrs),
    }
    token = _current.set(me)
    started_at = datetime.now(timezone.utc)
    t0 = time.perf_counter()
    status = 'ok'
    try:
        yield me
    except BaseException as e:
        status = _status_for(e)
        if status == 'error':
            me['attrs']['error_type'] = type(e).__name__
        raise
    finally:
        _current.reset(token)
        row = dict(me, started_at=started_at, duration_ms=round((time.perf_counter() - t0) * 1000, 3), status=status,
                   cost_usd=cost(me['model'], me['input_tokens'], me['output_tokens']) if me['model'] else None)
        if row['model'] and row['cost_usd'] is None:
            row['attrs']['unpriced'] = True
        _store(row)
        try:
            _emit_span(row)
        except Exception:
            log.warning('Could not emit metrics for %s', name, exc_info=True)


def set_thread(thread_id):
    """Attach the current span (and the spans started after this) to a case."""
    cur = _current.get()
    if cur is not None:
        cur['thread_id'] = thread_id


def current_trace_id():
    cur = _current.get()
    return str(cur['trace_id']) if cur else None


def traced(name=None, kind='step'):
    """Decorator form of span(). Keeps the wrapped function's signature for FastAPI and LangGraph."""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            with span(name or fn.__name__, kind):
                return fn(*args, **kwargs)
        return wrapper
    return deco


@contextmanager
def model_call(model, kind='llm', operation=None):
    """A span for one model call. Set tokens with .update(input_tokens=..., output_tokens=...)."""
    with span(operation or model, kind, operation=operation) as s:
        s['model'] = model
        yield s


def estimate(s, prompt, completion=''):
    s['input_tokens'] = estimate_tokens(prompt)
    s['output_tokens'] = estimate_tokens(completion) if completion else 0
    s['estimated'] = True


# ---------------- reports for the admin dashboard ----------------

def _f(x):
    return float(x) if x is not None else 0.0


def usage(days=7, conn=None):
    from app.db import connect
    own = conn is None
    c = connect() if own else conn
    try:
        p = {'days': int(days)}
        totals = c.execute(
            "SELECT count(*) FILTER (WHERE kind IN ('llm','embedding')) AS model_calls,"
            " coalesce(sum(input_tokens),0) AS input_tokens, coalesce(sum(output_tokens),0) AS output_tokens,"
            " coalesce(sum(cost_usd),0) AS cost_usd, bool_or(estimated) AS estimated,"
            " count(*) FILTER (WHERE kind='request') AS requests,"
            " count(*) FILTER (WHERE kind='request' AND status='error') AS request_errors,"
            " count(*) FILTER (WHERE kind IN ('llm','embedding') AND status='error') AS model_errors,"
            " count(DISTINCT thread_id) FILTER (WHERE kind='request' AND thread_id IS NOT NULL) AS cases"
            " FROM trace_spans WHERE started_at >= now() - make_interval(days => %(days)s)", p).fetchone()
        latency = c.execute(
            "SELECT kind, count(*) AS n, percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_ms) AS p50,"
            " percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95"
            " FROM trace_spans WHERE started_at >= now() - make_interval(days => %(days)s) AND status <> 'paused' GROUP BY kind ORDER BY kind", p).fetchall()
        by_model = c.execute(
            "SELECT model, kind, count(*) AS calls, coalesce(sum(input_tokens),0) AS input_tokens,"
            " coalesce(sum(output_tokens),0) AS output_tokens, coalesce(sum(cost_usd),0) AS cost_usd,"
            " percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95_ms"
            " FROM trace_spans WHERE started_at >= now() - make_interval(days => %(days)s) AND kind IN ('llm','embedding') GROUP BY model, kind ORDER BY cost_usd DESC", p).fetchall()
        by_agent = c.execute(
            "SELECT coalesce(agent,'(outside agents)') AS agent, count(*) AS calls,"
            " coalesce(sum(input_tokens)+sum(output_tokens),0) AS tokens, coalesce(sum(cost_usd),0) AS cost_usd"
            " FROM trace_spans WHERE started_at >= now() - make_interval(days => %(days)s) AND kind IN ('llm','embedding') GROUP BY 1 ORDER BY cost_usd DESC", p).fetchall()
        by_day = c.execute(
            "SELECT (date_trunc('day', started_at AT TIME ZONE 'UTC'))::date AS day,"
            " count(*) FILTER (WHERE kind IN ('llm','embedding')) AS model_calls,"
            " coalesce(sum(cost_usd),0) AS cost_usd, count(*) FILTER (WHERE kind='request') AS requests"
            " FROM trace_spans WHERE started_at >= now() - make_interval(days => %(days)s) GROUP BY 1 ORDER BY 1", p).fetchall()
        top_cases = c.execute(
            "SELECT thread_id, coalesce(sum(cost_usd),0) AS cost_usd, coalesce(sum(input_tokens)+sum(output_tokens),0) AS tokens,"
            " count(DISTINCT trace_id) AS requests FROM trace_spans"
            " WHERE started_at >= now() - make_interval(days => %(days)s) AND thread_id IS NOT NULL GROUP BY thread_id ORDER BY cost_usd DESC, tokens DESC LIMIT 5", p).fetchall()
    finally:
        if own:
            c.close()
    requests = totals['requests'] or 0
    return {
        'days': int(days),
        'estimated': bool(totals['estimated']),
        'totals': {'requests': requests, 'cases': totals['cases'], 'model_calls': totals['model_calls'],
                   'input_tokens': int(totals['input_tokens']), 'output_tokens': int(totals['output_tokens']),
                   'cost_usd': _f(totals['cost_usd']),
                   'cost_per_request_usd': _f(totals['cost_usd']) / requests if requests else 0.0,
                   'request_errors': totals['request_errors'], 'model_errors': totals['model_errors']},
        'latency_ms': {r['kind']: {'count': r['n'], 'p50': round(_f(r['p50']), 1), 'p95': round(_f(r['p95']), 1)}
                       for r in latency},
        'by_model': [{'model': r['model'], 'kind': r['kind'], 'calls': r['calls'], 'input_tokens': int(r['input_tokens']),
                      'output_tokens': int(r['output_tokens']), 'cost_usd': _f(r['cost_usd']),
                      'p95_ms': round(_f(r['p95_ms']), 1)} for r in by_model],
        'by_agent': [{'agent': r['agent'], 'calls': r['calls'], 'tokens': int(r['tokens']), 'cost_usd': _f(r['cost_usd'])}
                     for r in by_agent],
        'by_day': [{'day': r['day'].isoformat(), 'model_calls': r['model_calls'], 'requests': r['requests'],
                    'cost_usd': _f(r['cost_usd'])} for r in by_day],
        'top_cases': [{'thread_id': r['thread_id'], 'cost_usd': _f(r['cost_usd']), 'tokens': int(r['tokens']),
                       'requests': r['requests']} for r in top_cases],
        'prices_per_1k_tokens': prices(),
    }


def traces(limit=20, thread_id=None, conn=None):
    """Most recent traces, newest first, with their totals."""
    from app.db import connect
    own = conn is None
    c = connect() if own else conn
    try:
        rows = c.execute(
            "SELECT r.trace_id, r.name, r.thread_id, r.started_at, r.duration_ms, r.status,"
            " count(s.id) AS spans, count(s.id) FILTER (WHERE s.kind IN ('llm','embedding')) AS model_calls,"
            " coalesce(sum(s.input_tokens)+sum(s.output_tokens),0) AS tokens, coalesce(sum(s.cost_usd),0) AS cost_usd,"
            " bool_or(s.estimated) AS estimated"
            " FROM trace_spans r JOIN trace_spans s ON s.trace_id = r.trace_id"
            " WHERE r.parent_id IS NULL AND (%(thread)s::text IS NULL OR r.thread_id = %(thread)s)"
            " GROUP BY r.id ORDER BY r.started_at DESC LIMIT %(limit)s",
            {'thread': thread_id, 'limit': int(limit)}).fetchall()
    finally:
        if own:
            c.close()
    return [{'trace_id': str(r['trace_id']), 'name': r['name'], 'thread_id': r['thread_id'],
             'started_at': r['started_at'].isoformat(), 'duration_ms': round(r['duration_ms'], 1), 'status': r['status'],
             'spans': r['spans'], 'model_calls': r['model_calls'], 'tokens': int(r['tokens']),
             'cost_usd': _f(r['cost_usd']), 'estimated': bool(r['estimated'])} for r in rows]


def trace(trace_id, conn=None):
    """All spans of one trace, in start order, with their offset from the start of the trace."""
    from app.db import connect
    try:
        tid = uuid.UUID(str(trace_id))
    except ValueError:
        return None
    own = conn is None
    c = connect() if own else conn
    try:
        rows = c.execute('SELECT * FROM trace_spans WHERE trace_id=%s ORDER BY started_at, duration_ms DESC', (tid,)).fetchall()
    finally:
        if own:
            c.close()
    if not rows:
        return None
    t0 = min(r['started_at'] for r in rows)
    return {
        'trace_id': str(tid), 'thread_id': next((r['thread_id'] for r in rows if r['thread_id']), None),
        'spans': [{'id': str(r['id']), 'parent_id': str(r['parent_id']) if r['parent_id'] else None, 'name': r['name'],
                   'kind': r['kind'], 'agent': r['agent'], 'status': r['status'],
                   'offset_ms': round((r['started_at'] - t0).total_seconds() * 1000, 1),
                   'duration_ms': round(r['duration_ms'], 1), 'model': r['model'], 'input_tokens': r['input_tokens'],
                   'output_tokens': r['output_tokens'], 'cost_usd': _f(r['cost_usd']) if r['cost_usd'] is not None else None,
                   'estimated': r['estimated'], 'attrs': r['attrs']} for r in rows],
    }
