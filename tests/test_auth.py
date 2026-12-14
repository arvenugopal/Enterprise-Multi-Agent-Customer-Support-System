"""Sign-in and role-based access (needs PostgreSQL)."""
import uuid
from datetime import datetime, timedelta, timezone

import jwt
import pytest

from app.auth import hash_password, verify_password, jwt_secret

NO_AUTH = {'Authorization': ''}


def chat(client, headers, question, thread_id=None):
    return client.post('/api/chat', headers=headers, json={'question': question, 'thread_id': thread_id})


def test_password_hashing():
    h = hash_password('correct horse battery')
    assert h.startswith('scrypt$') and 'correct' not in h
    assert verify_password('correct horse battery', h)
    assert not verify_password('wrong', h)
    assert hash_password('same') != hash_password('same')


def test_public_endpoints_need_no_sign_in(client):
    assert client.get('/api/health', headers=NO_AUTH).status_code == 200
    assert client.get('/api/knowledge', headers=NO_AUTH).status_code == 200


@pytest.mark.parametrize('method, path', [
    ('post', '/api/chat'), ('post', '/api/approve'), ('get', '/api/orders'), ('get', '/api/auth/me'),
    ('get', '/api/events/x'), ('get', '/api/history/x'), ('get', '/api/memory/x'),
    ('get', '/api/refund-requests/x'), ('get', '/api/review/pending'), ('get', '/api/admin/users'),
])
def test_private_endpoints_need_sign_in(client, method, path):
    kwargs = {'json': {'question': 'hi', 'thread_id': 'x', 'approved': True, 'reason': 'Checked the order'}} if method == 'post' else {}
    assert getattr(client, method)(path, headers=NO_AUTH, **kwargs).status_code == 401


def test_wrong_password_and_unknown_email_look_the_same(client):
    a = client.post('/api/auth/login', headers=NO_AUTH, json={'email': 'admin@example.com', 'password': 'nope'})
    b = client.post('/api/auth/login', headers=NO_AUTH, json={'email': 'ghost@example.com', 'password': 'nope'})
    assert a.status_code == b.status_code == 401 and a.json() == b.json()


def test_expired_and_forged_tokens_are_rejected(client):
    past = datetime.now(timezone.utc) - timedelta(minutes=5)
    expired = jwt.encode({'sub': 'admin@example.com', 'role': 'admin', 'exp': past}, jwt_secret(), algorithm='HS256')
    forged = jwt.encode({'sub': 'admin@example.com', 'role': 'admin', 'exp': past + timedelta(hours=1)}, 'not-the-secret', algorithm='HS256')
    for token in (expired, forged):
        assert client.get('/api/auth/me', headers={'Authorization': f'Bearer {token}'}).status_code == 401


def test_me_reports_role(client, customer2):
    assert client.get('/api/auth/me', headers=customer2).json() == {
        'email': 'customer2@example.com', 'role': 'customer', 'customer': 'Customer 2', 'active': True}


def test_customer_sees_only_own_orders(client, customer2):
    ids = [o['id'] for o in client.get('/api/orders', headers=customer2).json()['orders']]
    assert ids == ['ORD-1002']
    own = chat(client, customer2, 'What is the status of order ORD-1002?').json()
    assert 'Delayed' in own['answer']
    other = chat(client, customer2, 'What is the status of order ORD-1003?').json()
    assert 'not found' in other['answer'].lower() and 'In transit' not in other['answer']


def test_customer_cannot_refund_someone_elses_order(client, customer2, reset_order):
    reset_order('ORD-1006', 'Delayed')
    body = chat(client, customer2, 'I want a refund for order ORD-1006').json()
    assert body['status'] == 'completed' and 'not found' in body['answer'].lower()


def test_customer_cannot_open_another_customers_case(client, customer2, customer6):
    thread = chat(client, customer6, 'Where is order ORD-1006?').json()['thread_id']
    for path in ('events', 'history', 'memory', 'refund-requests'):
        assert client.get(f'/api/{path}/{thread}', headers=customer2).status_code == 404
        assert client.get(f'/api/{path}/{thread}', headers=customer6).status_code == 200
    assert chat(client, customer2, 'hello', thread).status_code == 404


def test_only_staff_can_decide_refunds(client, customer6, reviewer, reset_order):
    reset_order('ORD-1006', 'Delayed')
    body = chat(client, customer6, 'I want a refund for order ORD-1006').json()
    assert body['status'] == 'approval_required'
    thread = body['thread_id']
    assert client.post('/api/approve', headers=customer6, json={'thread_id': thread, 'approved': True, 'reason': 'Checked the order'}).status_code == 403
    queue = client.get('/api/review/pending', headers=reviewer).json()
    assert any(r['thread_id'] == thread and r['owner_email'] == 'customer6@example.com' for r in queue)
    assert client.get('/api/review/pending', headers=customer6).status_code == 403
    # ORD-1006 is over the two-person limit: the reviewer's approval alone does not refund it.
    r = client.post('/api/approve', headers=reviewer, json={'thread_id': thread, 'approved': True, 'reason': 'Checked the order'})
    assert r.status_code == 200 and r.json()['status'] == 'approval_required'
    r = client.post('/api/approve', json={'thread_id': thread, 'approved': True, 'reason': 'Second check'})
    assert r.status_code == 200 and 'approved the refund' in r.json()['answer']
    staff_view = client.get(f'/api/refund-requests/{thread}', headers=reviewer).json()
    assert staff_view[0]['decided_by'] == 'admin@example.com'
    assert staff_view[0]['approvers'] == ['reviewer@example.com', 'admin@example.com']
    customer_view = client.get(f'/api/refund-requests/{thread}', headers=customer6).json()[0]
    assert customer_view['decided_by'] is None and customer_view['approvers'] is None and customer_view['reason'] is None
    reset_order('ORD-1006', 'Delayed')


def test_nobody_approves_a_refund_on_their_own_case(client, reviewer, reset_order):
    reset_order('ORD-1006', 'Delayed')
    thread = chat(client, reviewer, 'I want a refund for order ORD-1006').json()['thread_id']
    r = client.post('/api/approve', headers=reviewer, json={'thread_id': thread, 'approved': True, 'reason': 'Checked the order'})
    assert r.status_code == 403
    queue = client.get('/api/review/pending', headers=reviewer).json()
    assert [q['own_case'] for q in queue if q['thread_id'] == thread] == [True]
    # Someone else (the admin) can decide it.
    assert client.post('/api/approve', json={'thread_id': thread, 'approved': False, 'reason': 'Checked the order'}).status_code == 200
    reset_order('ORD-1006', 'Delayed')


def test_admin_manages_users(client, reviewer):
    email = f'new-{uuid.uuid4().hex[:8]}@example.com'
    new = {'email': email, 'password': 'a-long-password', 'role': 'customer', 'customer': 'Customer 3'}
    assert client.post('/api/admin/users', headers=reviewer, json=new).status_code == 403
    assert client.post('/api/admin/users', json=dict(new, customer=None)).status_code == 422
    assert client.post('/api/admin/users', json=dict(new, password='short')).status_code == 422
    assert client.post('/api/admin/users', json=new).status_code == 201
    assert client.post('/api/admin/users', json=new).status_code == 409
    assert email in [u['email'] for u in client.get('/api/admin/users').json()]

    r = client.post('/api/auth/login', headers=NO_AUTH, json={'email': email, 'password': 'a-long-password'})
    token = {'Authorization': f"Bearer {r.json()['access_token']}"}
    assert [o['id'] for o in client.get('/api/orders', headers=token).json()['orders']] == ['ORD-1003']

    assert client.patch(f'/api/admin/users/{email}', json={'active': False}).json()['active'] is False
    assert client.get('/api/orders', headers=token).status_code == 401


def test_admin_cannot_lock_themselves_out(client):
    assert client.patch('/api/admin/users/admin@example.com', json={'active': False}).status_code == 400
    assert client.patch('/api/admin/users/admin@example.com', json={'role': 'customer'}).status_code == 400
