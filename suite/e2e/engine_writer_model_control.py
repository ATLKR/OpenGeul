"""One source-bound XLoadable.load control. No factory fallback or acceptance."""
import ast
import hashlib
import json
import time


def _words(digest):
    return [int(digest[i:i+8], 16) for i in range(0, len(digest), 8)]


def _encoded(row):
    # Exact bytes from the pinned backend.write, including numeric types.
    return json.dumps(row, separators=(',', ':'), allow_nan=False).encode('ascii') + b'\n'


def _bind(core, backend, original, writer, run):
    require = core.require
    public = core.OUTPUT_ROOT / 'runtime-public'
    prior, raw = backend.read(public / 'receipt.numeric.json')
    require(hashlib.sha256(raw).hexdigest() == original and core.writer_file_eligible(prior)
            and core.uint(run, 2**64) and run > 0 and prior['runId'] == run and prior['runAttempt'] == 1
            and prior['sourceCommitWords'] == _words(core.SOURCE), 15)
    binding = core._context.binding_proof(dict(source=core.SOURCE, sourceWords=prior['sourceCommitWords'],
        runtimeWords=prior['runtimeFingerprintWords'], run=run))
    require(backend.read(public / 'binding.numeric.json')[1] == _encoded(binding), 15)
    previous, raw = backend.read(public / 'writer-file.numeric.json')
    require(hashlib.sha256(raw).hexdigest() == writer, 15)
    trial = core._validate_trial(previous['trial'])
    require(trial['loadSiteCode'] == 3 and trial['rpcErrorCode'] == 1 and not trial['observationComplete']
            and trial['engineErrorsKnown'] == 1 and not trial['engineGraceful']
            and trial['engineErrorCount'] > 0 and trial['cleanupErrorCode'] == 1 and not trial['closeErrorCode'], 18)
    expected = dict(schemaVersion=1, kindCode=35, diagnosticOnly=1, authority=0, acceptanceEligible=0,
        completed=0, actorRetired=1, runtimeRechecked=1, errorCode=18, trial=trial, runId=run, runAttempt=1,
        sourceCommitWords=prior['sourceCommitWords'], runtimeFingerprintWords=prior['runtimeFingerprintWords'],
        originalSha256Words=_words(original))
    require(raw == _encoded(expected), 15)
    core._verify_writer_input()


def _descriptor(core, engine):
    # Take the seven existing properties from the verified AST, without
    # executing the Desktop call or changing the original property list.
    from dispatch import make_interaction_handler
    core._verified_loader(engine)
    ctx = core._context
    props = ctx._verified_factory_node.body[1].value.args[0].generators[0].iter
    pin = ctx.baseline['factoryContract']
    core.require(core.ast_hash(props) == pin['propsAstSha256'] and len(props.elts) == pin['propertyCount'] == 7, 15)
    first = [ast.literal_eval(item) for item in props.elts[:-1]]
    first.append((ast.literal_eval(props.elts[-1].elts[0]), make_interaction_handler()))
    first.extend([('FileName', core._verify_writer_input().as_uri()), ('FilterName', 'writer8')])
    return tuple(engine.prop(k, v) for k, v in first)


_STEPS = ('contained', 'fileVerified', 'ownerBefore', 'serviceCreated', 'loadableFound', 'loadAttempted',
          'loadReturned', 'ownerAfter', 'writerService', 'contentMatched', 'noController', 'noFrames')


def _empty():
    return dict.fromkeys((*_STEPS, 'errorCode', 'rpcErrorCode', 'closed', 'disposed', 'closeErrorCode',
        'cleanupErrorCode', 'engineGraceful', 'engineRetired', 'inputUnchanged'), 0)


def _validate(core, trial):
    require = core.require
    require(type(trial) is dict and trial.keys() == _empty().keys())
    for name, value in trial.items():
        error = name.endswith('ErrorCode') or name == 'errorCode'
        require(type(value) is int and value in ((*range(22), 99) if error else (0, 1)))
    require(all(trial[a] >= trial[b] for a, b in zip(_STEPS, _STEPS[1:])))
    require(trial['inputUnchanged'] <= trial['fileVerified'] and trial['closed'] <= trial['loadReturned']
            and trial['disposed'] <= trial['serviceCreated'] - trial['loadReturned'])
    require(bool(trial['rpcErrorCode']) == bool(trial['loadAttempted'] - trial['loadReturned']))
    require(not trial['rpcErrorCode'] or trial['errorCode'] == trial['rpcErrorCode'])
    require(trial['noFrames'] or trial['errorCode'])
    return trial


def complete(core, row):
    success = dict(_empty(), **dict.fromkeys(_STEPS, 1), closed=1,
                   engineGraceful=1, engineRetired=1, inputUnchanged=1)
    return _validate(core, row) == success


def trial(core, backend, engine, check):
    require = core.require
    row = _empty()
    document = None
    try:
        check()
        require(backend.immediate_job() is True, 21)
        row['contained'] = 1
        core._verify_writer_input()
        row['fileVerified'] = 1
        check()
        engine.start()
        check()
        engine.acquire_fixture_lifetime()
        check()
        original = backend.owner(engine)

        def guard():
            check()
            backend.owner(engine, original)
            check()

        guard()
        row['ownerBefore'] = 1
        service = 'com.sun.star.text.TextDocument'
        document = engine.service(service)
        require(document is not None, 12)
        row['serviceCreated'] = 1
        guard()
        interface = document.queryInterface(engine.uno.getTypeByName('com.sun.star.frame.XLoadable'))
        require(interface is not None, 11)
        row['loadableFound'] = 1
        guard()
        args = _descriptor(core, engine)
        load = interface.load
        guard()
        row['loadAttempted'] = 1  # Client call site only, not evidence of server entry.
        try:
            load(args)
            row['loadReturned'] = 1
        except BaseException as error:
            row['rpcErrorCode'] = core.error_code(backend, error) or 99
            raise
        guard()
        row['ownerAfter'] = 1
        require(document.supportsService(service) is True, 11)
        row['writerService'] = 1
        guard()
        require(document.getText().getString() == 'Engine-OpenGeul-writer 한글', 11)
        guard()
        row['contentMatched'] = 1
        require(document.getCurrentController() is None, 11)
        guard()
        row['noController'] = 1
        count = engine.desktop.getFrames().getCount()
        require(type(count) is int and count == 0, 11)
        guard()
        row['noFrames'] = 1
    except BaseException as error:
        row['errorCode'] = core.error_code(backend, error) or 99
    finally:
        # Use only the retained component. The separate actor reserve covers cleanup.
        if document is not None:
            try:
                if row['loadReturned']:
                    engine.close_document(document)
                    row['closed'] = 1
                else:
                    component = document.queryInterface(engine.uno.getTypeByName('com.sun.star.lang.XComponent'))
                    require(component is not None, 11)
                    component.dispose()
                    row['disposed'] = 1
            except BaseException as error:
                row['closeErrorCode'] = core.error_code(backend, error) or 99
        try:
            engine.cleanup()
            row['engineRetired'] = backend.retired_engine(engine)
            proof = engine.cleanup_evidence
            row['engineGraceful'] = int(proof.get('gracefulQualified') is True)
            require(row['engineGraceful'] and type(proof.get('errors')) is list and not proof['errors'], 18)
        except BaseException as error:
            row['cleanupErrorCode'] = core.error_code(backend, error) or 99
        if row['fileVerified']:
            try:
                core._verify_writer_input()
                row['inputUnchanged'] = 1
            except Exception:
                pass
    return _validate(core, row)


def child(core, backend, request, engine, check):
    def checked():
        check()
        core._writer_model()
        core.require(time.monotonic() < request['actionDeadline'], 13)
    checked()
    _bind(core, backend, request['priorSha256'], request['writerSha256'], request['run'])
    row = trial(core, backend, engine, checked)
    core._writer_model()
    backend.write(core.OUTPUT_ROOT/'runtime-private'/'writer-model'/'trial.json', row)


def publish(core, backend, report, original, previous, launch, retire, check, finalize):
    writer = hashlib.sha256(_encoded(previous)).hexdigest()
    run = report['runId']
    def bound():
        check()
        core._writer_model()
        _bind(core, backend, original, writer, run)
        check()
    bound()
    row = dict(schemaVersion=1, kindCode=36, diagnosticOnly=1, authority=0, acceptanceEligible=0,
        completed=0, actorRetired=0, runtimeRechecked=0, errorCode=0, trial=_empty(),
        runId=run, runAttempt=1, sourceCommitWords=report['sourceCommitWords'],
        runtimeFingerprintWords=report['runtimeFingerprintWords'],
        originalSha256Words=_words(original), writerSha256Words=_words(writer))
    try:
        end = time.monotonic() + core.CASE_SECONDS
        action = end - core.RESERVE_SECONDS
        actor = launch(1, action, end, prior_digest=original, writer_digest=writer)
        core.require(backend.natural_actor(retire(actor, action, end)), 17)
        row['actorRetired'] = 1
        path = core.OUTPUT_ROOT/'runtime-private'/'writer-model'/'trial.json'
        row['trial'] = _validate(core, backend.read(path)[0])
        finalize()
        bound()
        row['runtimeRechecked'] = 1
        core.require(complete(core, row['trial']), 18)
        row['completed'] = 1
    except BaseException as error:
        row['errorCode'] = core.error_code(backend, error) or 99
    backend.write(core.OUTPUT_ROOT/'runtime-public'/'writer-model.numeric.json', row)
