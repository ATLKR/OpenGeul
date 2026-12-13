"""Observe installed Windows Skia tools; never qualify a build or install a toolchain.

Only a verified installed tuple may replace three process settings. Unknown observations
leave Cargo/Skia's original decision intact, including binary-cache success paths.
"""
from __future__ import annotations
import argparse
import ctypes
import hashlib
import json
import ntpath
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = ('LLVM_HOME', 'LIBCLANG_PATH', 'SKIA_GN_ARGS')
PRESERVED, SELECTED, NO_COMPATIBLE, AMBIGUOUS, EXISTING_ARGUMENTS, OBSERVATION_FAILED, UNKNOWN_CURRENT = range(7)
MAX_OUTPUT = 4096
MACHINES = (0x8664, 0xAA64)
VERSION = r'([1-9][0-9]*)\.([0-9]+)\.([0-9]+)'
TOOLSET = re.compile(r'[1-9][0-9]\.[0-9]{2}\.[0-9]{5}')


class Budget:
    def __init__(self, seconds=20): self.deadline = time.monotonic()+seconds
    def remaining(self):
        remaining=self.deadline-time.monotonic()
        if remaining <= 0: raise TimeoutError
        return remaining
    def check(self): self.remaining()


class RetirementUnknown(Exception):
    """The only owned query was not confirmed retired; stop the whole inventory."""


def settings(env=None):
    env=os.environ if env is None else env
    return {key:env.get(key) for key in SETTINGS}


def query_environment(env=None):
    """The query child needs Windows SxS roots, not the caller's full environment."""
    env=os.environ if env is None else env
    result={}
    for name in ('SystemRoot','WINDIR','TEMP','TMP'):
        value=env.get(name)
        if value is None: continue
        if (not isinstance(value,str) or not re.match(r'^[A-Za-z]:\\',value)
                or any(c in value for c in ('\0','\r','\n','%'))
                or any(part in ('.','..') or part.endswith((' ','.'))
                       for part in value[3:].split('\\') if part)):
            raise ValueError
        result[name]=value
    if not result.get('SystemRoot') or not ntpath.basename(ntpath.normpath(result['SystemRoot'])): raise ValueError
    if ('WINDIR' in result and ntpath.normcase(ntpath.normpath(result['WINDIR']))
            !=ntpath.normcase(ntpath.normpath(result['SystemRoot']))): raise ValueError
    return result


def plain(path, budget):
    budget.check(); path=Path(path)
    if not path.is_absolute(): raise ValueError
    for parent in (path, *path.parents):
        budget.check(); st=parent.lstat()
        if stat.S_ISLNK(st.st_mode) or getattr(st,'st_file_attributes',0)&0x400: raise ValueError
    return path


def pin(path, budget):
    path=plain(path,budget); before=path.stat()
    if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= 256*1024*1024: raise ValueError
    digest=hashlib.sha256()
    with path.open('rb') as source:
        while True:
            budget.check(); part=source.read(1024*1024)
            if not part: break
            digest.update(part)
    budget.check(); after=path.stat()
    identity=lambda s:(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns)
    if identity(before)!=identity(after): raise ValueError
    return (*identity(after),digest.hexdigest())


def require_pin(path, expected, budget):
    if pin(path,budget)!=expected: raise ValueError


def machine(path, budget):
    budget.check()
    with Path(path).open('rb') as file:
        head=file.read(64)
        if len(head)!=64 or head[:2]!=b'MZ': raise ValueError
        offset=struct.unpack_from('<I',head,60)[0]
        if not 64<=offset<=1024*1024: raise ValueError
        budget.check(); file.seek(offset); pe=file.read(6)
        if len(pe)!=6 or pe[:4]!=b'PE\0\0': raise ValueError
    value=struct.unpack_from('<H',pe,4)[0]
    if value not in MACHINES: raise ValueError
    return value


def library_machine(path,budget):
    """Read a standard COFF archive member, never infer target ISA from a filename."""
    with Path(path).open('rb') as file:
        budget.check()
        if file.read(8)!=b'!<arch>\n': raise ValueError
        for _ in range(128):
            budget.check(); header=file.read(60)
            if len(header)!=60 or header[58:]!=b'`\n': raise ValueError
            size=int(header[48:58].strip()); offset=file.tell()
            if size<0 or offset+size>Path(path).stat().st_size: raise ValueError
            if header[:16].strip() not in (b'/',b'//'):
                value=file.read(min(size,20))
                if len(value)<8: raise ValueError
                result=struct.unpack_from('<H',value,6 if value[:4]==b'\0\0\xff\xff' else 0)[0]
                if result not in MACHINES: raise ValueError
                return result
            file.seek(offset+size+(size&1))
    raise ValueError


def version(raw,kind):
    if not isinstance(raw,bytes) or not 0<len(raw)<=MAX_OUTPUT: raise ValueError
    text=raw.decode('ascii')
    pattern=(r'(?m)^clang version '+VERSION+r'(?:[ \r\n]|$)' if kind=='clang'
             else r'(?m)^LLD '+VERSION+r'(?:[ \r\n]|$)')
    matches=re.findall(pattern,text)
    if len(matches)!=1: raise ValueError
    return tuple(map(int,matches[0]))


def header_minimum(text):
    pattern=(r'#elif defined\(__clang__\)\s*\n#if __clang_major__ < ([1-9][0-9]*)\s*\n'
             r'_EMIT_STL_ERROR\(STL1000, "Unexpected compiler version, expected Clang '
             r'([1-9][0-9]*)(?:\.0\.0)? or newer\."\);')
    matches=re.findall(pattern,text)
    if len(matches)!=1 or matches[0][0]!=matches[0][1]: raise ValueError
    return int(matches[0][0])


def command(argv,budget,limit=MAX_OUTPUT,*,env=None):
    """Own one bounded version query; regular stdout avoids descendant pipe drains."""
    budget.check(); child_env=query_environment(env)
    if os.name=='nt' and not plain(Path(child_env['SystemRoot']),budget).is_dir(): raise ValueError
    folder=ROOT/'.work'; folder.mkdir(exist_ok=True)
    plain(folder,budget); process=None
    with tempfile.TemporaryFile(dir=folder) as output:
        try:
            budget.check()
            process=subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=output,
                                     stderr=subprocess.DEVNULL,shell=False,env=child_env)
            code=process.wait(timeout=min(2,budget.remaining()))
            budget.check()
            if code!=0 or output.tell()>limit: raise ValueError
            output.seek(0); raw=output.read(limit+1); budget.check()
            if len(raw)>limit: raise ValueError
            return raw
        finally:
            if process is not None and process.poll() is None:
                try:
                    process.kill()
                    # No fresh cleanup budget or later candidate after uncertain retirement.
                    process.wait(timeout=max(0,min(.25,budget.deadline-time.monotonic())))
                except (OSError,subprocess.SubprocessError): raise RetirementUnknown from None


def libclang_version(path):
    """Runs only in the bounded child; C ABI matches clang-c/CXString.h."""
    class CXString(ctypes.Structure):
        _fields_=[('data',ctypes.c_void_p),('private_flags',ctypes.c_uint)]
    library=ctypes.CDLL(str(path),winmode=0x1100)
    library.clang_getClangVersion.argtypes=[]; library.clang_getClangVersion.restype=CXString
    library.clang_getCString.argtypes=[CXString]; library.clang_getCString.restype=ctypes.c_char_p
    library.clang_disposeString.argtypes=[CXString]; library.clang_disposeString.restype=None
    value=library.clang_getClangVersion()
    try:
        raw=library.clang_getCString(value)
        if raw is None or len(raw)>MAX_OUTPUT: raise ValueError
        return version(raw,'clang')
    finally: library.clang_disposeString(value)


def compatible(row):
    try:
        versions=[row[key] for key in ('clang','lld','libclang')]
        return (row['known'] is True and row['sameRoot'] is True and row['unchanged'] is True
                and type(row['minimum']) is int and row['minimum']>0
                and all(type(v) in (tuple,list) and len(v)==3 and all(type(n) is int and n>=0 for n in v) for v in versions)
                and all(tuple(v)==tuple(versions[0]) for v in versions)
                and row['resource'][0]==versions[0][0] and versions[0][0]>=row['minimum']
                and type(row['machine']) is int and row['machine'] in MACHINES)
    except (KeyError,TypeError,IndexError): return False


def parsed_args(value):
    if not value: return {}
    pattern=r'\s*(win_vc|win_toolchain_version)="([^"\r\n]+)"'
    result={}; position=0
    while position<len(value):
        match=re.compile(pattern).match(value,position)
        if not match or match[1] in result: raise ValueError
        result[match[1]]=match[2]; position=match.end()
    if set(result)!={'win_vc','win_toolchain_version'} or not TOOLSET.fullmatch(result['win_toolchain_version']): raise ValueError
    return result


def select(current,rows,existing_args,*,preserve_unknown=False):
    if current is not None and compatible(current): return {'reasonCode':PRESERVED,'selected':None}
    if current is None and preserve_unknown: return {'reasonCode':UNKNOWN_CURRENT,'selected':None}
    try: parsed_args(existing_args)
    except (ValueError,TypeError): return {'reasonCode':EXISTING_ARGUMENTS,'selected':None}
    good=[row for row in rows if compatible(row)]
    if current is not None:
        same=[row for row in good if (row['vc'],row['toolset'])==(current['vc'],current['toolset'])]
        if same: good=same
    unique={row['key']:row for row in good}
    if len(unique)!=1: return {'reasonCode':AMBIGUOUS if unique else NO_COMPATIBLE,'selected':None}
    return {'reasonCode':SELECTED,'selected':next(iter(unique.values()))}


def summary(result,rows,*,current_known):
    candidates=[]
    for row in rows[:32]:
        clang=row.get('clang',(0,0,0)); candidates.append({
            'known':int(row.get('known') is True),'compatible':int(compatible(row)),
            'clangMajor':clang[0],'clangMinor':clang[1],'clangPatch':clang[2],
            'headerRequiredMajor':row.get('minimum',0),'machine':row.get('machine',0)})
    return {'schemaVersion':1,'reasonCode':result['reasonCode'],'overrideSelected':int(result['selected'] is not None),
            'currentKnown':int(current_known),'candidateCount':len(rows),'candidates':candidates,
            'sourceQualified':0,'buildQualified':0}


def llvm(root,budget,host_machine):
    root=plain(root,budget); paths=[root/'bin'/name for name in ('clang-cl.exe','lld-link.exe','libclang.dll')]
    pins={path:pin(path,budget) for path in paths}
    if any(machine(path,budget)!=host_machine for path in paths): raise ValueError
    clang=version(command([str(paths[0]),'--version'],budget),'clang')
    lld=version(command([str(paths[1]),'--version'],budget),'lld')
    raw=command([sys.executable,'-I','-S',str(Path(__file__).absolute()),'--libclang-version',str(paths[2])],budget)
    value=json.loads(raw)
    if not isinstance(value,dict) or set(value)!={'version'}: raise ValueError
    lib=tuple(value['version'])
    directories=[]
    for path in (root/'lib/clang').iterdir():
        budget.check()
        if len(directories)>=8: raise ValueError
        if path.is_dir() and re.fullmatch(r'[1-9][0-9]*(?:\.[0-9]+){0,2}',path.name):
            directories.append((tuple(int(n) for n in path.name.split('.')),plain(path,budget)))
    if not directories: raise ValueError
    resource,directory=max(directories); resource=(*resource,*([0]*(3-len(resource))))
    include=directory/'include/stddef.h'; pins[include]=pin(include,budget)
    for path,expected in pins.items(): require_pin(path,expected,budget)
    return {'root':root,'clang':clang,'lld':lld,'libclang':lib,'resource':resource,'pins':pins,'machine':host_machine}


def inventory(architecture,config,budget):
    """Fixed public install locations only; environment reads happen in settings()."""
    if os.name!='nt' or architecture not in ('x64','arm64'): raise ValueError
    source=Path(__file__).absolute(); source_pin=pin(source,budget)
    host_machine=machine(sys.executable,budget)
    existing=parsed_args(config['SKIA_GN_ARGS'])
    vswhere=Path(r'C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe')
    vs_pin=pin(vswhere,budget)
    raw=command([str(vswhere),'-products','*','-requires','Microsoft.VisualStudio.Component.VC.Tools.x86.x64',
                 '-format','json','-utf8'],budget,limit=65536)
    instances=json.loads(raw.decode('utf-8-sig'))
    if not isinstance(instances,list) or len(instances)>4: raise ValueError
    vcs=[]
    for instance in instances:
        if instance.get('isComplete') is not True or instance.get('isLaunchable') is not True: continue
        install=plain(Path(instance['installationPath']),budget)
        if install.parent.name not in ('2022','2019','18'): raise ValueError
        vcs.append(plain(install/'VC',budget))
    roots=[Path(r'C:\Program Files\LLVM'),Path(r'C:\LLVM')]
    for vc in vcs: roots.extend((vc/'Tools/Llvm/x64',vc/'Tools/Llvm'))
    # Inherited arbitrary roots are not newly loaded as installed executable/DLL evidence.
    if config['LLVM_HOME'] and Path(config['LLVM_HOME']) not in roots: raise ValueError
    roots=list(dict.fromkeys(root for root in roots if root.is_dir()))
    if len(roots)>4: raise ValueError
    observed=[]
    for root in roots:
        try: observed.append(llvm(root,budget,host_machine))
        except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError): continue
    rows=[]; target_machine={'x64':0x8664,'arm64':0xAA64}[architecture]
    for vc in vcs:
        toolsets=sorted(path for path in (vc/'Tools/MSVC').iterdir() if TOOLSET.fullmatch(path.name))
        if len(toolsets)>8: raise ValueError
        for toolset in toolsets:
            budget.check(); pins={}; minimum=0
            try:
                toolset=plain(toolset,budget)
                for path in (toolset/'include/yvals_core.h',toolset/f'lib/{architecture}/msvcprt.lib'):
                    pins[path]=pin(path,budget)
                header=toolset/'include/yvals_core.h'
                if header.stat().st_size>256*1024: raise ValueError
                minimum=header_minimum(header.read_text(encoding='utf-8-sig'))
                if library_machine(toolset/f'lib/{architecture}/msvcprt.lib',budget)!=target_machine: raise ValueError
                for path,expected in pins.items(): require_pin(path,expected,budget)
            except (OSError,ValueError,UnicodeError): continue
            for observed_llvm in observed:
                root=observed_llvm['root']; all_pins={**pins,**observed_llvm['pins']}
                rows.append({'key':(str(vc),toolset.name,str(root)),'vc':str(vc),'toolset':toolset.name,
                    'llvm':str(root),'clang':observed_llvm['clang'],'lld':observed_llvm['lld'],
                    'libclang':observed_llvm['libclang'],'resource':observed_llvm['resource'],
                    'machine':host_machine,'minimum':minimum,'known':True,'sameRoot':True,
                    'unchanged':True,'pins':all_pins})
                if len(rows)>32: raise ValueError
    # Without an explicit GN tuple inherited VCINSTALLDIR is intentionally unknown.
    current=None
    current_llvm=Path(config['LLVM_HOME']) if config['LLVM_HOME'] else next((r for r in roots if r in (Path(r'C:\Program Files\LLVM'),Path(r'C:\LLVM'))),None)
    for row in rows:
        if (existing and current_llvm is not None and Path(row['llvm'])==current_llvm
                and row['vc']==existing['win_vc'] and row['toolset']==existing['win_toolchain_version']
                and config['LIBCLANG_PATH'] and Path(config['LIBCLANG_PATH']) in
                    (current_llvm/'bin',current_llvm/'bin/libclang.dll')):
            current=row
    # ARM's existing successful/cache path is not a reason to force a different tuple.
    result=select(current,rows,config['SKIA_GN_ARGS'] or '',preserve_unknown=architecture=='arm64')
    selected=result['selected']; override={}
    if selected is not None:
        for path,expected in selected['pins'].items(): require_pin(path,expected,budget)
        root=Path(selected['llvm']); vc=selected['vc']
        if any(c in vc for c in ('"','$','\r','\n')): raise ValueError
        override={'LLVM_HOME':str(root),'LIBCLANG_PATH':str(root/'bin/libclang.dll'),
                  'SKIA_GN_ARGS':f'win_vc="{vc}" win_toolchain_version="{selected["toolset"]}"'}
    require_pin(vswhere,vs_pin,budget); require_pin(source,source_pin,budget)
    budget.check()
    return {'summary':summary(result,rows,current_known=current is not None),'override':override,
            'helperSha256':source_pin[-1]}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--architecture',choices=('x64','arm64'))
    parser.add_argument('--libclang-version')
    args=parser.parse_args()
    try:
        if args.libclang_version:
            if os.name!='nt' or args.architecture: raise ValueError
            print(json.dumps({'version':libclang_version(args.libclang_version)},separators=(',',':')))
            return
        value=inventory(args.architecture,settings(),Budget())
    except (OSError,ValueError,TypeError,KeyError,UnicodeError,TimeoutError,subprocess.SubprocessError,RetirementUnknown):
        if args.libclang_version: raise SystemExit(1) from None
        value={'summary':summary({'reasonCode':OBSERVATION_FAILED,'selected':None},[],current_known=False),
               'override':{},'helperSha256':''}
    # Parent PowerShell captures this control response; only numeric summary is logged.
    print(json.dumps(value,separators=(',',':')))


if __name__=='__main__': main()
