"""Draft native stage, requiring an observed Source-built generator and immutable source copy.

Not executed in this Linux draft. Workflow build remains a mandatory authority:
--expected-generator-sha256 must come from the same Source job's built binary.
"""
import argparse,hashlib,json,os,subprocess,sys
from pathlib import Path
import structured_oracle as oracle
HERE=Path(__file__).resolve().parent
ROOT=next(p for p in HERE.parents if (p/'config/upstream.lock.json').is_file())
sys.path[:0]=[str(ROOT/'e2e'),str(ROOT/'scripts')]
from mcp_worker import current_binding,strict_json,WorkerWatch
from native_architecture import verify_process,verify_host,verify_executable
import windows_components as components
from valid_companion import helpers,verify_generation

INPUTS=('structured.hwp','structured.hwpx','checkerboard.png','generation.json')
TRANSPORT_KEYS={'formatVersion','repository','sourceCommit','sourceRun','runAttempt','architecture',
                'editorProvenanceSha256','sourceContractSha256','generatorSha256','inputSha256','helperSha256'}

_NUMERIC_PREFIX=b'OPENGEUL_STRUCTURED_GENERATE_NUMERIC_V1 '
_NUMERIC_WRITE=os.write
_NUMERIC_DUMPS=json.dumps
_SOURCE_CODES={str(ROOT/name):index for index,name in enumerate((
    'e2e/structured_cli_mcp/stage_structured.py','e2e/structured_cli_mcp/structured_oracle.py',
    'e2e/structured_cli_mcp/valid_companion.py','e2e/mcp_worker.py','e2e/native_architecture.py',
    'scripts/windows_components.py','scripts/buildkit.py','scripts/com_source_contract.py',
    'scripts/native_source_contract.py','scripts/stored_lineseg_origin.py',
    'scripts/hwpx_persistence_verification.py','scripts/wasm_artifacts.py',
    'scripts/prepare_native_tests.py','scripts/pdf_search_text.py','scripts/pdf_font_resolution.py',
    'scripts/renderer_font_candidates.py'),1)}
_EXCEPTION_CODES={ValueError:1,AssertionError:2,OSError:3,FileNotFoundError:4,PermissionError:5,
    subprocess.TimeoutExpired:6,json.JSONDecodeError:7,UnicodeDecodeError:8,KeyError:9,TypeError:10,
    AttributeError:11,RuntimeError:12,TimeoutError:13,BrokenPipeError:14,ProcessLookupError:15,FileExistsError:16}


def _exception_numbers(exc):
    value=dict(knownMask=0,exceptionCode=0,errno=0,winerror=0,traceSeen=0,traceTruncated=0,frames=[])
    code=_EXCEPTION_CODES.get(type(exc),0)
    if type(code) is int and 1<=code<=16:value.update(knownMask=1,exceptionCode=code)
    # Only exact builtin OSError types have their optional scalar fields read.
    if code in (3,4,5,13,14,15,16):
        for field,bit in (('errno',2),('winerror',4)):
            try:
                number=getattr(exc,field,None)
                if type(number) is int and 0<=number<1<<32:
                    value[field]=number;value['knownMask']|=bit
            except BaseException:pass
    try:
        tb=BaseException.__traceback__.__get__(exc,type(exc))
        while tb is not None and value['traceSeen']<64:
            value['traceSeen']+=1;filename=tb.tb_frame.f_code.co_filename;line=tb.tb_lineno
            file_code=_SOURCE_CODES.get(filename,0) if type(filename) is str and len(filename)<=512 else 0
            if type(file_code) is int and 1<=file_code<=16 and type(line) is int and 1<=line<=1_000_000:
                if len(value['frames'])<16:value['frames'].append([file_code,line])
                else:value['traceTruncated']=1
            tb=tb.tb_next
        value['traceTruncated']|=int(tb is not None)
        value['knownMask']|=8
        if not value['traceTruncated']:value['knownMask']|=16
    except BaseException:
        value.update(traceSeen=0,traceTruncated=0,frames=[])
    return value


def _numeric_record(value):
    keys={'schemaVersion','diagnosticOnly','sourceAuthority','acceptanceEligible','sequence','phaseCode',
        'eventCode','knownMask','exceptionCode','errno','winerror','traceSeen','traceTruncated','frames'}
    assert type(value) is dict and set(value)==keys
    assert all(type(value[k]) is int and 0<=value[k]<1<<32 for k in keys-{'frames'})
    assert value['schemaVersion']==value['diagnosticOnly']==1 and value['sourceAuthority']==value['acceptanceEligible']==0
    assert 1<=value['sequence']<=32 and 1<=value['phaseCode']<=15 and value['eventCode'] in (1,2,3)
    assert value['knownMask']<32 and value['exceptionCode']<=16 and value['traceSeen']<=64 and value['traceTruncated'] in (0,1)
    rows=value['frames'];assert type(rows) is list and len(rows)<=16
    assert all(type(row) is list and len(row)==2 and all(type(n) is int for n in row)
        and 1<=row[0]<=16 and 1<=row[1]<=1_000_000 for row in rows)
    assert len(rows)<=value['traceSeen']
    mask=value['knownMask']
    assert bool(mask&1)==bool(value['exceptionCode'])
    assert mask&2 or value['errno']==0
    assert mask&4 or value['winerror']==0
    assert not mask&6 or value['exceptionCode'] in (3,4,5,13,14,15,16)
    assert mask&8 or not rows and value['traceSeen']==value['traceTruncated']==0
    assert not mask&16 or mask&8 and value['traceTruncated']==0
    if value['eventCode']!=3:
        assert mask==value['exceptionCode']==value['errno']==value['winerror']==value['traceSeen']==value['traceTruncated']==0 and not rows
    raw=_NUMERIC_PREFIX+_NUMERIC_DUMPS(value,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False).encode('ascii')+b'\n'
    assert len(raw)<=1024
    return raw


class _GenerateObserver:
    def __init__(self):self.count=0;self.disabled=False
    def emit(self,phase,event,exc=None):
        try:
            if self.disabled or type(self.count) is not int or not 0<=self.count<32:return
            self.count+=1
            value=dict(schemaVersion=1,diagnosticOnly=1,sourceAuthority=0,acceptanceEligible=0,
                sequence=self.count,phaseCode=phase,eventCode=event,knownMask=0,exceptionCode=0,
                errno=0,winerror=0,traceSeen=0,traceTruncated=0,frames=[])
            if exc is not None:
                try:value.update(_exception_numbers(exc))
                except BaseException:pass
            raw=_numeric_record(value)
            # One unbuffered write only. Do not flush/close/replace sys.stdout,
            # retry partial writes, or change the interpreter's exit behavior.
            written=_NUMERIC_WRITE(1,raw)
            if type(written) is not int or written!=len(raw):self.disabled=True
        except BaseException:
            try:self.disabled=True
            except BaseException:pass


class _GeneratePhase:
    def __init__(self,observer,code):self.observer=observer;self.code=code
    def __enter__(self):
        try:self.observer.emit(self.code,1)
        except BaseException:pass
    def __exit__(self,kind,exc,tb):
        try:self.observer.emit(self.code,3 if kind is not None else 2,exc)
        except BaseException:pass
        return False


class _NoGeneratePhase:
    def __enter__(self):pass
    def __exit__(self,*args):return False


_NO_GENERATE_PHASE=_NoGeneratePhase()
_GENERATE_PHASE_TYPE=_GeneratePhase
def _phase(observer,code):
    try:
        if observer is None:return _NO_GENERATE_PHASE
        value=_GeneratePhase(observer,code)
        return value if type(value) is _GENERATE_PHASE_TYPE else _NO_GENERATE_PHASE
    except BaseException:return _NO_GENERATE_PHASE


def require(value,message):
    if not value:raise ValueError(message)
def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def input_hashes(folder):
    files,directories=components.tree(Path(folder),16*1024*1024)
    require(not directories and set(files)==set(INPUTS),'Exactly four regular owned structured input files are required')
    return {name:files[name]['sha256'] for name in INPUTS}

def verify_transport(value,package,binding,architecture,folder,helper_map):
    require(type(value) is dict and set(value)==TRANSPORT_KEYS and type(value['formatVersion']) is int and value['formatVersion']==1,
            'Exact structured editor input binding is required')
    require(value['repository']=='ATLKR/OpenGeul' and value['architecture']==architecture and
            all(value[key]==expected for key,expected in binding.items()),'Structured input source/run/attempt/architecture differs')
    require(package.get('repository')=='ATLKR/OpenGeul' and package.get('architecture')==architecture and
            package.get('commit')==binding['sourceCommit'] and package.get('runId')==binding['sourceRun'],
            'Structured input package source differs')
    provenance=package.get('windowsComponents',{})
    require(all(provenance.get(key)==expected for key,expected in
            {'repository':'ATLKR/OpenGeul','commit':binding['sourceCommit'],'runId':binding['sourceRun'],'runAttempt':binding['runAttempt']}.items()),
            'Structured input component source differs')
    editor=provenance.get('components',{}).get('editor',{})
    require(value['editorProvenanceSha256']==editor.get('provenanceSha256') and
            value['sourceContractSha256']==provenance.get('sourceContractSha256') and
            value['helperSha256']==helper_map and value['inputSha256']==input_hashes(folder),
            'Structured input differs from externally bound editor/source/helpers/bytes')
    for key in ('editorProvenanceSha256','sourceContractSha256','generatorSha256'):
        require(type(value[key]) is str and components.SHA.fullmatch(value[key]),'Structured input SHA differs')
    return value['generatorSha256']

def generate(a):
    try:observer=_GenerateObserver()
    except BaseException:observer=None
    return _generate(a,observer)

def _generate(a,_observation):
    with _phase(_observation,1):binding=current_binding()
    with _phase(_observation,2):
        verify_host(a.architecture);verify_executable(a.generator_exe,a.architecture)
        components.regular(a.generator_exe)
    with _phase(_observation,3):
        require(digest(a.generator_exe)==a.expected_generator_sha256,'Built same-job native generator SHA differs')
    with _phase(_observation,4):
        components._ancestors(a.prepared_source)
        source=a.prepared_source;_,contract=components.source_contract(source,components.configured())
    with _phase(_observation,5):
        relative='apps/desktop/src-tauri/examples/opengeul-structured-fixtures.rs';copied=source/relative
        components.regular(copied)
        require(copied.is_file() and not copied.is_symlink() and digest(copied)==digest(HERE/'generate_structured.rs'),'Prepared native target differs from owned generator')
    with _phase(_observation,6):
        expected=strict_json((HERE/'expected.json').read_bytes());components.fresh(a.out);a.out.mkdir(parents=True)
        (a.out/'checkerboard.png').write_bytes(oracle.checkerboard())
    native=None;process=None
    try:
        with _phase(_observation,7):
            process=subprocess.Popen([str(a.generator_exe.resolve()),str(a.out.resolve())],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,cwd=source/'apps/desktop/src-tauri')
        with _phase(_observation,8):
            native=verify_process(process.pid,a.generator_exe,a.architecture,handle=int(process._handle));watch=WorkerWatch(native,a.generator_exe,a.expected_generator_sha256,a.architecture,context='portable');native['createdFileTime']=watch.created(int(process._handle))
        with _phase(_observation,9):
            raw,_=process.communicate(timeout=60);require(process.returncode==0 and len(raw)<=65536,'Actual native structured generator failed')
        with _phase(_observation,10):
            reply=strict_json(raw)
            require(reply=={'generated':True,'files':['structured.hwp','structured.hwpx'],'table':{'section':0,'paragraph':4,'control':0}},'Explicit native generator output differs')
        with _phase(_observation,11):
            require((a.out/'structured.hwp').read_bytes().startswith(bytes.fromhex('d0cf11e0a1b11ae1')) and (a.out/'structured.hwp').stat().st_size<=oracle.CAP,'Generated HWP CFB missing/unbounded')
        with _phase(_observation,12):original=oracle.inspect_hwpx(a.out/'structured.hwpx',expected)
        with _phase(_observation,13):oracle.verify_original(original,expected)
        with _phase(_observation,14):
            # No preflight native outcome is represented as CLI/MCP feature success.
            proof={'formatVersion':1,**binding,'architecture':a.architecture,'sourceContractSha256':hashlib.sha256(components.encoded(contract)).hexdigest(),'generatorSha256':digest(HERE/'generate_structured.rs'),'stageSha256':digest(Path(__file__)),'oracleSha256':digest(HERE/'structured_oracle.py'),'definitionSha256':digest(HERE/'expected.json'),'lockSha256':digest(ROOT/'config/upstream.lock.json'),'preparedGeneratorSha256':digest(copied),'generatorNative':native,'generatorExitCode':process.returncode,'stdoutSha256':hashlib.sha256(raw).hexdigest(),'stdoutBytes':len(raw),'inputs':{n:digest(a.out/n) for n in ('structured.hwp','structured.hwpx','checkerboard.png')},'independentOriginalVerified':True}
            (a.out/'generation.json').write_text(json.dumps(proof,ensure_ascii=False,sort_keys=True,indent=2)+'\n',encoding='utf-8')
            input_hashes(a.out)
    finally:
        with _phase(_observation,15):
            if process and process.poll() is None:process.kill();process.wait(timeout=10)
def seal(a):
    binding=current_binding();verify_host(a.architecture)
    components.regular(a.generator_exe);verify_executable(a.generator_exe,a.architecture)
    editor=components.validate_component(a.editor_component,'editor',components.identity(),components.configured(),architecture=a.architecture)
    require(editor['runAttempt']==binding['runAttempt'],'Structured fixtures require this exact editor attempt')
    source_hash=hashlib.sha256(components.encoded(editor['source'])).hexdigest()
    hashes=input_hashes(a.fixtures);helper_map=helpers();generator_hash=digest(a.generator_exe)
    generation=strict_json((a.fixtures/'generation.json').read_bytes())
    verify_generation(generation,binding,helper_map,a.architecture,generator_hash,hashes,source_hash)
    value={'formatVersion':1,'repository':'ATLKR/OpenGeul',**binding,'architecture':a.architecture,
           'editorProvenanceSha256':digest(a.editor_component/'provenance.json'),'sourceContractSha256':source_hash,
           'generatorSha256':generator_hash,'inputSha256':hashes,'helperSha256':helper_map}
    components.fresh(a.out)
    with a.out.open('xb') as stream:stream.write(components.encoded(value))

def main():
    p=argparse.ArgumentParser();sub=p.add_subparsers(dest='command',required=True)
    g=sub.add_parser('generate');g.add_argument('--generator-exe',type=Path,required=True);g.add_argument('--expected-generator-sha256',required=True);g.add_argument('--prepared-source',type=Path,required=True);g.add_argument('--architecture',choices=('x64','arm64'),required=True);g.add_argument('--out',type=Path,required=True)
    s=sub.add_parser('seal');s.add_argument('--generator-exe',type=Path,required=True);s.add_argument('--editor-component',type=Path,required=True);s.add_argument('--fixtures',type=Path,required=True);s.add_argument('--architecture',choices=('x64','arm64'),required=True);s.add_argument('--out',type=Path,required=True)
    a=p.parse_args();(generate if a.command=='generate' else seal)(a)

if __name__=='__main__':
    try:main()
    except Exception:raise SystemExit('Owned structured fixture generation/sealing failed; no native success is claimed.') from None
