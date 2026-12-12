"""Optional ARM stock control; prepare/collect only, never launch or qualify Office.

After prepare, use S000's Office/program/python.exe with the unchanged
suite/e2e/engine_smoke.py --suite S000 --output evidence-S. Record only its normal
0/1 return through returned, then collect. No return marker means unknown cleanup.
The treatment includes stock Python/UNO; it cannot isolate a C++ change alone.
"""
import json
import shutil
from pathlib import Path

SOURCE_ROOT = Path(__file__).resolve().parents[2]
ROOT = SOURCE_ROOT

import importlib.util


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


control = load('stock_control_original_bu', SOURCE_ROOT / 'suite/scripts/engine-branding-control.py')
baseline = load('stock_control_official_baseline', SOURCE_ROOT / 'suite/scripts/arm64-native-probe.py')
need, read, read_json, write = control.need, control.read, control.read_json, control.write
canonical, digest, tree = control.canonical, control.digest, control.tree
words = control.publisher.words


def layout(run):
    prior = control.layout(run)
    own = ROOT / '.work/suite-engine-stock-control'
    target = prior['control'] / 'S000 휴대용 검증'
    need(all(len(str(target).encode('utf-16-le')) == len(str(control.adapter(prior, arm)).encode('utf-16-le'))
             for arm in ('B', 'U')))
    return dict(prior=prior, control=own,
        public=ROOT / '.work/suite-engine-stock-control-public/receipt.numeric.json',
        adapter=target, extraction=own / 'msi', normalized=own / 'msi-runtime',
        returned=own / 'returned-S.json', evidence=prior['control'] / 'evidence-S')


def base(source, run):
    return dict(schemaVersion=1, kindCode=32, sourceCommitWords=words(source), runId=run,
        runAttempt=1, architectureCode=2, diagnosticOnly=True, acceptanceEligible=False,
        fullEngineQualified=False, guiVerified=False, sourceAuthorityQualified=False,
        cppOnlyCausalityEstablished=False, buQuiescenceValidated=False, setupCompleted=False,
        controllerReturned=False, exitCode=None, summaryValidated=False, cleanupKnown=False,
        ownedQuiescenceVerified=False, diagnosticIncomplete=True, reasonCode=0, cases=[],
        baselineLockSha256Words=[], inputMsiSha256Words=[], normalizedTreeSha256Words=[],
        adapterTreeSha256Words=[], entrySha256Words=[], workerTreeSha256Words=[],
        productSha256Words=[], buReportSha256Words=[])


def validate_public(raw, source, run):
    need(type(raw) is bytes and 0 < len(raw) <= 32768)
    value = json.loads(raw, object_pairs_hook=control.publisher.pairs,
                       parse_constant=control.publisher.reject_constant)
    template = base(source, run); need(type(value) is dict and value.keys() == template.keys())
    dynamic = {'buQuiescenceValidated', 'setupCompleted', 'controllerReturned', 'summaryValidated',
               'cleanupKnown', 'ownedQuiescenceVerified', 'diagnosticIncomplete'}
    for key, expected in template.items():
        actual = value[key]
        if key in dynamic:
            need(type(actual) is bool)
        elif key.endswith('Sha256Words'):
            need(type(actual) is list and len(actual) in (0, 8)
                 and all(control.publisher.uint32(x) for x in actual))
        elif key == 'exitCode':
            need(actual is None or type(actual) is int and actual in (0, 1))
        elif key == 'reasonCode':
            need(type(actual) is int and actual in (0, 1))
        elif key == 'cases':
            need(type(actual) is list and len(actual) in (0, 6))
            for index, case in enumerate(actual):
                need(type(case) is dict and set(case) == {'moduleCode', 'statusCode', 'failureStageCode',
                    'categoryCode', 'gracefulCode', 'forcedCode', 'jobEmptyCode', 'factoryLoadFailure'})
                need(all(control.publisher.uint32(v) for k, v in case.items() if k != 'factoryLoadFailure')
                     and case['moduleCode'] == index + 1 and case['statusCode'] in (1, 2)
                     and case['failureStageCode'] <= len(control.STAGES)
                     and case['categoryCode'] <= len(control.CATEGORIES)
                     and all(case[k] in (0, 1, 2) for k in ('gracefulCode', 'forcedCode', 'jobEmptyCode')))
                control.require_factory_failure_numbers(case['factoryLoadFailure'])
        else:
            need(type(actual) is type(expected) and actual == expected)
    need(type(value['sourceCommitWords']) is list and len(value['sourceCommitWords']) == 5
         and all(control.publisher.uint32(x) for x in value['sourceCommitWords']))
    need(value['controllerReturned'] == (value['exitCode'] is not None)
         and value['summaryValidated'] == (len(value['cases']) == 6)
         and value['cleanupKnown'] == value['ownedQuiescenceVerified'])
    need(not value['setupCompleted'] or value['buQuiescenceValidated']
         and all(len(value[k]) == 8 for k in template if k.endswith('Sha256Words')))
    need(not value['controllerReturned'] or value['setupCompleted'])
    need(not value['summaryValidated'] or value['controllerReturned'])
    need(not value['ownedQuiescenceVerified'] or value['setupCompleted'] and value['summaryValidated'])
    need(value['diagnosticIncomplete'] == (not value['ownedQuiescenceVerified']))
    return value


def bu_completed(paths, source, run):
    """Recheck original results, return markers and every retained cohort."""
    prior = paths['prior']; state = control.state_for(prior, source, run)
    raw = read(prior['public'], 32768)
    report = control.validate_public(raw, source, run)
    need(control.prepare._source_exact(report, state['report']))
    need(report['applicable'] and report['setupCompleted'] and report['ownedQuiescenceVerified']
         and not report['diagnosticIncomplete'] and report['safeToContinue'] is False
         and all(report[a + suffix] for a in ('b', 'u') for suffix in
                 ('ControllerReturned', 'SummaryValidated', 'Quiescent')))
    fingerprints = state['fingerprints']
    need(set(fingerprints) == {'unbranded', 'branded', 'entry', 'B', 'U'})
    need(fingerprints['unbranded'] == digest(canonical(tree(prior['unbranded'])))
         and fingerprints['branded'] == digest(canonical(tree(prior['branded'])))
         and fingerprints['entry'] == digest(read(SOURCE_ROOT / 'suite/e2e/engine_smoke.py')))
    for arm in ('B', 'U'):
        target = control.adapter(prior, arm)
        need(fingerprints[arm] == digest(canonical(tree(target))))
        returned = read_json(prior['control'] / ('returned-' + arm + '.json'), 256)
        need(set(returned) == {'returned', 'exitCode'} and returned['returned'] is True
             and type(returned['exitCode']) is int and returned['exitCode'] in (0, 1)
             and returned['exitCode'] == report[arm.lower() + 'ExitCode'])
        output = prior['control'] / ('evidence-' + arm)
        summary = control.publisher.validate_bytes(control.publisher.read_summary(output / 'engine-failure-summary.json'))
        rows = [read_json(output / ('engine-' + module + '.json')) for module in control.MODULES]
        need(control.engine.failure_summary(rows) == summary
             and returned['exitCode'] == (0 if summary['passed'] else 1)
             and control.numeric_cases(summary) == report[arm.lower() + 'Cases'])
        control.quiescent(rows, summary, target)
    return digest(raw)


def check_msi(asset, msi):
    control.publisher.plain(msi); before = control.ordinary(msi)
    control.prepare.check_asset(asset, msi)
    need(control.publisher.identity(before) == control.publisher.identity(control.ordinary(msi)))


def stock_runtime(runtime, asset):
    files = tree(runtime)
    need(not {'opengeul-source-build.json', 'opengeul-branding.json'} & files.keys())
    for name in ('soffice.exe', 'soffice.bin', 'python.exe'):
        control.payload._pe(runtime / 'program' / name, architecture='arm64')
    proof = read_json(runtime / 'opengeul-msi-dependencies.json')
    need(set(proof) == {'schemaVersion', 'architecture', 'inputMsiSha256', 'recovery', 'files'}
         and type(proof['schemaVersion']) is int and proof['schemaVersion'] == 1
         and proof['architecture'] == 'arm64' and proof['inputMsiSha256'] == asset['sha256']
         and proof['recovery'] == 'embedded-arm64-file-ids' and type(proof['files']) is dict)
    need(set(proof['files']) == {'program/' + n for n in control.prepare.crt_names('arm64')})
    for name, record in proof['files'].items():
        need(type(record) is dict and set(record) == {'source', 'size', 'sha256', 'fileId', 'cabinet'}
             and record['source'] == 'System64/' + name.split('/')[1]
             and type(record['size']) is int and record['size'] > 0
             and record['sha256'] == files[name] and record['size'] == (runtime / name).stat().st_size
             and all(type(record[k]) is str and 0 < len(record[k]) <= 256 for k in ('fileId', 'cabinet')))
        control.payload._pe(runtime / name, architecture='arm64')
    return digest(canonical(files))


def save(paths, state):
    validate_public(canonical(state['report']), state['source'], state['run'])
    write(paths['control'] / 'state.json', state); write(paths['public'], state['report'])


def prepare_stock(paths, source, run, msi, *, fetch=False):
    need(type(fetch) is bool and (msi is not None) != fetch)
    need(not paths['control'].exists() and not paths['public'].parent.exists()
         and not paths['adapter'].exists() and not paths['adapter'].is_symlink())
    control.directory(paths['public'].parent, True)
    report = base(source, run); write(paths['public'], report)
    bu_hash = bu_completed(paths, source, run)
    lock, binding = baseline.load_baseline(baseline.BASELINE_SELECTOR, ROOT)
    asset = lock['runtime']
    control.directory(paths['control'], True)
    if fetch:
        inputs = paths['control'] / 'inputs'
        control.directory(inputs, True); before = control.ordinary(inputs, True)
        expected = inputs / 'official-arm64.msi'
        need(not expected.exists() and not expected.is_symlink())
        msi = control.prepare.download_locked(asset, expected)
        after = control.ordinary(inputs, True)
        need(msi == expected and (before.st_dev, before.st_ino, before.st_mode)
             == (after.st_dev, after.st_ino, after.st_mode))
    check_msi(asset, msi)
    runtime = control.prepare.extract_msi(msi, paths['extraction'], architecture='arm64')
    need(runtime == paths['normalized']); check_msi(asset, msi)
    normalized = stock_runtime(runtime, asset)
    target = paths['adapter']; control.directory(target, True)
    shutil.copytree(runtime, target / 'Office')
    b = control.adapter(paths['prior'], 'B')
    shutil.copytree(b / 'worker', target / 'worker')
    shutil.copyfile(b / 'suite-product.json', target / 'suite-product.json')
    need(tree(target / 'Office') == tree(runtime) and tree(target / 'worker') == tree(b / 'worker')
         and read(target / 'suite-product.json') == read(b / 'suite-product.json'))
    need(bu_completed(paths, source, run) == bu_hash)
    hashes = dict(baselineLock=binding['lockSha256'], inputMsi=asset['sha256'], normalizedTree=normalized,
        adapterTree=digest(canonical(tree(target))), entry=digest(read(SOURCE_ROOT / 'suite/e2e/engine_smoke.py')),
        workerTree=digest(canonical(tree(target / 'worker'))), product=digest(read(target / 'suite-product.json')),
        buReport=bu_hash)
    report.update(buQuiescenceValidated=True, setupCompleted=True)
    for key, value in hashes.items(): report[key + 'Sha256Words'] = words(value)
    save(paths, dict(source=source, run=run, hashes=hashes, report=report))


def state_for(paths, source, run):
    state = read_json(paths['control'] / 'state.json')
    need(type(state) is dict and set(state) == {'source', 'run', 'hashes', 'report'}
         and type(state['run']) is int and state['source'] == source and state['run'] == run)
    validate_public(canonical(state['report']), source, run)
    need(state['report']['setupCompleted']
         and control.prepare._source_exact(validate_public(read(paths['public'], 32768), source, run),
                                           state['report']))
    hashes = state['hashes']
    need(type(hashes) is dict and set(hashes) == {'baselineLock', 'inputMsi', 'normalizedTree',
         'adapterTree', 'entry', 'workerTree', 'product', 'buReport'})
    need(all(control.payload._sha(v) and words(v) == state['report'][k + 'Sha256Words']
             for k, v in hashes.items()))
    return state


def unchanged(paths, state):
    hashes = state['hashes']; target = paths['adapter']
    lock, binding = baseline.load_baseline(baseline.BASELINE_SELECTOR, ROOT)
    need(hashes['baselineLock'] == binding['lockSha256'] and hashes['inputMsi'] == lock['runtime']['sha256']
         and hashes['buReport'] == bu_completed(paths, state['source'], state['run'])
         and hashes['normalizedTree'] == stock_runtime(paths['normalized'], lock['runtime'])
         and hashes['adapterTree'] == digest(canonical(tree(target)))
         and hashes['entry'] == digest(read(SOURCE_ROOT / 'suite/e2e/engine_smoke.py'))
         and hashes['workerTree'] == digest(canonical(tree(target / 'worker')))
         and hashes['product'] == digest(read(target / 'suite-product.json')))


def record_return(paths, state, exit_code):
    need(type(exit_code) is int and exit_code in (0, 1)
         and not paths['returned'].exists() and not paths['returned'].is_symlink())
    unchanged(paths, state)
    write(paths['returned'], dict(returned=True, exitCode=exit_code))


def collect_stock(paths, state):
    report = state['report']; need(not report['controllerReturned'])
    try:
        unchanged(paths, state)
        returned = read_json(paths['returned'], 256)
        need(set(returned) == {'returned', 'exitCode'} and returned['returned'] is True
             and type(returned['exitCode']) is int and returned['exitCode'] in (0, 1))
        report.update(controllerReturned=True, exitCode=returned['exitCode'])
        output = paths['evidence']
        summary = control.publisher.validate_bytes(control.publisher.read_summary(output / 'engine-failure-summary.json'))
        rows = [read_json(output / ('engine-' + module + '.json')) for module in control.MODULES]
        need(control.engine.failure_summary(rows) == summary and returned['exitCode'] == (0 if summary['passed'] else 1))
        report.update(summaryValidated=True, cases=control.numeric_cases(summary))
        control.quiescent(rows, summary, paths['adapter'])
        report.update(cleanupKnown=True, ownedQuiescenceVerified=True, diagnosticIncomplete=False)
    except Exception:
        report.update(reasonCode=1, diagnosticIncomplete=True, cleanupKnown=False, ownedQuiescenceVerified=False)
    save(paths, state)


def main(argv=None):
    try:
        parser = control.Arguments(description=__doc__)
        parser.add_argument('command', choices=('prepare', 'returned', 'collect', 'validate'))
        parser.add_argument('--source-commit', required=True)
        parser.add_argument('--run-id', type=int, required=True)
        input_group = parser.add_mutually_exclusive_group()
        input_group.add_argument('--msi', type=Path)
        input_group.add_argument('--fetch-msi', action='store_true')
        parser.add_argument('--exit-code', type=int)
        args = parser.parse_args(argv)
        control.context(args.source_commit, args.run_id); paths = layout(args.run_id)
        if args.command == 'prepare':
            need((args.msi is not None) != args.fetch_msi and args.exit_code is None)
            prepare_stock(paths, args.source_commit, args.run_id, args.msi, fetch=args.fetch_msi)
        else:
            need(args.msi is None and not args.fetch_msi)
            if args.command == 'validate':
                need(args.exit_code is None)
                validate_public(read(paths['public'], 32768), args.source_commit, args.run_id)
            else:
                state = state_for(paths, args.source_commit, args.run_id)
                if args.command == 'returned': record_return(paths, state, args.exit_code)
                else:
                    need(args.exit_code is None); collect_stock(paths, state)
        print(json.dumps(dict(diagnosticOnly=True, acceptanceEligible=False, commandCompleted=True)))
        return 0
    except Exception:
        print(json.dumps(dict(diagnosticOnly=True, acceptanceEligible=False, diagnosticIncomplete=True, errorCode=1)))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
