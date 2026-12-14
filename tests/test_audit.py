"""The audit log: what it records, who can read it, and that it cannot be rewritten quietly."""
import uuid

import psycopg
import pytest

from app import audit
from app.db import connect

NO_AUTH = {'Authorization': ''}


def latest(client, **filters):
    return client.get('/api/admin/audit', params=filters).json()


def test_only_admins_read_the_audit_log(client, reviewer, customer2):
    assert client.get('/api/admin/audit', headers=reviewer).status_code == 403
    assert client.get('/api/admin/audit', headers=customer2).status_code == 403
    assert client.get('/api/admin/audit', headers=NO_AUTH).status_code == 401
    assert client.get('/api/admin/audit/verify', headers=reviewer).status_code == 403
    # The refusal itself is recorded.
    denied = latest(client, action='access.denied', actor='reviewer@example.com', limit=1)[0]
    assert denied['outcome'] == 'wrong_role' and denied['detail'] == {'needs': ['admin']}


def test_sign_ins_are_recorded_without_passwords(client):
    email = f'nobody-{uuid.uuid4().hex[:6]}@example.com'
    client.post('/api/auth/login', headers=NO_AUTH, json={'email': email, 'password': 'guess-123'})
    entry = latest(client, action='auth.login', actor=email)[0]
    assert entry['outcome'] == 'failed' and 'guess-123' not in str(entry)
    assert latest(client, action='auth.login', actor='admin@example.com', limit=1)[0]['outcome'] == 'ok'


def test_probing_another_customers_case_is_recorded(client, customer2, customer6):
    thread = client.post('/api/chat', headers=customer6, json={'question': 'Where is order ORD-1006?'}).json()['thread_id']
    assert latest(client, action='case.opened', target=thread)[0]['actor'] == 'customer6@example.com'
    assert client.get(f'/api/history/{thread}', headers=customer2).status_code == 404
    entry = latest(client, action='case.access_denied', target=thread)[0]
    assert entry['actor'] == 'customer2@example.com' and entry['actor_role'] == 'customer'

    client.post('/api/chat', headers=customer2, json={'question': 'Where is order ORD-1006?'})
    assert latest(client, action='order.access_denied', actor='customer2@example.com', limit=1)[0]['target'] == 'ORD-1006'


def test_refund_trail_from_request_to_decision(client, customer2, reviewer, reset_order):
    reset_order('ORD-1002', 'Delayed')
    body = client.post('/api/chat', headers=customer2, json={'question': 'I want a refund for order ORD-1002'}).json()
    request_id = body['approval']['request_id']
    client.post('/api/approve', headers=reviewer,
                json={'thread_id': body['thread_id'], 'approved': True, 'reason': 'Parcel is a week late'})
    trail = [(e['action'], e['outcome'], e['actor']) for e in reversed(latest(client, target=request_id))]
    assert trail == [('refund.requested', 'pending', 'customer2@example.com'),
                     ('refund.approval_recorded', 'ok', 'reviewer@example.com'),
                     ('refund.decided', 'approved', 'reviewer@example.com')]
    decided = latest(client, action='refund.decided', target=request_id)[0]
    assert decided['detail']['reason'] == 'Parcel is a week late'
    assert decided['detail']['approvers'] == ['reviewer@example.com']
    assert decided['detail']['amount'] == 129.0
    reset_order('ORD-1002', 'Delayed')


def test_admin_changes_to_users_are_recorded(client):
    email = f'audited-{uuid.uuid4().hex[:6]}@example.com'
    client.post('/api/admin/users', json={'email': email, 'password': 'a-long-password', 'role': 'reviewer'})
    client.patch(f'/api/admin/users/{email}', json={'active': False})
    actions = [(e['action'], e['detail']) for e in reversed(latest(client, target=email))]
    assert actions == [('admin.user_created', {'role': 'reviewer'}),
                       ('admin.user_updated', {'role': None, 'active': False})]


def test_paging_back_through_the_log(client):
    page = latest(client, limit=3)
    assert len(page) == 3 and page[0]['seq'] > page[1]['seq'] > page[2]['seq']
    older = latest(client, limit=3, before=page[-1]['seq'])
    assert older[0]['seq'] < page[-1]['seq']


@pytest.mark.parametrize('statement', [
    "UPDATE audit_log SET outcome='ok' WHERE seq=(SELECT max(seq) FROM audit_log)",
    'DELETE FROM audit_log WHERE seq=(SELECT max(seq) FROM audit_log)',
    'TRUNCATE audit_log',
])
def test_entries_cannot_be_changed_or_removed(client, statement):
    with pytest.raises(psycopg.errors.RaiseException, match='append-only'):
        with connect() as c:
            c.execute(statement)


def test_chain_verifies(client):
    result = client.get('/api/admin/audit/verify').json()
    assert result['ok'] is True and result['checked'] > 0 and len(result['head']) == 64


@pytest.mark.parametrize('tamper', [
    "UPDATE audit_log SET outcome='approved' WHERE seq=%s",
    "UPDATE audit_log SET detail='{}'::jsonb WHERE seq=%s",
    'DELETE FROM audit_log WHERE seq=%s',
])
def test_tampering_is_detected(client, tamper):
    """Someone with owner rights switches the trigger off and edits history. The chain shows where."""
    audit.record('test.marker', 'ok', 'pytest', detail={'note': 'before'})
    audit.record('test.marker', 'ok', 'pytest', detail={'note': 'after'})
    with connect() as c:
        target = c.execute("SELECT seq FROM audit_log WHERE action='test.marker' ORDER BY seq DESC OFFSET 1 LIMIT 1").fetchone()['seq']
        c.execute('ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_change')
        c.execute(tamper, (target,))
        result = audit.verify(conn=c)
        c.rollback()  # leave the real log untouched
    assert result['ok'] is False
    # An edit breaks the edited entry; a deletion breaks the entry after the gap.
    assert result['first_bad_seq'] in (target, target + 1)
    assert audit.verify()['ok'] is True
