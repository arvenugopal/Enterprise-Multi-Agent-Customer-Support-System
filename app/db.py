"""PostgreSQL is the transactional source of truth; seed data is idempotent."""
import json, uuid
from pathlib import Path
import psycopg
from psycopg.rows import dict_row
from app.config import settings


DATA=Path(__file__).resolve().parents[1]/'data'


def connect():
    if not settings.database_url: raise RuntimeError('DATABASE_URL is required')
    return psycopg.connect(settings.database_url,row_factory=dict_row)


def init():
    with connect() as c:
        c.execute('CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY,customer TEXT,status TEXT,amount NUMERIC(12,2),delivered BOOLEAN DEFAULT FALSE,refunded BOOLEAN DEFAULT FALSE)')
        c.execute('CREATE TABLE IF NOT EXISTS events(id UUID PRIMARY KEY,thread_id TEXT,kind TEXT,detail JSONB,created_at TIMESTAMPTZ DEFAULT now())')
        c.execute('CREATE TABLE IF NOT EXISTS messages(id UUID PRIMARY KEY,thread_id TEXT,role TEXT,content TEXT,created_at TIMESTAMPTZ DEFAULT now())')
        c.execute('CREATE TABLE IF NOT EXISTS refund_requests(id UUID PRIMARY KEY,thread_id TEXT NOT NULL,order_id TEXT NOT NULL,decision TEXT NOT NULL,amount NUMERIC(12,2) NOT NULL,created_at TIMESTAMPTZ DEFAULT now(),decided_at TIMESTAMPTZ)')
        c.execute('CREATE TABLE IF NOT EXISTS memory_facts(thread_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, updated_at TIMESTAMPTZ DEFAULT now(), PRIMARY KEY(thread_id,key))')
        c.execute('CREATE TABLE IF NOT EXISTS knowledge_documents(id TEXT PRIMARY KEY,title TEXT,body TEXT,created_at TIMESTAMPTZ DEFAULT now())')
        c.execute("CREATE TABLE IF NOT EXISTS users(email TEXT PRIMARY KEY,password_hash TEXT NOT NULL,role TEXT NOT NULL CHECK (role IN ('customer','reviewer','admin')),customer TEXT,active BOOLEAN NOT NULL DEFAULT TRUE,created_at TIMESTAMPTZ DEFAULT now())")
        c.execute('CREATE TABLE IF NOT EXISTS threads(thread_id TEXT PRIMARY KEY,owner_email TEXT NOT NULL REFERENCES users(email),created_at TIMESTAMPTZ DEFAULT now())')
        c.execute('ALTER TABLE refund_requests ADD COLUMN IF NOT EXISTS decided_by TEXT')
        c.execute('ALTER TABLE refund_requests ADD COLUMN IF NOT EXISTS decision_reason TEXT')
        c.execute('ALTER TABLE refund_requests ADD COLUMN IF NOT EXISTS approvals_needed INT NOT NULL DEFAULT 1')
        # One row per person who approved a request. Large refunds need two different people.
        c.execute('CREATE TABLE IF NOT EXISTS refund_approvals(request_id UUID NOT NULL REFERENCES refund_requests(id) ON DELETE CASCADE,'
                  'approver TEXT NOT NULL,reason TEXT NOT NULL,approved_at TIMESTAMPTZ DEFAULT now(),PRIMARY KEY(request_id,approver))')
        for o in json.loads((DATA/'orders.json').read_text()):
            c.execute('INSERT INTO orders(id,customer,status,amount,delivered,refunded) VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT (id) DO NOTHING',(o['id'],o['customer'],o['status'],o['amount'],o['delivered'],o['refunded']))
        for d in json.loads((DATA/'policies.json').read_text()):
            c.execute('INSERT INTO knowledge_documents(id,title,body) VALUES(%s,%s,%s) ON CONFLICT (id) DO NOTHING',(d['id'],d['title'],d['text']))


def event(thread,kind,detail):
    with connect() as c:c.execute('INSERT INTO events(id,thread_id,kind,detail) VALUES(%s,%s,%s,%s::jsonb)',(uuid.uuid4(),thread,kind,json.dumps(detail,default=str)))


def message(thread,role,content):
    with connect() as c:c.execute('INSERT INTO messages(id,thread_id,role,content) VALUES(%s,%s,%s,%s)',(uuid.uuid4(),thread,role,content))


def history(thread,limit=12):
    with connect() as c:return list(reversed(c.execute('SELECT role,content FROM messages WHERE thread_id=%s ORDER BY created_at DESC,id DESC LIMIT %s',(thread,limit)).fetchall()))


def policies():
    with connect() as c:return c.execute('SELECT id,title,body FROM knowledge_documents ORDER BY id').fetchall()


def get_order(order_id):
    with connect() as c:
        row=c.execute('SELECT * FROM orders WHERE id=%s',(order_id,)).fetchone()
        if row:row['amount']=float(row['amount'])
        return row

    
def refund(order_id):
    with connect() as c:return bool(c.execute("UPDATE orders SET refunded=TRUE,status='Refund approved' WHERE id=%s AND refunded=FALSE RETURNING id",(order_id,)).fetchone())



def save_fact(thread_id, key, value):
    with connect() as c:
        c.execute('INSERT INTO memory_facts(thread_id,key,value) VALUES(%s,%s,%s) ON CONFLICT(thread_id,key) DO UPDATE SET value=EXCLUDED.value,updated_at=now()', (thread_id,key,value))


def facts(thread_id):
    with connect() as c:
        return {r['key']: r['value'] for r in c.execute('SELECT key,value FROM memory_facts WHERE thread_id=%s',(thread_id,)).fetchall()}


def record_refund_request(thread_id, order_id, amount, approvals_needed=1):
    with connect() as c:
        existing=c.execute("SELECT id FROM refund_requests WHERE thread_id=%s AND order_id=%s AND decision='pending'",(thread_id,order_id)).fetchone()
        if existing: return str(existing['id'])
        rid=uuid.uuid4()
        c.execute('INSERT INTO refund_requests(id,thread_id,order_id,decision,amount,approvals_needed) VALUES(%s,%s,%s,%s,%s,%s)',
                  (rid,thread_id,order_id,'pending',amount,approvals_needed))
        return str(rid)


def get_refund_request(request_id):
    with connect() as c:
        row=c.execute('SELECT * FROM refund_requests WHERE id=%s',(request_id,)).fetchone()
    return row


def refund_approvers(request_id):
    with connect() as c:
        return [r['approver'] for r in c.execute('SELECT approver FROM refund_approvals WHERE request_id=%s ORDER BY approved_at',(request_id,)).fetchall()]


def add_refund_approval(request_id, approver, reason, role=None):
    """Record one person's approval of a pending request. Returns the approvers so far,
    or None when this person had already approved it."""
    from app import audit
    with connect() as c:
        req=c.execute('SELECT * FROM refund_requests WHERE id=%s FOR UPDATE',(request_id,)).fetchone()
        if not req or req['decision']!='pending': raise ValueError('No pending refund request')
        added=c.execute('INSERT INTO refund_approvals(request_id,approver,reason) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING RETURNING approver',
                        (request_id,approver,reason)).fetchone()
        approvers=[r['approver'] for r in c.execute('SELECT approver FROM refund_approvals WHERE request_id=%s ORDER BY approved_at',(request_id,)).fetchall()]
        if added:
            audit.record('refund.approval_recorded','ok',approver,role,str(request_id),
                         {'order_id':req['order_id'],'amount':float(req['amount']),'reason':reason,
                          'approvals':len(approvers),'approvals_needed':req['approvals_needed']},conn=c)
    return approvers if added else None


def decide_refund_request(request_id, approved, decided_by=None, reason=None, role=None):
    # Lock the request row and order row in one transaction. No duplicate approval.
    # The audit entry is written in the same transaction: the decision and its record stand or fall together.
    from app import audit
    with connect() as c:
        req=c.execute('SELECT * FROM refund_requests WHERE id=%s FOR UPDATE',(request_id,)).fetchone()
        if not req: raise ValueError('Unknown refund request')
        if req['decision']!='pending': return req['decision']
        order=c.execute('SELECT * FROM orders WHERE id=%s FOR UPDATE',(req['order_id'],)).fetchone()
        if not order: raise ValueError('Order not found')
        approvers=[r['approver'] for r in c.execute('SELECT approver FROM refund_approvals WHERE request_id=%s',(request_id,)).fetchall()]
        if approved and len(set(approvers))<req['approvals_needed']:
            # Defence in depth: the API checks this too, but the money moves only here.
            raise PermissionError('This refund needs more approvals')
        if approved and order['refunded']: outcome='already_refunded'
        elif approved and order['delivered']: outcome='needs_return_review'
        elif approved:
            c.execute("UPDATE orders SET refunded=TRUE,status='Refund approved' WHERE id=%s",(req['order_id'],))
            outcome='approved'
        else: outcome='rejected'
        c.execute('UPDATE refund_requests SET decision=%s,decided_at=now(),decided_by=%s,decision_reason=%s WHERE id=%s',
                  (outcome,decided_by,reason,request_id))
        audit.record('refund.decided',outcome,decided_by or 'system',role,str(request_id),
                     {'order_id':req['order_id'],'amount':float(req['amount']),'reason':reason,
                      'approvers':approvers if approved else [],'thread_id':req['thread_id']},conn=c)
        return outcome


class Busy(Exception):
    pass


class decision_lock:
    """Hold a lock on one case while a reviewer decides it, so two people pressing
    Approve at the same moment cannot both resume the same request."""
    def __init__(self, thread_id):
        self.thread_id=thread_id
        self.conn=None

    def __enter__(self):
        self.conn=connect()
        self.conn.autocommit=True
        got=self.conn.execute("SELECT pg_try_advisory_lock(hashtext('refund-decision:'||%s)) AS ok",(self.thread_id,)).fetchone()['ok']
        if not got:
            self.conn.close()
            raise Busy(self.thread_id)
        return self

    def __exit__(self,*exc):
        try:
            self.conn.execute("SELECT pg_advisory_unlock(hashtext('refund-decision:'||%s))",(self.thread_id,))
        finally:
            self.conn.close()



def get_user(email):
    with connect() as c:
        return c.execute('SELECT * FROM users WHERE email=%s',(email,)).fetchone()


def create_user(email, password_hash, role, customer=None, exist_ok=False):
    with connect() as c:
        row=c.execute('INSERT INTO users(email,password_hash,role,customer) VALUES(%s,%s,%s,%s) ON CONFLICT (email) DO NOTHING RETURNING email',
                      (email,password_hash,role,customer)).fetchone()
    if not row and not exist_ok: raise ValueError('User already exists')
    return bool(row)


def update_user(email, role=None, active=None):
    with connect() as c:
        row=c.execute('UPDATE users SET role=COALESCE(%s,role),active=COALESCE(%s,active) WHERE email=%s RETURNING email,role,customer,active',
                      (role,active,email)).fetchone()
    return row


def list_users():
    with connect() as c:
        return c.execute('SELECT email,role,customer,active,created_at FROM users ORDER BY role,email').fetchall()


def thread_owner(thread_id):
    with connect() as c:
        row=c.execute('SELECT owner_email FROM threads WHERE thread_id=%s',(thread_id,)).fetchone()
    return row['owner_email'] if row else None


def claim_thread(thread_id, email):
    """Record the owner of a new thread. Returns the owner (existing or new)."""
    with connect() as c:
        c.execute('INSERT INTO threads(thread_id,owner_email) VALUES(%s,%s) ON CONFLICT (thread_id) DO NOTHING',(thread_id,email))
        return c.execute('SELECT owner_email FROM threads WHERE thread_id=%s',(thread_id,)).fetchone()['owner_email']


def pending_refund_requests():
    with connect() as c:
        rows=c.execute("""SELECT r.id,r.thread_id,r.order_id,r.amount,r.created_at,r.approvals_needed,t.owner_email,o.customer,o.status,
                                 COALESCE(ARRAY(SELECT a.approver FROM refund_approvals a WHERE a.request_id=r.id ORDER BY a.approved_at),'{}') AS approvers
                          FROM refund_requests r LEFT JOIN threads t ON t.thread_id=r.thread_id
                          LEFT JOIN orders o ON o.id=r.order_id
                          WHERE r.decision='pending' ORDER BY r.created_at""").fetchall()
    return [dict(r,id=str(r['id']),amount=float(r['amount']),created_at=r['created_at'].isoformat()) for r in rows]
