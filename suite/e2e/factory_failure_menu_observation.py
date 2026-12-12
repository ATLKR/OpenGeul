"""Independent blank-document menu observation after a failed engine gate.

This never repairs that gate or provides an acceptance receipt. The original
six-module entry point and its input, source, ownership and cleanup guards run
unchanged, with private empty fixture/output folders outside the Suite payload.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re


def argument_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('suite', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--architecture', choices=('arm64',), required=True)
    parser.add_argument('--runtime-format', choices=('source-built-zip',), required=True)
    parser.add_argument('--upstream-outcome', choices=('failure',), required=True)
    parser.add_argument('--run-id', type=int, required=True)
    parser.add_argument('--run-attempt', type=int, required=True)
    parser.add_argument('--source-commit', required=True)
    return parser


def run(args, *, menu_main=None):
    assert __debug__ and args.architecture == 'arm64'
    assert args.runtime_format == 'source-built-zip' and args.upstream_outcome == 'failure'
    assert type(args.run_id) is int and 0 < args.run_id < 2**63
    assert type(args.run_attempt) is int and 0 < args.run_attempt < 2**31
    assert type(args.source_commit) is str and re.fullmatch('[0-9a-f]{40}', args.source_commit)
    assert args.source_commit != '0' * 40
    for path in (args.suite, args.output):
        assert not str(path).startswith(('\\\\', '//'))
        for part in (path, *path.parents):
            assert not part.is_symlink() and not getattr(part, 'is_junction', lambda: False)()
    suite, output = args.suite.resolve(), args.output.resolve()
    assert suite.is_dir() and suite != output and suite not in output.parents
    assert output not in suite.parents
    output.mkdir(exist_ok=False)
    fixtures = output / 'empty-fixtures'
    fixtures.mkdir(exist_ok=False)
    record = dict(schemaVersion=1, diagnosticOnly=1, qualification=0,
        acceptanceEligible=0, authority=0, guiAcceptanceVerified=0,
        upstreamFailurePreserved=1, architectureCode=2, runId=args.run_id,
        runAttempt=args.run_attempt, sourceCommitWords=[int(args.source_commit[i:i+8], 16)
            for i in range(0, 40, 8)], callerContextOnly=1, executionCommitBound=0,
        entryPointIsDefault=int(menu_main is None), menuMainEntered=0,
        menuExitKnown=0, menuExitCode=0, exceptionCode=0)
    result = 1
    try:
        if menu_main is None:
            from native_menu_smoke import main as menu_main
        record['menuMainEntered'] = 1
        result = menu_main(['--suite', str(suite), '--fixtures', str(fixtures),
            '--output', str(output / 'native-menu'), '--source-qualified-menu', 'arm64'])
        assert type(result) is int and 0 <= result <= 255
        record.update(menuExitKnown=1, menuExitCode=result)
    except Exception as error:
        record['exceptionCode'] = 1 if isinstance(error, AssertionError) else 2 if isinstance(error, OSError) else 3
        result = 1
    finally:
        raw = (json.dumps(record, separators=(',', ':'), allow_nan=False) + '\n').encode('ascii')
        assert len(raw) <= 4096
        with (output / 'observation.numeric.json').open('xb') as stream:
            stream.write(raw)
    return result


def main(argv=None):
    return run(argument_parser().parse_args(argv))


if __name__ == '__main__':
    raise SystemExit(main())
