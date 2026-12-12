"""Prepare fixed ARM controls and collect original CLI results; never run or qualify them."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import zipfile

SOURCE_ROOT = Path(__file__).resolve().parents[2]
ROOT = SOURCE_ROOT
sys.path.insert(0, str(SOURCE_ROOT))
from suite import payload, prepare


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


publisher = load('branding_control_closed_summary', SOURCE_ROOT / 'suite/scripts/publish-engine-failure-summary.py')
engine = load('branding_control_original_engine', SOURCE_ROOT / 'suite/e2e/engine_smoke.py')
retirement = load('branding_control_original_members', SOURCE_ROOT / 'suite/e2e/native_cleanup_receipt.py')
MODULES = tuple(engine.FILES)
STAGES = tuple(sorted(publisher.STAGES))
CATEGORIES = tuple(sorted(publisher.CATEGORIES))
MAX_JSON = 1024 * 1024
FACTORY_FAILURE_KEYS = frozenset(('observationCode', 'rpcBoundaryCode', 'selectionCode',
    'ownerGenerationMatched', 'apiCode', 'waitBeforeKnown', 'waitBefore', 'exitApiSucceededCode',
    'exitCodeKnown', 'exitCode', 'waitAfterKnown', 'waitAfter', 'stateReadsAtomic', 'acceptanceEligible'))


def need(value):
    if not value:
        raise ValueError('Closed branding control rejected')


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(value).hexdigest()


def ordinary(path, directory=False):
    info = path.lstat()
    need(not stat.S_ISLNK(info.st_mode) and not getattr(info, 'st_file_attributes', 0) & 0x400)
    need(stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    return info


def directory(path, fresh=False):
    for parent in reversed(path.parents):
        if parent.exists() or parent.is_symlink():
            ordinary(parent, True)
    if fresh:
        need(not path.exists() and not path.is_symlink())
    path.mkdir(parents=True, exist_ok=not fresh)
    ordinary(path, True)


def read(path, cap=MAX_JSON):
    publisher.plain(path)
    before = ordinary(path)
    need(0 < before.st_size <= cap)
    with path.open('rb') as stream:
        need(publisher.identity(os.fstat(stream.fileno())) == publisher.identity(before))
        raw = stream.read(cap + 1)
        need(len(raw) == before.st_size and publisher.identity(os.fstat(stream.fileno())) == publisher.identity(before))
    need(publisher.identity(ordinary(path)) == publisher.identity(before))
    return raw


def read_json(path, cap=MAX_JSON):
    return json.loads(read(path, cap), object_pairs_hook=publisher.pairs, parse_constant=publisher.reject_constant)


def write(path, value):
    directory(path.parent)
    if path.exists() or path.is_symlink():
        ordinary(path)
    temporary = path.with_name(path.name + '.pending')
    with temporary.open('xb') as stream:
        stream.write(canonical(value) + b'\n')
    os.replace(temporary, path)


def tree(root):
    publisher.plain(root); ordinary(root, True)
    result = {}; aliases = set(); total = 0
    for path in sorted(root.rglob('*')):
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode):
            ordinary(path, True)
            continue
        ordinary(path)
        total += info.st_size
        need(len(result) < 100000 and total <= 16 * 1024**3)
        name = payload._name(path.relative_to(root).as_posix())
        need(name.casefold() not in aliases); aliases.add(name.casefold())
        with path.open('rb') as stream:
            result[name] = hashlib.file_digest(stream, 'sha256').hexdigest()
            need(publisher.identity(os.fstat(stream.fileno())) == publisher.identity(info))
        need(publisher.identity(ordinary(path)) == publisher.identity(info))
    need(result)
    return result


def layout(run):
    label = f'{run}-arm64-1 휴대용 검증'
    control = ROOT / '.work/suite-engine-branding-control'
    return dict(control=control, public=ROOT / '.work/suite-engine-branding-control-public/receipt.numeric.json',
        unbranded=ROOT / '.work/office-suite/source-engine-runtime',
        branded=ROOT / '.work/suite-portable' / label / 'OpenGeul Office 복구 검증',
        portable=ROOT / '.work/suite-portable' / (label + '.receipt.json'))


def adapter(paths, arm):
    need(arm in ('B', 'U'))
    return paths['control'] / (arm + '000 휴대용 검증')


def base(source, run):
    # Version2 adds per-case RPC observations; version1 evidence remains historical.
    return dict(schemaVersion=2, kindCode=31, sourceCommitWords=publisher.words(source), runId=run,
        runAttempt=1, architectureCode=2, diagnosticOnly=True, acceptanceEligible=False,
        fullEngineQualified=False, guiVerified=False, sourceAuthorityQualified=False,
        applicable=False, setupCompleted=False, diagnosticIncomplete=True,
        safeToContinue=False, ownedQuiescenceVerified=False, reasonCode=0,
        bControllerReturned=False, bSummaryValidated=False, bQuiescent=False, bExitCode=None, bCases=[],
        uControllerReturned=False, uSummaryValidated=False, uQuiescent=False, uExitCode=None, uCases=[],
        unbrandedTreeSha256Words=[], brandedTreeSha256Words=[], entrySha256Words=[])


def context(source, run):
    need(type(source) is str and len(source) == 40 and all(c in '0123456789abcdef' for c in source))
    need(type(run) is int and 0 < run < 2**64)
    need(os.environ.get('GITHUB_SHA') == source and os.environ.get('GITHUB_RUN_ID') == str(run)
         and os.environ.get('GITHUB_RUN_ATTEMPT') == '1')
    publisher.binding(os.environ, 'arm64', 1, b'context')


def save(paths, state):
    validate_public(canonical(state['report']), state['source'], state['run'])
    write(paths['control'] / 'state.json', state)
    write(paths['public'], state['report'])


def prepare_control(paths, source, run):
    need(not paths['public'].parent.exists() and not paths['control'].exists())
    directory(paths['public'].parent, True)
    report = base(source, run); write(paths['public'], report)
    raw = publisher.read_summary(ROOT / '.work/suite-engine/engine-failure-summary.json')
    need(prepare._source_exact(read_json(ROOT / '.work/suite-engine-summary-first/binding.numeric.json', 4096),
                               publisher.binding(os.environ, 'arm64', 1, raw)))
    first = publisher.validate_bytes(raw)
    if first['cases'][0]['failure'] != dict(stage='load-factory', category='DisposedException'):
        report['diagnosticIncomplete'] = False; write(paths['public'], report)
        return
    report['applicable'] = True
    portable = read_json(paths['portable'], 16 * MAX_JSON)
    need(portable.get('schemaVersion') == 1 and portable.get('kind') == 'portable-package-file-check'
         and portable.get('sourceCommit') == source and portable.get('architecture') == 'arm64'
         and portable.get('repairedRoot') == str(paths['branded']))
    need(all(portable.get(k) is True for k in ('passed', 'archiveInventoryMatched', 'relocationVerified',
        'sameVersionCoexistenceVerified', 'corruptionDetected', 'repairVerified')))
    need(portable.get('updateVerified') is False and portable.get('guiVerified') is False
         and portable.get('existingHwpPreserved', {}).get('passed') is True)
    lock = read_json(ROOT / 'suite/config/runtime.arm64.lock.json')
    runtime = lock.get('runtime'); need(lock.get('architecture') == 'arm64' and type(runtime) is dict
        and runtime.get('format') == 'source-built-zip')
    proof = prepare.validate_source_build_receipt(runtime, paths['unbranded'] / 'opengeul-source-build.json', architecture='arm64')
    prepare.validate_source_build_runtime(paths['unbranded'], proof, architecture='arm64', runtime=runtime)
    branded = paths['branded']; inventory = read_json(branded / payload.INVENTORY, 16 * MAX_JSON)
    payload.verify_payload(branded, inventory)
    provenance = read_json(branded / 'suite-provenance.json')
    need(provenance.get('sourceCommit') == source and provenance.get('architecture') == 'arm64'
         and prepare._source_exact(provenance.get('runtime'), runtime))
    branding = read_json(branded / 'runtime-branding.json')
    need(branding == read_json(branded / 'Office/opengeul-branding.json'))
    original = tree(paths['unbranded']); branded_tree = tree(branded / 'Office')
    need(branding.get('inputTreeSha256') == digest(canonical(original)))
    expected = dict(original)
    changes = branding.get('modifiedFiles'); need(type(changes) is dict)
    for name, change in changes.items():
        payload._name(name)
        need(type(change) is dict and set(change) == {'beforeSha256', 'sha256'}
             and change['beforeSha256'] == original.get(name) and payload._sha(change['sha256']))
        expected[name] = change['sha256']
    expected['opengeul-branding.json'] = digest(read(branded / 'Office/opengeul-branding.json'))
    need(expected == branded_tree)
    entry = read(SOURCE_ROOT / 'suite/e2e/engine_smoke.py')
    with zipfile.ZipFile(branded / 'Sources/OpenGeul-Office-source.zip') as zipped:
        item = zipped.getinfo('suite/e2e/engine_smoke.py'); need(item.file_size <= MAX_JSON)
        need(zipped.read(item) == entry)
    snapshots = dict(unbranded=digest(canonical(original)), branded=digest(canonical(tree(branded))),
                     entry=digest(entry))
    directory(paths['control'], True)
    for arm, office in (('B', branded / 'Office'), ('U', paths['unbranded'])):
        target = adapter(paths, arm); directory(target, True)
        shutil.copytree(office, target / 'Office')
        tree(branded / 'worker'); shutil.copytree(branded / 'worker', target / 'worker')
        shutil.copyfile(branded / 'suite-product.json', target / 'suite-product.json')
        need(tree(target / 'Office') == (branded_tree if arm == 'B' else original))
        need(tree(target / 'worker') == tree(branded / 'worker'))
        need(read(target / 'suite-product.json') == read(branded / 'suite-product.json'))
        snapshots[arm] = digest(canonical(tree(target)))
    need(snapshots['unbranded'] == digest(canonical(tree(paths['unbranded'])))
         and snapshots['branded'] == digest(canonical(tree(branded))))
    report.update(setupCompleted=True, unbrandedTreeSha256Words=publisher.words(snapshots['unbranded']),
        brandedTreeSha256Words=publisher.words(snapshots['branded']), entrySha256Words=publisher.words(snapshots['entry']))
    save(paths, dict(source=source, run=run, fingerprints=snapshots, report=report))


def state_for(paths, source, run):
    state = read_json(paths['control'] / 'state.json')
    need(set(state) == {'source', 'run', 'fingerprints', 'report'} and state['source'] == source and state['run'] == run)
    validate_public(canonical(state['report']), source, run)
    need(state['report']['setupCompleted'])
    return state


def record_return(paths, state, arm, exit_code):
    need(exit_code in (0, 1) and type(exit_code) is int)
    need(arm == 'B' or state['report']['safeToContinue'])
    path = paths['control'] / ('returned-' + arm + '.json'); need(not path.exists() and not path.is_symlink())
    write(path, dict(returned=True, exitCode=exit_code))


def quiescent(rows, summary, target):
    expected = retirement._image(str(target / 'Office/program/soffice.bin'))
    allowed = {('fixture desktop lifetime release', 'DisposedException'), ('desktop termination', 'DisposedException')}
    for row, case in zip(rows, summary['cases']):
        proof = row.get('engineCleanup'); need(type(proof) is dict)
        need(proof.get('schemaVersion') == 1 and proof.get('kind') == 'owned-engine-job-cleanup'
             and retirement._image(proof.get('expectedEngineImage')) == expected)
        need(proof.get('forcedTermination') is False and proof.get('jobEmptyVerified') is True
             and proof.get('finalJobPids') == [] and proof.get('launcherExitCode') == 0)
        initial = retirement._members(proof.get('initialMembers'), final=False)
        final = retirement._members(proof.get('finalMembers'), final=True)
        need(initial <= final and any(member[3] == expected for member in initial))
        need(any(member.get('alive') is True and retirement._image(member.get('image')) == expected
                 for member in proof['initialMembers']))
        cleanup = case['cleanup']
        need(not case['finalizationFailures'] and not cleanup['errorsTruncated']
             and case['cleanupErrorCount'] == len(cleanup['errors'])
             and all((error['stage'], error['category']) in allowed for error in cleanup['errors']))
        need(row.get('status') != 'passed' or proof.get('gracefulQualified') is True)


def require_factory_failure_numbers(value):
    need(type(value) is dict and set(value) == FACTORY_FAILURE_KEYS
         and all(publisher.uint32(number) for number in value.values()))
    need(value['observationCode'] in (0, 1, 2, 3)
         and value['stateReadsAtomic'] == value['acceptanceEligible'] == 0)
    if value['observationCode'] < 3:
        need(all(number == 0 for key, number in value.items() if key != 'observationCode'))
        return
    need(value['rpcBoundaryCode'] == 1 and value['selectionCode'] in (0, 1, 2)
         and value['ownerGenerationMatched'] == int(value['selectionCode'] == 1)
         and value['apiCode'] in (0, 1, 2, 3) and value['exitApiSucceededCode'] in (0, 1, 2))
    for key in ('waitBefore', 'exitCode', 'waitAfter'):
        need(value[key + 'Known'] in (0, 1) and (value[key + 'Known'] or value[key] == 0))
    step = value['apiCode']
    need(value['selectionCode'] == 1 or step == 0)
    if step == 0:
        need(not any(value[key] for key in ('waitBeforeKnown', 'exitApiSucceededCode', 'exitCodeKnown', 'waitAfterKnown')))
    if step == 1:
        need(not any(value[key] for key in ('exitApiSucceededCode', 'exitCodeKnown', 'waitAfterKnown')))
    if step >= 2:
        need(value['waitBeforeKnown'] == 1 and value['waitBefore'] in (0, 258))
    need((value['exitApiSucceededCode'] == 2) == (value['exitCodeKnown'] == 1))
    need(step >= 3 or value['waitAfterKnown'] == 0)
    need(step != 3 or value['exitApiSucceededCode'] == 2)


def factory_failure_numbers(owner):
    """Project an already validated original summary, never query the process.

    Codes0/1/2 mean no original owner / no RPC field / unavailable RPC field.
    Code3 is the original closed packet. A known zero differs from an unknown
    zero placeholder; sequential Wait/exit reads never establish atomic death.
    """
    result = dict.fromkeys(FACTORY_FAILURE_KEYS, 0)
    if owner is None:
        return result
    result['observationCode'] = 1
    if 'factoryLoadFailure' not in owner:
        return result
    result['observationCode'] = 2
    packet = owner['factoryLoadFailure']
    if packet is None:
        return result
    selected = packet['selectionCode'] == 1
    if selected:
        need(tuple(packet[key] for key in ('pid', 'creationTime', 'handleValue'))
             == tuple(owner[key] for key in ('pid', 'creationTime', 'handleValue')))
    result.update(observationCode=3, rpcBoundaryCode=packet['rpcBoundaryCode'],
        selectionCode=packet['selectionCode'], ownerGenerationMatched=int(selected), apiCode=packet['apiCode'],
        exitApiSucceededCode=0 if packet['exitApiSucceeded'] is None else 2 if packet['exitApiSucceeded'] is True else 1)
    for key in ('waitBefore', 'exitCode', 'waitAfter'):
        result[key + 'Known'] = int(packet[key] is not None)
        result[key] = packet[key] if packet[key] is not None else 0
    require_factory_failure_numbers(result)
    return result


def numeric_cases(summary):
    flag = lambda value: 2 if value is True else 1 if value is False else 0
    return [dict(moduleCode=index + 1, statusCode=1 if case['status'] == 'passed' else 2,
        failureStageCode=STAGES.index(case['failure']['stage']) + 1 if case['failure'] else 0,
        categoryCode=CATEGORIES.index(case['failure']['category']) + 1 if case['failure'] else 0,
        gracefulCode=flag(case['cleanup']['gracefulQualified']), forcedCode=flag(case['cleanup']['forcedTermination']),
        jobEmptyCode=flag(case['cleanup']['jobEmptyVerified']),
        factoryLoadFailure=factory_failure_numbers(case['cleanup']['originalEngine']))
        for index, case in enumerate(summary['cases'])]


def collect(paths, state, arm):
    report = state['report']; prefix = arm.lower()
    need(not report[prefix + 'SummaryValidated'] and (arm == 'B' or report['safeToContinue']))
    report['safeToContinue'] = False
    try:
        returned = read_json(paths['control'] / ('returned-' + arm + '.json'), 256)
        need(set(returned) == {'returned', 'exitCode'} and returned['returned'] is True
             and type(returned['exitCode']) is int and returned['exitCode'] in (0, 1))
        report[prefix + 'ControllerReturned'] = True; report[prefix + 'ExitCode'] = returned['exitCode']
        fingerprints = state['fingerprints']
        need(fingerprints['unbranded'] == digest(canonical(tree(paths['unbranded'])))
             and fingerprints['branded'] == digest(canonical(tree(paths['branded'])))
             and fingerprints['entry'] == digest(read(SOURCE_ROOT / 'suite/e2e/engine_smoke.py'))
             and fingerprints[arm] == digest(canonical(tree(adapter(paths, arm)))))
        output = paths['control'] / ('evidence-' + arm)
        summary = publisher.validate_bytes(publisher.read_summary(output / 'engine-failure-summary.json'))
        rows = [read_json(output / ('engine-' + module + '.json')) for module in MODULES]
        need(engine.failure_summary(rows) == summary and returned['exitCode'] == (0 if summary['passed'] else 1))
        report[prefix + 'SummaryValidated'] = True; report[prefix + 'Cases'] = numeric_cases(summary)
        quiescent(rows, summary, adapter(paths, arm))
        report[prefix + 'Quiescent'] = True
        report['reasonCode'] = 0
        report['safeToContinue'] = arm == 'B'
        report['ownedQuiescenceVerified'] = report['bQuiescent'] and report['uQuiescent']
        report['diagnosticIncomplete'] = not report['ownedQuiescenceVerified']
    except Exception:
        report['reasonCode'] = 1
        report['diagnosticIncomplete'] = True
        report['ownedQuiescenceVerified'] = False
    save(paths, state)


def validate_public(raw, source, run):
    need(type(raw) is bytes and 0 < len(raw) <= 32768)
    value = json.loads(raw, object_pairs_hook=publisher.pairs, parse_constant=publisher.reject_constant)
    template = base(source, run); need(type(value) is dict and value.keys() == template.keys())
    for key, expected in template.items():
        actual = value[key]
        if key.endswith('Cases'):
            need(type(actual) is list and len(actual) in (0, 6))
            for index, case in enumerate(actual):
                need(type(case) is dict and set(case) == {'moduleCode', 'statusCode', 'failureStageCode',
                    'categoryCode', 'gracefulCode', 'forcedCode', 'jobEmptyCode', 'factoryLoadFailure'})
                need(all(type(v) is int and v >= 0 for key, v in case.items() if key != 'factoryLoadFailure')
                     and case['moduleCode'] == index + 1
                     and case['statusCode'] in (1, 2) and case['failureStageCode'] <= len(STAGES)
                     and case['categoryCode'] <= len(CATEGORIES)
                     and all(case[k] in (0, 1, 2) for k in ('gracefulCode', 'forcedCode', 'jobEmptyCode')))
                require_factory_failure_numbers(case['factoryLoadFailure'])
        elif key == 'sourceCommitWords':
            need(type(actual) is list and len(actual) == 5
                 and all(type(v) is int and 0 <= v < 2**32 for v in actual) and actual == expected)
        elif key.endswith('Sha256Words'):
            need(type(actual) is list and len(actual) in (0, 8) and all(type(v) is int and 0 <= v < 2**32 for v in actual))
        elif key in ('bExitCode', 'uExitCode'):
            need(actual is None or type(actual) is int and actual in (0, 1))
        elif key in ('applicable', 'setupCompleted', 'diagnosticIncomplete', 'safeToContinue', 'ownedQuiescenceVerified',
                     'bControllerReturned', 'bSummaryValidated', 'bQuiescent', 'uControllerReturned', 'uSummaryValidated', 'uQuiescent'):
            need(type(actual) is bool)
        elif key == 'reasonCode':
            need(type(actual) is int and actual in (0, 1))
        else:
            need(type(actual) is type(expected) and actual == expected)
    need(not value['safeToContinue'] or value['bControllerReturned'] and value['bSummaryValidated'] and value['bQuiescent'])
    need(value['diagnosticIncomplete'] or not value['applicable'] or value['bQuiescent'] and value['uQuiescent'])
    for prefix in ('b', 'u'):
        need(value[prefix + 'ControllerReturned'] == (value[prefix + 'ExitCode'] is not None))
        need(value[prefix + 'SummaryValidated'] == (len(value[prefix + 'Cases']) == 6))
        need(not value[prefix + 'Quiescent'] or value[prefix + 'ControllerReturned'] and value[prefix + 'SummaryValidated'])
    need(value['ownedQuiescenceVerified'] == (value['bQuiescent'] and value['uQuiescent']))
    need(not value['setupCompleted'] or value['applicable'] and all(len(value[key]) == 8
         for key in ('unbrandedTreeSha256Words', 'brandedTreeSha256Words', 'entrySha256Words')))
    return value


class Arguments(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError('Closed branding control arguments rejected')


def main(argv=None):
    try:
        parser = Arguments(description=__doc__)
        parser.add_argument('command', choices=('prepare', 'returned', 'collect', 'validate'))
        parser.add_argument('--run-id', type=int, required=True)
        parser.add_argument('--source-commit', required=True)
        parser.add_argument('--arm', choices=('B', 'U'))
        parser.add_argument('--exit-code', type=int)
        args = parser.parse_args(argv)
        context(args.source_commit, args.run_id); paths = layout(args.run_id)
        if args.command == 'prepare':
            need(args.arm is None and args.exit_code is None)
            prepare_control(paths, args.source_commit, args.run_id)
        elif args.command == 'validate':
            need(args.arm is None and args.exit_code is None)
            validate_public(read(paths['public'], 32768), args.source_commit, args.run_id)
        else:
            need(args.arm in ('B', 'U'))
            state = state_for(paths, args.source_commit, args.run_id)
            if args.command == 'returned':
                record_return(paths, state, args.arm, args.exit_code)
            else:
                need(args.exit_code is None); collect(paths, state, args.arm)
        print(json.dumps(dict(diagnosticOnly=True, acceptanceEligible=False, commandCompleted=True)))
        return 0
    except Exception:
        print(json.dumps(dict(diagnosticOnly=True, acceptanceEligible=False, diagnosticIncomplete=True, errorCode=1)))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
