"""Closed numeric geometry for owned synthetic print fixtures; no print actions.

The DOM expression and packet schema are independent of native print admission.
The private transport requires the pinned version and frame channel. It opens no new page/connection or input.
"""
import json
import math
import inspect
from pathlib import Path

BYTE_CAP=16*1024
PAGE_CAP=6
NODE_CAP=4096
TEXT_CAP=64
PATH_CAP=64
SERVER_TIMEOUT_MS=1000
FILENAME='print-geometry-observation.numeric.json'

# Text row: ordinal,x,y,textLengthSpecified,textLength,fontSize,fontFamilyCode,
# bboxState,bbox4-or-empty,ctmState,ctm6-or-empty. Path row: ordinal and both pairs.
# States: 1 missing API,2 exception,3 invalid,4 zero box/null CTM,5 measured.
# Family codes are exact source labels only; they never identify a supplied font.
OBSERVATION_JS=r"""() => {
  const PAGE_CAP=6, NODE_CAP=4096, TEXT_CAP=64, PATH_CAP=64;
  const SVG='http://www.w3.org/2000/svg';
  let visits=0, scheduled=0, textCount=0, pathCount=0, fontStatusBefore=0, fontStatusAfter=0, reading=false;
  let rootDisplayCode=0, printMediaKnown=0, printMediaMatches=0;
  const fontStatus=()=>{const status=document.fonts?.status;return status==='loading'?1:status==='loaded'?2:0;};
  const failure=code=>({schemaVersion:1,failureCode:code,nodeVisits:visits,fontStatusBefore,fontStatusAfter,
    rootDisplayCode,printMediaKnown,printMediaMatches,viewport:[],pages:[]});
  const number=value=>{
    if(typeof value!=='number'||!Number.isFinite(value)||Math.abs(value)>1000000)throw 4;
    return Math.round(value*1000)/1000;
  };
  const box=(value,positive=false)=>{
    const row=[number(value.x),number(value.y),number(value.width),number(value.height)];
    if(row[2]<0||row[3]<0||(positive&&(row[2]<=0||row[3]<=0)))throw 4;
    return row;
  };
  const measuredBox=(node,name)=>{
    try{
      if(typeof node[name]!=='function')return [1,[]];
      const values=box(node[name]());
      return [values[2]===0||values[3]===0?4:5,values];
    }catch(error){return [error===4?3:2,[]];}
  };
  const matrix=node=>{
    try{
      if(typeof node.getCTM!=='function')return [1,[]];
      const value=node.getCTM();if(value===null)return [4,[]];
      if(typeof value!=='object')return [3,[]];
      return [5,[value.a,value.b,value.c,value.d,value.e,value.f].map(number)];
    }catch(error){return [error===4?3:2,[]];}
  };
  const display=node=>{
    try{
      const value=getComputedStyle(node).display;
      return value==='none'?1:value==='block'?2:value==='inline'?3:value==='inline-block'?4:
        value==='flex'?5:value==='grid'?6:value==='contents'?7:0;
    }catch{return 0;}
  };
  const familyCode=family=>{
    const names=[['HCRBatang',1],['HCR Batang',1],['Arial',2],['TimesNewRoman',3],
      ['Times New Roman',3],['맑은고딕',4],['맑은 고딕',4]];
    for(const [name,code]of names)if(family===name||family==='"'+name+'"'||family==="'"+name+"'")return code;
    return 0;
  };
  const visit=()=>{if(visits>=NODE_CAP)throw 5;visits++;};
  const coordinate=list=>{
    if(list.baseVal.numberOfItems!==1)throw 4;
    return number(list.baseVal.getItem(0).value);
  };
  try {
    const roots=document.querySelectorAll('#hop-print-root');
    if(roots.length!==1||roots[0].isConnected!==true)return failure(2);
    const root=roots[0];visit();
    if(root.children.length<1||root.children.length>PAGE_CAP)return failure(3);
    reading=true;fontStatusBefore=fontStatus();
    rootDisplayCode=display(root);
    try{
      if(typeof matchMedia==='function'){
        const media=matchMedia('print');
        if(typeof media.matches==='boolean'){printMediaKnown=1;printMediaMatches=media.matches?1:0;}
      }
    }catch{}
    const viewport=[number(innerWidth),number(innerHeight),number(devicePixelRatio)];
    if(viewport[0]<1||viewport[0]>100000||viewport[1]<1||viewport[1]>100000||viewport[2]<0.1||viewport[2]>16)throw 4;
    const pages=[];
    for(let pageIndex=0;pageIndex<root.children.length;pageIndex++){
      const page=root.children[pageIndex];visit();
      if(!page.classList.contains('hop-print-page')||page.children.length!==1)throw 3;
      const svg=page.children[0];
      if(svg.namespaceURI!==SVG||svg.localName!=='svg'||!svg.hasAttribute('viewBox'))throw 3;
      const [pageBoxState,pageBox]=measuredBox(page,'getBoundingClientRect');
      const [svgBoxState,svgBox]=measuredBox(svg,'getBoundingClientRect');
      const value={pageCode:pageIndex+1,viewBox:box(svg.viewBox.baseVal,true),
        pageBoxState,pageBox,svgBoxState,svgBox,pageDisplayCode:display(page),svgDisplayCode:display(svg),texts:[],paths:[]};
      const stack=[svg];scheduled++;
      while(stack.length){
        const node=stack.pop();visit();
        if(node.namespaceURI!==SVG)throw 3;
        if(node.localName==='text'){
          if(textCount>=TEXT_CAP)throw 5;
          const style=getComputedStyle(node),match=/^([0-9]+(?:\.[0-9]+)?)px$/.exec(style.fontSize);
          if(match===null)throw 4;
          const size=number(Number(match[1]));if(size<=0||size>10000)throw 4;
          const fontCode=familyCode(style.fontFamily);
          const specified=node.hasAttribute('textLength')?1:0;
          const length=specified?number(node.textLength.baseVal.value):0;if(length<0)throw 4;
          const [bboxState,bbox]=measuredBox(node,'getBBox'),[ctmState,ctm]=matrix(node);
          value.texts.push([++textCount,coordinate(node.x),coordinate(node.y),specified,length,size,fontCode,bboxState,bbox,ctmState,ctm]);
        }else if(node.localName==='path'){
          if(pathCount>=PATH_CAP)throw 5;
          const [bboxState,bbox]=measuredBox(node,'getBBox'),[ctmState,ctm]=matrix(node);
          value.paths.push([++pathCount,bboxState,bbox,ctmState,ctm]);
        }
        const children=[];
        for(let child=node.firstElementChild;child!==null;child=child.nextElementSibling){
          if(scheduled>=NODE_CAP)throw 5;scheduled++;children.push(child);
        }
        for(let i=children.length-1;i>=0;i--)stack.push(children[i]);
      }
      pages.push(value);
    }
    fontStatusAfter=fontStatus();reading=false;
    if(textCount+pathCount===0)return failure(4);
    const result={schemaVersion:1,failureCode:0,nodeVisits:visits,fontStatusBefore,fontStatusAfter,
      rootDisplayCode,printMediaKnown,printMediaMatches,viewport,pages};
    // Reserve packet-header space; no dynamic text/font/path data is serialized.
    if(JSON.stringify(result).length>15872)return failure(7);
    return result;
  }catch(error){
    if(reading){try{fontStatusAfter=fontStatus();}catch{}reading=false;}
    return failure(Number.isInteger(error)&&error>=1&&error<=7?error:6);
  }
}"""


class GeometryError(ValueError):
    def __init__(self,code=10):self.code=int(code);super().__init__(self.code)


def _need(value,code=10):
    if not value:raise GeometryError(code)


def _integer(value,low,high):
    _need(type(value)is int and low<=value<=high,11);return value


def _number(value,low=-1000000,high=1000000):
    _need(type(value)in(int,float)and low<=value<=high and math.isfinite(value),11);return value


def _numbers(value,length):
    _need(type(value)is list and len(value)==length)
    return [_number(item)for item in value]


def _box(value,positive=False):
    result=_numbers(value,4)
    _need(result[2]>=0 and result[3]>=0 and (not positive or result[2]>0 and result[3]>0),11)
    return result


def _geometry(state,value,matrix=False):
    state=_integer(state,1,5);_need(type(value)is list)
    if state<=3 or matrix and state==4:
        _need(value==[]);return state,[]
    if matrix:return state,_numbers(value,6)
    values=_box(value)
    _need(state==4 and (values[2]==0 or values[3]==0)
        or state==5 and values[2]>0 and values[3]>0,11)
    return state,values


def validate_snapshot(value):
    _need(type(value)is dict and set(value)=={'schemaVersion','failureCode','nodeVisits','fontStatusBefore','fontStatusAfter',
        'rootDisplayCode','printMediaKnown','printMediaMatches','viewport','pages'})
    _integer(value['schemaVersion'],1,1);code=_integer(value['failureCode'],0,31)
    visits=_integer(value['nodeVisits'],0,NODE_CAP)
    fonts=[_integer(value[name],0,2)for name in('fontStatusBefore','fontStatusAfter')]
    display=_integer(value['rootDisplayCode'],0,7)
    media=[_integer(value[name],0,1)for name in('printMediaKnown','printMediaMatches')]
    _need(media[0]==1 or media[1]==0)
    _need(type(value['pages'])is list and type(value['viewport'])is list)
    if code:
        _need(value['pages']==value['viewport']==[])
        return dict(schemaVersion=1,failureCode=code,nodeVisits=visits,fontStatusBefore=fonts[0],fontStatusAfter=fonts[1],
            rootDisplayCode=display,printMediaKnown=media[0],printMediaMatches=media[1],viewport=[],pages=[])
    _need(1<=len(value['pages'])<=PAGE_CAP)
    viewport=_numbers(value['viewport'],3)
    _need(1<=viewport[0]<=100000 and 1<=viewport[1]<=100000 and 0.1<=viewport[2]<=16,11)
    pages=[];texts=paths=0
    for page_index,page in enumerate(value['pages'],1):
        _need(type(page)is dict and set(page)=={'pageCode','viewBox','pageBoxState','pageBox','svgBoxState','svgBox',
            'pageDisplayCode','svgDisplayCode','texts','paths'})
        _integer(page['pageCode'],page_index,page_index)
        _need(type(page['texts'])is list and type(page['paths'])is list
            and len(page['texts'])<=TEXT_CAP and len(page['paths'])<=PATH_CAP)
        text_rows=[];path_rows=[]
        for row in page['texts']:
            _need(type(row)is list and len(row)==11)
            texts+=1;_integer(row[0],texts,texts);_need(texts<=TEXT_CAP)
            specified=_integer(row[3],0,1);length=_number(row[4],0)
            _need(specified==1 or length==0,11)
            size=_number(row[5],0,10000);_need(size>0,11)
            bbox_state,bbox=_geometry(row[7],row[8]);ctm_state,ctm=_geometry(row[9],row[10],True)
            text_rows.append([texts,_number(row[1]),_number(row[2]),specified,length,size,
                _integer(row[6],0,4),bbox_state,bbox,ctm_state,ctm])
        for row in page['paths']:
            _need(type(row)is list and len(row)==5)
            paths+=1;_integer(row[0],paths,paths);_need(paths<=PATH_CAP)
            bbox_state,bbox=_geometry(row[1],row[2]);ctm_state,ctm=_geometry(row[3],row[4],True)
            path_rows.append([paths,bbox_state,bbox,ctm_state,ctm])
        page_state,page_box=_geometry(page['pageBoxState'],page['pageBox'])
        svg_state,svg_box=_geometry(page['svgBoxState'],page['svgBox'])
        pages.append(dict(pageCode=page_index,viewBox=_box(page['viewBox'],True),
            pageBoxState=page_state,pageBox=page_box,svgBoxState=svg_state,svgBox=svg_box,
            pageDisplayCode=_integer(page['pageDisplayCode'],0,7),svgDisplayCode=_integer(page['svgDisplayCode'],0,7),texts=text_rows,paths=path_rows))
    _need(texts+paths>0 and visits>=1+2*len(pages)+texts+paths,11)
    return dict(schemaVersion=1,failureCode=0,nodeVisits=visits,fontStatusBefore=fonts[0],fontStatusAfter=fonts[1],
        rootDisplayCode=display,printMediaKnown=media[0],printMediaMatches=media[1],viewport=viewport,pages=pages)


def make_packet(case_code,snapshot):
    _need(type(case_code)is int and case_code in(5,6))
    value=validate_snapshot(snapshot)
    return dict(schemaVersion=1,diagnosticOnly=1,syntheticOnly=1,sourceReportedOnly=1,
        sourceQualified=0,qualification=0,acceptanceEligible=0,fontIdentityKnown=0,
        caseCode=case_code,observationKnown=int(value['failureCode']==0),snapshot=value)


def validate_packet(value):
    keys={'schemaVersion','diagnosticOnly','syntheticOnly','sourceReportedOnly','sourceQualified',
        'qualification','acceptanceEligible','fontIdentityKnown','caseCode','observationKnown','snapshot'}
    _need(type(value)is dict and set(value)==keys)
    for name in('schemaVersion','diagnosticOnly','syntheticOnly','sourceReportedOnly'):_integer(value[name],1,1)
    for name in('sourceQualified','qualification','acceptanceEligible','fontIdentityKnown'):_integer(value[name],0,0)
    result=make_packet(value['caseCode'],value['snapshot'])
    _integer(value['observationKnown'],result['observationKnown'],result['observationKnown'])
    return result


def packet_bytes(value):
    # Serialize only the fresh, validated numeric structure, never raw JS data.
    packet=validate_packet(value)
    raw=(json.dumps(packet,ensure_ascii=True,allow_nan=False,separators=(',',':'))+'\n').encode('ascii')
    _need(len(raw)<=BYTE_CAP,12);return raw


def read_packet(raw):
    _need(type(raw)is bytes and 0<len(raw)<=BYTE_CAP,12)
    def pairs(rows):
        value={}
        for key,item in rows:_need(key not in value);value[key]=item
        return value
    def integer(text):_need(len(text)<=20);return int(text)
    def forbidden(_):raise GeometryError(10)
    try:value=json.loads(raw.decode('ascii'),object_pairs_hook=pairs,parse_int=integer,parse_constant=forbidden)
    except GeometryError:raise
    except (ValueError,TypeError,UnicodeError,RecursionError):raise GeometryError(10)from None
    return validate_packet(value)


def _runtime_bindings():
    """Admit only the frame channel generated for the pinned Python package."""
    try:
        from playwright._repo_version import version
        _need(type(version)is str and version=='1.65.1',8)
        from playwright.sync_api import Page,Frame
        from playwright._impl.page import Page as ImplPage
        from playwright._impl.frame import Frame as ImplFrame
        from playwright._impl.protocol_channels import FrameChannel
        from playwright._impl.js_handle import serialize_argument,parse_result
        return Page,Frame,ImplPage,ImplFrame,FrameChannel,serialize_argument,parse_result
    except Exception:raise GeometryError(8)from None


def bounded_snapshot(page):
    """One ordinary sync RPC on the same frame; no public evaluate fallback.

    1000ms is the requested server action timeout, not an absolute RPC wall cap:
    instrumentation before/after and a stalled transport can take additional time.
    No extra connection, thread, asyncio waiter or task wrapper is introduced.
    """
    try:
        Page,Frame,ImplPage,ImplFrame,FrameChannel,serialize_argument,parse_result=_runtime_bindings()
        _need(type(page)is Page and type(page._impl_obj)is ImplPage,8)
        frame=page.main_frame;_need(type(frame)is Frame and type(frame._impl_obj)is ImplFrame,8)
        impl=frame._impl_obj;channel=impl._channel
        _need(type(channel)is FrameChannel and channel._object is impl
            and impl._page is page._impl_obj and page._impl_obj._main_frame is impl,8)
        parameters=tuple(inspect.signature(FrameChannel.evaluateExpression).parameters.values())
        _need(tuple(p.name for p in parameters)==('self','expression','isFunction','arg','timeout')
            and all(p.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD for p in parameters)
            and all(p.default is inspect.Parameter.empty for p in parameters[:4])
            and parameters[4].default==0,8)
        _need(tuple(inspect.signature(Frame._sync).parameters)==('self','awaitable')
            and tuple(inspect.signature(serialize_argument).parameters)==('arg','register_callback')
            and inspect.signature(serialize_argument).parameters['register_callback'].default is None
            and tuple(inspect.signature(parse_result).parameters)==('value',),8)
    except Exception:raise GeometryError(8)from None
    try:
        # Mirror Frame.evaluate in 1.65.1, with a finite server timeout.
        result=frame._sync(channel.evaluateExpression(expression=OBSERVATION_JS,
            isFunction=None,arg=serialize_argument(None),timeout=SERVER_TIMEOUT_MS))
        return parse_result(result['value'])
    except Exception:raise GeometryError(9)from None


def _failed_snapshot(code):
    return dict(schemaVersion=1,failureCode=code,nodeVisits=0,fontStatusBefore=0,fontStatusAfter=0,
        rootDisplayCode=0,printMediaKnown=0,printMediaMatches=0,viewport=[],pages=[])


def observe_print_geometry(session,case_name,folder):
    """At most one numeric file/read for either exact owned basic fixture case."""
    if type(case_name)is not str or case_name not in('basic-hwp','basic-hwpx'):return False
    code=5 if case_name=='basic-hwp'else 6
    try:
        # Reserve before RPC so a repeated invocation never re-observes or overwrites.
        with (Path(folder)/FILENAME).open('xb')as stream:
            try:value=bounded_snapshot(session.page)
            except GeometryError as error:value=_failed_snapshot(error.code)
            except Exception:value=_failed_snapshot(9)
            try:raw=packet_bytes(make_packet(code,value))
            except GeometryError as error:raw=packet_bytes(make_packet(code,_failed_snapshot(error.code)))
            except Exception:raw=packet_bytes(make_packet(code,_failed_snapshot(10)))
            stream.write(raw)
        return True
    except Exception:return False


# The editor removes its temporary print tree on afterprint. Keep only a
# closure in the original execution context, never a page-global property.
_ARM_JS = """() => {
  const owner = document;
  const snapshot = (""" + OBSERVATION_JS + """);
  const media = matchMedia('print');
  let result = null;
  let started = false;
  function stop() {
    window.removeEventListener('beforeprint', begin, true);
    window.removeEventListener('afterprint', end, true);
    media.removeEventListener('change', change);
  }
  function measure() {
    stop();
    try { result = snapshot(); } catch { result = 15; }
  }
  function end(event) {
    if (event.isTrusted && event.target === window && document === owner) stop();
  }
  function change(event) {
    if (!event.isTrusted || event.target !== media || !started || document !== owner) return;
    if (event.matches && media.matches) measure();
  }
  function begin(event) {
    if (!event.isTrusted || event.target !== window || document !== owner || started) return;
    started = true;
    // Chromium can fire beforeprint while screen CSS still hides the root.
    if (media.matches) measure();
    else media.addEventListener('change', change, {passive: true});
  }
  window.addEventListener('afterprint', end, {capture: true, passive: true});
  window.addEventListener('beforeprint', begin, {capture: true, passive: true});
  return () => {
    stop();
    if (document !== owner) return 13;
    return result === null ? (started ? 16 : 12) : result;
  };
}"""


def _arm_frame(page):
    """One handle on the pinned frame, one read, then disposal. No input or navigation."""
    Page, Frame, ImplPage, ImplFrame, FrameChannel, serialize, parse = _runtime_bindings()
    from playwright._impl.errors import is_target_closed_error
    from playwright._impl.js_handle import JSHandle
    from playwright._impl.protocol_channels import JSHandleChannel
    _need(type(page) is Page and type(page._impl_obj) is ImplPage, 8)
    frame = page.main_frame
    _need(type(frame) is Frame and type(frame._impl_obj) is ImplFrame, 8)
    impl = frame._impl_obj
    channel = impl._channel
    _need(type(channel) is FrameChannel and channel._object is impl and impl._page is page._impl_obj
          and page._impl_obj._main_frame is impl, 8)
    for call in (FrameChannel.evaluateExpressionHandle, JSHandleChannel.evaluateExpression):
        params = inspect.signature(call).parameters
        _need(tuple(params) == ('self', 'expression', 'isFunction', 'arg', 'timeout')
              and params['timeout'].default == 0, 8)
    _need(tuple(inspect.signature(JSHandleChannel.dispose).parameters) == ('self','timeout'), 8)
    handle = frame._sync(channel.evaluateExpressionHandle(
        expression=_ARM_JS, isFunction=None, arg=serialize(None), timeout=SERVER_TIMEOUT_MS))['handle']
    _need(type(handle) is JSHandleChannel and type(handle._object) is JSHandle
          and handle._object._channel is handle and handle._object._connection is impl._connection, 8)

    def take():
        cleanup_failed = False
        try:
            if (page.main_frame is not frame or frame._impl_obj is not impl
                    or impl._channel is not channel or page._impl_obj._main_frame is not impl):
                value = _failed_snapshot(13)
            else:
                response = frame._sync(handle.evaluateExpression(
                    expression='read => read()', isFunction=True, arg=serialize(None), timeout=SERVER_TIMEOUT_MS))
                data = parse(response['value'])
                value = _failed_snapshot(data) if type(data) is int and data in (12, 13, 15, 16) else data
        finally:
            try:
                frame._sync(handle.dispose(timeout=SERVER_TIMEOUT_MS))
            except Exception as error:
                # Match JSHandle.dispose on a closed target. Never mask a
                # read exception or a more specific earlier failure.
                cleanup_failed = not is_target_closed_error(error)
        if cleanup_failed and type(value) is dict and value.get('failureCode') == 0:
            return _failed_snapshot(17)
        return value
    return take


def arm_print_geometry(resources, session, case_name, folder):
    """Reserve the existing exclusive file before the modal dialog, then drain on exit."""
    if session.mode != 'native' or type(case_name) is not str or case_name not in ('basic-hwp','basic-hwpx'):
        return
    code = 5 if case_name == 'basic-hwp' else 6
    try:
        # The ordinary snapshot hook uses the same exclusive pathname and
        # therefore cannot issue another query while the dialog blocks JS.
        stream = (Path(folder)/FILENAME).open('xb')
    except OSError:
        return
    take = None

    def finish():
        try:
            with stream:
                try:
                    value = _failed_snapshot(14) if take is None else take()
                    raw = packet_bytes(make_packet(code, value))
                except Exception:
                    raw = packet_bytes(make_packet(code, _failed_snapshot(15)))
                stream.write(raw)
        except Exception:
            pass  # The original print result and cleanup always take precedence.

    try:
        resources.callback(finish)
    except Exception:
        stream.close()
        raise
    try:
        take = _arm_frame(session.page)
    except Exception:
        pass  # No retry. The exit callback records the unavailable observation.
