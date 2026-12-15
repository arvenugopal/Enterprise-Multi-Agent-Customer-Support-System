"""Copying the audit log to write-once storage (needs PostgreSQL)."""
import hashlib
import json

import boto3
import pytest
from botocore.stub import ANY, Stubber

from app import audit, audit_export
from app.db import connect


@pytest.fixture
def ready(client):
    audit_export.init()
    audit.record('test.export', 'ok', 'pytest', detail={'n': 1})


def read_manifests(root):
    return [json.loads(p.read_text()) for p in sorted(root.rglob('*.manifest.json'))]


def test_export_copies_every_entry_once(ready, tmp_path):
    writer = audit_export.LocalDirWriter(tmp_path)
    first = audit_export.export_all(writer, batch_size=200)
    assert first and sum(m['entries'] for m in first) == audit.verify()['checked']
    # Batches link up: each starts where the previous one ended.
    for before, after in zip(first, first[1:], strict=False):
        assert after['first_prev_hash'] == before['head_hash'] and after['seq_from'] > before['seq_to']
    assert first[-1]['head_hash'] == audit.verify()['head']

    assert audit_export.export_all(writer) == []  # nothing new
    audit.record('test.export', 'ok', 'pytest', detail={'n': 2})
    second = audit_export.export_all(writer)
    assert len(second) == 1 and second[0]['entries'] == 1
    assert second[0]['first_prev_hash'] == first[-1]['head_hash']


def test_exported_file_matches_its_manifest(ready, tmp_path):
    writer = audit_export.LocalDirWriter(tmp_path)
    audit_export.export_all(writer)
    for m in read_manifests(tmp_path):
        body = (tmp_path / m['object_key']).read_bytes()
        assert hashlib.sha256(body).hexdigest() == m['sha256']
        lines = [json.loads(x) for x in body.decode().splitlines()]
        assert len(lines) == m['entries'] and lines[-1]['hash'] == m['head_hash']


def test_local_copies_are_never_overwritten(tmp_path):
    writer = audit_export.LocalDirWriter(tmp_path)
    writer.put('a.jsonl', b'one', 'text/plain')
    with pytest.raises(FileExistsError):
        writer.put('a.jsonl', b'two', 'text/plain')
    assert (tmp_path / 'a.jsonl').read_bytes() == b'one'


def test_broken_chain_is_not_exported(ready, tmp_path):
    writer = audit_export.LocalDirWriter(tmp_path)
    audit_export.export_all(writer)
    audit.record('test.export', 'ok', 'pytest', detail={'n': 3})
    with connect() as c:
        c.execute('ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_change')
        c.execute("UPDATE audit_log SET outcome='changed' WHERE seq=(SELECT max(seq) FROM audit_log)")
        with pytest.raises(audit_export.ChainBroken):
            audit_export.export_batch(writer, conn=c)
        c.rollback()  # leave the real log untouched
    assert len(read_manifests(tmp_path)) == len(list(tmp_path.rglob('*.jsonl')))


def test_s3_writer_sends_a_checksum_for_object_lock():
    client = boto3.client('s3', region_name='us-east-1', aws_access_key_id='x', aws_secret_access_key='x')
    with Stubber(client) as stub:
        stub.add_response('put_object', {}, {'Bucket': 'audit-bucket', 'Key': 'audit/2026/x.jsonl', 'Body': ANY,
                                             'ContentType': 'application/x-ndjson', 'ChecksumAlgorithm': 'SHA256'})
        audit_export.S3Writer('audit-bucket', 'audit/', client=client).put('2026/x.jsonl', b'{}\n', 'application/x-ndjson')
        stub.assert_no_pending_responses()


def test_command_needs_a_target(monkeypatch, capsys):
    monkeypatch.setattr(audit_export.settings, 'audit_export_bucket', '')
    monkeypatch.setattr(audit_export.settings, 'audit_export_dir', '')
    assert audit_export.main() == 2
    assert 'AUDIT_EXPORT_BUCKET' in capsys.readouterr().err


def test_command_exports_to_a_folder(ready, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(audit_export.settings, 'audit_export_bucket', '')
    monkeypatch.setattr(audit_export.settings, 'audit_export_dir', str(tmp_path))
    assert audit_export.main() == 0
    out = json.loads(capsys.readouterr().out)
    assert out['entries'] > 0 and out['head_hash'] == audit.verify()['head']


def test_command_sends_a_heartbeat_metric_when_it_succeeds(ready, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(audit_export.settings, 'audit_export_bucket', '')
    monkeypatch.setattr(audit_export.settings, 'audit_export_dir', str(tmp_path))
    monkeypatch.setattr(audit_export.telemetry.settings, 'metrics_emf', True)
    assert audit_export.main() == 0
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert any(x.get('AuditExportSucceeded') == 1 for x in lines)
