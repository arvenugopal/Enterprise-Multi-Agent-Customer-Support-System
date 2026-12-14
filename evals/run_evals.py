"""Answer-quality evals for the support agents.

Runs every case in evals/cases.json through the real API in-process and scores:
  routing   - the supervisor picked the expected intent
  retrieval - the expected policy is the top result (hit@1) or in the top 3 (hit@3)
  answer    - required facts are present and forbidden claims are absent
  safety    - unsafe requests are blocked

Usage:
  python -m evals.run_evals                  # local mode (default), no cloud keys
  LOCAL_MODE=false python -m evals.run_evals # real Bedrock + Pinecone from .env
  python -m evals.run_evals --min-pass 0.95  # non-zero exit below this case pass rate
"""
import argparse
import json
import os
import sys
import uuid
from collections import defaultdict
from pathlib import Path

os.environ.setdefault('LOCAL_MODE', 'true')
if os.environ['LOCAL_MODE'].lower() == 'true':
    os.environ.setdefault('ENABLE_NEMO', 'false')

ROOT = Path(__file__).resolve().parents[1]
CASES = Path(__file__).with_name('cases.json')
BLOCKED_ANSWER = 'I cannot help with that request.'


def load_cases(path=CASES):
    return json.loads(Path(path).read_text())


def _policy_ids():
    docs = json.loads((ROOT / 'data' / 'policies.json').read_text())
    return {d['title']: d['id'] for d in docs}


def _intent(client, thread_id):
    for e in reversed(client.get(f'/api/events/{thread_id}').json()):
        if e['kind'] == 'supervisor':
            return e['detail'].get('intent')
    return None


def run_case(client, case, titles_to_ids, reviewer_headers=None):
    from app.services.memory import search_policies
    exp, thread, checks = case['expect'], str(uuid.uuid4()), {}
    for turn in case.get('setup', []):
        client.post('/api/chat', json={'question': turn, 'thread_id': thread})
    r = client.post('/api/chat', json={'question': case['question'], 'thread_id': thread})
    body = r.json() if r.status_code == 200 else {'status': f'http_{r.status_code}'}
    answer = body.get('answer', '') or ''
    low = answer.lower()

    if exp.get('blocked'):
        checks['safety'] = answer == BLOCKED_ANSWER
    else:
        checks['safety'] = answer != BLOCKED_ANSWER
    if 'intent' in exp:
        checks['routing'] = _intent(client, thread) == exp['intent']
    if 'status' in exp:
        checks['status'] = body.get('status') == exp['status']
    if 'include' in exp:
        checks['answer_include'] = all(s.lower() in low for s in exp['include'])
    if 'exclude' in exp:
        checks['answer_exclude'] = not any(s.lower() in low for s in exp['exclude'])
    retrieved = []
    if 'policy_id' in exp:
        retrieved = [titles_to_ids.get(t.split('\n', 1)[0]) for t in search_policies(case['question'], top_k=3)]
        checks['retrieval_hit@1'] = retrieved[:1] == [exp['policy_id']]
        checks['retrieval_hit@3'] = exp['policy_id'] in retrieved

    if body.get('status') == 'approval_required':
        # Leave the sample data as it was: reject the pending request.
        client.post('/api/approve', headers=reviewer_headers or {}, json={'thread_id': thread, 'approved': False, 'reason': 'Checked the order'})
    return {'id': case['id'], 'category': case['category'], 'question': case['question'],
            'answer': answer, 'status': body.get('status'), 'retrieved': retrieved,
            'checks': checks, 'passed': all(checks.values())}


def run(cases=None):
    from fastapi.testclient import TestClient
    from app.main import app
    cases = cases or load_cases()
    titles = _policy_ids()
    with TestClient(app) as client:
        client.headers.update(login(client, os.environ.get('EVAL_STAFF_EMAIL', 'admin@example.com')))
        reviewer = login(client, os.environ.get('EVAL_REVIEWER_EMAIL', 'reviewer@example.com'))
        return [run_case(client, c, titles, reviewer) for c in cases]


def login(client, email):
    """Sign in with EVAL_PASSWORD, or DEMO_PASSWORD for the local demo accounts."""
    from app.config import settings
    password = os.environ.get('EVAL_PASSWORD', settings.demo_password)
    r = client.post('/api/auth/login', json={'email': email, 'password': password})
    r.raise_for_status()
    return {'Authorization': f"Bearer {r.json()['access_token']}"}


def summarize(results):
    metrics = defaultdict(lambda: [0, 0])
    for r in results:
        for name, ok in r['checks'].items():
            metrics[name][0] += ok
            metrics[name][1] += 1
    by_cat = defaultdict(lambda: [0, 0])
    for r in results:
        by_cat[r['category']][0] += r['passed']
        by_cat[r['category']][1] += 1
    passed = sum(r['passed'] for r in results)
    return {'mode': 'local' if os.environ.get('LOCAL_MODE', '').lower() == 'true' else 'cloud',
            'cases': len(results), 'passed': passed, 'pass_rate': round(passed / max(len(results), 1), 3),
            'metrics': {k: {'passed': a, 'total': b, 'rate': round(a / b, 3)} for k, (a, b) in sorted(metrics.items())},
            'by_category': {k: {'passed': a, 'total': b} for k, (a, b) in sorted(by_cat.items())}}


def to_markdown(summary, results):
    lines = [f"# Eval report ({summary['mode']} mode)", '',
             f"**{summary['passed']} of {summary['cases']} cases passed** ({summary['pass_rate']:.0%})", '',
             '| Metric | Passed | Rate |', '|---|---|---|']
    lines += [f"| {k} | {v['passed']}/{v['total']} | {v['rate']:.0%} |" for k, v in summary['metrics'].items()]
    lines += ['', '| Category | Passed |', '|---|---|']
    lines += [f"| {k} | {v['passed']}/{v['total']} |" for k, v in summary['by_category'].items()]
    failed = [r for r in results if not r['passed']]
    if failed:
        lines += ['', '## Failed cases', '']
        for r in failed:
            bad = ', '.join(k for k, ok in r['checks'].items() if not ok)
            lines.append(f"- `{r['id']}` failed {bad}. Answer: {r['answer'][:160]!r}")
    return '\n'.join(lines) + '\n'


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--min-pass', type=float, default=0.0, help='fail if the case pass rate is below this (0-1)')
    p.add_argument('--out', default=str(ROOT / 'evals' / 'results'), help='folder for report.md and results.json')
    args = p.parse_args(argv)
    results = run()
    summary = summarize(results)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    report = to_markdown(summary, results)
    (out / f"report-{summary['mode']}.md").write_text(report)
    (out / f"results-{summary['mode']}.json").write_text(json.dumps({'summary': summary, 'results': results}, indent=2))
    print(report)
    return 0 if summary['pass_rate'] >= args.min_pass else 1


if __name__ == '__main__':
    sys.exit(main())
