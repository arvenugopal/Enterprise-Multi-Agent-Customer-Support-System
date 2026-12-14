"""Run the answer-quality eval set in local mode and require every case to pass."""
from evals.run_evals import load_cases, run_case, summarize, _policy_ids


def test_eval_set_passes_in_local_mode(client, reviewer):
    titles = _policy_ids()
    results = [run_case(client, case, titles, reviewer) for case in load_cases()]
    failed = {r['id']: [k for k, ok in r['checks'].items() if not ok] for r in results if not r['passed']}
    assert not failed, failed
    summary = summarize(results)
    assert summary['metrics']['routing']['rate'] == 1.0
    assert summary['metrics']['retrieval_hit@1']['rate'] == 1.0
