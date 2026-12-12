"""Select real Windows controls; never a search field or hidden legacy control."""
import hashlib
import time

from ui_contract import canonical_local_path

def bind_dialog(desktop, pid):
    """Freeze the exact HWND before a following same-class TaskDialog can appear."""
    selected = desktop.window(class_name='#32770', process=pid)
    selected.wait('visible', timeout=20)
    actual = selected.wrapper_object()
    if actual.process_id() != pid or actual.class_name() != '#32770':
        raise ValueError('Native dialog ownership changed before binding')
    return desktop.window(handle=actual.handle)


def filename_control(controls):
    candidates=[control for control in controls
        if control.class_name()=='Edit' and control.is_visible() and control.is_enabled()
        and control.parent().class_name()=='ComboBox']
    if len(candidates)!=1:
        raise ValueError(f'Expected exactly one visible filename edit; found {len(candidates)}')
    return candidates[0]


def explorer_window_binding(probe, hwnd, pid, process_record, *, expected=None, diagnostic=None):
    """Hold the actual Explorer PID/thread/HWND through move, input and cleanup."""
    report = diagnostic if diagnostic is not None else {}
    report['stage'] = 'explorer-process'
    probe.verify_process(pid, process_record)
    report['stage'] = 'explorer-window'
    window = probe.window(hwnd)
    report['window'] = window
    if (window['hwnd'] != hwnd or window['root'] != hwnd or window['pid'] != pid
            or type(window['tid']) is not int or window['tid'] <= 0
            or window['cls'] not in ('CabinetWClass', 'ExploreWClass')
            or not window['visible'] or not window['enabled']):
        raise AssertionError('Explorer selection window ownership is unavailable')
    if expected is not None and window != expected:
        raise AssertionError('Owned Explorer window identity changed')
    return window


def explorer_item_binding(probe, hwnd, pid, process_record, item, *, viewport, expected=None, window_expected=None, diagnostic=None):
    """Read and bind an owned physical item point before any selection input."""
    report = diagnostic if diagnostic is not None else {}
    window = explorer_window_binding(probe, hwnd, pid, process_record, expected=window_expected, diagnostic=report)
    report['stage'] = 'explorer-item'
    if item.process_id() != pid or not item.is_visible() or not item.is_enabled():
        raise AssertionError('Explorer selection item is not owned and ready')
    runtime_id = tuple(item.element_info.element.GetRuntimeId())
    if not runtime_id or len(runtime_id) > 64 or any(type(value) is not int for value in runtime_id):
        raise AssertionError('Explorer selection item runtime identity is unavailable')
    rect = item.rectangle()
    bounds = [rect.left, rect.top, rect.right, rect.bottom]
    if any(type(value) is not int for value in bounds) or rect.right <= rect.left or rect.bottom <= rect.top:
        raise AssertionError('Explorer selection item has no actual bounds')
    # Explorer's UIA row can extend beyond a resized window. Its full midpoint
    # can hit the editor even while Explorer owns the foreground. Use only the
    # live intersection with this exact owned Win32 window's client rectangle.
    if (viewport.handle != hwnd or viewport.process_id() != pid
            or viewport.class_name() != window['cls']):
        raise AssertionError('Explorer viewport is not the bound owned window')
    client = viewport.client_rect()
    raw_client = [client.left, client.top, client.right, client.bottom]
    if (any(type(value) is not int for value in raw_client)
            or client.right <= client.left or client.bottom <= client.top):
        raise AssertionError('Explorer viewport has no actual client bounds')
    left, top = viewport.client_to_screen((client.left, client.top))
    right, bottom = viewport.client_to_screen((client.right, client.bottom))
    viewport_bounds = [left, top, right, bottom]
    if any(type(value) is not int for value in viewport_bounds) or right <= left or bottom <= top:
        raise AssertionError('Explorer viewport screen bounds are invalid')
    visible = [max(rect.left, left), max(rect.top, top), min(rect.right, right), min(rect.bottom, bottom)]
    report.update({'itemRuntimeId': list(runtime_id), 'itemBounds': bounds,
                   'viewportBounds': viewport_bounds, 'visibleItemBounds': visible})
    if visible[2] <= visible[0] or visible[3] <= visible[1]:
        raise AssertionError('Owned Explorer item has no visible client intersection')
    point = ((visible[0]+visible[2])//2, (visible[1]+visible[3])//2)
    report['point'] = list(point)
    report['stage'] = 'explorer-point'
    hit = probe.window(probe.hit(point))
    foreground = probe.foreground()
    report.update({'hit': hit, 'foreground': foreground})
    if (hit['root'] != hwnd or hit['pid'] != pid or type(hit['tid']) is not int
            or hit['tid'] <= 0 or not hit['visible'] or not hit['enabled'] or foreground != hwnd):
        raise AssertionError('Physical Explorer selection point or foreground is not owned')
    record = {'window': window, 'itemRuntimeId': list(runtime_id), 'itemBounds': bounds,
              'viewportBounds': viewport_bounds, 'visibleItemBounds': visible,
              'point': list(point), 'hit': hit, 'foreground': foreground}
    if expected is not None and record != expected:
        raise AssertionError('Explorer selection ownership changed before physical input')
    report['stage'] = 'explorer-selection-bound'
    return record


def physical_explorer_selection(probe, hwnd, pid, process_record, item, click, *, viewport, window_expected=None, diagnostic=None):
    """One real mouse click, only after two matching live ownership observations."""
    first = explorer_item_binding(probe, hwnd, pid, process_record, item, viewport=viewport, window_expected=window_expected, diagnostic=diagnostic)
    explorer_item_binding(probe, hwnd, pid, process_record, item, viewport=viewport, expected=first, diagnostic=diagnostic)
    if diagnostic is not None: diagnostic['selectionInputAttempted'] = True
    click(tuple(first['point']))
    if diagnostic is not None: diagnostic['selectionInputCompleted'] = True
    return first


def require_explorer_selection(row, target, hwnd, *, diagnostic=None):
    """Read one actual Shell selected path; aliases cannot change ownership."""
    report = diagnostic if diagnostic is not None else {}
    report['stage'] = 'explorer-selection-readback'
    target = canonical_local_path(target)
    if not target.is_file():
        raise AssertionError('Explorer target is not an actual owned file')
    selected = row.get('selected') if isinstance(row, dict) else None
    report['selectedCount'] = len(selected) if isinstance(selected, list) else None
    report['selected'] = []
    if isinstance(selected, list) and len(selected) <= 100:
        for raw in selected[:4]:
            owned = False
            if isinstance(raw, str) and len(raw) <= 2048:
                try:
                    owned = canonical_local_path(raw).is_relative_to(target.parent)
                except (ValueError, OSError):
                    pass
            if owned:
                report['selected'].append({'owned': True, 'raw': raw})
            else:
                data = raw.encode('utf-8', errors='replace') if isinstance(raw, str) else b''
                report['selected'].append({'owned': False, 'characters': len(raw) if isinstance(raw, str) else None,
                                           'sha256': hashlib.sha256(data).hexdigest()})
    if not isinstance(row, dict) or type(row.get('hwnd')) is not int or row['hwnd'] != hwnd:
        raise AssertionError('Explorer selection readback is from another window')
    try:
        folder_matched = canonical_local_path(row.get('path')) == target.parent
    except (ValueError, OSError):
        folder_matched = False
    report['folderMatched'] = folder_matched
    if not folder_matched or not isinstance(selected, list) or len(selected) != 1:
        raise AssertionError('Explorer selection is not exactly one owned fixture path')
    try:
        matched = canonical_local_path(selected[0]) == target
    except (ValueError, OSError):
        matched = False
    if not matched:
        raise AssertionError('Explorer selection is not the exact owned fixture path')
    report['stage'] = 'explorer-selected-owned'
    return row


def dismiss_error_dialog(pid: int, *, locale_code=1, purpose='open') -> str:
    """Read the actual TaskDialog text through its HWND, then dismiss it physically."""
    from driver import native_public_text_for_locale
    if type(purpose) is not str or purpose != 'open':
        raise AssertionError('Unknown source-defined native error purpose')
    prefix = native_public_text_for_locale(locale_code, 'openErrorAlertPrefix')
    from pywinauto import Desktop
    dialog=bind_dialog(Desktop(backend='win32'), pid)
    # Win32 exposes the button but not the DirectUI message. UIA root enumeration
    # can omit the dialog, but its verified HWND exposes the accessible text.
    accessible=Desktop(backend='uia').window(handle=dialog.handle)
    message='\n'.join(control.window_text() for control in accessible.descendants(control_type='Text')
                      if control.window_text())
    if not message.startswith(prefix):
        raise AssertionError(f'Expected the native file-open error, got {message!r}')
    buttons=[control for control in dialog.descendants(class_name='Button')
             if control.is_visible() and control.is_enabled()
             and control.window_text().replace('&','').strip() in ('OK','확인')]
    if len(buttons)!=1:
        raise AssertionError(f'Expected one visible native error confirmation button; found {len(buttons)}')
    dialog.set_focus()
    buttons[0].click_input()
    dialog.wait_not('visible',timeout=20)
    return message



_INFORMATION_BUTTON_KEYS=frozenset(('index','controlId','hwnd','pid','visible','enabled',
    'hwndMatches','pidMatches','rootMatches','nativeReady','nativeClassMatches','failed'))
_INFORMATION_FAILURE_KEYS=frozenset(('schemaVersion','stageCode','expectedHwnd','expectedPid','selectedCount',
    'buttonCount','truncated','collectionFailed','elapsedMs','processMatches','dialogMatches',
    'foregroundHwnd','foregroundMatches','buttons'))


def information_button_failure(error):
    """Return only the closed numeric failure schema, never arbitrary attributes."""
    try:
        value=getattr(error,'_opengeul_information_buttons',None)
        if type(value)is not dict or set(value)!=_INFORMATION_FAILURE_KEYS:return None
        if any(type(v)is not int or not -1<=v<2**64 for k,v in value.items() if k!='buttons'):return None
        if value['schemaVersion']!=1 or value['stageCode']!=1:return None
        if not 0<=value['elapsedMs']<2**32 or not 0<=value['foregroundHwnd']<2**64:return None
        if not 0<value['expectedHwnd']<2**64 or not 0<value['expectedPid']<2**32:return None
        if not -1<=value['selectedCount']<=2**31-1 or not -1<=value['buttonCount']<=2**31-1:return None
        if any(value[k] not in (-1,0,1) for k in ('processMatches','dialogMatches','foregroundMatches')):return None
        if any(value[k] not in (0,1) for k in ('truncated','collectionFailed')):return None
        rows=value['buttons']
        if type(rows)is not list or len(rows)>64:return None
        for index,row in enumerate(rows):
            if type(row)is not dict or set(row)!=_INFORMATION_BUTTON_KEYS:return None
            if any(type(v)is not int or not -2**31<=v<2**64 for v in row.values()):return None
            if row['index']!=index or not -2**31<=row['controlId']<2**31:return None
            if not 0<=row['hwnd']<2**64 or not 0<=row['pid']<2**32 or not 0<=row['failed']<=31:return None
            if any(row[k] not in (-1,0,1) for k in ('visible','enabled','hwndMatches','pidMatches',
                    'rootMatches','nativeReady','nativeClassMatches')):return None
        if value['buttonCount']!=-1 and len(rows)>value['buttonCount']:return None
        return {**value,'buttons':[dict(row) for row in rows]}
    except Exception:return None


def _information_button_inventory(probe, controls, hwnd, pid, process_record, window, selected):
    """Failure-only, one second/64 Button metadata observations; no text or input."""
    started=time.monotonic();deadline=started+1.
    value=dict(schemaVersion=1,stageCode=1,expectedHwnd=hwnd,expectedPid=pid,selectedCount=selected,
        buttonCount=-1,truncated=0,collectionFailed=0,elapsedMs=0,processMatches=-1,dialogMatches=-1,
        foregroundHwnd=0,foregroundMatches=-1,buttons=[])
    try:
        probe.verify_process(pid,process_record);value['processMatches']=1
        value['dialogMatches']=int(probe.window(hwnd)==window)
        foreground=probe.foreground()
        if type(foreground)is int and 0<=foreground<2**64:
            value['foregroundHwnd']=foreground;value['foregroundMatches']=int(foreground==hwnd)
        else:value['collectionFailed']=1
    except Exception:value['collectionFailed']=1
    if type(controls) not in (list,tuple):value['collectionFailed']=1
    else:
        value['buttonCount']=len(controls);value['truncated']=int(len(controls)>64)
        for index,control in enumerate(controls[:64]):
            if time.monotonic()>=deadline:value['truncated']=1;break
            row=dict(index=index,controlId=0,hwnd=0,pid=0,visible=-1,enabled=-1,
                hwndMatches=-1,pidMatches=-1,rootMatches=-1,nativeReady=-1,nativeClassMatches=-1,failed=0)
            for field,query,low,high,code in (
                ('controlId',control.control_id,-2**31,2**31,1),
                ('hwnd',lambda:control.handle,1,2**64,2),
                ('pid',control.process_id,1,2**32,4)):
                try:
                    result=query()
                    if type(result)is not int or not low<=result<high:raise ValueError()
                    row[field]=result
                except Exception:row['failed']|=code
            for field,query in (('visible',control.is_visible),('enabled',control.is_enabled)):
                try:
                    result=query()
                    if type(result)not in (bool,int) or result not in (0,1):raise ValueError()
                    row[field]=int(result)
                except Exception:row['failed']|=8
            if row['hwnd']:
                try:
                    native=probe.window(row['hwnd'])
                    row.update(hwndMatches=int(native['hwnd']==row['hwnd']),
                        pidMatches=int(native['pid']==pid and row['pid']==pid),
                        rootMatches=int(native['root']==hwnd),nativeClassMatches=int(native['cls']=='Button'),
                        nativeReady=int(bool(native['visible']) and bool(native['enabled'])))
                except Exception:row['failed']|=16
            value['buttons'].append(row)
            if row['failed']:value['collectionFailed']=1
    value['elapsedMs']=max(0,int((time.monotonic()-started)*1000))
    return value


def _attach_information_button_failure(error, probe, controls, hwnd, pid, process_record, window, selected):
    try:
        value=_information_button_inventory(probe,controls,hwnd,pid,process_record,window,selected)
        error._opengeul_information_buttons=value
        if information_button_failure(error)is None:del error._opengeul_information_buttons
    except Exception:pass  # Diagnostic collection cannot replace the original failure.


def information_dialog_binding(probe, dialog, accessible, pid, process_record, message, *, expected=None, operation=None, locale_code=1):
    """Bind one exact public native message and its actual confirmation point."""
    recent_empty = type(operation) is str and operation == 'file:open-recent-empty'
    from driver import native_public_text_for_locale
    if operation is not None and not recent_empty or recent_empty and message != native_public_text_for_locale(locale_code, 'noRecentAlert'):
        raise AssertionError('Unknown source-defined native information operation')
    probe.verify_process(pid, process_record)
    hwnd = dialog.handle
    window = probe.window(hwnd)
    if (window['hwnd'] != hwnd or window['root'] != hwnd or window['pid'] != pid
            or type(window['tid']) is not int or window['tid'] <= 0 or window['cls'] != '#32770'
            or not window['visible'] or not window['enabled']
            or dialog.process_id() != pid or dialog.class_name() != '#32770'
            or accessible.handle != hwnd or accessible.process_id() != pid):
        raise AssertionError('Native information dialog is not the held owned window')
    if not isinstance(message, str) or not message or len(message) > 2048:
        raise AssertionError('Expected native information text must be bounded and exact')
    owner = None
    if recent_empty:
        # HOP's empty-recent alert uses dialog 2.7's default Ok configuration.
        # Its title is source productName; GWL_ID is not TaskDialog's result ID.
        if dialog.window_text() != 'OpenGeul' or not window['owners']:
            raise AssertionError('Recent-empty TaskDialog title or owner is not source-defined')
        owner = probe.window(window['owners'][0])
        if (owner['hwnd'] != window['owners'][0] or owner['root'] != owner['hwnd']
            or owner['pid'] != pid or type(owner['tid']) is not int or owner['tid'] <= 0
            or owner['cls'] not in ('Tauri Window', 'Chrome_WidgetWin_1') or not owner['visible']
            or owner['owners'] != window['owners'][1:]):
            raise AssertionError('Recent-empty TaskDialog owner is not the original native editor')
    from uia_snapshot import snapshot_descendants
    texts = snapshot_descendants(accessible, control_type='Text')
    if len(texts) > 128:
        raise AssertionError('Native information text inventory exceeds its bound')
    matching = [text for text in texts if text.is_visible() and text.process_id() == pid
                and text.window_text() == message]
    if len(matching) != 1:
        raise AssertionError('Native information message does not match exactly once')
    controls = None
    try:
        controls = dialog.descendants(class_name='Button')
        if recent_empty:
            buttons = [control for control in controls if control.is_visible() and control.is_enabled()] if len(controls) == 1 else []
        else:
            buttons = [control for control in controls
                       if control.control_id() == 1 and control.is_visible() and control.is_enabled()]
    except Exception as error:
        _attach_information_button_failure(error,probe,controls,hwnd,pid,process_record,window,-1)
        raise
    if len(buttons) != 1:
        error = AssertionError('Expected one owned native information confirmation button')
        _attach_information_button_failure(error,probe,controls,hwnd,pid,process_record,window,len(buttons))
        raise error
    control = buttons[0]
    button = probe.window(control.handle)
    if (control.process_id() != pid or button['pid'] != pid or button['root'] != hwnd
            or button['cls'] != 'Button' or type(button['tid']) is not int or button['tid'] <= 0
            or not button['visible'] or not button['enabled']):
        raise AssertionError('Native information confirmation button is not owned')
    observed_gwl = None
    if recent_empty:
        if button['hwnd'] != control.handle or control.handle == hwnd or control.class_name() != 'Button':
            raise AssertionError('Recent-empty TaskDialog configuration has no distinct native button')
        observed_gwl = control.control_id()
        if type(observed_gwl) is not int or not -(2**31) <= observed_gwl < 2**31:
            raise AssertionError('Recent-empty native window identifier is unavailable')
    rect = control.rectangle(); bounds = [rect.left, rect.top, rect.right, rect.bottom]
    if any(type(value) is not int for value in bounds) or rect.right <= rect.left or rect.bottom <= rect.top:
        raise AssertionError('Native information confirmation has no actual bounds')
    point = ((rect.left+rect.right)//2, (rect.top+rect.bottom)//2)
    hit = probe.window(probe.hit(point)); foreground = probe.foreground()
    if hit != button or foreground != hwnd:
        raise AssertionError('Native information confirmation point or foreground is not owned')
    record = {'window': window, 'message': message, 'button': button, 'buttonId': 1,
              'buttonBounds': bounds, 'point': list(point), 'hit': hit, 'foreground': foreground}
    if recent_empty:
        record.pop('buttonId')
        record.update(sourceOperation=operation, dialogTitle='OpenGeul', owner=owner,
                      sourceDefinedLogicalId=1, observedNativeGwlId=observed_gwl)
        probe.verify_process(pid, process_record)
    if expected is not None and record != expected:
        raise AssertionError('Native information ownership changed before physical confirmation')
    return record


def acknowledge_information_dialog(probe, dialog, accessible, pid, process_record, message, click, *, operation=None, locale_code=1):
    first = information_dialog_binding(probe, dialog, accessible, pid, process_record, message, operation=operation, locale_code=locale_code)
    information_dialog_binding(probe, dialog, accessible, pid, process_record, message, expected=first, operation=operation, locale_code=locale_code)
    click(tuple(first['point']))
    return first
