"""Tamper-evident audit log: who did what, to which record, and what came of it.

Every entry is chained to the one before it with SHA-256, so editing or deleting an
old entry breaks the chain and `verify()` reports where. The table also refuses
UPDATE, DELETE and TRUNCATE through a trigger, so the application cannot rewrite history.

The case event trail (`events` table) explains how the agents handled a conversation.
This log is the security record: sign-ins, access refusals, refund requests and
decisions, and changes to user accounts.
"""
import hashlib
import json
from datetime import datetime, timezone

from app.db import connect

GENESIS = '0' * 64
# Any fixed number works; it only has to be the same for every writer.
_CHAIN_LOCK = 7_402_119


SCHEMA = [
    """CREATE TABLE IF NOT EXISTS audit_log(
        seq BIGSERIAL PRIMARY KEY,
        at TIMESTAMPTZ NOT NULL,
        actor TEXT NOT NULL,
        actor_role TEXT,
        action TEXT NOT NULL,
        target TEXT,
        outcome TEXT NOT NULL,
        detail JSONB NOT NULL DEFAULT '{}'::jsonb,
        prev_hash TEXT NOT NULL,
        hash TEXT NOT NULL UNIQUE)""",
    'CREATE INDEX IF NOT EXISTS audit_log_action_idx ON audit_log(action)',
    'CREATE INDEX IF NOT EXISTS audit_log_actor_idx ON audit_log(actor)',
    'CREATE INDEX IF NOT EXISTS audit_log_target_idx ON audit_log(target)',
    """CREATE OR REPLACE FUNCTION audit_log_is_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
       BEGIN RAISE EXCEPTION 'audit_log is append-only'; END $$""",
    """DO $$ BEGIN
         IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname='audit_log_no_change') THEN
           CREATE TRIGGER audit_log_no_change BEFORE UPDATE OR DELETE ON audit_log
             FOR EACH ROW EXECUTE FUNCTION audit_log_is_append_only();
         END IF;
         IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname='audit_log_no_truncate') THEN
           CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log
             FOR EACH STATEMENT EXECUTE FUNCTION audit_log_is_append_only();
         END IF;
       END $$""",
]


def init():
    with connect() as c:
        for statement in SCHEMA:
            c.execute(statement)


def _utc(ts):
    return ts.astimezone(timezone.utc).isoformat()


def _hash(prev_hash, at, actor, actor_role, action, target, outcome, detail):
    payload = json.dumps({'prev': prev_hash, 'at': at, 'actor': actor, 'actor_role': actor_role, 'action': action,
                          'target': target, 'outcome': outcome, 'detail': detail},
                         sort_keys=True, separators=(',', ':'), default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


def record(action, outcome, actor, actor_role=None, target=None, detail=None, conn=None):
    """Append one entry. Pass `conn` to write inside the caller's transaction, so the
    entry is saved if and only if the change it describes is saved."""
    if conn is None:
        with connect() as c:
            return record(action, outcome, actor, actor_role, target, detail, conn=c)
    # Round-trip through JSON so the stored detail hashes the same way when it is read back.
    detail = json.loads(json.dumps(detail or {}, default=str))
    actor = (actor or 'anonymous')[:254]
    target = None if target is None else str(target)[:254]
    # One writer at a time, so every entry links to the entry written just before it.
    conn.execute('SELECT pg_advisory_xact_lock(%s)', (_CHAIN_LOCK,))
    last = conn.execute('SELECT hash FROM audit_log ORDER BY seq DESC LIMIT 1').fetchone()
    prev_hash = last['hash'] if last else GENESIS
    at = datetime.now(timezone.utc)
    digest = _hash(prev_hash, _utc(at), actor, actor_role, action, target, outcome, detail)
    row = conn.execute('INSERT INTO audit_log(at,actor,actor_role,action,target,outcome,detail,prev_hash,hash) '
                       'VALUES(%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s) RETURNING seq',
                       (at, actor, actor_role, action, target, outcome, json.dumps(detail), prev_hash, digest)).fetchone()
    return row['seq']


def entries(action=None, actor=None, target=None, limit=100, before=None):
    """Newest first, with optional exact-match filters."""
    where, args = [], []
    for column, value in (('action', action), ('actor', actor), ('target', target)):
        if value:
            where.append(f'{column}=%s')
            args.append(value)
    if before:
        where.append('seq<%s')
        args.append(before)
    sql = 'SELECT seq,at,actor,actor_role,action,target,outcome,detail,hash FROM audit_log'
    if where:
        sql += ' WHERE ' + ' AND '.join(where)
    sql += ' ORDER BY seq DESC LIMIT %s'
    with connect() as c:
        rows = c.execute(sql, (*args, limit)).fetchall()
    return [dict(r, at=_utc(r['at'])) for r in rows]


def verify(conn=None):
    """Recompute the whole chain. Returns ok, how many entries were checked and,
    when the chain is broken, the first entry that no longer matches."""
    if conn is None:
        with connect() as c:
            return verify(conn=c)
    prev_hash, checked = GENESIS, 0
    with conn.cursor(name='audit_verify') as cur:
        cur.execute('SELECT seq,at,actor,actor_role,action,target,outcome,detail,prev_hash,hash FROM audit_log ORDER BY seq')
        for r in cur:
            expected = _hash(prev_hash, _utc(r['at']), r['actor'], r['actor_role'], r['action'], r['target'],
                             r['outcome'], r['detail'])
            if r['prev_hash'] != prev_hash or r['hash'] != expected:
                return {'ok': False, 'checked': checked, 'first_bad_seq': r['seq']}
            prev_hash, checked = r['hash'], checked + 1
    return {'ok': True, 'checked': checked, 'first_bad_seq': None, 'head': prev_hash}
