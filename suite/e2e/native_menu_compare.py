"""One typed profile-4 CompareElements call using the existing SDK ABI gate.

Borrowed references and the caller's timeout/source scope are retained. This
does not initialize COM, query interfaces, add references or retry a comparison.
Only S_OK authorizes reading BOOL; errors and late returns are never FALSE proof.
"""
import _thread
import ctypes as C
import math


def compare(probe,left,right,observation):
    value=dict(schemaVersion=1,abiVerified=0,sourceScopeUnchanged=0,actualCalls=0,
        callReturned=0,hresultObserved=0,hresult=0,boolObserved=0,boolBits=0)
    observation['nativeComparison']=value
    from native_menu_msaa_hit import SdkAbi,_iid
    from comtypes import GUID,HRESULT
    from comtypes.automation import VARIANT
    client=probe.provider_client;uia=probe._uia;library=probe._uia_library
    creator=probe._provider_creator;scope=probe._identity_scope
    generation=probe._source_generation_binding;handles=probe._point_source
    selection=probe.source_selection;context=probe._menu_classification_context
    deadline=probe.deadline;call=probe._observed_call
    backend=probe._sdk_backend();backend_anchor=backend.snapshot()
    scope_keys={'version','binding','shellPid','shellCreationTime','officeCreationTime','startedAt','deadline'}
    assert (probe._native_point_profile is True and type(probe._native_point_profile_version) is int
        and probe._native_point_profile_version==4 and type(probe._native_identity_diagnostic) is int
        and probe._native_identity_diagnostic==0
        and type(creator) is dict and set(creator)=={'threadId','mta'} and creator['mta'] is True
        and type(creator['threadId']) is int and creator['threadId']==_thread.get_native_id()
        and type(scope) is dict and type(scope.get('binding')) is dict
        and type(generation) is dict and type(handles) is dict
        and selection is not None and probe._source_bound_selection is selection
        and type(context) is tuple and len(context)==2 and type(context[0]) is dict and set(context[0])==scope_keys
        and callable(context[1]) and uia.iuia is client), 'Native comparison source unavailable'
    scope_copy=dict(scope,binding=dict(scope['binding']));generation_copy=dict(generation)
    handles_copy=dict(handles);creator_copy=dict(creator);context_copy=dict(context[0],binding=dict(context[0]['binding']))
    timeout=timeout_copy=None
    # Source-point measurement narrows the action budget to its 1.5-second
    # lifetime. Keep its original owner scope while allowing only a tighter
    # deadline; budget() still requires this captured deadline to stay fixed.
    assert (scope['startedAt']<deadline<=scope['deadline'] and scope['version']==1
        and all(context_copy[key]==scope_copy[key] for key in context_copy)
        and all(generation[key]==scope['binding'][key] for key in ('document','parent','child','officePid'))
        and (generation['shellPid'],generation['shellCreationTime'],generation['engineCreationTime'])==
            (scope['shellPid'],scope['shellCreationTime'],scope['officeCreationTime'])
        and handles==dict(shellHandle=generation['shellHandleValue'],engineHandle=generation['engineHandleValue'])), 'Native comparison source differs'
    def budget():
        now=probe.clock()
        assert (type(now) in (int,float) and math.isfinite(now) and scope['startedAt']<=now<deadline
            and probe.deadline==deadline and probe.provider_client is client and probe._uia is uia
            and uia.iuia is client and probe._uia_library is library
            and not probe._provider_closed and not probe._provider_pending()
            and probe._provider_creator is creator and creator==creator_copy
            and creator['threadId']==_thread.get_native_id()
            and probe._identity_scope is scope and scope==scope_copy
            and probe._source_generation_binding is generation and generation==generation_copy
            and probe._point_source is handles and handles==handles_copy
            and probe.source_selection is selection and probe._source_bound_selection is selection
            and probe._menu_classification_context is context and context[0]==context_copy
            and probe._observed_call is call and type(call) is dict and call.get('apiCode')==5
            and probe._sdk_backend() is backend and backend.snapshot()==backend_anchor
            and call.get('phaseCode')==2 and call.get('calleeEntered') is True
            and (timeout is None or call.get('providerBudget') is timeout
                and timeout.keys()==timeout_copy.keys()
                and all(type(timeout[key]) is type(saved) and timeout[key]==saved for key,saved in timeout_copy.items())
                and probe.provider_timeout_verified is True)), 'Native comparison scope or deadline changed'
        return now
    budget()
    legacy=library.IUIAutomationLegacyIAccessiblePattern
    methods=[item for item in vars(legacy)['_methods_'] if item.name=='GetIAccessible']
    assert len(methods)==1, 'Native comparison accessible ABI unavailable'
    accessible=methods[0].argtypes[0]._type_.__com_interface__
    factory=getattr(C,'WINFUNCTYPE',None)
    assert factory is not None, 'Native comparison calling convention unavailable'
    sdk=SdkAbi(client_interface=library.IUIAutomation,element_interface=library.IUIAutomationElement,
        legacy_interface=legacy,accessible_interface=accessible,guid_type=GUID,hresult_type=HRESULT,
        variant_type=VARIANT,function_factory=factory)
    for pointer,expected in ((client,'client'),(left,'element'),(right,'element')):
        kind=type(pointer);interface=getattr(kind,'__com_interface__',None)
        assert (issubclass(kind,C.c_void_p) and isinstance(interface,type)
            and any(_iid(base,expected) for base in interface.__mro__)
            and bool(C.cast(pointer,C.c_void_p).value)), 'Native comparison borrowed interface differs'
    value['abiVerified']=1;now=budget();timeout=call.get('providerBudget')
    assert (type(timeout) is dict and timeout.get('setupComplete')==1
        and timeout.get('observedMask')==15 and timeout.get('verifiedMask')==3
        and type(timeout.get('requestedMs')) is int and 1<=timeout['requestedMs']<=1250
        and timeout.get('connectionReadbackMs')==timeout['requestedMs']==timeout.get('transactionReadbackMs')
        and 2*timeout['requestedMs']<(deadline-now)*1000 and probe.provider_timeout_verified is True), 'Native comparison timeout not verified'
    timeout_copy=dict(timeout)
    out=C.c_int32();value['actualCalls']=1
    # SdkAbi above remains the generated declaration gate. Only the original
    # provider invocation is replaced by the compiler's WinSDK typed call.
    hr=backend.compare(client,left,right,C.byref(out))
    assert type(hr) is int and -(1<<31)<=hr<1<<31, 'Native comparison HRESULT invalid'
    value.update(callReturned=1,hresultObserved=1,hresult=hr)
    budget();value['sourceScopeUnchanged']=1
    if hr!=0:
        error=AssertionError('Native UIA comparison did not return S_OK');error.hresult=hr
        raise error from None
    value.update(boolObserved=1,boolBits=out.value&0xffffffff)
    return bool(out.value)
