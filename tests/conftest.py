"""Test setup: run the real app in LOCAL_MODE against the docker-compose PostgreSQL."""
import os

os.environ.setdefault('DATABASE_URL', 'postgresql://support:support@localhost:5432/support')
os.environ['LOCAL_MODE'] = 'true'
os.environ['ENABLE_NEMO'] = 'false'
os.environ['RIUS_API_KEY'] = ''
os.environ['SEED_DEMO_USERS'] = 'true'
os.environ.setdefault('DEMO_PASSWORD', 'demo-pass-123')

import psycopg  # noqa: E402
import pytest  # noqa: E402


def _db_reachable(url):
    try:
        with psycopg.connect(url, connect_timeout=3):
            return True
    except Exception:
        return False


@pytest.fixture(scope='session')
def client():
    url = os.environ['DATABASE_URL']
    if not _db_reachable(url):
        # In CI a missing database is a failure, not a reason to skip half the suite.
        if os.environ.get('REQUIRE_DB') == '1':
            pytest.fail(f'PostgreSQL not reachable at {url}')
        pytest.skip(f'PostgreSQL not reachable at {url}; run `docker compose up -d db`')
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        # Requests are made as the demo admin unless a test passes other headers.
        c.headers.update(login_headers(c, 'admin@example.com'))
        yield c


def login_headers(client, email, password=None):
    r = client.post('/api/auth/login', json={'email': email, 'password': password or os.environ['DEMO_PASSWORD']},
                    headers={'Authorization': ''})
    assert r.status_code == 200, r.text
    return {'Authorization': f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope='session')
def reviewer(client):
    return login_headers(client, 'reviewer@example.com')


@pytest.fixture(scope='session')
def customer2(client):
    """Owner of ORD-1002 in the sample data."""
    return login_headers(client, 'customer2@example.com')


@pytest.fixture(scope='session')
def customer6(client):
    """Owner of ORD-1006 in the sample data."""
    return login_headers(client, 'customer6@example.com')


@pytest.fixture
def reset_order():
    """Put a sample order back to its seeded state so refund tests can be re-run."""
    from app.db import connect

    def _reset(order_id, status):
        with connect() as c:
            c.execute('UPDATE orders SET refunded=FALSE, status=%s WHERE id=%s', (status, order_id))
            c.execute("DELETE FROM refund_requests WHERE order_id=%s", (order_id,))
    return _reset
