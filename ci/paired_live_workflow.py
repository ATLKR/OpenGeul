"""Exact inverse of two diagnostic-only live-prefix steps; original hashes stay."""
from copy import deepcopy
import hashlib
import json

_FAILURE = ("always() && !cancelled() && github.repository == 'ATLKR/OpenGeul'"
    " && github.event.repository.private == false && github.event_name == 'pull_request'"
    " && github.event.pull_request.draft == true"
    " && github.event.pull_request.head.repo.full_name == 'ATLKR/OpenGeul'"
    " && github.event.pull_request.head.ref == 'work/opengeul-office-arm64'"
    " && matrix.os == 'windows-2025' && steps.paired-print.outcome == 'failure'")
_ADMIT = _FAILURE + " && steps.paired-failure-admit.outcome == 'success'"
_TAIL = [
    {'name': '실패한 비교의 제한된 실시간 숫자 prefix만 독립 재검증',
     'id': 'paired-live-admit', 'if': _ADMIT, 'shell': 'pwsh',
     'run': 'python e2e/paired_print_live_prefix.py --expected-source $env:GITHUB_SHA --expected-run $env:GITHUB_RUN_ID --expected-attempt $env:GITHUB_RUN_ATTEMPT'},
    {'name': '검증된 비수용 실시간 숫자 prefix 한 파일만 전송',
     'id': 'paired-live-evidence', 'if': _ADMIT + " && steps.paired-live-admit.outcome == 'success'",
     'uses': 'actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02',
     'with': {'name': 'opengeul-paired-print-live-prefix-windows-2025-${{ github.run_id }}-${{ github.run_attempt }}',
              'path': 'paired-print-live-prefix.numeric.json', 'retention-days': '1',
              'if-no-files-found': 'error', 'compression-level': '9'}},
]
_PREIMAGE = '07cae4466618ff4e7d4afc0e1d2b818c28e14e2f038cf7f94c4f4d7844c5d80e'


def _strings(value):
    """Match BaseLoader scalar types for both existing workflow readers."""
    if type(value) is dict:
        return {key: _strings(item) for key, item in value.items()}
    if type(value) is list:
        return [_strings(item) for item in value]
    if type(value) is bool:
        return 'true' if value else 'false'
    if type(value) is int:
        return str(value)
    return '' if value is None else value


def without_live_prefix_addendum(workflow):
    """Remove only the exact two-step tail and require the entire old workflow."""
    result = deepcopy(workflow)
    steps = result['jobs']['virtual-print']['steps']
    assert len(steps) >= 4
    assert [step.get('id') for step in steps[-4:-2]] == ['paired-failure-admit', 'paired-failure-evidence']
    assert _strings(steps[-2:]) == _TAIL
    del steps[-2:]
    encoded = json.dumps(_strings(result), sort_keys=True, separators=(',', ':')).encode()
    assert hashlib.sha256(encoded).hexdigest() == _PREIMAGE
    return result
