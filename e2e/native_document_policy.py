"""Draft native observation policy; offline tests are not Windows qualification.

The Windows adapter supplies only read-only observations. These functions never
activate, retarget, retry input, call the document engine, or alter a file.
"""
from __future__ import annotations
import copy
import io
from pathlib import Path
import re
import zipfile
import xml.etree.ElementTree as ET
from hwpx_oracle import inspect_hwpx

EDITOR_CLASSES = ('Tauri Window', 'Chrome_WidgetWin_1')
IDENTITY = ('hwnd', 'root', 'pid', 'tid', 'cls', 'owners')
HP = 'http://www.hancom.co.kr/hwpml/2011/paragraph'
HS = 'http://www.hancom.co.kr/hwpml/2011/section'
# tauri-plugin-dialog 2.7.0 enables rfd 0.16.0 common-controls-v6; these are
# win_cid/message_dialog.rs YesNoCancelCustom logical return IDs, never HWND
# GWL_ID values and never learned from the displayed controls.
# Cargo.lock rfd checksum: a15ad77d9e70a92437d8f74c35d99b4e4691128df018833e99f90bcd36152672
UNSAVED_CHOICE_IDS = {'저장': 1004, '저장 안 함': 1008, '취소': 1001}

def _window(row, *, ready=True):
    if not isinstance(row, dict):
        raise AssertionError('Missing actual native window observation')
    if any(type(row.get(key)) is not int or row[key] <= 0 for key in ('hwnd', 'root', 'pid', 'tid')):
        raise AssertionError('Native HWND/PID/thread/root must be positive integers')
    if (not isinstance(row.get('cls'), str) or not row['cls'] or len(row['cls']) > 128
            or type(row.get('visible')) is not bool or type(row.get('enabled')) is not bool):
        raise AssertionError('Native class/readiness observation is invalid')
    owners = row.get('owners')
    if (not isinstance(owners, list) or len(owners) > 8
            or any(type(value) is not int or value <= 0 for value in owners)
            or len(set(owners)) != len(owners) or row['hwnd'] in owners):
        raise AssertionError('Native owner chain is invalid or cyclic')
    if ready and (not row['visible'] or not row['enabled']):
        raise AssertionError('Exact native input window is not ready')
    return row

def _identity(row):
    _window(row, ready=False)
    return {key: copy.deepcopy(row[key]) for key in IDENTITY}

def choose_editor_hwnd(before, after, app_pid):
    if type(app_pid) is not int or app_pid <= 0:
        raise AssertionError('Expected owned native process is invalid')
    for rows in (before, after):
        if not isinstance(rows, list) or len(rows) > 32:
            raise AssertionError('Native editor inventory is missing or unbounded')
        seen = set()
        for row in rows:
            _window(row)
            if (row['pid'] != app_pid or row['root'] != row['hwnd']
                    or row['cls'] not in EDITOR_CLASSES or row['owners'] or row['hwnd'] in seen):
                raise AssertionError('Native editor inventory is foreign or ambiguous')
            seen.add(row['hwnd'])
    previous = {row['hwnd'] for row in before}
    current = {row['hwnd'] for row in after}
    if not previous.issubset(current):
        raise AssertionError('Existing owned editor disappeared while creating a new window')
    for row in before:
        actual = next(value for value in after if value['hwnd'] == row['hwnd'])
        if _identity(row) != _identity(actual):
            raise AssertionError('Existing owned editor changed while creating a new window')
    new = current - previous
    if len(new) != 1:
        raise AssertionError('Exactly one new owned native HWND is required')
    return new.pop()

def require_editor(row, expected):
    _window(row)
    if (row['root'] != row['hwnd'] or row['cls'] not in EDITOR_CLASSES or row['owners']
            or _identity(row) != _identity(expected)):
        raise AssertionError('Bound native editor identity changed')
    return row

def require_hit(hit, editor, allowed_pids):
    _window(hit)
    _window(editor)
    if (hit['root'] != editor['hwnd'] or hit['pid'] not in allowed_pids):
        raise AssertionError('Native input point is outside the exact held editor')
    return hit

def require_focus_map(page_key, rows):
    if not isinstance(rows, list) or not rows or len(rows) > 32:
        raise AssertionError('Actual live document-page focus inventory is missing')
    keys = []
    for row in rows:
        if (not isinstance(row, dict) or set(row) != {'pageKey', 'focused'}
                or not isinstance(row['pageKey'], str) or not row['pageKey'] or len(row['pageKey']) > 64
                or type(row['focused']) is not bool):
            raise AssertionError('Actual document-page focus observation is invalid')
        keys.append(row['pageKey'])
    if len(set(keys)) != len(keys) or page_key not in keys:
        raise AssertionError('Document-page mapping is duplicate or missing')
    if [row['pageKey'] for row in rows if row['focused']] != [page_key]:
        raise AssertionError('Foreground native editor does not map to the exact document page')
    return rows

def require_owned_dialog(row, editor, editor_hwnds):
    _window(row)
    _window(editor, ready=False)  # Modal disables its exact parent editor.
    if (row['root'] != row['hwnd'] or row['cls'] != '#32770' or row['pid'] != editor['pid']
            or not row['owners']):
        raise AssertionError('Native dialog is not an owned root dialog')
    editor_owners = [hwnd for hwnd in row['owners'] if hwnd in editor_hwnds]
    if editor_owners != [editor['hwnd']]:
        raise AssertionError('Native dialog belongs to another editor or has no exact owner')
    return row

def require_filename_control(child, combo, dialog, *, _numeric=None):
    """Require the exact ready Win32 Edit/ComboBox route within a held picker."""
    def stage(code):
        try:
            if _numeric is not None: _numeric['stageCode'] = code
        except BaseException:
            pass
    def checked(bit, failed):
        try:
            if _numeric is not None and type(failed) is bool:
                _numeric['knownMask'] |= bit
                if failed is False: _numeric['passedMask'] |= bit
        except BaseException:
            pass
        return failed
    for index, row in enumerate((child, combo, dialog), 2):
        stage(index)
        _window(row)
    stage(5)
    if (checked(1, child['cls'] != 'Edit') or checked(2, combo['cls'] != 'ComboBox')
            or checked(4, child['hwnd'] in (combo['hwnd'], dialog['hwnd']))
            or checked(8, combo['hwnd'] == dialog['hwnd'])
            or any(checked(1 << (4 + index*4), row['root'] != dialog['hwnd'])
                   or checked(1 << (5 + index*4), row['pid'] != dialog['pid'])
                   or checked(1 << (6 + index*4), row['tid'] != dialog['tid'])
                   or checked(1 << (7 + index*4), row['owners'] != dialog['owners'])
                   for index, row in enumerate((child, combo)))):
        raise AssertionError('Native filename Edit/ComboBox identity is outside the exact owned picker')
    stage(6)
    return child

def filename_identity_failure_observation(attempt, numeric):
    """Only completed original predicates; no row values or extra observation.

    Stages 1/2..4/5/6/7 are adapter entry/three _window calls/twelve identity
    conditions/policy success/adapter return. Prefix bits preserve short-circuit
    unknowns. Passing a condition cannot qualify the failed input action.
    """
    if (type(numeric) is dict and set(numeric) == {'stageCode', 'knownMask', 'passedMask',
            'hitMatchesChild', 'foregroundMatchesDialog'}):
        hit, foreground = numeric['hitMatchesChild'], numeric['foregroundMatchesDialog']
        if (type(hit) is not int or type(foreground) is not int
                or hit not in (-1, 0, 1) or foreground not in (-1, 0, 1)):
            return None
        legacy = filename_identity_failure_observation(attempt,
            {key: numeric[key] for key in ('stageCode', 'knownMask', 'passedMask')})
        if (legacy is None or legacy['stageCode'] < 6 and (hit, foreground) != (-1, -1)
                or hit == 0 and foreground != -1
                or legacy['stageCode'] == 7 and (hit == 0 or foreground == 0)):
            return None
        return {**legacy, 'schemaVersion': 2, 'hitMatchesChild': hit,
                'foregroundMatchesDialog': foreground}
    if (type(attempt) is not int or not 1 <= attempt <= 2
            or type(numeric) is not dict or set(numeric) != {'stageCode', 'knownMask', 'passedMask'}
            or any(type(value) is not int for value in numeric.values())):
        return None
    stage, known, passed = (numeric[key] for key in ('stageCode', 'knownMask', 'passedMask'))
    if (not 1 <= stage <= 7 or known not in tuple((1 << count)-1 for count in range(13))
            or passed not in (known, known >> 1) or stage < 5 and (known or passed)
            or stage > 5 and (known != 4095 or passed != 4095)):
        return None
    return {'schemaVersion': 1, 'diagnosticOnly': 1, 'acceptanceEligible': 0,
            'attempt': attempt, 'stageCode': stage, 'knownMask': known,
            'passedMask': passed, 'observationAtomic': 0}

def double_checked_action(read, action):
    before = copy.deepcopy(read())
    if read() != before:
        raise AssertionError('Owned input target changed immediately before input')
    action(before)
    return before

def dialog_button_point_failure_observation(attempt, numeric):
    """Current pre-input read only; unread short-circuit conditions stay unknown.

    Bits 1/2/4/8/16 are hit PID/root/button ancestry/dialog ancestry/foreground.
    Stages 1..6 are dialog/button/point/five-condition/semantics/return boundaries.
    This cannot establish an atomic observation or qualify the failed action.
    """
    if (type(attempt) is not int or not 1 <= attempt <= 2
            or type(numeric) is not dict or set(numeric) != {'stageCode', 'knownMask', 'passedMask'}
            or any(type(value) is not int for value in numeric.values())):
        return None
    stage, known, passed = (numeric[key] for key in ('stageCode', 'knownMask', 'passedMask'))
    if (not 1 <= stage <= 6 or known not in (0, 1, 3, 7, 15, 31)
            or passed not in (known, known >> 1) or stage < 4 and (known or passed)
            or stage > 4 and (known != 31 or passed != 31)):
        return None
    return {'schemaVersion': 1, 'diagnosticOnly': 1, 'acceptanceEligible': 0,
            'attempt': attempt, 'stageCode': stage, 'knownMask': known,
            'passedMask': passed, 'observationAtomic': 0}

def require_dialog_action(actual, expected):
    keys = {'controlId', 'label', 'title', 'promptText'}
    for row in (actual, expected):
        if (not isinstance(row, dict) or set(row) != keys
                or type(row['controlId']) is not int or row['controlId'] <= 0
                or not isinstance(row['label'], str) or not row['label'] or len(row['label']) > 128
                or not isinstance(row['title'], str) or not row['title'] or len(row['title']) > 128
                or row['promptText'] is not None and (not isinstance(row['promptText'], str)
                    or not row['promptText'] or len(row['promptText']) > 4096)):
            raise AssertionError('Expected native dialog action semantics are invalid')
    if actual != expected:
        raise AssertionError('Native dialog action label, ID, title or document prompt changed')
    return actual

UNSAVED_LOCALE_LABELS = {
    1: {'저장': '저장', '저장 안 함': '저장 안 함', '취소': '취소'},
    2: {'저장': 'Save', '저장 안 함': 'Discard', '취소': 'Cancel'},
}
UNSAVED_LOCALE_TITLES = {1: '저장 확인', 2: 'Confirm save'}

def unsaved_dialog_action(choice, document_name, *, locale_code=1):
    if (type(locale_code) is not int or locale_code not in UNSAVED_LOCALE_LABELS
            or choice not in UNSAVED_CHOICE_IDS or not isinstance(document_name, str)
            or not document_name or len(document_name) > 512
            or any(character in document_name for character in ('\r', '\n', '\0'))):
        raise AssertionError('Expected unsaved-document choice/name is invalid')
    return {'sourceDefinedLogicalId': UNSAVED_CHOICE_IDS[choice],
            'label': UNSAVED_LOCALE_LABELS[locale_code][choice], 'title': UNSAVED_LOCALE_TITLES[locale_code],
            'promptText': f'{document_name}의 변경 내용을 저장할까요?' if locale_code == 1 else f'Save changes to {document_name}?'}

def require_unsaved_dialog_action(actual, expected):
    """Bind the source-defined action through the complete owned TaskDialog.

    TaskDialog nButtonID is a return value. GWL_ID is only observed window data;
    this boundary does not claim to observe a native logical-command callback.
    """
    locale_code = next((code for code, title in UNSAVED_LOCALE_TITLES.items()
                        if type(expected) is dict and expected.get('title') == title), 0)
    labels = {label: UNSAVED_CHOICE_IDS[choice] for choice, label in UNSAVED_LOCALE_LABELS.get(locale_code, {}).items()}
    if (type(expected) is not dict or set(expected)!={'sourceDefinedLogicalId','label','title','promptText'}
            or expected.get('label') not in labels
            or type(expected.get('sourceDefinedLogicalId')) is not int
            or expected['sourceDefinedLogicalId']!=labels[expected['label']]
            or locale_code == 0
            or not isinstance(expected.get('promptText'),str) or not 0<len(expected['promptText'])<=4096):
        raise AssertionError('Unsaved action differs from the locked logical definition')
    if (type(actual) is not dict or set(actual)!={'dialog','buttons','selectedHwnd','title','promptText'}
            or actual['title']!=expected['title'] or actual['promptText']!=expected['promptText']):
        raise AssertionError('Unsaved action title or exact document prompt changed')
    dialog=_window(actual['dialog'])
    if dialog['root']!=dialog['hwnd'] or dialog['cls']!='#32770' or not dialog['owners']:
        raise AssertionError('Unsaved action needs its owned native TaskDialog root')
    rows=actual['buttons']
    if type(rows) is not list or len(rows)!=3 or type(actual['selectedHwnd']) is not int:
        raise AssertionError('Unsaved dialog needs the complete source-defined button triplet')
    observed_labels=set();handles=set();selected=None
    for row in rows:
        if (type(row) is not dict or set(row)!={'window','wrapperHwnd','controlId','label'}
                or type(row['label']) is not str or row['label'] not in labels
                or row['label'] in observed_labels or type(row['wrapperHwnd']) is not int
                or type(row['controlId']) is not int or not -2**31<=row['controlId']<2**31):
            raise AssertionError('Unsaved dialog button configuration is foreign or ambiguous')
        window=_window(row['window'])
        if (window['hwnd']!=row['wrapperHwnd'] or window['hwnd'] in handles
                or window['hwnd']==dialog['hwnd'] or window['cls']!='Button'
                or any(window[key]!=dialog[key] for key in ('pid','tid','owners'))
                or window['root']!=dialog['hwnd']):
            raise AssertionError('Unsaved button identity is outside the exact owned TaskDialog')
        observed_labels.add(row['label']);handles.add(window['hwnd'])
        if window['hwnd']==actual['selectedHwnd']:selected=row
    if observed_labels!=set(labels) or selected is None:
        raise AssertionError('Unsaved dialog source configuration or selected HWND changed')
    logical=labels[selected['label']]
    if selected['label']!=expected['label'] or logical!=expected['sourceDefinedLogicalId']:
        raise AssertionError('Selected TaskDialog label has a different source-defined action')
    return {'sourceDefinedLogicalId':logical,'label':selected['label'],'title':actual['title'],
            'promptText':actual['promptText'],'logicalCommandObserved':False,
            'configuration':copy.deepcopy(sorted(rows,key=lambda row:row['window']['hwnd']))}

def assert_body_markers(data, required, forbidden=(), exact_text=None):
    raw = data.read_bytes() if isinstance(data, Path) else data
    inspection = inspect_hwpx(raw)
    required, forbidden = tuple(required), tuple(forbidden)
    if (not required or len(set(required)) != len(required)
            or any(not isinstance(marker, str) or not marker or len(marker) > 512
                   for marker in (*required, *forbidden))):
        raise AssertionError('Expected body markers must be nonempty and bounded')
    paragraphs = []
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        sections = sorted((name for name in archive.namelist()
                           if re.fullmatch(r'Contents/section\d+\.xml', name)),
                          key=lambda name: int(re.search(r'(\d+)\.xml$', name)[1]))
        for name in sections:
            section = ET.fromstring(archive.read(name))
            if section.tag != f'{{{HS}}}sec':
                raise AssertionError('Saved section uses an unexpected XML namespace')
            for paragraph in section:
                if paragraph.tag != f'{{{HP}}}p':
                    continue
                paragraphs.append(''.join(node.text or '' for run in paragraph
                    if run.tag == f'{{{HP}}}run' for node in run if node.tag == f'{{{HP}}}t'))
    body = '\n'.join(paragraphs)
    for marker in required:
        if body.count(marker) != 1 or inspection['text'].count(marker) != 1:
            raise AssertionError('Saved marker is missing, duplicated, or outside the direct document body')
    if any(marker in inspection['text'] for marker in forbidden):
        raise AssertionError('Saved document contains another document or replaced-source marker')
    if exact_text is not None and body != exact_text:
        raise AssertionError('Saved new-document body does not exactly match the entered text')
    return {**inspection, 'bodyText': body, 'bodyParagraphs': paragraphs}


def focus_map_failure_observation(page_key, rows, read_count, evaluation_completed):
    completed = type(evaluation_completed) is bool and evaluation_completed
    record = {'schemaVersion': 1, 'diagnosticOnly': 1, 'acceptanceEligible': 0,
              'readCount': 0, 'evaluationCompleted': completed, 'countsKnown': False,
              'unknown': 1, 'unknownCode': 1, 'targetFocused': None,
              'otherFocusedCount': None, 'focusedCount': None}
    if type(read_count) is not int or not 0 <= read_count <= 2147483647:
        record['unknownCode'] = 4
        return record
    record['readCount'] = read_count
    if not completed:
        return record
    record['unknownCode'] = 2
    if type(page_key) is not str or not 0 < len(page_key) <= 64:
        return record
    if type(rows) is not list or not 1 <= len(rows) <= 32:
        return record
    keys = set()
    target = None
    focused_count = 0
    for row in rows:
        if type(row) is not dict or len(row) != 2:
            return record
        if any(type(key) is not str or key not in ('pageKey', 'focused') for key in row):
            return record
        key, focused = row['pageKey'], row['focused']
        if type(key) is not str or not 0 < len(key) <= 64 or type(focused) is not bool:
            return record
        if key in keys:
            record['unknownCode'] = 3
            return record
        keys.add(key)
        if key == page_key:
            target = focused
        focused_count += 1 if focused else 0
    if target is None:
        record['unknownCode'] = 3
        return record
    record.update(countsKnown=True, unknown=0, unknownCode=0, targetFocused=target,
                  focusedCount=focused_count, otherFocusedCount=focused_count - (1 if target else 0))
    return record

# BEGIN FILENAME_POINT_FAILURE_POLICY_V1
def filename_point_failure_observation(child, hit, dialog, foreground,
        bounds, client_bounds, screen, visible, point):
    """Only already-read point/window facts. No native reads or input authority.

    Bit order: hwnd,pid,tid,cls,visible,enabled,root,owners. -1 means unknown.
    Foreground equality uses an already-read value, not predicate-execution proof.
    """
    fields=('hwnd','pid','tid','cls','visible','enabled','root','owners')
    rows=(child,hit,dialog)
    if any(type(row)is not dict or len(row)>16 for row in rows):return None
    if any(type(key)is not str for row in rows for key in row):return None
    def window_field(row,key):
        value=row.get(key)
        if key in('hwnd','root'):
            return value if type(value)is int and 0<value<2**64 else None
        if key in('pid','tid'):
            return value if type(value)is int and 0<value<2**32 else None
        if key=='cls':return value if type(value)is str and 0<len(value)<=128 else None
        if key in('visible','enabled'):return value if type(value)is bool else None
        if key=='owners':
            if (type(value)is list and len(value)<=8
                    and all(type(n)is int and 0<n<2**64 for n in value)
                    and len(set(value))==len(value)):return tuple(value)
        return None
    def equal(a,b):return -1 if a is None or b is None else int(a==b)
    def rectangle(values):
        if (type(values)not in(list,tuple)or len(values)!=4
                or any(type(n)is not int or not -2**31<=n<2**31 for n in values)
                or values[2]<=values[0]or values[3]<=values[1]):return None
        return list(values)
    boxes=[rectangle(value)for value in(bounds,client_bounds,screen,visible)]
    if any(value is None for value in boxes):return None
    b,c,s,v=boxes
    if v!=[max(b[0],s[0]),max(b[1],s[1]),min(b[2],s[2]),min(b[3],s[3])]:return None
    if (type(point)not in(list,tuple)or len(point)!=2
            or any(type(n)is not int or not -2**31<=n<2**31 for n in point)
            or list(point)!=[(v[0]+v[2])//2,(v[1]+v[3])//2]):return None
    observed=[[window_field(row,key)for key in fields]for row in rows]
    states=[equal(a,b)for a,b in zip(observed[0],observed[1])]
    known=sum(1<<i for i,state in enumerate(states)if state!=-1)
    different=sum(1<<i for i,state in enumerate(states)if state==0)
    classes=('Edit','ComboBox','#32770','Tauri Window','Chrome_WidgetWin_1')
    class_codes=[classes.index(row[3])+1 if row[3]in classes else 0 for row in observed]
    current_foreground=foreground if type(foreground)is int and 0<foreground<2**64 else None
    return {'schemaVersion':1,'diagnosticOnly':1,'sourceQualified':0,'acceptanceEligible':0,
        'alreadyReadScopeCode':1,'observationAtomic':0,'sameGenerationKnown':0,
        'originalForegroundPredicateEvaluationKnown':0,'knownFieldMask':known,
        'differentFieldMask':different,'fieldEqualStates':states,
        'rowFieldSetsExact':[int(set(row)==set(fields))for row in rows],
        'classRoleCodes':class_codes,
        'hitDialogEqualStates':[equal(observed[1][i],observed[2][i])for i in(0,1,2,6,7)],
        'alreadyReadForegroundEqualsDialog':equal(current_foreground,observed[2][0]),
        'bounds':b,'clientBounds':c,'screenBounds':s,'visibleBounds':v,'point':list(point)}
# END FILENAME_POINT_FAILURE_POLICY_V1
