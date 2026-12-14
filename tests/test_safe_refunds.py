"""Refund decisions: a reason every time, two people for large refunds, one decision per request."""
import pytest

from app.config import settings
from app.db import connect, decide_refund_request, decision_lock


def chat(client, headers, question, thread_id=None):
    return client.post('/api/chat', headers=headers, json={'question': question, 'thread_id': thread_id})


def order_row(order_id):
    with connect() as c:
        return c.execute('SELECT status, refunded FROM orders WHERE id=%s', (order_id,)).fetchone()


def decide(client, headers, thread, approved, reason='Checked the order'):
    return client.post('/api/approve', headers=headers or {},
                       json={'thread_id': thread, 'approved': approved, 'reason': reason})


@pytest.fixture
def large_refund(client, customer6, reset_order):
    """ORD-1006 costs 399, above the default two-person limit of 250."""
    reset_order('ORD-1006', 'Delayed')
    body = chat(client, customer6, 'I want a refund for order ORD-1006').json()
    assert body['status'] == 'approval_required'
    yield body
    reset_order('ORD-1006', 'Delayed')


@pytest.fixture
def small_refund(client, customer2, reset_order):
    """ORD-1002 costs 129, under the limit."""
    reset_order('ORD-1002', 'Delayed')
    body = chat(client, customer2, 'I want a refund for order ORD-1002').json()
    assert body['status'] == 'approval_required'
    yield body
    reset_order('ORD-1002', 'Delayed')


@pytest.mark.parametrize('payload', [{}, {'reason': ''}, {'reason': '   '}, {'reason': 'x' * 501}])
def test_every_decision_needs_a_reason(client, reviewer, small_refund, payload):
    body = {'thread_id': small_refund['thread_id'], 'approved': False, **payload}
    assert client.post('/api/approve', headers=reviewer, json=body).status_code == 422
    assert order_row('ORD-1002') == {'status': 'Delayed', 'refunded': False}


def test_small_refund_needs_one_approval(client, reviewer, small_refund):
    assert small_refund['approval']['approvals_needed'] == 1
    r = decide(client, reviewer, small_refund['thread_id'], True)
    assert 'approved the refund' in r.json()['answer']
    staff_view = client.get(f"/api/refund-requests/{small_refund['thread_id']}", headers=reviewer).json()[0]
    assert staff_view['reason'] == 'Checked the order' and staff_view['approvers'] == ['reviewer@example.com']


def test_large_refund_needs_two_different_people(client, reviewer, large_refund):
    thread = large_refund['thread_id']
    assert large_refund['approval']['approvals_needed'] == 2
    first = decide(client, reviewer, thread, True).json()
    assert first['status'] == 'approval_required' and first['approval']['approvals'] == 1
    assert order_row('ORD-1006') == {'status': 'Delayed', 'refunded': False}

    # The same person cannot count twice.
    assert decide(client, reviewer, thread, True).status_code == 409
    queue = {q['thread_id']: q for q in client.get('/api/review/pending', headers=reviewer).json()}
    assert queue[thread]['approvers'] == ['reviewer@example.com'] and queue[thread]['i_approved'] is True

    second = decide(client, None, thread, True, 'Second check').json()
    assert 'approved the refund' in second['answer']
    assert order_row('ORD-1006') == {'status': 'Refund approved', 'refunded': True}


def test_one_rejection_stops_a_large_refund(client, reviewer, large_refund):
    thread = large_refund['thread_id']
    decide(client, reviewer, thread, True)
    r = decide(client, None, thread, False, 'Customer already got a replacement')
    assert 'rejected' in r.json()['answer']
    assert order_row('ORD-1006') == {'status': 'Delayed', 'refunded': False}
    staff_view = client.get(f'/api/refund-requests/{thread}').json()[0]
    assert staff_view['decision'] == 'rejected' and staff_view['reason'] == 'Customer already got a replacement'


def test_customers_do_not_see_who_approved(client, customer6, reviewer, large_refund):
    thread = large_refund['thread_id']
    assert 'approvers' not in large_refund['approval']
    decide(client, reviewer, thread, True)
    body = chat(client, customer6, 'Where is order ORD-1006?', thread)
    assert body.status_code == 409  # still waiting for the second approval
    view = client.get(f'/api/refund-requests/{thread}', headers=customer6).json()[0]
    assert view['approvers'] is None and view['reason'] is None


def test_two_reviewers_cannot_decide_at_the_same_moment(client, reviewer, small_refund):
    thread = small_refund['thread_id']
    with decision_lock(thread):
        r = decide(client, reviewer, thread, True)
    assert r.status_code == 409 and 'right now' in r.json()['detail']
    assert order_row('ORD-1002') == {'status': 'Delayed', 'refunded': False}
    assert 'approved the refund' in decide(client, reviewer, thread, True).json()['answer']


def test_database_refuses_an_approval_short_of_the_rule(client, large_refund):
    request_id = large_refund['approval']['request_id']
    with pytest.raises(PermissionError):
        decide_refund_request(request_id, True, 'admin@example.com', 'skipping the second approval')
    assert order_row('ORD-1006') == {'status': 'Delayed', 'refunded': False}
    decide(client, None, large_refund['thread_id'], False, 'Clean up')


def test_limit_is_configurable(client, customer2, reviewer, reset_order, monkeypatch):
    monkeypatch.setattr(settings, 'refund_dual_approval_limit', 100.0)
    reset_order('ORD-1002', 'Delayed')
    body = chat(client, customer2, 'I want a refund for order ORD-1002').json()
    assert body['approval']['approvals_needed'] == 2
    decide(client, reviewer, body['thread_id'], False, 'Clean up')
    reset_order('ORD-1002', 'Delayed')
