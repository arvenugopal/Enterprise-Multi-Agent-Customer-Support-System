"""Every refund and approval path, end to end through the API (needs PostgreSQL)."""
import uuid

import pytest

from app.db import connect


def ask(client, question, thread_id):
    return client.post('/api/chat', json={'question': question, 'thread_id': thread_id})


def order_row(order_id):
    with connect() as c:
        return c.execute('SELECT status, refunded FROM orders WHERE id=%s', (order_id,)).fetchone()


@pytest.fixture
def thread():
    return str(uuid.uuid4())


@pytest.fixture
def fresh_1002(client, reset_order):
    reset_order('ORD-1002', 'Delayed')
    yield 'ORD-1002'
    reset_order('ORD-1002', 'Delayed')


def test_rejected_refund_leaves_order_unchanged(client, reviewer, thread, fresh_1002):
    body = ask(client, f'I want a refund for order {fresh_1002}', thread).json()
    assert body['status'] == 'approval_required'
    r = client.post('/api/approve', headers=reviewer, json={'thread_id': thread, 'approved': False, 'reason': 'Checked the order'})
    assert 'rejected' in r.json()['answer']
    assert order_row(fresh_1002) == {'status': 'Delayed', 'refunded': False}
    decisions = [x['decision'] for x in client.get(f'/api/refund-requests/{thread}').json()]
    assert decisions == ['rejected']


def test_approved_refund_updates_order_once(client, reviewer, thread, fresh_1002):
    ask(client, f'I want a refund for order {fresh_1002}', thread)
    client.post('/api/approve', headers=reviewer, json={'thread_id': thread, 'approved': True, 'reason': 'Checked the order'})
    assert order_row(fresh_1002) == {'status': 'Refund approved', 'refunded': True}
    again = ask(client, f'I want a refund for order {fresh_1002}', str(uuid.uuid4())).json()
    assert again['status'] == 'completed' and 'already been marked as refunded' in again['answer']


def test_new_message_blocked_while_approval_pending(client, reviewer, thread, fresh_1002):
    ask(client, f'I want a refund for order {fresh_1002}', thread)
    r = ask(client, 'Hello?', thread)
    assert r.status_code == 409
    client.post('/api/approve', headers=reviewer, json={'thread_id': thread, 'approved': False, 'reason': 'Checked the order'})


def test_approve_without_pending_request_is_rejected(client, reviewer, thread):
    ask(client, 'Hello there', thread)
    assert client.post('/api/approve', headers=reviewer, json={'thread_id': thread, 'approved': True, 'reason': 'Checked the order'}).status_code == 409


def test_delivered_order_needs_return_review(client, thread):
    body = ask(client, 'I want a refund for order ORD-1001', thread).json()
    assert body['status'] == 'completed'
    assert 'return investigation' in body['answer']
    assert order_row('ORD-1001')['refunded'] is False


@pytest.mark.parametrize('question, expected', [
    ('I want a refund please', 'provide your order number'),
    ('I want a refund for order ORD-9999', 'Order not found'),
])
def test_refund_without_valid_order(client, thread, question, expected):
    body = ask(client, question, thread).json()
    assert body['status'] == 'completed' and expected in body['answer']


def test_order_id_is_remembered_within_a_thread(client, thread):
    ask(client, 'Where is order ORD-1003?', thread)
    body = ask(client, 'What is the status of my order?', thread).json()
    assert 'ORD-1003' in body['answer'] and 'In transit' in body['answer']


def test_every_step_is_recorded_as_an_event(client, reviewer, thread, fresh_1002):
    ask(client, f'I want a refund for order {fresh_1002}', thread)
    client.post('/api/approve', headers=reviewer, json={'thread_id': thread, 'approved': False, 'reason': 'Checked the order'})
    kinds = [e['kind'] for e in client.get(f'/api/events/{thread}').json()]
    for step in ('supervisor', 'order_agent', 'policy_agent', 'approval_decision', 'answer_agent'):
        assert step in kinds
