"""Test setup: run the real app in LOCAL_MODE against the docker-compose PostgreSQL."""
import os

os.environ.setdefault('DATABASE_URL', 'postgresql://support:support@localhost:5432/support')
os.environ['LOCAL_MODE'] = 'true'
os.environ['ENABLE_NEMO'] = 'false'
os.environ['RIUS_API_KEY'] = ''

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
        pytest.skip(f'PostgreSQL not reachable at {url}; run `docker compose up -d db`')
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        yield c


@pytest.fixture
def reset_order():
    """Put a sample order back to its seeded state so refund tests can be re-run."""
    from app.db import connect

    def _reset(order_id, status):
        with connect() as c:
            c.execute('UPDATE orders SET refunded=FALSE, status=%s WHERE id=%s', (status, order_id))
            c.execute("DELETE FROM refund_requests WHERE order_id=%s", (order_id,))
    return _reset
