"""Synthetic model control. No Git, real job, UNO or user input."""
import contextlib
import hashlib
import importlib.util
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch


def fixtures():
    path = Path(__file__).with_name('test_engine_factory_control.py')
    spec = importlib.util.spec_from_file_location('factory_fixture', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class WriterModelTests(unittest.TestCase):
    def setUp(self):
        f = fixtures()
        base = f.PortableFactoryTests()
        base.setUp()
        self.prior = base.prior_disposal()
        self.core, self.ctx = base.m, base.live_context()
        self.ctx.expected = '00000001' * 5
        helper = f.ENTRY.with_name('engine_writer_model_control.py')
        self.ctx.tracked[helper.relative_to(f.REPO).as_posix()] = f.blob(helper.read_bytes())
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        folder = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.output = folder / 'control'
        self.suite = folder / 'U'
        stack.enter_context(f.uncached_sources(self.ctx))
        stack.enter_context(self.ctx.imports())
        self.backend = self.ctx.backend()
        branding = types.SimpleNamespace(context=lambda *_: None, layout=lambda run: run,
                                         adapter=lambda *_: self.suite)
        stack.enter_context(patch.multiple(self.core, _context=self.ctx, SOURCE=self.ctx.expected,
            OUTPUT_ROOT=self.output, sys=types.SimpleNamespace(modules=sys.modules, platform='win32',
                                                     version_info=sys.version_info),
            observe=lambda engine, code, emit, **kw: emit(self.prior['cases'][self.core.CASES.index(code)]),
            writer_file_trial=self.previous))
        self.site = 3
        self.events, self.calls, self.retirements, self.actors = [], [], [], []
        self.handler = object()
        self.poison = ''
        self.generation = (13, 19, 23)
        self.verified = 0
        stack.enter_context(patch.multiple(self.backend, source_pins=lambda: {}, admission=self.admit,
            python_environment=lambda *_: {'SYNTHETIC': '1'}, immediate_job=lambda: self.poison != 'job',
            checkout=lambda *_: None, branding_module=lambda: branding,
            owner=self.owner, retired_engine=lambda engine: int(self.poison != 'engine')))
        stack.enter_context(patch.object(self.core.os, 'environ', {'SYNTHETIC': '1'}))
        self.smoke = self.ctx.load_file('engine_smoke', f.ENTRY.with_name('engine_smoke.py'))
        stack.enter_context(patch.object(self.smoke.Engine, '__init__', lambda engine, suite: self.prepare(engine, suite)))
        stack.enter_context(patch.dict(sys.modules, {
            'dispatch': types.SimpleNamespace(make_interaction_handler=lambda: self.handler),
            'calc_failure_actor': types.SimpleNamespace(ActorProcess=self.launch)}))
        import calc_early_cleanup
        stack.enter_context(patch.object(calc_early_cleanup, 'await_actor', self.retire))

    def admit(self, *_):
        def verify():
            self.verified += 1
            if self.verified == 3 and self.poison == 'runtime':
                raise self.core.Rejected(16)
        return (dict(suite=self.suite, pins={}, source=self.ctx.expected, sourceWords=[1]*5,
                     runtimeWords=[2]*8, python=(Path('python.exe'), Path('program'), None), run=17),
                lambda: None, verify)

    def owner(self, engine, original=None):
        if original is not None and original != self.generation:
            raise self.core.Rejected(14)
        return self.generation

    def previous(self, engine, backend, *, check, containment):
        check()
        self.core._writer_input().write_bytes(self.core.writer_sample())
        return dict(self.core._trial_row(), contained=1, fileVerified=1, ownerBefore=1, rpcAttempted=1,
                    rpcErrorCode=1, inputUnchanged=1, engineRetired=1, engineErrorsKnown=1,
                    engineErrorCount=2, cleanupErrorCode=1, loadSiteCode=self.site)

    def prepare(self, engine, suite):
        self.assertEqual(suite, self.suite)
        self.actors.append(engine)
        events = self.events
        def load(props):
            events.append('load')
            self.props = props
            if self.poison == 'rpc':
                raise type('DisposedException', (Exception,), {})('NO_PUBLIC_DETAIL')
            if self.poison == 'owner':
                self.generation = (13, 20, 23)
            if self.poison == 'file':
                self.core._writer_input().write_bytes(b'changed')
        def interface(name):
            events.append(name.rsplit('.', 1)[-1])
            return {'com.sun.star.frame.XLoadable': types.SimpleNamespace(load=load),
                    'com.sun.star.lang.XComponent': types.SimpleNamespace(dispose=lambda: events.append('dispose'))}[name]
        svc = 'com.sun.star.text.TextDocument'
        document = types.SimpleNamespace(queryInterface=interface, supportsService=lambda value: value == svc,
            getText=lambda: types.SimpleNamespace(getString=lambda: 'NO_PUBLIC_DETAIL' if self.poison == 'body'
                                                  else 'Engine-OpenGeul-writer 한글'),
            getCurrentController=lambda: object() if self.poison == 'controller' else None)
        engine.desktop = types.SimpleNamespace(getFrames=lambda: types.SimpleNamespace(
            getCount=lambda: int(self.poison == 'frame')))
        engine.prop = lambda name, value: (name, value)
        engine.service = lambda name: events.append(name) or (document if name == svc else None)
        engine.uno = types.SimpleNamespace(getTypeByName=lambda value: value)
        engine.start = lambda: events.append('start')
        engine.acquire_fixture_lifetime = lambda: events.append('lease')
        engine.close_document = lambda doc: events.append('close' if doc is document else 'wrong')
        engine.cleanup_evidence = dict(gracefulQualified=True, errors=[])
        engine.cleanup = lambda: events.append('cleanup')

    def launch(self, argv, program, *, environment, without_console):
        self.assertTrue(without_console and environment == {'SYNTHETIC': '1'})
        get = lambda key: argv[argv.index(key)+1]
        path = Path(get('--child-request'))
        request = self.backend.read(path)[0]
        name = path.parent.name
        self.calls.append(name)
        if name == 'writer-model':
            self.old = {key: (self.output/'runtime-public'/key).read_bytes()
                        for key in ('binding.numeric.json', 'receipt.numeric.json', 'writer-file.numeric.json')}
        self.assertEqual(self.core.child(self.core, self.backend, path, get('--request-sha256'),
                                         int(get('--request-nonce'))), 0)
        return name, request['actionDeadline'], request['deadline']

    def retire(self, actor, action, end):
        self.assertEqual(actor, (self.calls[-1], action, end))
        self.assertEqual(end - action, 3)
        self.retirements.append(actor[0])
        return dict(deathProved=True, forced=self.poison == 'forced' and actor[0] == 'writer-model',
                    timedOut=False, exitCode=0, handlesReleased=True, errors=[])

    def run_control(self):
        result = self.core.controller(self.core, self.backend, 17)
        self.assertEqual(result, self.prior)
        self.assertEqual(self.calls, ['case-1', 'case-4', 'case-5', 'writer-file', 'writer-model'])
        self.assertEqual(self.calls, self.retirements)
        self.assertEqual(len({id(engine) for engine in self.actors}), 5)
        for key, original in self.old.items():
            self.assertEqual((self.output/'runtime-public'/key).read_bytes(), original)
        row, raw = self.backend.read(self.output/'runtime-public'/'writer-model.numeric.json')
        self.assertNotIn(b'NO_PUBLIC_DETAIL', raw)
        self.assertNotIn(b'probe.odt', raw)
        self.assertEqual((row['kindCode'], row['diagnosticOnly'], row['authority'], row['acceptanceEligible']),
                         (36, 1, 0, 0))
        return row

    def test_fifth_owned_actor_uses_pinned_odt_without_desktop_load_or_init_new(self):
        row = self.run_control()
        self.assertEqual((row['completed'], row['actorRetired'], row['runtimeRechecked'], self.verified),
                         (1, 1, 1, 3))
        self.assertEqual(self.events, ['start', 'lease', 'com.sun.star.text.TextDocument',
                                       'XLoadable', 'load', 'close', 'cleanup'])
        self.assertEqual(self.props, (('Hidden', True), ('ReadOnly', False), ('MacroExecutionMode', 0),
            ('UpdateDocMode', 0), ('PickListEntry', False), ('AsTemplate', False),
            ('InteractionHandler', self.handler), ('FileName', self.core._writer_input().as_uri()),
            ('FilterName', 'writer8')))
        self.assertEqual((row['trial']['loadReturned'], row['trial']['contentMatched'],
                          row['trial']['noController'], row['trial']['noFrames']), (1, 1, 1, 1))

    def _trial(self, poison='', check=lambda: None):
        self.poison = poison
        self.events.clear()
        self.generation = (13, 19, 23)
        path = self.core._writer_input()
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(self.core.writer_sample())
        return self.core._writer_model().trial(self.core, self.backend, self.smoke.Engine(self.suite), check)

    def test_no_fallback_when_load_throws_and_cleanup_cannot_masquerade_as_return(self):
        row = self._trial('rpc')
        self.assertEqual((row['rpcErrorCode'], row['errorCode'], row['loadAttempted'], row['loadReturned'],
                          row['ownerAfter'], row['closed'], row['disposed']), (1, 1, 1, 0, 0, 0, 1))
        self.assertEqual(self.events[-4:], ['load', 'XComponent', 'dispose', 'cleanup'])
        self.assertEqual(self.events.count('load'), 1)
        self.assertTrue(all(type(x) is int for x in row.values()))

    def test_job_deadline_and_generation_loss_block_further_observations(self):
        row = self._trial('job')
        self.assertEqual((row['errorCode'], self.events), (21, ['cleanup']))
        def check():
            if 'XLoadable' in self.events:
                raise self.core.Rejected(13)
        row = self._trial(check=check)
        self.assertEqual((row['errorCode'], row['loadAttempted'], row['disposed']), (13, 0, 1))
        self.assertEqual(self.events[-2:], ['dispose', 'cleanup'])
        row = self._trial('owner')
        self.assertEqual((row['errorCode'], row['loadReturned'], row['ownerAfter'], row['contentMatched']),
                         (14, 1, 0, 0))
        self.assertEqual(self.events[-2:], ['close', 'cleanup'])

    def test_mismatch_controller_frame_and_changed_input_never_complete(self):
        for poison, flag in [('body', 'contentMatched'), ('controller', 'noController'),
                             ('frame', 'noFrames'), ('file', 'inputUnchanged'), ('engine', 'engineRetired')]:
            with self.subTest(poison=poison):
                row = self._trial(poison)
                self.assertEqual((row[flag], row['closed'], row['loadReturned']), (0, 1, 1))
                self.assertEqual(self.events[-2:], ['close', 'cleanup'])
                self.assertFalse(self.core._writer_model().complete(self.core, row))

    def test_strict_trial_types_and_causal_order(self):
        model = self.core._writer_model()
        valid = self._trial()
        self.assertTrue(model.complete(self.core, valid))
        for change in (dict(closed=True), dict(ownerAfter=1.0), dict(contentMatched=0),
                       dict(disposed=1), dict(rpcErrorCode=1), dict(unknown=0), dict(ownerBefore=0)):
            with self.subTest(keys=tuple(change)), self.assertRaises(self.core.Rejected):
                model._validate(self.core, dict(valid, **change))

    def test_no_model_after_unclassified_writer_failure(self):
        self.site = 0
        self.assertEqual(self.core.controller(self.core, self.backend, 17), self.prior)
        self.assertEqual(self.calls, ['case-1', 'case-4', 'case-5', 'writer-file'])
        self.assertFalse((self.output/'runtime-public'/'writer-model.numeric.json').exists())

    def test_failed_retirement_does_not_credit_a_complete_child(self):
        self.poison = 'forced'
        row = self.run_control()
        self.assertEqual((row['completed'], row['actorRetired'], row['runtimeRechecked'], row['errorCode']),
                         (0, 0, 0, 17))

    def test_runtime_recheck_failure_does_not_credit_a_complete_child(self):
        self.poison = 'runtime'
        row = self.run_control()
        self.assertEqual((row['completed'], row['actorRetired'], row['runtimeRechecked'], row['errorCode']),
                         (0, 1, 0, 16))

    def test_actor_rebinds_original_writer_source_file_and_runtime_before_start(self):
        row = self.run_control()
        model = self.core._writer_model()
        def digest(data):
            return hashlib.sha256(data).hexdigest()
        original = digest(self.old['receipt.numeric.json'])
        writer = digest(self.old['writer-file.numeric.json'])
        self.assertEqual(row['writerSha256Words'], model._words(writer))
        for case in ('original', 'writer', 'run', 'source', 'binding', 'odt', 'helper', 'altered', 'cleanup'):
            with self.subTest(case=case), contextlib.ExitStack() as stack:
                def change(path, data):
                    stack.callback(path.write_bytes, path.read_bytes())
                    path.write_bytes(data)
                claimed = writer
                if case == 'source':
                    stack.enter_context(patch.object(self.core, 'SOURCE', 'a'*40))
                if case == 'odt':
                    change(self.core._writer_input(), b'wrong fixture')
                if case == 'binding':
                    path = self.output/'runtime-public'/'binding.numeric.json'
                    change(path, self.old[path.name].replace(b'"kindCode":34', b'"kindCode":35'))
                if case in ('altered', 'cleanup'):
                    path = self.output/'runtime-public'/'writer-file.numeric.json'
                    item = self.backend.read(path)[0]
                    if case == 'altered':
                        item['actorRetired'] = True
                    else:
                        item['trial']['cleanupErrorCode'] = 99
                    data = model._encoded(item)
                    change(path, data)
                    claimed = digest(data)
                if case == 'helper':
                    stack.enter_context(patch.dict(self.ctx.tracked,
                                        {'suite/e2e/engine_writer_model_control.py': b'0'*40}))
                with self.assertRaises(self.core.Rejected):
                    self.core._writer_model()._bind(self.core, self.backend,
                        writer if case == 'original' else original, original if case == 'writer' else claimed,
                        18 if case == 'run' else 17)


if __name__ == '__main__':
    unittest.main()
