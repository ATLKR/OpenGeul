"""Non-accepting native BOOL observation after a returned retained-self FALSE."""
import ctypes as C
import math
from types import SimpleNamespace

def _call_observation(code):
    return dict(callCode=code,setupComplete=0,providerObservedMask=0,providerVerifiedMask=0,
        remainingMicros=0,requestedMs=0,connectionReadbackMs=0,transactionReadbackMs=0,
        entered=0,completed=0,hresultObserved=0,hresultBits=0,boolObserved=0,boolBits=0,
        clockObservedMask=0,startedOffsetMicros=0,finishedOffsetMicros=0,
        elapsedKnown=0,elapsedMicros=0,clockClipped=0)


def collect(probe,left,right):
    # Bits: 1 original owner verified, 2 fresh timeout verified, 4 raw HRESULT,
    # 8 S_OK out BOOL, 16 original owner verified after the extra call.
    value=dict(schemaVersion=1,diagnosticOnly=1,acceptanceEligible=0,statusCode=0,
        phaseCode=0,observedMask=0,nativeAttempted=0,nativeReturned=0,
        hresultBits=0,outBoolBits=0)
    matrix=dict(schemaVersion=1,diagnosticOnly=1,acceptanceEligible=0,statusCode=0,
        phaseCode=0,knownMask=0,acquiredMask=0,pairAttemptMask=0,pairHresultMask=0,
        pairBoolMask=0,pairEqualMask=0,hresult0=0,hresult1=0,hresult2=0)
    value['freshMatrix']=matrix
    calls=[_call_observation(code)for code in range(1,5)]
    value['callObservations']=calls
    missing=object();saved=None
    class Halt(Exception):pass
    def require(condition):
        if not condition:raise Halt()
    try:
        # Normal/default runs have no creator/retained-HANDLE witness. Do not
        # manufacture those prerequisites or initialize an unused COM provider.
        if getattr(probe,'_native_point_profile',False) is not True:return value
        scope=getattr(probe,'_identity_scope',None);context=getattr(probe,'_menu_classification_context',None)
        refs=getattr(probe,'_identity_refs',None);handles=getattr(probe,'_point_source',None)
        creator=getattr(probe,'_provider_creator',None);client=getattr(probe,'provider_client',None)
        uia=getattr(probe,'_uia',None);interop=getattr(probe,'interop',None)
        require(type(scope) is dict and type(context) is tuple and len(context)==2
            and type(context[0]) is dict and callable(context[1]) and type(refs) is dict
            and 1<=len(refs)<=21 and left is right and any(right is ref for ref in refs.values())
            and type(handles) is dict and set(handles)=={'shellHandle','engineHandle'}
            and type(creator) is dict and set(creator)=={'threadId','mta'}
            and type(creator['threadId']) is int and creator['threadId']>0 and creator['mta'] is True
            and client is not None and uia is not None and uia.iuia is client and type(interop) is dict
            and not getattr(probe,'_provider_closed',False)
            and getattr(probe,'_diagnostic_sink',None) is None)
        comparison=interop.get('lastComparison');call=interop.get('lastCall');rows=interop.get('lastRoleComparisons')
        require(type(comparison) is dict and comparison.get('callReturned') is True
            and comparison.get('areSameObserved') is True and comparison.get('areSame') is False
            and comparison.get('returnTypeCode') in (1,2) and type(call) is dict
            and call.get('apiCode')==5 and call.get('calleeEntered') is True
            and call.get('callCompleted') is True and call.get('failed') is False and call.get('phaseCode')==4
            and type(rows) is list and 1<=len(rows)<=21 and type(rows[-1]) is dict
            and rows[-1].get('areSame') is False and rows[-1].get('samePythonObject') is True)
        priority=getattr(probe,'_native_point_profile_version',1)==4
        if priority:
            primary=comparison.get('nativeComparison')
            expected=dict(schemaVersion=1,abiVerified=1,sourceScopeUnchanged=1,actualCalls=1,
                callReturned=1,hresultObserved=1,hresult=0,boolObserved=1,boolBits=0)
            require(type(probe._native_point_profile_version) is int
                and left is refs.get('file') and rows[-1].get('roleCode')==1
                and type(rows[-1].get('roleCode')) is int and type(primary) is dict
                and primary.keys()==expected.keys()
                and all(type(primary[k]) is int and primary[k]==v for k,v in expected.items()))
            value['schemaVersion']=2
        binding=scope.get('binding');deadline=probe.deadline
        require(type(binding) is dict and set(binding)=={'document','parent','child','officePid'}
            and all(type(n) is int and 0<n<1<<64 for n in binding.values())
            and all(type(handles[k]) is int and 0<handles[k]<1<<64 for k in handles)
            and scope.get('version')==1 and all(type(scope.get(k)) is int and scope[k]>0 for k in
                ('shellPid','shellCreationTime','officeCreationTime'))
            and scope['shellPid']!=binding['officePid'] and scope['officeCreationTime']>=scope['shellCreationTime']
            and all(type(scope.get(k)) in (int,float) and math.isfinite(scope[k]) for k in ('startedAt','deadline'))
            and scope['startedAt']<deadline==scope['deadline']<=scope['startedAt']+5)
        keys=('version','binding','shellPid','shellCreationTime','officeCreationTime','startedAt','deadline')
        require(set(context[0])==set(keys) and all(context[0][k]==scope.get(k) for k in keys))
        anchor={k:(dict(binding) if k=='binding' else scope[k]) for k in keys}
        original_handles=dict(handles);original_creator=dict(creator);original_refs=tuple(refs.items())
        names=('_diagnostic_sink','_observed_call','_last_call_exception','provider_timeout_verified','last_foreground_snapshot')
        saved=[(name,vars(probe).get(name,missing)) for name in names]
        sink={};probe._diagnostic_sink=sink;probe._observed_call=None
        pending_clock=None
        def begin_call(index,now,timeout):
            nonlocal pending_clock
            row=calls[index]
            for target,source,limit in (
                    ('setupComplete','setupComplete',1),('providerObservedMask','observedMask',15),
                    ('providerVerifiedMask','verifiedMask',3),('remainingMicros','remainingMicros',5000000),
                    ('requestedMs','requestedMs',1250),('connectionReadbackMs','connectionReadbackMs',1250),
                    ('transactionReadbackMs','transactionReadbackMs',1250)):
                number=timeout.get(source)
                if type(number)is int and 0<=number<=limit:row[target]=number
            row.update(entered=1,clockObservedMask=1,
                startedOffsetMicros=int((now-anchor['startedAt'])*1000000))
            pending_clock=(row,now)
        def budget():
            nonlocal pending_clock
            now=probe.clock()
            # Reuse this existing clock read, never another provider query or
            # clock. The interval includes return bookkeeping; it is not a
            # measurement isolated to the SDK call. Missing endpoints stay unknown.
            if pending_clock is not None and pending_clock[0]['completed']:
                row,started=pending_clock;pending_clock=None
                if type(now)in(int,float) and math.isfinite(now):
                    offset=now-anchor['startedAt'];elapsed=now-started
                    row.update(clockObservedMask=row['clockObservedMask']|2,
                        finishedOffsetMicros=int(max(0,min(5,offset))*1000000),
                        clockClipped=int(not 0<=offset<=5 or not 0<=elapsed<=5))
                    if elapsed>=0:row.update(elapsedKnown=1,elapsedMicros=int(min(5,elapsed)*1000000))
            require(type(now) in (int,float) and math.isfinite(now)
                and probe.deadline==deadline and scope['startedAt']<=now<deadline
                and not probe._provider_pending() and not getattr(probe,'_provider_closed',False)
                and probe.provider_client is client and probe._uia is uia and uia.iuia is client
                and probe.interop is interop and probe._diagnostic_sink is sink
                and probe._identity_scope is scope and all(scope.get(k)==anchor[k] for k in keys)
                and probe._menu_classification_context is context and context[1] is probe._menu_classification_context[1]
                and all(context[0].get(k)==anchor[k] for k in keys)
                and probe._point_source is handles and handles==original_handles
                and probe._provider_creator is creator and creator==original_creator
                and probe._identity_refs is refs and len(refs)==len(original_refs)
                and all(refs.get(k) is old for k,old in original_refs))
            return now
        def owner():
            budget();require(probe._require_provider_creator()==dict(original_creator,sameThread=True));budget()
            context[1]();budget()
            shell=probe.process_snapshot(SimpleNamespace(_handle=handles['shellHandle']));budget()
            engine=probe.engine_snapshot(handles['engineHandle']);budget()
            for row,pid,birth,handle in (
                    (shell,scope['shellPid'],scope['shellCreationTime'],handles['shellHandle']),
                    (engine,binding['officePid'],scope['officeCreationTime'],handles['engineHandle'])):
                require(type(row) is dict and row.get('pid')==pid and row.get('creationTime')==birth
                    and row.get('handleValue')==handle and row.get('waitResult')==258)
            attachment=probe.attachment_snapshot(binding);budget()
            child=probe.window_snapshot(binding['child']);budget()
            require(type(attachment) is dict and attachment.get('valid') is True
                and type(child) is dict and (child.get('hwnd'),child.get('pid'),child.get('rootHwnd'))==
                    (binding['child'],binding['officePid'],binding['document'])
                and child.get('visible') is child.get('enabled') is True
                and type(child.get('threadId')) is int and child['threadId']>0
                and attachment['windows']['child']['threadId']==child['threadId'])
            foreground=probe.foreground();budget();require(foreground==binding['document'])
            return (shell,engine,attachment,child,foreground)
        value['phaseCode']=1;before=owner();value['observedMask']|=1
        from native_menu_msaa_hit import SdkAbi,_iid
        from comtypes import GUID,HRESULT
        from comtypes.automation import VARIANT
        library=probe._uia_library;legacy=library.IUIAutomationLegacyIAccessiblePattern
        method=next(item for item in vars(legacy)['_methods_'] if item.name=='GetIAccessible')
        accessible=method.argtypes[0]._type_.__com_interface__
        factory=getattr(C,'WINFUNCTYPE',None);require(factory is not None)
        sdk=SdkAbi(client_interface=library.IUIAutomation,element_interface=library.IUIAutomationElement,
            legacy_interface=legacy,accessible_interface=accessible,guid_type=GUID,hresult_type=HRESULT,
            variant_type=VARIANT,function_factory=factory)
        compiled=getattr(probe,'_native_point_profile_version',1)==4
        backend=probe._sdk_backend() if compiled else None
        backend_anchor=backend.snapshot() if compiled else None
        def compare_once(first,second,out):
            if not compiled:return sdk.call('compare',client,first,second,out)
            require(probe._sdk_backend() is backend and backend.snapshot()==backend_anchor)
            result=backend.compare(client,first,second,out)
            require(probe._sdk_backend() is backend and backend.snapshot()==backend_anchor)
            return result
        for pointer,expected in ((client,'client'),(left,'element'),(right,'element')):
            kind=type(pointer);interface=getattr(kind,'__com_interface__',None)
            require(issubclass(kind,C.c_void_p) and isinstance(interface,type)
                and any(_iid(base,expected) for base in interface.__mro__) and bool(C.cast(pointer,C.c_void_p).value))
        value['phaseCode']=2
        def native():
            require(owner()==before);now=budget()
            observed=probe._observed_call;timeout=observed.get('providerBudget') if type(observed) is dict else None
            require(type(timeout) is dict and timeout.get('setupComplete')==1
                and timeout.get('observedMask')==15 and timeout.get('verifiedMask')==3
                and type(timeout.get('requestedMs')) is int and 1<=timeout['requestedMs']<=1250
                and timeout.get('connectionReadbackMs')==timeout['requestedMs']==timeout.get('transactionReadbackMs')
                and 2*timeout['requestedMs']<(deadline-now)*1000 and probe.provider_timeout_verified is True)
            value['observedMask']|=2;out=C.c_int32()
            value['phaseCode']=3;value['nativeAttempted']=1
            begin_call(0,now,timeout)
            hr=compare_once(left,right,C.byref(out));calls[0]['completed']=1
            require(type(hr) is int and -(1<<31)<=hr<1<<31)
            value.update(nativeReturned=1,hresultBits=hr&0xffffffff);value['observedMask']|=4
            calls[0].update(hresultObserved=1,hresultBits=hr&0xffffffff)
            if hr==0:
                value.update(outBoolBits=out.value&0xffffffff);value['observedMask']|=8
                calls[0].update(boolObserved=1,boolBits=out.value&0xffffffff)
            return hr
        def retained_self():
            # Reuse the original wrapper without its client-creating path.
            probe._observed_call=probe._call_record(5)
            hr=probe._call(native)
            if priority:budget();require(hr==0)
            value['phaseCode']=4;require(owner()==before);budget()
            value['observedMask']|=16;value.update(statusCode=1,phaseCode=5)
        def fresh_matrix():
            try:
                from owned_native_menu import _comparison_proof
                from suite_window_activation import Point
                matrix['phaseCode']=1
                selection=getattr(probe,'source_selection',None)
                generation=getattr(probe,'_source_generation_binding',None)
                receipt=getattr(probe,'_source_input_receipt',None)
                require(probe._native_point_profile_version==4 and selection is not None
                    and probe._source_bound_selection is selection and type(generation) is dict
                    and generation==dict(binding,shellPid=scope['shellPid'],
                        shellCreationTime=scope['shellCreationTime'],engineCreationTime=scope['officeCreationTime'],
                        shellHandleValue=handles['shellHandle'],engineHandleValue=handles['engineHandle'])
                    and all(type(n)is int for n in generation.values())
                    and type(receipt) is dict and type(probe._source_input_use_code)is int
                    and probe._source_input_use_code==3)
                generation_anchor=dict(generation);scope_anchor=dict(scope,binding=dict(binding))
                def receipt_signature():
                    require(receipt['target']=='file' and receipt['clickCompleted'] is True
                        and all(type(receipt[k])is int for k in ('inputCallAttempts','requestedInputs','insertedInputs'))
                        and (receipt['inputCallAttempts'],receipt['requestedInputs'],receipt['insertedInputs'])==(1,2,2))
                    point=receipt['chosenPhysicalPoint'];snapshots=receipt['snapshots']
                    require(type(point)is list and len(point)==2
                        and all(type(n)is int and -(1<<31)<=n<1<<31 for n in point)
                        and type(snapshots)is list and len(snapshots)==3)
                    result=[]
                    for snapshot in snapshots:
                        require(type(snapshot)is dict and snapshot['binding']==binding)
                        proof=snapshot['identityProof']
                        anchor=_comparison_proof(proof,binding,scope['shellPid'],'file')
                        require(proof['scope']==scope_anchor)
                        control=snapshot['control'];rect=control['rectangle']
                        require(type(control['pid'])is int and control['pid']==binding['officePid']
                            and control['controlType']=='MenuItem' and type(rect)is list and len(rect)==4
                            and all(type(n)is int for n in rect)
                            and rect[0]<=point[0]<rect[2] and rect[1]<=point[1]<rect[3])
                        result.append((anchor,tuple(rect)))
                    return (tuple(point),tuple(result))
                receipt_anchor=receipt_signature();point=receipt_anchor[0]
                def source_budget():
                    now=budget()
                    require(probe.source_selection is selection and probe._source_bound_selection is selection
                        and probe._source_generation_binding is generation and generation==generation_anchor
                        and probe._identity_scope is scope and scope==scope_anchor
                        and probe._source_input_receipt is receipt and probe._source_input_use_code==3
                        and receipt_signature()==receipt_anchor)
                    return now
                def read(code,operation,*args):
                    source_budget();previous=probe._observed_call
                    probe._observed_call=probe._call_record(code)
                    try:result=probe._call(operation,*args)
                    finally:probe._observed_call=previous
                    source_budget();return result
                source_budget();require(owner()==before);source_budget();matrix['knownMask']|=1
                require(read(0,probe.user.WindowFromPhysicalPoint,Point(*point))==binding['child'])
                matrix['knownMask']|=2;matrix['phaseCode']=2
                first=read(4,client.ElementFromPoint,probe._point_type(*point));matrix['acquiredMask']|=1
                second=read(4,client.ElementFromPoint,probe._point_type(*point));matrix['acquiredMask']|=2
                root=read(1,client.ElementFromHandle,binding['child']);matrix['acquiredMask']|=4
                for element,expected_kind in ((first,(50011,)),(second,(50011,)),(root,(50032,50033))):
                    kind=type(element);interface=getattr(kind,'__com_interface__',None)
                    require(issubclass(kind,C.c_void_p) and isinstance(interface,type)
                        and any(_iid(base,'element')for base in interface.__mro__)
                        and bool(C.cast(element,C.c_void_p).value))
                    pid=read(8,lambda:element.CurrentProcessId);control=read(9,lambda:element.CurrentControlType)
                    require(type(pid)is type(control)is int and pid==binding['officePid'] and control in expected_kind)
                hwnd=read(7,lambda:root.CurrentNativeWindowHandle)
                require(type(hwnd)is int and -(1<<31)<=hwnd<1<<32
                    and (hwnd&0xffffffff if hwnd<0 else hwnd)==binding['child'])
                matrix['knownMask']|=4;matrix['phaseCode']=3
                pairs=((left,first),(first,second),(first,root))
                for index in ((1,2,0) if priority else (0,1,2)):
                    first_arg,second_arg=pairs[index]
                    def compare_pair():
                        now=source_budget();observed=probe._observed_call;timeout=observed.get('providerBudget')
                        require(type(observed)is dict and observed.get('apiCode')==5
                            and observed.get('phaseCode')==2 and observed.get('calleeEntered') is True
                            and type(timeout)is dict and timeout.get('setupComplete')==1
                            and timeout.get('observedMask')==15 and timeout.get('verifiedMask')==3
                            and type(timeout.get('requestedMs'))is int and 1<=timeout['requestedMs']<=1250
                            and timeout.get('connectionReadbackMs')==timeout['requestedMs']==timeout.get('transactionReadbackMs')
                            and 2*timeout['requestedMs']<(deadline-now)*1000 and probe.provider_timeout_verified is True)
                        timeout_anchor=dict(timeout)
                        out=C.c_int32();matrix['pairAttemptMask']|=1<<index
                        begin_call(index+1,now,timeout)
                        hr=compare_once(first_arg,second_arg,C.byref(out));calls[index+1]['completed']=1
                        require(type(hr)is int and -(1<<31)<=hr<1<<31)
                        matrix['pairHresultMask']|=1<<index;matrix['hresult'+str(index)]=hr&0xffffffff
                        calls[index+1].update(hresultObserved=1,hresultBits=hr&0xffffffff)
                        source_budget()
                        require(probe._observed_call is observed and observed.get('apiCode')==5
                            and observed.get('phaseCode')==2 and observed.get('calleeEntered') is True
                            and observed.get('providerBudget') is timeout and timeout.keys()==timeout_anchor.keys()
                            and all(type(timeout[k])is type(saved) and timeout[k]==saved for k,saved in timeout_anchor.items())
                            and probe.provider_timeout_verified is True and hr==0)
                        matrix['pairBoolMask']|=1<<index
                        calls[index+1].update(boolObserved=1,boolBits=out.value&0xffffffff)
                        if out.value:matrix['pairEqualMask']|=1<<index
                    read(5,compare_pair)
                matrix['phaseCode']=4;require(owner()==before);source_budget()
                matrix['knownMask']|=8;matrix.update(statusCode=1,phaseCode=5)
            except BaseException:matrix['statusCode']=2
        if priority:
            fresh_matrix()
            require(matrix['statusCode']==1)
            retained_self()
        else:
            retained_self()
            if value['observedMask']&8:fresh_matrix()
    except BaseException:
        value['statusCode']=2
    finally:
        if saved is not None:
            for name,old in saved:
                if old is missing:vars(probe).pop(name,None)
                else:setattr(probe,name,old)
    return value
