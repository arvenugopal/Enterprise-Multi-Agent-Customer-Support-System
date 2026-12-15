"""Copy new audit entries to storage that cannot be changed.

Run it on a schedule (the Terraform in infra/terraform runs it hourly as an ECS task):

    python -m app.audit_export

Each run takes the entries written since the last export to the same target, checks
that they still chain onto the last exported entry, and writes them as one JSON Lines
file plus a small manifest holding the batch's last hash. On AWS the target is an S3
bucket with Object Lock, so a copy cannot be overwritten or deleted until its retention
date, even by an administrator when the lock is in compliance mode. If the chain is
broken, nothing is exported and the command exits with status 1 so the scheduler
can alert.

Exit status: 0 exported or nothing new, 1 chain broken, 2 no target configured,
3 another export to the same target is running.
"""
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from app import audit, telemetry
from app.config import settings
from app.db import connect

SCHEMA = """CREATE TABLE IF NOT EXISTS audit_exports(
    id BIGSERIAL PRIMARY KEY,
    target TEXT NOT NULL,
    seq_from BIGINT NOT NULL,
    seq_to BIGINT NOT NULL,
    entries INT NOT NULL,
    head_hash TEXT NOT NULL,
    object_key TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    exported_at TIMESTAMPTZ NOT NULL DEFAULT now())"""


class ChainBroken(Exception):
    pass


class Busy(Exception):
    pass


class LocalDirWriter:
    """Writes to a folder. For local runs and tests; never overwrites a file."""

    def __init__(self, path):
        self.root = Path(path)
        self.target = f'dir:{self.root.resolve()}'

    def put(self, key, body, content_type):
        path = self.root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'xb') as f:  # 'x' refuses to replace an existing copy
            f.write(body)


class S3Writer:
    """Writes to an S3 bucket. The bucket's Object Lock default retention protects each object."""

    def __init__(self, bucket, prefix='', client=None):
        if client is None:
            import boto3
            client = boto3.client('s3', region_name=settings.aws_region)
        self.client, self.bucket, self.prefix = client, bucket, prefix
        self.target = f's3://{bucket}/{prefix}'

    def put(self, key, body, content_type):
        # Object Lock buckets require an integrity checksum on every write.
        self.client.put_object(Bucket=self.bucket, Key=self.prefix + key, Body=body,
                               ContentType=content_type, ChecksumAlgorithm='SHA256')


def init():
    with connect() as c:
        c.execute(SCHEMA)


def _rows_after(conn, seq, limit):
    rows = conn.execute('SELECT seq,at,actor,actor_role,action,target,outcome,detail,prev_hash,hash '
                        'FROM audit_log WHERE seq>%s ORDER BY seq LIMIT %s', (seq, limit)).fetchall()
    return [dict(r, at=audit._utc(r['at'])) for r in rows]


def _check_chain(rows, expected_prev):
    prev = expected_prev
    for r in rows:
        recomputed = audit._hash(r['prev_hash'], r['at'], r['actor'], r['actor_role'], r['action'],
                                 r['target'], r['outcome'], r['detail'])
        if (prev is not None and r['prev_hash'] != prev) or r['hash'] != recomputed:
            raise ChainBroken(f"audit entry {r['seq']} does not match the chain")
        prev = r['hash']


def export_batch(writer, batch_size=5000, conn=None):
    """Export one batch. Returns its manifest, or None when there is nothing new."""
    if conn is None:
        with connect() as c:
            return export_batch(writer, batch_size, conn=c)
    lock = int.from_bytes(hashlib.sha256(writer.target.encode()).digest()[:4], 'big')
    if not conn.execute('SELECT pg_try_advisory_xact_lock(%s) AS ok', (lock,)).fetchone()['ok']:
        raise Busy(writer.target)
    last = conn.execute('SELECT seq_to, head_hash FROM audit_exports WHERE target=%s ORDER BY seq_to DESC LIMIT 1',
                        (writer.target,)).fetchone()
    rows = _rows_after(conn, last['seq_to'] if last else 0, batch_size)
    if not rows:
        return None
    # The first new entry must link to the last one exported; the first export starts at the chain's beginning.
    _check_chain(rows, last['head_hash'] if last else audit.GENESIS)
    body = ''.join(json.dumps(r, sort_keys=True, separators=(',', ':'), default=str) + '\n' for r in rows).encode()
    now = datetime.now(timezone.utc)
    name = f"{now:%Y/%m/%d}/audit-{rows[0]['seq']:012d}-{rows[-1]['seq']:012d}"
    manifest = {'seq_from': rows[0]['seq'], 'seq_to': rows[-1]['seq'], 'entries': len(rows),
                'first_prev_hash': rows[0]['prev_hash'], 'head_hash': rows[-1]['hash'],
                'sha256': hashlib.sha256(body).hexdigest(), 'object_key': name + '.jsonl',
                'exported_at': now.isoformat()}
    writer.put(name + '.jsonl', body, 'application/x-ndjson')
    writer.put(name + '.manifest.json', json.dumps(manifest, indent=2).encode(), 'application/json')
    conn.execute('INSERT INTO audit_exports(target,seq_from,seq_to,entries,head_hash,object_key,sha256) '
                 'VALUES(%s,%s,%s,%s,%s,%s,%s)',
                 (writer.target, manifest['seq_from'], manifest['seq_to'], len(rows), manifest['head_hash'],
                  manifest['object_key'], manifest['sha256']))
    return manifest


def export_all(writer, batch_size=5000):
    manifests = []
    while (m := export_batch(writer, batch_size)) is not None:
        manifests.append(m)
    return manifests


def default_writer():
    if settings.audit_export_bucket:
        return S3Writer(settings.audit_export_bucket, settings.audit_export_prefix)
    if settings.audit_export_dir:
        return LocalDirWriter(settings.audit_export_dir)
    return None


def main():
    writer = default_writer()
    if writer is None:
        print('Set AUDIT_EXPORT_BUCKET (or AUDIT_EXPORT_DIR for a local copy).', file=sys.stderr)
        return 2
    audit.init()
    init()
    try:
        manifests = export_all(writer)
    except ChainBroken as e:
        print(f'Audit chain broken, nothing exported: {e}', file=sys.stderr)
        telemetry.count('AuditExportFailed')
        return 1
    except Busy:
        print('Another export to this target is running.', file=sys.stderr)
        return 3
    total = sum(m['entries'] for m in manifests)
    head = manifests[-1]['head_hash'] if manifests else 'unchanged'
    print(json.dumps({'target': writer.target, 'files': len(manifests), 'entries': total, 'head_hash': head}))
    # The scheduled job's heartbeat: CloudWatch alarms when this stops arriving.
    telemetry.count('AuditExportSucceeded')
    return 0


if __name__ == '__main__':
    sys.exit(main())
