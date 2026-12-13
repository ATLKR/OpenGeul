"""Fake UNO command boundaries; these tests do not prove native GUI behavior."""
import importlib
from pathlib import Path
from types import SimpleNamespace as NS
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'worker'))


class CalcSaveTests(unittest.TestCase):
    def setUp(self):
        self.reset_boundary()

    def reset_boundary(self):
        self.api = importlib.import_module('calc_save')
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name).resolve()
        self.path = self.folder / 'Original space 한글.xlsx'
        self.target = self.folder / 'Selected.xlsx'
        self.calls = []
        self.url = self.path.as_uri()
        self.filter = 'Calc MS Excel 2007 XML'
        self.values = {'WarnAlienFormat': True, 'AlwaysSaveAs': True}
        self.config = NS(getPropertyValue=lambda n: self.values[n],
            setPropertyValue=lambda n, v: self.values.__setitem__(n, v),
            commitChanges=lambda: self.calls.append(('config-commit',)))
        self.controller = NS()
        self.peer = NS(getWindowHandle=lambda *a: 456)
        self.frame = NS(getController=lambda: self.controller, getContainerWindow=lambda: self.peer,
            activate=lambda: self.calls.append(('activate',)), isActive=lambda: True,
            queryDispatch=lambda *a: self.fail('The intercepted frame must not be queried'))
        self.document = NS(getCurrentController=lambda: self.controller,
            supportsService=lambda n: n == self.api.CALC_SERVICE,
            getURL=lambda: self.url, hasLocation=lambda: bool(self.url), isReadonly=lambda: False,
            getArgs=lambda: (NS(Name='FilterName', Value=self.filter),), isModified=lambda: False,
            store=lambda: self.fail('Native Save is the sole persistence operation'),
            storeAsURL=lambda *a: self.fail('Native SaveAs is the sole persistence operation'))
        self.controller.getModel = lambda: self.document
        self.controller.getFrame = lambda: self.frame
        self.dispatch = NS(dispatchWithNotification=lambda *a: self.fail('Helper must marshal notification'))
        def query_native(url, target, flags):
            self.assertEqual('.uno:', url.Protocol)
            self.assertIn(url.Path, ('Save', 'SaveAs'))
            self.assertEqual(url.Complete, url.Protocol + url.Path)
            return self.calls.append(('query-native', (url, target, flags))) or self.dispatch
        self.controller.queryDispatch = query_native
        self.result = NS(State=1, Result=True)
        def execute(provider, command, target, flags, props):
            self.calls.append(('execute', provider, command, target, flags, {p.Name:p.Value for p in props}))
            if self.effect: self.effect()
            return self.result
        self.effect = None
        self.helper = NS(executeDispatch=execute)
        def create(name, context):
            if name.endswith('ConfigurationProvider'):
                return NS(createInstanceWithArguments=lambda *a: self.config)
            if name.endswith('DispatchHelper'): return self.helper
            if name.endswith('FilterFactory'): return NS(getByName=lambda name:(NS(Name='Flags',Value=3),))
            self.fail('Unexpected service ' + name)
        self.context = NS(ServiceManager=NS(createInstanceWithContext=create))
        from urllib.parse import urlsplit
        from urllib import request
        self.uno = NS(createUnoStruct=lambda n:NS(),
            fileUrlToSystemPath=lambda url: request.url2pathname(urlsplit(url).path))
        self.desktop=NS(getFrames=lambda:NS(getCount=lambda:1,getByIndex=lambda i:self.frame))
        self.frame.getCreator=lambda:self.desktop
        self.backend = NS(desktop=self.desktop,document=self.document, frame=self.frame, peer=self.peer, context=self.context,
            interceptor=object(),
            uno=self.uno, process=NS(poll=lambda:None),
            window_api=NS(validate_child=lambda c,p:self.calls.append(('validate-child',c,p))),
            _property=lambda n,v:NS(Name=n,Value=v))
        self.abort = object()
        self.patcher = patch.object(self.api, 'make_interaction_handler', return_value=self.abort)
        self.patcher.start(); self.addCleanup(self.patcher.stop)

    def transaction(self):
        return self.api.CalcSaveTransaction(self.backend, {'xlsx':self.filter,'ods':'calc8'}, self.path, 123, 456)

    def executed(self): return [c for c in self.calls if c[0]=='execute']

    def returned_view(self):
        previous = self.controller
        self.controller = NS(getFrame=lambda:self.frame, getModel=lambda:self.document,
            supportsService=lambda name:name == 'com.sun.star.sheet.SpreadsheetView',
            getImplementationName=lambda:'ScTabViewObj', queryDispatch=previous.queryDispatch)
        return self.controller

    def test_save_and_save_as_after_native_view_return_use_the_new_sheet_view_only(self):
        for save_as in (False, True):
            with self.subTest(save_as=save_as):
                self.reset_boundary()
                save = self.transaction()
                original = self.controller
                editor = self.returned_view()
                original.queryDispatch = lambda *a:self.fail('Disposed view was reused')
                if save_as:
                    self.effect = lambda:setattr(self, 'url', self.target.as_uri())
                    save.save(self.target, self.filter)
                else:
                    save.save(None, None)
                self.assertEqual(self.target if save_as else self.path, save.path)
                self.assertEqual(1, len(self.executed()))
                self.assertIs(self.executed()[0][1], editor)
                self.assertEqual(1, self.calls.count(('config-commit',)))

    def test_changed_view_requires_the_original_attachment_and_a_calc_editor(self):
        for fault in ('preview','service','foreignFrame','foreignModel','container','process',
                      'desktop','interceptor','child','policy','changeDuringCheck','changedLocation','filter'):
            with self.subTest(fault=fault):
                self.reset_boundary()
                save = self.transaction()
                editor = self.returned_view()
                if fault=='preview':editor.getImplementationName=lambda:'Preview'
                if fault=='service':editor.supportsService=lambda n:False
                if fault=='foreignFrame':editor.getFrame=lambda:object()
                if fault=='foreignModel':editor.getModel=lambda:object()
                if fault=='container':self.frame.getContainerWindow=lambda:object()
                if fault=='process':self.backend.process=NS(poll=lambda:None)
                if fault=='desktop':self.backend.desktop=NS(getFrames=self.desktop.getFrames)
                if fault=='interceptor':self.backend.interceptor=object()
                if fault=='child':self.peer.getWindowHandle=lambda *a:789
                if fault=='policy':self.values['AlwaysSaveAs']=True
                if fault=='changeDuringCheck':editor.supportsService=lambda n:bool(self.returned_view())
                if fault=='changedLocation':self.url=self.target.as_uri()
                if fault=='filter':self.filter='different'
                with self.assertRaises(self.api.WorkerError):save.save(self.target,'Calc MS Excel 2007 XML')
                self.assertEqual([],self.executed())
                self.assertEqual(1,self.calls.count(('config-commit',)))
                self.assertEqual(self.path,save.path)

    def test_command_pins_one_returned_editor_across_activation_query_and_dispatch(self):
        for phase in ('activate','query','dispatch'):
            with self.subTest(phase=phase):
                self.reset_boundary()
                save=self.transaction()
                editor=self.returned_view()
                if phase=='activate':self.frame.activate=self.returned_view
                if phase=='query':editor.queryDispatch=lambda *a:self.returned_view() and self.dispatch
                if phase=='dispatch':self.effect=self.returned_view
                with self.assertRaises(self.api.WorkerError):save.save(None,None)
                self.assertEqual(int(phase=='dispatch'),len(self.executed()))
                self.assertEqual(self.path,save.path)

    def test_returned_editor_keeps_autodetected_input_filter_until_verified_save_as(self):
        input_filter = 'Calc Office Open XML'
        export_filter = self.filter
        self.filter = input_filter
        save = self.api.CalcSaveTransaction(self.backend, {'xlsx':export_filter}, self.path, 123, 456)
        self.returned_view()
        with self.assertRaises(self.api.WorkerError):
            save.save(None, None)
        self.assertEqual([],self.executed())
        self.result = NS(State=0,Result=False)
        with self.assertRaises(self.api.WorkerError):
            save.save(self.target, export_filter)
        self.assertEqual(1,len(self.executed()))
        self.assertEqual(self.path,save.path)
        self.result = NS(State=1,Result=True)
        def complete():
            self.url = self.target.as_uri()
            self.filter = export_filter
        self.effect = complete
        save.save(self.target, export_filter)
        self.effect = None
        self.returned_view()
        save.save(None, None)
        self.assertEqual(self.target,save.path)
        self.assertEqual(['.uno:SaveAs','.uno:SaveAs','.uno:Save'],[x[2] for x in self.executed()])

    def test_returned_editor_requires_win32_attachment_through_save_confirmation(self):
        from native_windows import WindowApi
        from session import DocumentSession
        for save_as in (False,True):
            for fault in ('none','destroyed','reparented'):
                with self.subTest(save_as=save_as,fault=fault):
                    self.reset_boundary()
                    # Keep the UNO peer and its reported HWND unchanged. Exercise the
                    # real WindowApi validation with only the two user32 calls faked.
                    window=NS(live=True,parent=123)
                    api=object.__new__(WindowApi)
                    api.is_window=lambda child:child==456 and window.live
                    api.get_parent=lambda child:window.parent
                    self.backend.window_api=api
                    save=self.transaction()
                    editor=self.returned_view()
                    self.backend.save=save.save
                    self.backend.status=lambda:dict(modified=False,title='Calc')
                    session=DocumentSession(self.folder,{'calc':{'filters':save.filters}})
                    session.state='attached';session.module='calc';session.path=self.path;session.backend=self.backend
                    def modified():
                        if fault=='destroyed':window.live=False
                        if fault=='reparented':window.parent=789
                        return False
                    self.document.isModified=modified
                    args={}
                    if save_as:
                        self.effect=lambda:setattr(self,'url',self.target.as_uri())
                        args=dict(path=str(self.target),filter=self.filter)
                    if fault=='none':
                        reply=session.dispatch('save',args)
                        self.assertEqual(str(self.target if save_as else self.path),reply['path'])
                    else:
                        with self.assertRaises(self.api.WorkerError) as caught:
                            session.dispatch('save',args)
                        self.assertEqual('save_failed',caught.exception.code)
                        self.assertEqual('embedding_failed',caught.exception.__cause__.code)
                        self.assertEqual((self.path,self.path),(session.path,save.path))
                    self.assertEqual('attached',session.state)
                    self.assertFalse(save.saving)
                    self.assertEqual(1,len(self.executed()))
                    self.assertIs(self.executed()[0][1],editor)

    def test_fixture_paths_follow_validated_canonical_directory_contract(self):
        canonical=Path(self.temp.name)/'canonical-directory'
        with patch.object(Path,'resolve',return_value=canonical):
            self.reset_boundary()
        self.assertEqual(canonical,self.path.parent)
        self.assertEqual(canonical,self.target.parent)

    def test_fake_uno_decoder_uses_native_windows_drive_url_conversion(self):
        import nturl2path
        from urllib import request
        url='file:///D:/OpenGeul%20case/%ED%95%9C%EA%B8%80.xlsx'
        with patch.object(request,'url2pathname',nturl2path.url2pathname):
            self.assertEqual('D:\\OpenGeul case\\한글.xlsx',self.uno.fileUrlToSystemPath(url))

    def test_backend_calc_save_routes_to_transaction_without_store(self):
        native=importlib.import_module('native'); backend=native.UnoBackend(self.folder)
        backend.module_factory='private:factory/scalc'
        backend.document=self.document
        backend.calc_save=NS(save=lambda p,f:self.calls.append(('calc-save',p,f)))
        backend.save(None,None)
        self.assertIn(('calc-save',None,None),self.calls)

    def test_attach_captures_calc_transaction_before_revealing_owned_editor(self):
        native=importlib.import_module('native');calls=[];services_seen=[];listeners=[]
        queue=NS(addCallback=lambda *a:self.fail('Registration must not queue a view action'))
        class Transaction:
            def _service(transaction,name):
                self.assertIs(value,transaction)
                self.assertEqual('com.sun.star.awt.AsyncCallback',name)
                services_seen.append(name);return queue
        value=Transaction()
        peer=NS(setProperty=lambda *a:None,getProperty=lambda n:'OpenGeul Calc',
            setPosSize=lambda *a:None,setVisible=lambda v:calls.append('visible'),getWindowHandle=lambda *a:456)
        frame=NS(initialize=lambda p:None,setName=lambda n:None,
            registerDispatchProviderInterceptor=lambda i:None,activate=lambda:calls.append('activate'))
        from test_worker import native_menu_boundary
        interceptor=native_menu_boundary(frame,peer,self.document,'scalc')
        desktop=NS(getFrames=lambda:NS(append=lambda f:None),loadComponentFromURL=lambda *a:self.document)
        services={'com.sun.star.frame.Desktop':desktop,'com.sun.star.frame.Frame':frame,
            'com.sun.star.awt.Toolkit':NS(createSystemChild=lambda *a:peer)}
        context=NS(ServiceManager=NS(createInstanceWithContext=lambda n,c:services[n]))
        windows=NS(validate_parent=lambda h:None,validate_child=lambda c,p:calls.append('validated'))
        backend=native.UnoBackend(self.folder,window_api=windows,uno_loader=lambda:NS(
            Any=lambda kind,value:value,createUnoStruct=lambda n:NS()),connector=lambda *a:context)
        backend._start_runtime=lambda:None
        backend._isolate_legacy_style_controls=lambda *a:None;backend._bootstrap_ui=lambda *a:None
        module=dict(factory='private:factory/scalc',displayName='OpenGeul Calc',filters={'xlsx':self.filter})
        def capture(*args):
            calls.append('capture');self.assertIs(backend,args[0]);self.assertIs(self.document,backend.document)
            self.assertEqual((module['filters'],self.path,123,456),args[1:]);return value
        def register(listener):
            self.assertEqual(['validated','capture','visible','activate'],calls)
            listeners.append(listener)
        self.document.addDocumentEventListener=register
        interfaces={'unohelper':NS(Base=type('Base',(),{})),
            'com.sun.star.document':NS(XDocumentEventListener=type('Listener',(),{})),
            'com.sun.star.awt':NS(XCallback=type('Callback',(),{}))}
        with patch.object(native,'make_interceptor',return_value=interceptor), \
                patch.object(native,'make_interaction_handler',return_value=object()), \
                patch.object(self.api,'CalcSaveTransaction',side_effect=capture), \
                patch.dict(sys.modules,interfaces):
            backend.attach(123,module,640,480,self.path)
        self.assertIs(value,backend.calc_save)
        self.assertEqual(['validated','capture','visible','activate'],calls)
        self.assertEqual(['com.sun.star.awt.AsyncCallback'],services_seen)
        self.assertEqual(1,len(listeners));self.assertIs(queue,listeners[0].queue)

    def test_confirmed_backend_cleanup_releases_retained_calc_controller(self):
        native=importlib.import_module('native');backend=native.UnoBackend(self.folder)
        backend.calc_save=object();backend.cleanup()
        self.assertIsNone(backend.calc_save)

    def test_current_save_uses_retained_controller_main_thread_and_one_native_operation(self):
        save = self.transaction(); save.save(None, None)
        self.assertEqual({'WarnAlienFormat':False,'AlwaysSaveAs':False},self.values)
        self.assertEqual(1,len(self.executed()))
        _,provider,command,target,flags,args=self.executed()[0]
        self.assertIs(provider,self.controller)
        self.assertEqual(('.uno:Save','_self',0),(command,target,flags))
        self.assertIs(args['DontTerminateEdit'],False)
        self.assertIs(args['OnMainThread'],True)
        self.assertIs(args['InteractionHandler'],self.abort)
        self.assertNotIn('URL',args);self.assertNotIn('FilterName',args)
        self.assertIs(save.path,self.path)

    def test_save_as_uses_only_selected_url_filter_and_advances_after_success(self):
        save=self.transaction();self.effect=lambda:setattr(self,'url',self.target.as_uri())
        save.save(self.target,self.filter)
        row=self.executed()[0];self.assertEqual('.uno:SaveAs',row[2])
        self.assertEqual(self.target.as_uri(),row[5]['URL']);self.assertEqual(self.filter,row[5]['FilterName'])
        self.assertIs(row[5]['Overwrite'],True);self.assertNotIn('SaveTo',row[5])
        self.assertEqual(self.target,save.path)

    def test_native_cross_format_save_as_updates_descriptor_before_next_save(self):
        target=self.target.with_suffix('.ods');save=self.transaction()
        self.effect=lambda:(setattr(self,'url',target.as_uri()),setattr(self,'filter','calc8'))
        save.save(target,'calc8');self.effect=None;save.save(None,None)
        self.assertEqual(['.uno:SaveAs','.uno:Save'],[r[2] for r in self.executed()])
        self.assertEqual(target,save.path)

    def test_effective_config_failure_stops_initialization_without_native_write(self):
        self.config.setPropertyValue=lambda n,v:None
        with self.assertRaises(self.api.WorkerError):self.transaction()
        self.assertEqual([],self.executed())

    def test_reentrant_save_is_rejected_without_a_second_native_operation(self):
        save=self.transaction();rejected=[]
        def nested():
            with self.assertRaises(self.api.WorkerError):save.save(None,None)
            rejected.append(True)
        self.effect=nested;save.save(None,None)
        self.assertEqual([True],rejected);self.assertEqual(1,len(self.executed()))

    def test_active_owned_frame_must_survive_native_transaction(self):
        save=self.transaction();self.effect=lambda:setattr(self.frame,'isActive',lambda:False)
        with self.assertRaises(self.api.WorkerError):save.save(None,None)
        self.assertEqual(1,len(self.executed()))

    def test_false_unknown_empty_or_untyped_native_result_is_failure_without_fallback(self):
        for result in [None, NS(State=0,Result=True),NS(State=2,Result=True),NS(State=1,Result=False),
                       NS(State=1,Result=1),NS(State=1,Result='true'),NS(State=True,Result=True),NS(State=1)]:
            with self.subTest(result=result):
                save=self.transaction();self.result=result;self.calls.clear()
                with self.assertRaises(self.api.WorkerError):save.save(None,None)
                self.assertEqual(1,len(self.executed()));self.assertEqual(self.path,save.path)

    def test_cancelled_save_as_keeps_original_owned_path_and_model(self):
        save=self.transaction();self.result=NS(State=0,Result=False)
        with self.assertRaises(self.api.WorkerError):save.save(self.target,self.filter)
        self.assertEqual(self.path,save.path);self.assertIs(self.document,self.backend.document)
        self.assertEqual(1,len(self.executed()))

    def test_wrong_controller_frame_peer_or_native_child_fails_before_dispatch(self):
        mutations=[lambda:setattr(self.document,'getCurrentController',lambda:object()),
            lambda:setattr(self.controller,'getModel',lambda:object()),
            lambda:setattr(self.controller,'getFrame',lambda:object()),
            lambda:setattr(self.frame,'getController',lambda:object()),
            lambda:setattr(self.frame,'getContainerWindow',lambda:object()),
            lambda:setattr(self.peer,'getWindowHandle',lambda *a:999),
            lambda:setattr(self.backend.process,'poll',lambda:1),
            lambda:setattr(self.frame,'getCreator',lambda:object()),
            lambda:setattr(self.desktop,'getFrames',lambda:NS(getCount=lambda:0))]
        for mutate in mutations:
            with self.subTest(mutate=mutate):
                self.reset_boundary();save=self.transaction();mutate()
                with self.assertRaises(self.api.WorkerError):save.save(None,None)
                self.assertEqual([],self.executed())

    def test_changed_effective_policy_current_url_readonly_or_filter_fails_before_dispatch(self):
        changes=[lambda:self.values.update(WarnAlienFormat=True),lambda:self.values.update(AlwaysSaveAs=True),
            lambda:setattr(self,'url',self.target.as_uri()),lambda:setattr(self.document,'isReadonly',lambda:True),
            lambda:setattr(self,'filter','foreign-filter'),lambda:setattr(self,'url','file://server/share/other.xlsx')]
        for change in changes:
            with self.subTest(change=change):
                self.reset_boundary();save=self.transaction();change()
                with self.assertRaises(self.api.WorkerError):save.save(None,None)
                self.assertEqual([],self.executed())

    def test_native_dispatch_disposal_or_missing_notification_fails_without_storage_fallback(self):
        save=self.transaction();self.dispatch=NS(dispatch=lambda *a:None)
        with self.assertRaises(self.api.WorkerError):save.save(None,None)
        self.assertEqual([],self.executed())

    def test_failed_postconditions_never_advance_owned_path_or_retry(self):
        for effect in [lambda:None,lambda:setattr(self.document,'getCurrentController',lambda:object()),
                       lambda:setattr(self.document,'isModified',lambda:True)]:
            with self.subTest(effect=effect):
                self.reset_boundary();save=self.transaction();self.effect=effect
                with self.assertRaises(self.api.WorkerError):save.save(self.target,self.filter)
                self.assertEqual(self.path,save.path);self.assertEqual(1,len(self.executed()))

    def test_wrong_native_filter_after_success_does_not_advance_owned_path(self):
        save=self.transaction()
        self.effect=lambda:(setattr(self,'url',self.target.as_uri()),setattr(self,'filter','foreign-filter'))
        with self.assertRaises(self.api.WorkerError):save.save(self.target,self.filter)
        self.assertEqual(self.path,save.path);self.assertEqual(1,len(self.executed()))

    def test_session_failed_native_save_as_preserves_attached_original_path(self):
        from session import DocumentSession
        save=self.transaction();self.backend.save=save.save;self.result=NS(State=0,Result=False)
        session=DocumentSession(self.folder,{'calc':{'filters':{'xlsx':self.filter}}})
        session.state='attached';session.module='calc';session.path=self.path;session.backend=self.backend
        with self.assertRaises(self.api.WorkerError) as caught:
            session.dispatch('save',{'path':str(self.target),'filter':self.filter})
        self.assertEqual('save_failed',caught.exception.code)
        self.assertEqual('attached',session.state);self.assertEqual(self.path,session.path)
        self.assertIs(self.backend,session.backend);self.assertEqual(1,len(self.executed()))

    def test_new_document_requires_suite_selected_destination(self):
        self.url='';save=self.api.CalcSaveTransaction(self.backend,{'xlsx':self.filter},None,123,456)
        with self.assertRaises(self.api.WorkerError):save.save(None,None)
        self.assertEqual([],self.executed())

    def test_selected_extension_and_filter_must_match_even_at_native_boundary(self):
        save=self.transaction()
        for path,filter_name in [(self.target,'calc8'),(self.target.with_suffix('.bad'),self.filter)]:
            with self.subTest(path=path),self.assertRaises(self.api.WorkerError):save.save(path,filter_name)
        self.assertEqual([],self.executed())


if __name__=='__main__':unittest.main()
