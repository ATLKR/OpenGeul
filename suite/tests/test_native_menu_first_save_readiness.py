"""Only a completed empty first Save query may wait after one File click."""
import copy
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import test_owned_native_menu as menu_fixtures
import test_native_menu_source_selection as source_fixtures


class VisibleSavePointReached(AssertionError):
    pass


class FirstSaveReadinessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = source_fixtures.SourceMenuSelectionTests(methodName='runTest')
        cls.source.setUp()
        cls.addClassCleanup(cls.source.doCleanups)
        cls.prepared = cls.source.prepared()
        cls.selection = cls.source.selected(cls.prepared)

    def fixture(self, *, empty=2, mutation=None, branch=None, point_error=None, invalid_count=None):
        owner = menu_fixtures.OwnedNativeMenuTests(methodName='runTest')
        self.addCleanup(owner.doCleanups)
        m, api, process, record, clock, boundary = owner.real_chrome_fixture()
        probe = boundary.probe
        root = self.prepared.admission.suite_root
        process.opengeul_suite_root = root
        process.args = [str(root/'OpenGeul.Office.exe')]
        process.opengeul_source_menu_selection = self.selection
        boundary.native.shell['image'] = str(root/'OpenGeul.Office.exe')
        boundary.native.engine.update(image=str(root/'Office/program/soffice.bin'), handleValue=9)
        probe.source_selection = self.selection
        probe._native_point_profile = probe._physical_file_refresh = True
        probe._native_point_profile_version = 4
        probe._native_identity_diagnostic = 0
        probe._msaa_lease = None
        probe._provider_started, probe._provider_closed = True, False
        probe.provider_client = probe.uia.iuia
        probe._same = boundary.compare
        keyboard=NS(deadline=clock()+5,send=boundary.send,release=lambda payload:len(payload),
            keyboard_snapshot=lambda thread:dict(targetLayout=0x04090409,currentThreadLayout=0x04090409,keysDown=[]))
        probe._keyboard=lambda:keyboard
        probe.close_provider = lambda: True
        probe.attachment_snapshot = lambda binding: dict(valid=True,
            binding=dict(binding), exported=[55,56], windows={
                'document': dict(hwnd=11,pid=77,threadId=7,rootHwnd=11),
                'parent': dict(hwnd=55,pid=77,threadId=7,rootHwnd=11),
                'child': dict(hwnd=56,pid=88,threadId=9,rootHwnd=11)})
        original_find = boundary.find
        trace = NS(save_queries=0, snapshots=0, sleeps=[], wait=None)
        trace.popup_scans=0
        original_window=probe.window_snapshot
        def window(hwnd):
            row=original_window(hwnd)
            if hwnd==99:row.update(rectangle=[20,50,260,480],iconic=False,cloaked=0)
            return row
        def enumerate_windows(thread,callback,param):
            self.assertEqual(thread,9)
            trace.popup_scans+=1
            return callback(99,param)
        def class_name(hwnd,name,count):
            self.assertEqual(hwnd,99)
            name.value='SALTMPSUBFRAME'
            return len(name.value)
        probe.window_snapshot=window
        probe.user.EnumThreadWindows=enumerate_windows
        probe.user.GetClassNameW=class_name
        probe.user.IsWindowVisible=lambda hwnd:int(hwnd==99 and boundary.native.opened)
        probe.user.GetWindowLongW=lambda hwnd,flag:0x94000000 if flag==-16 else 0x80
        original_snapshot=probe.snapshot
        def snapshot(*args,**kwargs):
            trace.snapshots+=1
            trace.wait=kwargs.get('_first_save')
            return original_snapshot(*args,**kwargs)
        probe.snapshot=snapshot
        def find(key, scope, condition):
            if branch == 'contrast' and key == 'bar' and boundary.native.opened:
                return NS(Length=0, GetElement=lambda index: None)
            if key == 'file' and boundary.native.opened:
                trace.save_queries += 1
                if invalid_count is not None and trace.save_queries==1:
                    return NS(Length=invalid_count,GetElement=lambda index:None)
                if branch == 'generic': raise m.NativeMenuPending('Synthetic generic pending')
                if branch == 'com': raise OSError('Synthetic provider failure')
                if branch == 'foreign-query':
                    raise m._EmptyMenuQuery(object(),object(),m.LABELS['save'],probe.interop['menuDiscovery'])
                if branch == 'retained' and trace.save_queries == 2:
                    return NS(Length=0, GetElement=lambda index: None)
                if trace.save_queries <= empty:
                    if mutation is not None: mutation(probe, process, record, clock)
                    return NS(Length=0, GetElement=lambda index: None)
            return original_find(key, scope, condition)
        boundary.find = find
        original_point = probe.point_snapshot
        def point(scope, physical, control):
            if control.element_info._element.key == 'save':
                if point_error is not None: raise point_error(m)
                raise VisibleSavePointReached('Existing Save point validation was reached')
            return original_point(scope, physical, control)
        probe.point_snapshot = point
        if branch=='stale':
            original_click=probe.click
            def stale_click(receipt):
                original_click(receipt)
                boundary.mode='stale'
            probe.click=stale_click
        def sleep(seconds):
            trace.sleeps.append(seconds)
            clock.pause(seconds)
        return m, api, process, record, clock, boundary, trace, sleep

    def invoke(self, fixture, operation='open-escape', *, command=False):
        import native_menu_source_selection as selected
        m, api, process, record, clock, boundary, trace, sleep = fixture
        error = None
        with patch.object(selected.time, 'monotonic', clock), patch.object(m.time, 'sleep', sleep):
            try:
                run=m.click_native_menu_action if command else m.inspect_native_menu
                run(api, process, 11, record, operation,
                    probe=boundary.probe, clock=clock)
            except BaseException as exc:
                error = exc
        return error

    def test_physical_file_click_waits_for_own_thread_popup_before_first_provider_query(self):
        fixture=self.fixture(empty=0)
        m,api,process,record,clock,boundary,trace,_=fixture
        probe=boundary.probe
        calls=[]
        probe.user.IsWindowVisible=lambda hwnd:int(trace.popup_scans>2)
        provider=probe.uia.iuia.ElementFromPoint
        def point(*args):
            if boundary.native.opened:
                calls.append(trace.popup_scans)
                if trace.popup_scans<3:raise TimeoutError
            return provider(*args)
        probe.uia.iuia.ElementFromPoint=point
        self.assertIs(type(self.invoke(fixture)),VisibleSavePointReached)
        self.assertEqual(trace.popup_scans,3)
        self.assertEqual(trace.sleeps,[.01,.01])
        self.assertTrue(calls and all(n==3 for n in calls))
        action,=record['nativeMenuActions']
        self.assertEqual(action['deadline'],action['startedAt']+5)
        self.assertEqual(len(action['pointers']),1)
        self.assertEqual(action['keys'],[])
        self.assertEqual(action['pointers'][0]['insertedInputs'],2)

    def test_first_physical_command_waits_for_exposure_but_never_retries_a_provider_failure(self):
        for command in ('open','save','saveAs'):
            with self.subTest(command=command):
                f=self.fixture(empty=0)
                probe,trace=f[5].probe,f[6]
                probe.user.IsWindowVisible=lambda hwnd:int(trace.popup_scans>1)
                point=probe.uia.iuia.ElementFromPoint
                calls=[]
                def provider(*args):
                    if f[5].native.opened:
                        calls.append(trace.popup_scans)
                        raise TimeoutError
                    return point(*args)
                probe.uia.iuia.ElementFromPoint=provider
                self.assertIs(type(self.invoke(f,command,command=True)),TimeoutError)
                self.assertEqual((trace.popup_scans,trace.sleeps,calls),(2,[.01],[2]))
                self.assertIsNone(trace.wait)
                action,=f[3]['nativeMenuActions']
                self.assertEqual(action['deadline'],action['startedAt']+5)
                self.assertEqual([(p['target'],p['insertedInputs']) for p in action['pointers']],[('file',2)])
                self.assertEqual(action['keys'],[])

    def test_each_command_checks_only_its_first_file_popup_target_before_discovery(self):
        for command in ('new-writer','new-calc','new-impress','new-draw','new-math','new-base',
                        'new-hwp','home','close','exit','printPreview'):
            with self.subTest(command=command):
                f=self.fixture(empty=0)
                probe,trace=f[5].probe,f[6]
                point=probe.uia.iuia.ElementFromPoint
                seen=[]
                def provider(*args):
                    if f[5].native.opened:
                        seen.append((trace.popup_scans,probe._active_target))
                        raise TimeoutError
                    return point(*args)
                probe.uia.iuia.ElementFromPoint=provider
                self.assertIs(type(self.invoke(f,command,command=True)),TimeoutError)
                expected='new' if command in ('new-writer','new-calc','new-impress','new-draw','new-math','new-base') else command
                self.assertEqual(seen,[(1,expected)])
                self.assertIsNone(trace.wait)
                action,=f[3]['nativeMenuActions']
                self.assertEqual([(p['target'],p['insertedInputs']) for p in action['pointers']],[('file',2)])
                self.assertEqual(action['keys'],[])
                self.assertFalse(action['success'])

    def test_command_does_not_gain_the_empty_query_retry_of_open_escape(self):
        f=self.fixture(empty=1)
        self.assertIsInstance(self.invoke(f,'save',command=True),AssertionError)
        self.assertEqual((f[6].popup_scans,f[6].save_queries,f[6].sleeps),(1,1,[]))
        self.assertIsNone(f[6].wait)
        self.assertEqual(len(f[3]['nativeMenuActions'][0]['pointers']),1)

    def test_command_must_stop_on_attachment_change_while_waiting_for_popup(self):
        f=self.fixture(empty=0)
        probe=f[5].probe
        def changed(hwnd):
            probe.attachment_snapshot=lambda binding:dict(valid=False)
            return 0
        probe.user.IsWindowVisible=changed
        self.assertIsInstance(self.invoke(f,'save',command=True),AssertionError)
        self.assertEqual((f[6].popup_scans,f[6].save_queries,f[6].sleeps),(1,0,[]))
        self.assertEqual(len(f[3]['nativeMenuActions'][0]['pointers']),1)

    def test_file_point_rejects_same_engine_sibling_before_move_or_click(self):
        # UIA still matches the retained handle-less File item. Only the
        # physical recipient changes after the separate header refresh.
        for changed_at in (1,2):
            with self.subTest(changed_at=changed_at):
                f=self.fixture(empty=0)
                probe=f[5].probe;original=probe.point_snapshot;calls=[]
                def observe(*args):
                    calls.append(1)
                    if len(calls)!=changed_at:return original(*args)
                    with patch.object(probe.user,'WindowFromPhysicalPoint',return_value=57):
                        return original(*args)
                probe.point_snapshot=observe
                self.assertIs(type(self.invoke(f)),AssertionError)
                action,=f[3]['nativeMenuActions']
                pointer,=action['pointers']
                hit=pointer['hits'][-1]
                self.assertEqual((hit['pid'],hit['rootHwnd'],hit['hitHwnd']),(88,11,57))
                self.assertEqual(action['binding']['child'],56)
                self.assertTrue(hit['withinControl'] and hit['uiaMatches'])
                self.assertEqual((len(calls),pointer.get('pointerMoveAttempts',0)),(changed_at,changed_at-1))
                self.assertEqual((pointer.get('inputCallAttempts',0),action['keys'],f[6].popup_scans),(0,[],0))
                self.assertFalse(action['success'])
                self.assertTrue(action['engineHandleReleased'] and action['providerClientReleased'])

    def test_no_popup_has_bounded_native_observations_and_cannot_reach_uia_or_resend(self):
        f=self.fixture(empty=0)
        f[5].probe.user.IsWindowVisible=lambda hwnd:0
        self.assertIsInstance(self.invoke(f),AssertionError)
        self.assertEqual((f[6].popup_scans,len(f[6].sleeps),f[6].save_queries),(101,100,0))
        a,=f[3]['nativeMenuActions']
        self.assertTrue(a['engineHandleReleased'] and a['providerClientReleased'])
        self.assertEqual((len(a['pointers']),a['keys']),(1,[]))
        self.assertEqual(a['filePopupFailureCounts'],dict(schemaVersion=1,diagnosticOnly=1,
            authority=0,acceptanceEligible=0,completedScans=101,enumeratedWindows=101,
            visibleWindows=0,visiblePopupClassMatches=0))

    def test_missing_popup_counts_existing_visible_class_checks_only(self):
        f=self.fixture(empty=0);user=f[5].probe.user;trace=f[6]
        checks=[]
        def windows(thread,callback,param):
            trace.popup_scans+=1
            return callback(99,param) and callback(100,param)
        def visible(hwnd):
            checks.append(1)
            return int(hwnd==100 and trace.popup_scans%2==1)
        def name(hwnd,buffer,size):
            checks.append(2)
            buffer.value='SYNTHETIC PRIVATE'
            return len(buffer.value)
        user.EnumThreadWindows=windows;user.IsWindowVisible=visible;user.GetClassNameW=name
        self.assertIs(type(self.invoke(f)),AssertionError)
        self.assertEqual(checks,[1,1,2,1,1]*50+[1,1,2])
        action,=f[3]['nativeMenuActions']
        self.assertEqual(action['filePopupFailureCounts'],dict(schemaVersion=1,diagnosticOnly=1,
            authority=0,acceptanceEligible=0,completedScans=101,enumeratedWindows=202,
            visibleWindows=51,visiblePopupClassMatches=0))
        self.assertFalse(action['success'])
        self.assertEqual((trace.save_queries,len(trace.sleeps),action['keys']),(0,100,[]))
        self.assertEqual([p['insertedInputs'] for p in action['pointers']],[2])
        self.assertEqual(action['deadline'],action['startedAt']+5)
        self.assertTrue(action['engineHandleReleased'] and action['providerClientReleased'])

    def test_wrong_popup_or_changed_scope_cannot_authorize_a_provider_read(self):
        for fault in ('wrongpid','wrongthread','ambiguous','foreignowner','style','covered','late',
                      'enumeration','duplicate','overflow','changed','drift','cloaked','callback'):
            with self.subTest(fault=fault):
                f=self.fixture(empty=0);probe=f[5].probe;user=probe.user
                original=user.EnumThreadWindows;pid=user.GetWindowThreadProcessId
                hit=user.WindowFromPhysicalPoint
                def enumerate_windows(thread,callback,param):
                    if fault=='enumeration':return 0
                    if fault=='duplicate':return callback(99,param) and callback(99,param)
                    if fault=='ambiguous':return callback(99,param) and callback(100,param)
                    if fault=='overflow':
                        for index in range(300):
                            if not callback(99+index,param):break
                        return 1
                    if fault=='late':f[4].pause(5)
                    if fault=='changed':probe._source_file_header=None
                    if fault=='callback':return callback(None,param) or 1
                    return original(thread,callback,param)
                def owner(hwnd,ptr):
                    tid=pid(hwnd,ptr)
                    if hwnd==99 and fault=='wrongpid':ptr._obj.value=111
                    if hwnd==99 and fault=='wrongthread':return 70
                    return tid
                user.EnumThreadWindows=enumerate_windows
                user.GetWindowThreadProcessId=owner
                if fault=='ambiguous':
                    user.IsWindowVisible=lambda hwnd:1
                    user.GetClassNameW=lambda hwnd,buf,cap:(setattr(buf,'value','SALTMPSUBFRAME') or 14)
                if fault=='foreignowner':user.GetWindow=lambda hwnd,flag:0
                if fault=='style':user.GetWindowLongW=lambda hwnd,flag:0
                if fault=='covered':user.WindowFromPhysicalPoint=lambda point:56 if point.y>=50 else hit(point)
                if fault=='cloaked':
                    original_window=probe.window_snapshot
                    probe.window_snapshot=lambda hwnd:dict(original_window(hwnd),cloaked=1) if hwnd==99 else original_window(hwnd)
                if fault=='drift':probe.foreground=lambda:88 if f[5].native.opened else 11
                self.assertIsInstance(self.invoke(f),AssertionError)
                self.assertEqual(f[6].save_queries,0)
                a,=f[3]['nativeMenuActions']
                self.assertEqual((len(a['pointers']),a['keys']),(1,[]))
                self.assertFalse(a['success'])
                self.assertNotIn('filePopupFailureCounts',a)

    def test_popup_ready_does_not_allow_retry_after_provider_timeout(self):
        f=self.fixture(empty=0);b=f[5];probe=b.probe
        point=probe.uia.iuia.ElementFromPoint
        calls=[]
        def timeout(*args):
            if b.native.opened:
                calls.append(1)
                raise TimeoutError
            return point(*args)
        probe.uia.iuia.ElementFromPoint=timeout
        self.assertIs(type(self.invoke(f)),TimeoutError)
        self.assertEqual((calls,f[6].popup_scans,f[6].sleeps),([1],1,[]))
        self.assertEqual(f[6].save_queries,0)

    def test_popup_enumeration_timeout_identifies_save_and_preserves_the_failed_call(self):
        f=self.fixture(empty=0);probe=f[5].probe
        original=probe.user.EnumThreadWindows
        def late(thread,callback,param):
            result=original(thread,callback,param)
            f[4].pause(5)
            return result
        probe.user.EnumThreadWindows=late
        self.assertIsInstance(self.invoke(f),AssertionError)
        self.assertEqual(f[6].save_queries,0)
        raw=probe.interop
        self.assertEqual(raw['preUiaWin32']['targetCode'],2)
        for key in ('lastCall','primaryFailureCall'):
            self.assertEqual(raw[key]['targetCode'],2)
            self.assertTrue(raw[key]['failed'])

    def test_popup_enumeration_timeout_identifies_open_command_before_any_provider_call(self):
        f=self.fixture(empty=0);probe=f[5].probe
        original=probe.user.EnumThreadWindows
        def late(thread,callback,param):
            result=original(thread,callback,param)
            f[4].pause(5)
            return result
        probe.user.EnumThreadWindows=late
        self.assertIsInstance(self.invoke(f,'open',command=True),AssertionError)
        self.assertEqual(f[6].save_queries,0)
        raw=probe.interop
        self.assertEqual(raw['preUiaWin32']['targetCode'],4)
        for key in ('lastCall','primaryFailureCall'):
            self.assertEqual(raw[key]['targetCode'],4)
            self.assertTrue(raw[key]['failed'])

    def test_actual_observe_snapshot_reaches_existing_point_after_empty_save_queries(self):
        fixture = self.fixture(empty=2)
        error = self.invoke(fixture)
        m, api, process, record, clock, boundary, trace, sleep = fixture
        self.assertIs(type(error), VisibleSavePointReached)
        # The fourth query is the unchanged fresh-target proof after discovery.
        self.assertEqual(trace.save_queries, 4)
        self.assertEqual(trace.sleeps, [.01,.01])
        action, = record['nativeMenuActions']
        self.assertEqual(len(action['pointers']), 1)
        self.assertEqual(action['pointers'][0]['insertedInputs'], 2)
        self.assertEqual(action['keys'], [])
        self.assertEqual(action['deadline'], action['startedAt']+5)
        self.assertTrue(action['engineHandleReleased'])
        self.assertTrue(action['providerClientReleased'])
        self.assertFalse(action['success'])

    def test_initial_plus_reobservations_have_a_fixed_101_query_cap(self):
        fixture = self.fixture(empty=1000)
        error = self.invoke(fixture)
        self.assertIsInstance(error, AssertionError)
        self.assertEqual(fixture[6].save_queries, 101)
        self.assertEqual(fixture[6].sleeps, [.01]*100)
        self.assertEqual(len(fixture[3]['nativeMenuActions'][0]['pointers']), 1)
        self.assertEqual(fixture[3]['nativeMenuActions'][0]['keys'], [])

    def test_popup_uses_fresh_file_not_retained_provider_for_geometry(self):
        for operation in ('open-escape', 'keyboard-escape'):
            with self.subTest(operation=operation):
                fixture = self.fixture(empty=0)
                boundary = fixture[5]
                pid = boundary.Node.CurrentProcessId.fget
                queried = []
                def get_pid(node):
                    if boundary.native.opened and node.key == 'file':
                        if node is boundary.probe._identity_refs['file']:
                            raise TimeoutError('Retained File getter blocked in popup')
                        queried.append(node)
                    return pid(node)
                boundary.Node.CurrentProcessId = property(get_pid)
                error = self.invoke(fixture, operation)
                self.assertIs(type(error), VisibleSavePointReached)
                self.assertTrue(queried)
                proof = boundary.probe.interop['graphRefresh']
                self.assertTrue(proof['fileEqualsRetained'] and proof['ownershipAfter'])
                self.assertEqual(fixture[6].sleeps, [])

    def test_header_refresh_accepts_only_a_tighter_point_deadline(self):
        for widen in (False, True):
            with self.subTest(widen=widen):
                completed = []
                def point(m):
                    probe = fixture[5].probe
                    original = probe.deadline
                    try:
                        probe.deadline = original+1 if widen else min(original,probe.clock()+1.5)
                        self.assertNotEqual(probe.deadline,original)
                        proof, fresh = probe._fresh_proof_with_refs('save')
                        completed.append((proof['scope']['deadline'], fresh['file'].key))
                    finally:
                        probe.deadline = original
                    return VisibleSavePointReached()
                fixture = self.fixture(empty=0, point_error=point)
                error = self.invoke(fixture)
                self.assertIs(type(error), AssertionError if widen else VisibleSavePointReached)
                self.assertEqual(completed, [] if widen else [(fixture[5].probe.deadline, 'file')])
                self.assertEqual(fixture[3]['nativeMenuActions'][0]['keys'], [])

    def test_live_header_mismatch_blocks_query_even_after_a_valid_click(self):
        for field, damage in (
                ('CurrentProcessId', 99), ('CurrentControlType', 50010),
                ('CurrentIsEnabled', False), ('CurrentIsOffscreen', True),
                ('CurrentBoundingRectangle', NS(left=12, top=5, right=84, bottom=40))):
            with self.subTest(field=field):
                fixture = self.fixture(empty=0)
                boundary = fixture[5]
                getter = getattr(boundary.Node, field).fget
                def read(node):
                    if (boundary.native.opened and node.key == 'file'
                            and node is not boundary.probe._identity_refs['file']):
                        return damage
                    return getter(node)
                setattr(boundary.Node, field, property(read))
                self.assertIs(type(self.invoke(fixture)), AssertionError)
                self.assertEqual(fixture[6].save_queries, 0)
                self.assertEqual(fixture[6].sleeps, [])
                self.assertEqual(fixture[3]['nativeMenuActions'][0]['keys'], [])

    def test_a_short_remaining_deadline_never_starts_another_observation(self):
        def late(probe, process, record, clock): clock.now=probe.deadline-.009
        fixture=self.fixture(empty=1000, mutation=late)
        self.assertIsInstance(self.invoke(fixture), AssertionError)
        self.assertEqual(fixture[6].save_queries, 1)
        self.assertEqual(len(fixture[6].sleeps), 1)
        self.assertGreater(fixture[6].sleeps[0], 0)
        self.assertLessEqual(fixture[6].sleeps[0], .00900000001)
        action=fixture[3]['nativeMenuActions'][0]
        self.assertEqual(action['deadline'], action['startedAt']+5)
        self.assertEqual(action['keys'], [])

    def test_popup_scan_fetches_only_role_and_visibility_together_and_rechecks_match(self):
        fixture = self.fixture(empty=0)
        m, _, _, _, _, boundary, trace, _ = fixture
        probe = boundary.probe
        root = boundary.Node('file')
        boundary.native.opened = True
        found = boundary.Node.FindAllBuildCache
        requests, live = [], []
        def scan(node, scope, condition, request):
            requests.append(request)
            self.assertEqual((scope, condition), (4, (30003, 50011)))
            result = found(node, scope, condition, request)
            for i in range(result.Length):
                result.GetElement(i).completed_scan = True
            return result
        boundary.Node.FindAllBuildCache = scan
        for key in ('CurrentIsOffscreen', 'CurrentControlType'):
            original = getattr(boundary.Node, key).fget
            def get(node, original=original):
                if getattr(node, 'completed_scan', False):
                    live.append(node.key)
                return original(node)
            setattr(boundary.Node, key, property(get))
        for _ in range(2):
            self.assertEqual(probe._find(root, 'save').key, 'save')
        self.assertEqual(live, ['save']*4)
        self.assertEqual(len(requests), 2)
        self.assertIsNot(requests[0], requests[1])
        self.assertEqual(trace.save_queries, 2)

    def test_cache_error_duplicate_or_stale_match_blocks_before_popup_input(self):
        for fault in ('request', 'duplicate', 'visibility', 'name', 'type', 'missing'):
            with self.subTest(fault=fault):
                fixture = self.fixture(empty=0)
                boundary = fixture[5]
                build = boundary.Node.FindAllBuildCache
                def scan(node, scope, condition, request):
                    if node.key == 'file' and fault == 'request':
                        raise TimeoutError('Synthetic cache failure')
                    result = build(node, scope, condition, request)
                    if node.key != 'file': return result
                    first = result.GetElement(0)
                    if fault == 'missing': del first.CachedControlType
                    if fault == 'duplicate': result.GetElement(1).key = 'save'
                    first.after_scan = True
                    return result
                boundary.Node.FindAllBuildCache = scan
                for field, fail, changed in (('CurrentName', 'name', 'Other'),
                                              ('CurrentControlType', 'type', 50010),
                                              ('CurrentIsOffscreen', 'visibility', True)):
                    original = getattr(boundary.Node, field).fget
                    def get(node, fail=fail, changed=changed, original=original):
                        if getattr(node, 'after_scan', False) and fault == fail:
                            if fail != 'name' or getattr(node, 'seen', False): return changed
                            node.seen = True
                        return original(node)
                    setattr(boundary.Node, field, property(get))
                error = self.invoke(fixture)
                self.assertIs(type(error), {'request':TimeoutError, 'missing':AttributeError}.get(fault, AssertionError))
                self.assertEqual(fixture[6].save_queries, int(fault != 'request'))
                self.assertEqual(fixture[6].sleeps, [])
                self.assertEqual(fixture[3]['nativeMenuActions'][0]['keys'], [])

    def test_other_pending_boundaries_and_provider_failures_are_terminal(self):
        for branch in ('generic','com','contrast','retained','foreign-query','stale'):
            with self.subTest(branch=branch):
                fixture=self.fixture(empty=0, branch=branch)
                self.assertIsNot(type(self.invoke(fixture)), VisibleSavePointReached)
                self.assertEqual(fixture[6].sleeps, [])
                self.assertEqual(fixture[3]['nativeMenuActions'][0]['keys'], [])
        fixture=self.fixture(empty=0, point_error=lambda m:m.NativeMenuPending('Synthetic later point query'))
        self.assertIsInstance(self.invoke(fixture), AssertionError)
        self.assertEqual(fixture[6].sleeps, [])

    def test_other_operations_cannot_use_the_wait(self):
        for operation in ('open-outside','keyboard-escape'):
            with self.subTest(operation=operation):
                fixture=self.fixture(empty=2)
                self.assertIsInstance(self.invoke(fixture,operation), AssertionError)
                self.assertEqual(fixture[6].save_queries,1)
                self.assertEqual(fixture[6].sleeps,[])

    def test_pending_query_state_mutation_is_terminal_without_restoring_it(self):
        def replace_attr(name):
            return lambda p,*args:setattr(p,name,object())
        def copy_attr(name):
            return lambda p,*args:setattr(p,name,copy.deepcopy(getattr(p,name)))
        mutations={
            'file':replace_attr('file_element'), 'bar':replace_attr('menu_bar_element'),
            'refs-replaced':lambda p,*args:setattr(p,'_identity_refs',dict(p._identity_refs)),
            'ref-file':lambda p,*args:p._identity_refs.update(file=object()),
            'ref-peer':lambda p,*args:p._identity_refs.update(peer=object()),
            'ref-contrast':lambda p,*args:p._identity_refs.update({'contrast-edit':object()}),
            'ref-keys':lambda p,*args:p._identity_refs.update(extra=object()),
            'control':replace_attr('current_control'),
            'control-element':lambda p,*args:setattr(p.current_control.element_info,'_element',object()),
            'scope':copy_attr('_identity_scope'),
            'scope-types':lambda p,*args:p._identity_scope.update(version=True),
            'context':lambda p,*args:setattr(p,'_menu_classification_context',
                (dict(p._menu_classification_context[0]),p._menu_classification_context[1])),
            'context-callback':lambda p,*args:setattr(p,'_menu_classification_context',
                (p._menu_classification_context[0],lambda:None)),
            'generation':copy_attr('_source_generation_binding'),
            'generation-value':lambda p,*args:p._source_generation_binding.update(engineCreationTime=201),
            'selection':replace_attr('source_selection'),
            'bound-selection':replace_attr('_source_bound_selection'),
            'process-selection':lambda p,process,*args:setattr(process,'opengeul_source_menu_selection',object()),
            'point-source':copy_attr('_point_source'),
            'point-sequence':lambda p,*args:setattr(p,'_point_sequence',1),
            'point-uses':lambda p,*args:p._source_point_uses.append({}),
            'point-uses-replaced':copy_attr('_source_point_uses'),
            'input-points':lambda p,*args:p._source_input_points.append({}),
            'input-points-replaced':copy_attr('_source_input_points'),
            'input-receipt':copy_attr('_source_input_receipt'),
            'input-code':lambda p,*args:setattr(p,'_source_input_use_code',4),
            'lease':lambda p,*args:setattr(p,'_msaa_lease',NS(pending=False)),
            'deadline':lambda p,*args:setattr(p,'deadline',p.deadline+.5),
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name):
                fixture=self.fixture(empty=2, mutation=mutate)
                self.assertIsInstance(self.invoke(fixture), AssertionError)
                self.assertEqual(fixture[6].save_queries,1)
                self.assertEqual(fixture[6].sleeps,[])
                self.assertEqual(fixture[3]['nativeMenuActions'][0]['keys'],[])

    def test_completed_query_marker_requires_exact_provenance_and_integer_fields(self):
        for damage in ({'schemaVersion':True},{'queryKindCode':1},{'targetCode':3},
                       {'visibleCount':False},{'extra':0}):
            with self.subTest(field=next(iter(damage))):
                def mutate(probe,*args):probe.interop['menuDiscovery'].update(damage)
                fixture=self.fixture(mutation=mutate)
                self.assertIsInstance(self.invoke(fixture),AssertionError)
                self.assertEqual(fixture[6].save_queries,1)
                self.assertEqual(fixture[6].sleeps,[])

    def test_a_new_global_lease_is_terminal_without_releasing_or_replacing_it(self):
        import native_menu_msaa_hit as hit
        lease=object()
        def mutate(*args):
            replacement=patch.object(hit,'pending_msaa_hit',return_value=lease)
            replacement.start();self.addCleanup(replacement.stop)
        fixture=self.fixture(mutation=mutate)
        self.assertIsInstance(self.invoke(fixture),AssertionError)
        self.assertIs(hit.pending_msaa_hit(),lease)
        self.assertEqual(fixture[6].save_queries,1)
        self.assertEqual(fixture[6].sleeps,[])

    def test_a_caught_reentrant_observation_still_stops_the_original_wait(self):
        holder={};nested=[]
        def mutate(probe,process,record,clock):
            wait=holder['fixture'][6].wait
            try:probe._source_snapshot_original(record['nativeMenuActions'][0]['binding'],'save',_first_save=wait)
            except AssertionError:nested.append(True)
        fixture=self.fixture(mutation=mutate);holder['fixture']=fixture
        self.assertIsInstance(self.invoke(fixture),AssertionError)
        self.assertEqual(nested,[True])
        self.assertEqual(fixture[6].save_queries,1)
        self.assertEqual(fixture[6].sleeps,[])

    def test_a_changed_scope_is_not_restored_on_failure(self):
        changed=[]
        def mutate(probe,*args):
            changed.append(probe._source_point_uses)
            probe._source_point_uses.append({})
        fixture=self.fixture(mutation=mutate)
        self.assertIsInstance(self.invoke(fixture),AssertionError)
        self.assertIs(fixture[5].probe._source_point_uses,changed[0])
        self.assertEqual(changed[0],[{}])
        self.assertEqual(fixture[6].sleeps,[])

    def test_action_binding_and_container_replacements_are_terminal(self):
        changes={
            'binding-types':lambda p,process,r,c:r['nativeMenuActions'][0]['binding'].update(document=11.),
            'binding-object':lambda p,process,r,c:r['nativeMenuActions'][0].update(binding=dict(r['nativeMenuActions'][0]['binding'])),
            'pointers-list':lambda p,process,r,c:r['nativeMenuActions'][0].update(pointers=list(r['nativeMenuActions'][0]['pointers'])),
            'keys-list':lambda p,process,r,c:r['nativeMenuActions'][0].update(keys=[]),
            'source-header':lambda p,process,r,c:r['nativeMenuActions'][0].update(sourceMenu=copy.deepcopy(r['nativeMenuActions'][0]['sourceMenu'])),
            'scope-receipt':lambda p,process,r,c:r['nativeMenuActions'][0].update(elementIdentityScope=copy.deepcopy(r['nativeMenuActions'][0]['elementIdentityScope'])),
            'process-pid-type':lambda p,process,r,c:setattr(process,'pid',77.),
            'process-handle-type':lambda p,process,r,c:setattr(process,'_handle',8.),
        }
        for name,change in changes.items():
            with self.subTest(field=name):
                fixture=self.fixture(mutation=change)
                error=self.invoke(fixture)
                self.assertIsNot(type(error),VisibleSavePointReached)
                self.assertEqual(fixture[6].save_queries,1)
                self.assertEqual(fixture[6].sleeps,[])

    def test_coercible_noninteger_provider_count_cannot_become_readiness(self):
        for count in (False,0.,'0'):
            with self.subTest(type=type(count).__name__):
                fixture=self.fixture(empty=0,invalid_count=count)
                self.assertIsNot(type(self.invoke(fixture)),VisibleSavePointReached)
                self.assertEqual(fixture[6].save_queries,1)
                self.assertEqual(fixture[6].sleeps,[])

    def test_windows_style_int_subclass_handle_remains_compatible(self):
        class RetainedHandle(int):pass
        fixture=self.fixture(empty=1)
        fixture[2]._handle=RetainedHandle(8)
        self.assertIs(type(self.invoke(fixture)),VisibleSavePointReached)
        self.assertEqual(fixture[6].sleeps,[.01])


if __name__ == '__main__':
    unittest.main()
