"""Exercise the real seven-command observation and replay at synthetic UIA boundaries."""
import copy
import json
import unittest
from unittest.mock import patch

import test_native_menu_point_profile as support


class SourceCoreSnapshots(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_native_menu_source_selection import SourceMenuSelectionTests
        gate = SourceMenuSelectionTests(methodName='test_prepares_actual_bare_gate_context_and_freezes_contexts')
        gate.setUp()
        cls.addClassCleanup(gate.doCleanups)
        cls.prepared = gate.prepared()
        cls.selection = gate.selected(cls.prepared)

    def acquire(self, mode='local', capture=False):
        ctx = support._source_qualified_action_context(self, self.prepared.admission, self.selection,
                                                       started_at=12345.125)
        ctx.record['module'] = 'writer'
        api = ctx.probe.uia.iuia
        fallback = api.ElementFromPoint
        if mode != 'local':
            def at(point):
                node = ctx.boundary.from_point(point)
                return fallback(point) if mode == 'mixed' and node.key == 'home' else node
            api.ElementFromPoint = at
        if capture:
            original = ctx.probe.native_focus
            ctx.probe.native_focus = lambda tid: dict(original(tid), captureHwnd=99 if ctx.boundary.native.opened else 0)
        m = ctx.module
        store = m.retain_native_menu_receipt
        before = []

        def record(process, value):
            if 'coreSnapshots' in value:
                ctx.original_file=copy.deepcopy(value['pointers'][0]['snapshots'])
                before.append(copy.deepcopy(value['coreSnapshots']))
            store(process, value)

        with patch.object(m, 'retain_native_menu_receipt', record):
            action = ctx.run('core-commands', True)
        self.assertTrue(action['success'])
        self.assertEqual([('mouse', 2), ('keyboard', 2)], [(e['kind'], e['count']) for e in ctx.native_inputs])
        return m, ctx, action, before[0]

    def test_seven_distinct_observations_fit_before_escape_and_replay_inside_both_fullscreen_toggles(self):
        import native_menu_source_selection as selected
        from test_owned_fullscreen import Probe
        import owned_fullscreen
        for mode in ('global', 'mixed', 'local'):
            for capture in (False, True):
                with self.subTest(mode=mode, capture=capture):
                    m, ctx, action, original = self.acquire(mode, capture)
                    wire = json.loads(json.dumps(action, sort_keys=True))
                    self.assertIs(m.require_native_menu_action(wire,77,11,'core-commands',
                        source_admission=self.prepared.admission),wire)
                    full = m.source_core_action(wire)
                    self.assertEqual(m._menu_bytes(full['coreSnapshots']), m._menu_bytes(original))
                    self.assertEqual(full['keys'][-1]['before'], full['menuObservation']['snapshot'])
                    self.assertEqual(len(ctx.runs), {'global':0, 'mixed':1, 'local':8}[mode])
                    ctx.record['nativeArchiveGeneration']={k:action['originalEngine'][k] for k in ('pid','creationTime','image')}
                    ctx.record.update(officePid=88,officeCreationTime=200)
                    for _ in range(2):
                        ctx.clock.now+=.1
                        probe=Probe(action,ctx.clock)
                        probe.source_selection=self.selection
                        with patch.object(selected.time,'monotonic',ctx.clock):
                            toggle=owned_fullscreen.toggle_native_fullscreen(ctx.api,ctx.process,11,ctx.record,
                                module='writer',probe=probe,clock=ctx.clock)
                        self.assertTrue(toggle['success'])
                        self.assertEqual(toggle['nativeMenuOrigin'],action)
                        self.assertLessEqual(len(m._menu_bytes(toggle))+1,m.CAP)

    def system_fixture(self,role):
        import test_owned_native_menu as boundary
        owner=boundary.OwnedNativeMenuTests;fixture=owner.real_chrome_fixture
        def with_system(case):
            m,a,p,r,c,b,_=case.system_bar_fixture(base=fixture(case))
            b.from_point=b.probe.uia.iuia.ElementFromPoint
            b.probe.uia.iuia.GetFocusedElement=lambda:b.Node(role)
            b.native.shell['creationTime']=134123000123456789
            b.native.engine['creationTime']=134123000123457890
            return m,a,p,r,c,b
        return patch.object(owner,'real_chrome_fixture',with_system)

    def test_system_bar_and_save_focus_preserve_all_file_reads_inside_both_toggles(self):
        from test_owned_fullscreen import Probe
        import native_menu_source_selection as selected
        import owned_fullscreen
        with self.system_fixture('save'):
            m,ctx,action,_=self.acquire()
        ctx.record['nativeArchiveGeneration']={k:action['originalEngine'][k] for k in ('pid','creationTime','image')}
        ctx.record.update(officePid=88,officeCreationTime=action['originalEngine']['creationTime'])
        for _ in range(2):
            ctx.clock.now+=.1
            probe=Probe(action,ctx.clock);probe.source_selection=self.selection
            with patch.object(selected.time,'monotonic',ctx.clock):
                toggle=owned_fullscreen.toggle_native_fullscreen(ctx.api,ctx.process,11,ctx.record,
                    module='writer',probe=probe,clock=ctx.clock)
            self.assertTrue(toggle['success'])
            self.assertLessEqual(len(m._menu_bytes(toggle))+1,m.CAP)
            original=toggle['nativeMenuOrigin']
            self.assertEqual(m._menu_bytes(original),m._menu_bytes(action))
            replay=m.source_core_action(json.loads(m._menu_bytes(original)))
            files=replay['pointers'][0]['snapshots']
            self.assertTrue(m._menu_bytes(files)==m._menu_bytes(ctx.original_file))
            self.assertIsNot(files[0]['ancestry'],files[1]['ancestry'])
        self.assertIn('ancestry',action['fileColumns']['fields'])
        for change in ('duplicate','badField','shadow','damaged','removed','lost'):
            bad=copy.deepcopy(action)
            refs=bad['fileColumns']['fields'];rows=bad['pointers'][0]['snapshots']
            if change=='duplicate':refs.append('ancestry')
            if change=='badField':refs.append('unknown')
            if change=='shadow':rows[1]['ancestry']=rows[0]['ancestry']
            if change=='damaged':rows[0]['nativeReady']=True
            if change=='removed':refs.remove('ancestry')
            if change=='lost':rows.pop()
            with self.subTest(change=change),self.assertRaises(AssertionError):
                m.require_native_menu_action(bad,77,11,source_admission=self.prepared.admission)

    def test_calc_exit_reserves_room_for_the_complete_cancel_receipt(self):
        import native_menu_archive_completeness as archive
        import native_menu_source_selection as selected
        import owned_menu_cancel
        from test_owned_menu_cancel import PromptProbe,CAPTION
        with self.system_fixture('exit'):
            ctx=support._source_qualified_action_context(self,self.prepared.admission,self.selection,
                started_at=12345.125)
        ctx.record['module']='calc'
        action=ctx.run('exit')
        m=ctx.module
        m.require_native_menu_action(action,77,11,'exit',source_admission=self.prepared.admission)
        archive._action_profiles_v4(action,self.prepared.admission)
        ctx.clock.now+=.1
        probe=PromptProbe(action,ctx.clock)
        probe.source_selection=self.selection
        with patch.object(selected.time,'monotonic',ctx.clock):
            result=owned_menu_cancel.cancel_native_menu_prompt(ctx.api,ctx.process,11,ctx.record,
                44,CAPTION,probe=probe,clock=ctx.clock)
        self.assertTrue(result['success'])
        self.assertEqual(probe.calls.count('click'),1)
        self.assertEqual(probe.observations,3)
        self.assertEqual([e['count'] for e in ctx.native_inputs],[2,2])
        self.assertIn('fileColumns',action)
        self.assertEqual(m._menu_bytes(result['nativeMenuTrigger']),m._menu_bytes(action))
        self.assertLessEqual(len(m._menu_bytes(result))+1,m.CAP)

    def test_large_new_hwp_reuses_the_same_file_storage_without_changing_target_evidence(self):
        import owned_native_menu as menu
        import native_menu_archive_completeness as archive
        with self.system_fixture('new-hwp'):
            ctx=support._source_qualified_action_context(self,self.prepared.admission,self.selection,
                started_at=12345.125)
        boundary=ctx.boundary
        original=boundary.Node.GetRuntimeId
        def runtime(node):
            values=original(node)
            if node.key in ('peer','host'):return values+list(range(123456780,123456792))
            return values
        snapshots=[];packed_at=[];store=ctx.module.retain_native_menu_receipt
        def retain(process,value):
            if len(value['pointers'])==2 and 'fileColumns' not in value:
                snapshots.append(copy.deepcopy(value['pointers'][0]['snapshots']))
            active=value['pointers'][-1]
            store(process,value)
            self.assertIs(value['pointers'][-1],active)
            if 'fileColumns' in value:packed_at.append(len(ctx.native_inputs))
        with patch.object(boundary.Node,'GetRuntimeId',runtime),patch.object(ctx.module,'retain_native_menu_receipt',retain):
            value=ctx.run('new-hwp')
        self.assertEqual([x['count'] for x in ctx.native_inputs],[2,2])
        self.assertIn('fileColumns',value);self.assertNotIn('coreColumns',value)
        self.assertEqual((packed_at[0],packed_at[-1]),(1,2))
        wire=json.loads(menu._menu_bytes(value))
        self.assertLessEqual(len(menu._menu_bytes(wire))+1,menu.CAP)
        def replay(action):
            menu.require_native_menu_action(action,77,11,'new-hwp',source_admission=self.prepared.admission)
        replay(wire)
        archive._action_profiles_v4(wire,self.prepared.admission)
        observed=menu.source_core_action(wire)
        self.assertGreater(len(menu._menu_bytes(observed))+1,menu.CAP)
        self.assertTrue(menu._menu_bytes(observed['pointers'][0]['snapshots'])==menu._menu_bytes(snapshots[0]))
        self.assertEqual(observed['pointers'][1],wire['pointers'][1])
        for what in ('file','target','point','count','digest','alias','version','gesture'):
            bad=copy.deepcopy(wire)
            if what=='file':bad['pointers'][0]['snapshots'][0]['nativeReady']=True
            if what=='target':bad['pointers'][1]['snapshots'][1]['control']['enabled']=False
            if what=='point':bad['pointers'][1]['hits'][0]['point'][0]+=1
            if what=='count':bad['pointers'][1]['insertedInputs']=1
            if what=='version':bad['fileColumns']['version']=True
            if what=='gesture':bad['gesture']=True
            if what=='digest':bad['fileColumns']['sha256']='0'*64
            if what=='alias':bad['fileColumns']['fields'].append('control')
            with self.subTest(what=what),self.assertRaises(AssertionError):replay(bad)

    def test_local_compact_receipt_rejects_damaged_scope_order_and_oversize(self):
        m, _, action, original = self.acquire()
        def replay(value):
            m.require_native_menu_action(value,77,11,source_admission=self.prepared.admission)
        self.assertIn('coreColumns',action)
        for damage in ('version','bool','digest','plain','order','missing','excess','badTag','point','extra','different','invalid','lost','stale','float'):
            with self.subTest(damage=damage):
                a=copy.deepcopy(action)
                if damage=='version':a['coreColumns']['version']=2
                if damage=='bool':a['coreColumns']['version']=True
                if damage=='digest':a['coreColumns']['sha256']='f'*64
                if damage=='plain':a['coreSnapshots']=original
                if damage=='order':a['coreCommands'].reverse()
                if damage=='missing':del a['coreColumns']['data']
                if damage=='excess':a['unplanned']='x'*m.CAP
                if damage=='badTag':a['coreColumns']['data'][0]=True
                if damage=='point':a['pointUses'].pop()
                if damage=='extra':a['coreColumns']['extra']=1
                if damage=='invalid':a['menuObservation']=[]
                if damage=='lost':a['menuObservation']={}
                if damage=='stale':a['menuObservation']['stageCode']=22
                if damage=='float':a['menuObservation']['targetCode']=float(a['menuObservation']['targetCode'])
                if damage=='different':a['keys'][0]['before']['nativeReady']=True
                with self.assertRaises((AssertionError,ValueError,KeyError)):replay(a)

    def test_direct_source_replay_always_requires_the_actual_gate_with_no_local_point_uses(self):
        ctx = support._source_qualified_action_context(self, self.prepared.admission, self.selection)
        ctx.probe.uia.iuia.ElementFromPoint = ctx.boundary.from_point
        action=ctx.run('open-escape',True)
        self.assertEqual(action['pointUses'],[])
        replay=ctx.module.require_source_qualified_native_menu_action
        self.assertIs(replay(action,77,11,admission=self.prepared.admission),action)
        with self.assertRaises((ValueError,AssertionError)):
            replay(action,77,11,admission=None)
