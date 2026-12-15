"""Traces, token counts, cost and the admin usage endpoints."""
import json
import uuid

import pytest

from app import telemetry
from app.config import settings
from app.db import connect


def chat(client, headers, question, thread_id=None):
    return client.post('/api/chat', headers=headers or {}, json={'question': question, 'thread_id': thread_id})


def spans_of(trace_id):
    with connect() as c:
        return c.execute('SELECT * FROM trace_spans WHERE trace_id=%s ORDER BY started_at', (trace_id,)).fetchall()


# ---------------- prices ----------------

def test_cost_uses_price_per_thousand_tokens():
    assert telemetry.cost('amazon.nova-lite-v1:0', 1000, 1000) == pytest.approx(0.00006 + 0.00024)
    assert telemetry.cost('amazon.titan-embed-text-v2:0', 5000, 0) == pytest.approx(0.0001)


def test_cross_region_profile_ids_use_the_base_model_price():
    assert telemetry.cost('us.amazon.nova-lite-v1:0', 1000, 0) == telemetry.cost('amazon.nova-lite-v1:0', 1000, 0)


def test_unknown_model_has_no_cost_rather_than_a_wrong_one():
    assert telemetry.cost('someone.unknown-model', 1000, 1000) is None


def test_prices_can_be_overridden(monkeypatch):
    monkeypatch.setattr(settings, 'model_prices_json', json.dumps({'amazon.nova-lite-v1:0': {'input': 1, 'output': 2},
                                                                   'my.model': {'input': 0.5}}))
    assert telemetry.cost('amazon.nova-lite-v1:0', 1000, 1000) == 3
    assert telemetry.cost('my.model', 2000, 0) == 1


def test_bad_price_override_falls_back_to_defaults(monkeypatch):
    monkeypatch.setattr(settings, 'model_prices_json', 'not json')
    assert telemetry.cost('amazon.nova-lite-v1:0', 1000, 0) == pytest.approx(0.00006)


# ---------------- spans ----------------

def test_nested_spans_share_a_trace_and_know_their_agent(client):
    with telemetry.span('outer', 'request', thread_id='t-nested') as outer:
        with telemetry.span('some_agent', 'agent'):
            with telemetry.model_call('amazon.nova-lite-v1:0') as call:
                call['input_tokens'], call['output_tokens'] = 1000, 500
    rows = {r['name']: r for r in spans_of(outer['trace_id'])}
    assert set(rows) == {'outer', 'some_agent', 'amazon.nova-lite-v1:0'}
    model = rows['amazon.nova-lite-v1:0']
    assert model['parent_id'] == rows['some_agent']['id'] and rows['some_agent']['parent_id'] == rows['outer']['id']
    assert model['agent'] == 'some_agent' and model['thread_id'] == 't-nested'
    assert float(model['cost_usd']) == pytest.approx(0.00006 + 0.00012)
    assert rows['outer']['cost_usd'] is None


def test_failures_are_recorded_and_still_raised(client):
    with pytest.raises(RuntimeError):
        with telemetry.span('boom', 'step') as s:
            raise RuntimeError('x')
    row = spans_of(s['trace_id'])[0]
    assert row['status'] == 'error' and row['attrs']['error_type'] == 'RuntimeError'


def test_a_refused_request_is_not_counted_as_an_error(client):
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        with telemetry.span('refused', 'request') as s:
            raise HTTPException(404, 'nope')
    assert spans_of(s['trace_id'])[0]['status'] == 'rejected'


def test_tracing_never_breaks_the_work(client, monkeypatch):
    def down():
        raise RuntimeError('database down')
    monkeypatch.setattr('app.db.connect', down)
    with telemetry.span('still works') as s:
        value = 42
    assert value == 42 and s['name'] == 'still works'


def test_old_spans_are_purged(client):
    old = uuid.uuid4()
    with connect() as c:
        c.execute("INSERT INTO trace_spans(id,trace_id,name,kind,started_at,duration_ms,status) "
                  "VALUES(%s,%s,'old','request',now() - interval '40 days',1,'ok')", (old, old))
    assert telemetry.purge(30) >= 1
    assert spans_of(old) == []


# ---------------- metrics for CloudWatch ----------------

def test_metrics_are_printed_in_embedded_metric_format(client, monkeypatch, capsys):
    monkeypatch.setattr(settings, 'metrics_emf', True)
    with telemetry.model_call('amazon.nova-lite-v1:0') as call:
        call['input_tokens'], call['output_tokens'] = 2000, 1000
    telemetry.count('GuardrailBlocks')
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith('{"_aws"')]
    model = next(x for x in lines if 'ModelCalls' in x)
    meta = model['_aws']['CloudWatchMetrics'][0]
    assert meta['Namespace'] == 'SupportAgents' and meta['Dimensions'] == [['Model'], []]
    assert model['Model'] == 'amazon.nova-lite-v1:0' and model['InputTokens'] == 2000
    assert model['ModelCostUSD'] == pytest.approx(0.00012 + 0.00024)
    blocks = next(x for x in lines if 'GuardrailBlocks' in x)
    assert blocks['GuardrailBlocks'] == 1 and blocks['_aws']['CloudWatchMetrics'][0]['Dimensions'] == [[]]


def test_no_metrics_are_printed_unless_switched_on(client, capsys):
    with telemetry.model_call('amazon.nova-lite-v1:0'):
        pass
    assert '"_aws"' not in capsys.readouterr().out


# ---------------- through the API ----------------

def test_a_chat_request_becomes_one_trace_with_agents_and_model_calls(client):
    thread = f'telemetry-{uuid.uuid4()}'
    assert chat(client, None, 'What is the return window policy?', thread).status_code == 200
    found = client.get('/api/admin/traces', params={'thread_id': thread}).json()
    assert len(found) == 1
    t = found[0]
    assert t['name'] == 'POST /api/chat' and t['status'] == 'ok' and t['estimated'] is True
    assert t['model_calls'] >= 2 and t['tokens'] > 0 and t['cost_usd'] > 0

    detail = client.get(f"/api/admin/traces/{t['trace_id']}").json()
    names = [s['name'] for s in detail['spans']]
    assert names[0] == 'POST /api/chat'
    assert {'supervisor', 'policy_agent', 'answer_agent'} <= set(names)
    llm = next(s for s in detail['spans'] if s['kind'] == 'llm')
    assert llm['agent'] == 'answer_agent' and llm['model'] == settings.bedrock_chat_model
    assert llm['input_tokens'] > 0 and llm['cost_usd'] > 0
    assert all(s['offset_ms'] >= 0 for s in detail['spans'])


def test_waiting_for_a_reviewer_is_paused_not_failed(client, customer2, reviewer, reset_order):
    reset_order('ORD-1002', 'Delayed')
    try:
        body = chat(client, customer2, 'I want a refund for order ORD-1002').json()
        assert body['status'] == 'approval_required'
        first = client.get('/api/admin/traces', params={'thread_id': body['thread_id']}).json()[0]
        steps = client.get(f"/api/admin/traces/{first['trace_id']}").json()['spans']
        assert next(s for s in steps if s['name'] == 'approval_agent')['status'] == 'paused'
        assert first['status'] == 'ok'

        client.post('/api/approve', headers=reviewer,
                    json={'thread_id': body['thread_id'], 'approved': True, 'reason': 'Checked the order'})
        latest = client.get('/api/admin/traces', params={'thread_id': body['thread_id']}).json()[0]
        assert latest['name'] == 'POST /api/approve'
        steps = client.get(f"/api/admin/traces/{latest['trace_id']}").json()['spans']
        assert next(s for s in steps if s['name'] == 'approval_agent')['status'] == 'ok'
    finally:
        reset_order('ORD-1002', 'Delayed')


def test_message_text_is_not_stored_in_traces(client):
    secret = f'zebra-{uuid.uuid4().hex}'
    thread = f'telemetry-{uuid.uuid4()}'
    chat(client, None, f'My name is {secret}', thread)
    with connect() as c:
        hits = c.execute("SELECT count(*) AS n FROM trace_spans WHERE name LIKE %(s)s OR attrs::text LIKE %(s)s",
                         {'s': f'%{secret}%'}).fetchone()['n']
    assert hits == 0


def test_usage_report_adds_up(client):
    chat(client, None, 'How many days do I have to return an item?', f'telemetry-{uuid.uuid4()}')
    u = client.get('/api/admin/usage', params={'days': 7}).json()
    totals = u['totals']
    assert u['estimated'] is True and totals['requests'] >= 1 and totals['model_calls'] >= 2
    assert totals['cost_usd'] == pytest.approx(sum(m['cost_usd'] for m in u['by_model']))
    assert totals['cost_usd'] == pytest.approx(sum(d['cost_usd'] for d in u['by_day']))
    assert {m['model'] for m in u['by_model']} >= {settings.bedrock_chat_model, settings.bedrock_embed_model}
    assert 'answer_agent' in {a['agent'] for a in u['by_agent']}
    assert u['latency_ms']['request']['p95'] >= u['latency_ms']['request']['p50'] >= 0
    assert settings.bedrock_chat_model in u['prices_per_1k_tokens']


@pytest.mark.parametrize('path', ['/api/admin/usage', '/api/admin/traces', f'/api/admin/traces/{uuid.uuid4()}'])
def test_only_admins_see_usage_and_traces(client, reviewer, customer2, path):
    assert client.get(path, headers=reviewer).status_code == 403
    assert client.get(path, headers=customer2).status_code == 403


@pytest.mark.parametrize('trace_id', [str(uuid.uuid4()), 'not-a-uuid'])
def test_unknown_trace_is_not_found(client, trace_id):
    assert client.get(f'/api/admin/traces/{trace_id}').status_code == 404
