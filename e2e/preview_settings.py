"""Configure genuine print-preview controls; never mutate internal browser state."""
from __future__ import annotations
import json,time
from pathlib import Path
from uia_snapshot import snapshot_descendants
from print_focus import _node
from preview_policy import dropdown_index,option_index,validate_settings

_SETTING_SECONDS=30
_TIMEOUT='Print preview setting did not reach the requested state'

def wait(read,seconds=_SETTING_SECONDS):
    return _wait_until(read,time.monotonic()+seconds)

def _wait_until(read,end):
    while time.monotonic()<end:
        value=read()
        # A UIA read started in time can return after the deadline.
        remaining=end-time.monotonic()
        if remaining<=0:break
        if value is not None and value is not False:return value
        time.sleep(min(.15,remaining))
    raise AssertionError(_TIMEOUT)

def rows(preview):
    controls=snapshot_descendants(preview);nodes=[]
    for c in controls:
        node=_node(c)
        if node['type']=='ComboBox':
            p=c.parent()
            for _ in range(4):
                if p.element_info.control_type=='Group' and p.window_text() in ('Paper size','Margins'):
                    node['group']=p.window_text();break
                p=p.parent()
        nodes.append(node)
    return controls,nodes

def dropdown(preview,label,pids):
    controls,nodes=rows(preview);i=dropdown_index(nodes,label,pids)
    return controls[i] if i is not None else None

def selected(control,label):
    name=control.window_text()
    if control.element_info.control_type=='Button':return name.removeprefix(label+' ')
    return control.iface_value.CurrentValue

def activate_option(choice,focus):
    """Commit by native input; SelectionItem alone did not commit on WebView2 153."""
    if not choice.is_visible():
        focus.check(choice,'option-scroll')
        choice.iface_scroll_item.ScrollIntoView()
    wait(lambda:choice.is_visible() and choice.is_enabled())
    focus.check(choice,'option-click',physical=True)
    choice.click_input()
    focus.read(focus.preview,'option-after-click')

def configure_preview(preview,pids,folder:Path|None=None,*,focus):
    if preview.window_text()!='Print' or preview.class_name()!='RootView' or preview.process_id() not in pids:
        raise AssertionError('Cannot configure a foreign print preview')
    more=[c for c in snapshot_descendants(preview,control_type='Button') if c.window_text()=='More settings' and c.is_enabled()]
    if len(more)>1:raise AssertionError('Ambiguous More settings action')
    if more:
        focus.prepare(more[0],'more-settings-expand')
        from pywinauto.uia_defines import NoPatternInterfaceError
        try:pattern=more[0].iface_expand_collapse
        except NoPatternInterfaceError:pattern=None
        if pattern is not None:pattern.Expand()
        else:more[0].iface_invoke.Invoke()
        focus.read(preview,'more-settings-after-expand')
    state={}
    def retain_settings():
        if folder:
            _,nodes=rows(preview)
            (folder/'preview-settings.json').write_text(json.dumps({'requested':state,'controls':nodes},ensure_ascii=False,indent=2),encoding='utf-8')
    try:
        for label,value,key in (('Paper size','A4','paper'),('Margins','None','margins')):
            target=wait(lambda:dropdown(preview,label,pids))
            before=selected(target,label);state[key+'Before']=before;state[key+'RecoveryCount']=0
            if before!=value:
                binding=focus.target_binding(target);recovered=False
                focus.prepare(target,key+'-expand')
                target.iface_expand_collapse.Expand()
                focus.read(target,key+'-after-expand')
                # Conditional recovery runs inside the option poll, on its original clock.
                option_end=time.monotonic()+_SETTING_SECONDS
                def check_deadline():
                    if time.monotonic()>=option_end:raise AssertionError(_TIMEOUT)
                def option():
                    nonlocal recovered
                    focus.read(preview,key+'-option-read')
                    controls,nodes=rows(preview);target_index=dropdown_index(nodes,label,pids)
                    if target_index is None:return None
                    current=controls[target_index]
                    foreign=focus.foreign_foreground(current,binding)
                    state[key+'ForeignForeground']=foreign
                    i=option_index(nodes,value,pids)
                    if i is not None:return controls[i]
                    expanded=current.iface_expand_collapse.CurrentExpandCollapseState
                    state[key+'LatestExpandState']=expanded if type(expanded)is int and 0<=expanded<=3 else None
                    if not recovered and foreign and type(expanded)is int and expanded==0:
                        check_deadline()
                        recovered=True;state[key+'RecoveryCount']=1
                        focus.prepare(current,key+'-collapsed-focus-recovery',binding=binding,check_deadline=check_deadline)
                        expand=current.iface_expand_collapse.Expand
                        check_deadline()
                        expand()
                        focus.read(current,key+'-after-recovery')
                    return None
                choice=_wait_until(option,option_end);state[key+'Option']=_node(choice)
                activate_option(choice,focus)
            # Count only the existing readback, without retaining arbitrary UIA values.
            pending=state['commitPending']=dict(settingCode=1 if key=='paper' else 2,
                missingCount=0,unchangedCount=0,otherCount=0)
            def committed():
                current=dropdown(preview,label,pids)
                if current is None:
                    pending['missingCount']+=1
                    return False
                observed=selected(current,label)
                if observed==value:return True
                pending['unchangedCount' if observed==before else 'otherCount']+=1
                return False
            wait(committed)
            del state['commitPending']
            state[key]=value
        actual=[c for c in snapshot_descendants(preview,control_type='RadioButton') if c.window_text()=='Actual size' and c.is_enabled() and c.process_id() in pids]
        if len(actual)!=1:raise AssertionError('Actual size choice is not unique')
        if not actual[0].iface_selection_item.CurrentIsSelected:
            focus.prepare(actual[0],'actual-size-select')
            actual[0].iface_selection_item.Select()
            focus.read(preview,'actual-size-after-select')
        state['actualSize']=bool(actual[0].iface_selection_item.CurrentIsSelected)
        validate_settings(state)
    except BaseException:
        try:retain_settings()
        except BaseException:pass  # A second failure cannot replace the original one.
        raise
    retain_settings()
    return state
