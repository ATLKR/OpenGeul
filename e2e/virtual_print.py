"""Real Print UI -> owned Windows spooler -> independently rasterized PDF.
No direct-PDF or app test bridge. No physical/default printer is changed.
"""
from __future__ import annotations
import argparse,json,shutil,subprocess,time,traceback
from contextlib import ExitStack
from pathlib import Path
import xml.etree.ElementTree as ET
import psutil
from PIL import ImageGrab
from pywinauto import Desktop
from pywinauto.keyboard import send_keys
from driver import Session,digest,edit
from print_raster import inspect_print_pdf
from print_queue import VirtualQueue,require_host
from print_results import completed_job,validate_cases
from print_focus import open_system_dialog,fill_print_output,prepare_app_for_print,click_owned_print_preferences
from print_dialog_input import click_owned_print_dialog

def wait(check,seconds=30):
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        value=check()
        if value:return value
        time.sleep(.15)
    raise AssertionError('Timed out waiting for real printer UI/output')
def belongs_to(window,pid):
    try:return window.process_id()==pid or any(p.pid==pid for p in psutil.Process(window.process_id()).parents())
    except psutil.Error:return False
def visible_dialog(title,pid=None):
    found=[w for w in Desktop(backend='win32').windows(class_name='#32770',visible_only=True) if w.window_text()==title and (pid is None or belongs_to(w,pid))]
    if len(found)>1:raise AssertionError(f'Ambiguous native dialog: {title}')
    return found[0] if found else None
def control(dialog,cls,id):
    items=[w for w in dialog.descendants(class_name=cls) if w.control_id()==id and w.is_visible()]
    if len(items)!=1:raise AssertionError(f'Expected one {cls}/{id} in native print dialog')
    return items[0]
def snapshot(folder):
    ImageGrab.grab().save(folder/'native-screen.png');rows=[]
    for w in Desktop(backend='win32').windows(class_name='#32770',visible_only=True):
        rows.append({'title':w.window_text(),'pid':w.process_id(),'hwnd':w.handle,'children':[{'title':c.window_text(),'class':c.class_name(),'id':c.control_id()} for c in w.descendants() if c.is_visible()][:200]})
    (folder/'native-dialogs.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
def system_dialog(session,queue,folder):
    windows=[w for w in Desktop(backend='win32').windows(process=session.proc.pid,visible_only=True) if w.class_name()=='Tauri Window']
    if len(windows)!=1:raise AssertionError('Expected one owned app window')
    # Open the preview at the product's normal window geometry. If the exact
    # semantic system-print action is off-screen, print_focus may adjust the
    # already-open preview only after its accessibility tree is observed.
    runtime=json.loads((folder/'session/runtime.json').read_text(encoding='utf-8'))
    prepare_app_for_print(windows[0].handle,session.proc.pid,runtime,
                          app_handle=int(session.proc._handle),evidence_dir=folder)
    send_keys('^p',vk_packet=False)
    open_system_dialog(windows[0].handle,session.proc.pid,folder,app_handle=int(session.proc._handle))
    dialog=wait(lambda:visible_dialog('Print',session.proc.pid))
    lists=[c for c in dialog.descendants(class_name='SysListView32') if c.is_visible()]
    if len(lists)!=1:raise AssertionError('Printer selection list was not found')
    item=lists[0].get_item(queue.name);item.select();wait(item.is_selected)
    if not item.is_selected():raise AssertionError('Owned printer is not selected')
    return dialog
def configure_media(dialog,pid,folder,*,app_handle):
    runtime=json.loads((folder/'session/runtime.json').read_text(encoding='utf-8'))
    click_owned_print_preferences(dialog,pid,runtime,app_handle=app_handle,evidence_dir=folder)
    preferences=wait(lambda:visible_dialog('Printing Preferences',pid))
    control(preferences,'ComboBox',1232).select('Portrait')
    control(preferences,'Button',8000).click_input()
    advanced=wait(lambda:visible_dialog('Microsoft Print To PDF Advanced Options',pid))
    paper=control(advanced,'ComboBox',9060);paper.select('A4')
    if paper.selected_text()!='A4':raise AssertionError('Driver did not accept requested A4 media')
    (folder/'requested-media.json').write_text(json.dumps({'paper':paper.selected_text(),'orientation':'Portrait'}))
    control(advanced,'Button',1).click_input();control(preferences,'Button',1).click_input()
    wait(lambda:not visible_dialog('Printing Preferences',pid))
def capture_failure(folder, error_type):
    if error_type is not None:
        try:snapshot(folder)
        except Exception as error:
            (folder/'capture-error.txt').write_text(str(error),encoding='utf-8')
    return False

def print_output_wait(folder,phase,check,seconds):
    """Preserve the failing output stage without changing its existing wait."""
    report={'kind':'diagnostic-metadata','phase':phase,'timeoutSeconds':seconds,
            'passed':False,'sourceQualified':False,'productTelemetry':False}
    start=time.monotonic()
    try:
        result=wait(check,seconds);report['passed']=True;return result
    except BaseException as error:
        report['errorType']=type(error).__name__[:64];raise
    finally:
        report['durationSeconds']=round(time.monotonic()-start,3)
        try:(folder/'print-output-progress-diagnostic.json').write_text(json.dumps(report,separators=(',',':')),encoding='utf-8')
        except OSError:pass

def save_print_output(session,output,folder):
    save=wait(lambda:visible_dialog('Save Print Output As',session.proc.pid))
    runtime=json.loads((folder/'session/runtime.json').read_text(encoding='utf-8'))
    fill_print_output(save,output,session.proc.pid,runtime,app_handle=int(session.proc._handle),evidence_dir=folder)

def stop_session(session):
    # Unblock the native print/modal operation before deleting its owned queue.
    try:
        if session.proc and session.proc.poll() is None:
            subprocess.run(['taskkill','/PID',str(session.proc.pid),'/T','/F'],capture_output=True,timeout=15)
    finally:
        session.close()

def print_document(exe,fixture,case,folder,*,admission=None):
    folder.mkdir(parents=True,exist_ok=False);source=folder/fixture.name;shutil.copyfile(fixture,source)
    before=digest(source);output=folder/'printed.pdf';session=None
    try:
        with ExitStack() as resources:
            queue=resources.enter_context(VirtualQueue())
            session=Session('native',folder/'session',source,executable=exe)
            resources.callback(stop_session,session)
            # BEGIN OWNED BASIC PRINT EVENT
            if admission is None and case.get('name') in ('basic-hwp', 'basic-hwpx'):
                try:
                    from print_geometry_observation import arm_print_geometry
                    arm_print_geometry(resources, session, case['name'], folder)
                except Exception:
                    pass  # Optional. No retry, new input, or change to the print verdict.
            # END OWNED BASIC PRINT EVENT
            if admission is not None:
                observer=admission(session,folder)
                if observer is not None:
                    resources.push(observer)
            resources.push(lambda error_type,error,tb: capture_failure(folder,error_type))
            if admission is not None and observer is not None:
                def remember_operation(error_type,error,tb):
                    try:
                        remember=getattr(observer,'remember_primary',None)
                        if remember is not None:remember(error)
                    except BaseException:pass
                    return False
                resources.push(remember_operation)
            if queue.jobs():raise AssertionError('Queue contains stale jobs')
            dialog=system_dialog(session,queue,folder);configure_media(dialog,session.proc.pid,folder,app_handle=int(session.proc._handle))
            if case.get('range'):
                control(dialog,'Button',1059).click_input();control(dialog,'Edit',1152).set_edit_text(case['range'])
            snapshot(folder)
            # BEGIN PRINT_GEOMETRY_OBSERVATION_V1
            try:
                if case['name'] in ('basic-hwp', 'basic-hwpx'):
                    from print_geometry_observation import observe_print_geometry
                    observe_print_geometry(session, case['name'], folder)
            except Exception:
                pass  # Optional numeric observation never changes the print result.
            # END PRINT_GEOMETRY_OBSERVATION_V1
            if case.get('cancel'):
                control(dialog,'Button',2).click_input();wait(lambda:not visible_dialog('Print',session.proc.pid))
                edit(session.page,' AFTER-PRINT-CANCEL ')
                if not session.page.title().startswith('• '):raise AssertionError('Editor is not usable after print cancellation')
                if queue.jobs() or output.exists():raise AssertionError('Cancelled print produced output')
                report={'cancelled':True,'jobs':[],'queue':queue.name}
            else:
                runtime=json.loads((folder/'session/runtime.json').read_text(encoding='utf-8'))
                click_owned_print_dialog(dialog,session.proc.pid,runtime,
                                         app_handle=int(session.proc._handle),evidence_dir=folder)
                save_print_output(session,output,folder)
                print_output_wait(folder,'pdf-created',lambda:output.is_file() and output.stat().st_size>100,90)
                print_output_wait(folder,'pdf-eof',lambda:output.read_bytes().rstrip().endswith(b'%%EOF'),30)
                def completed():
                    jobs=queue.jobs()
                    if not jobs:return None
                    dm=jobs[0].get('pDevMode')
                    media={} if dm is None else {k:getattr(dm,k) for k in ('PaperSize','PaperLength','PaperWidth','FormName','Orientation')}
                    observation={'queue':queue.name,'jobs':[{k:j.get(k) for k in ('JobId','pPrinterName','pDocument','pDatatype','pStatus','Status','TotalPages','PagesPrinted')} for j in jobs], 'jobMedia':media}
                    (folder/'spooler-latest.json').write_text(json.dumps(observation,ensure_ascii=False,indent=2),encoding='utf-8')
                    job=completed_job(jobs,queue.name,source.name,len(case['pages']),media)
                    return observation if job is not None else None
                spool=print_output_wait(folder,'owned-spooler-completed',completed,30)
                (folder/'spooler.json').write_text(json.dumps(spool,ensure_ascii=False,indent=2),encoding='utf-8')
                report=inspect_print_pdf(output,{'pages':case['pages']},folder/'pdf-check',case['name']);report.update(spool)
            if digest(source)!=before:raise AssertionError('Printing modified the source document')
            report['sourceSha256']=before
            (folder/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
            return report
    finally:
        actual=digest(source)
        (folder/'source-preservation.json').write_text(json.dumps({'before':before,'after':actual,'unchanged':actual==before}),encoding='utf-8')
        if actual!=before:raise AssertionError('Printing modified the source document, including on failure/cancellation')
def build_cases(inputs,fixtures):
    cases=json.loads((fixtures/'print-cases.json').read_text(encoding='utf-8'))
    cases=[{**c,'path':fixtures/c['file']} for c in cases]
    basic={'pages':[{'size_pt':[595.28,841.86],'markers':['OpenGeul fixture','한글','123']}]}
    for suffix in ('hwp','hwpx'):cases.append({**basic,'name':'basic-'+suffix,'path':inputs/('basic.'+suffix)})
    multi=next(c for c in cases if c['name']=='multipage')
    cases.append({**multi,'name':'page-range','range':'2','pages':multi['pages'][1:]})
    cases.append({**basic,'name':'cancel','path':inputs/'basic.hwpx','cancel':True})
    validate_cases(cases)
    return cases

def main():
    require_host();parser=argparse.ArgumentParser()
    for name in ('exe','inputs','fixtures','out'):parser.add_argument('--'+name,type=Path,required=True)
    args=parser.parse_args();exe=args.exe.resolve();out=args.out.resolve();out.mkdir(parents=True,exist_ok=True)
    cases=build_cases(args.inputs,args.fixtures)
    results=[];suite=ET.Element('testsuite',name='virtual-print',tests=str(len(cases)),failures='0',skipped='0')
    for case in cases:
        item=ET.SubElement(suite,'testcase',name=case['name'])
        try:
            print('PRINT',case['name'],flush=True);print_document(exe,case['path'].resolve(),case,out/case['name'])
            results.append({'name':case['name'],'passed':True})
        except Exception:
            error=traceback.format_exc();print(error,flush=True);ET.SubElement(item,'failure').text=error
            results.append({'name':case['name'],'passed':False,'error':error})
    failures=sum(not r['passed'] for r in results);suite.set('failures',str(failures))
    ET.ElementTree(suite).write(out/'junit.xml',encoding='utf-8',xml_declaration=True)
    (out/'summary.json').write_text(json.dumps({'tests':8,'failures':failures,'skipped':0,'results':results},indent=2),encoding='utf-8')
    if failures:raise SystemExit(f'{failures} virtual-print scenarios failed')
    print('All 8 virtual-printer scenarios passed; physical devices are not certified.',flush=True)
if __name__=='__main__':main()
