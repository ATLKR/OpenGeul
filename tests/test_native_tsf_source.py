"""Portable wire expressions and native-source boundaries, never Windows success."""
import ast
import ctypes as C
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT=Path(__file__).resolve().parents[1]
FOLDER=ROOT/'e2e/native_tsf_profile'
spec=importlib.util.spec_from_file_location('tsf_worker_source_tested',FOLDER/'worker.py')
w=importlib.util.module_from_spec(spec);spec.loader.exec_module(w)


class NativeSourceTests(unittest.TestCase):
    def test_windows_structures_have_fixed_widths(self):
        self.assertEqual([C.sizeof(kind) for kind in (w.FileTime,w.GuiInfo,w.Message,w.FileInfo)],[8,72,48,52])

    def test_profile_reader_never_activates_writes_compartments_or_reads_text(self):
        source=(FOLDER/'profile_query.cpp').read_text()
        for forbidden in ('ActivateProfile','SetFocus','SetForegroundWindow','SendInput','WriteProcessMemory',
                'PROCESS_VM_WRITE','TF_CreateThreadMgr','ImmSet','GetWindowText','GetCompartment','SetValue'):
            self.assertNotIn(forbidden,source)
        self.assertEqual(source.count('manager->GetActiveProfile(kKeyboard,&profile)'),1)
        self.assertIn('std::memcpy(s->clsid,&profile.clsid',source)
        self.assertIn('std::memcpy(s->profile,&profile.guidProfile',source)
        self.assertIn('reinterpret_cast<uintptr_t>(profile.hkl)',source)
        self.assertIn('GetKeyboardLayout(0)',source)
        self.assertNotIn('hklSubstitute',source)

    def test_target_cleanup_nonce_ack_follows_successful_mapping_handle_and_view_close(self):
        source=(FOLDER/'profile_query.cpp').read_text()
        self.assertLess(source.index('closed=CloseHandle(mapping)'),source.index('const bool unmapped=UnmapViewOfFile(state)'))
        self.assertLess(source.index('const bool unmapped=UnmapViewOfFile(state)'),source.index('PostThreadMessageW('))
        self.assertIn('processed && closed && unmapped && Within(completed)',source)

    def test_com_or_reentry_failure_is_sticky_and_cannot_be_reset_by_later_success(self):
        source=(FOLDER/'profile_query.cpp').read_text()
        self.assertEqual(source.count('InterlockedCompareExchange(reinterpret_cast<volatile LONG*>(&s->status), code, 0)'),1)
        self.assertNotIn('s->status=',source)
        self.assertIn('manager->Release()',source)
        self.assertIn('FileTime(made)!=c.focusThreadCreated',source)

    def test_worker_has_only_stdlib_numeric_regular_file_transport_and_exact_hook_tid(self):
        tree=ast.parse((FOLDER/'worker.py').read_bytes())
        imported={node.names[0].name.split('.')[0] for node in tree.body if isinstance(node,ast.Import)}
        self.assertTrue(imported<={'ctypes','hashlib','importlib','json','os','pathlib','stat','struct','sys'})
        names={node.id for node in ast.walk(tree) if isinstance(node,ast.Name)}
        attrs={node.attr for node in ast.walk(tree) if isinstance(node,ast.Attribute)}
        self.assertFalse(names&{'print','repr','eval'})
        self.assertFalse(attrs&{'communicate','PIPE','environ','SendInput','SetForegroundWindow','SetFocus'})
        hook=next(node for node in ast.walk(tree) if isinstance(node,ast.FunctionDef) and node.name=='install_hook')
        call=next(node for node in ast.walk(hook) if isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute) and node.func.attr=='acquire_slot')
        self.assertEqual(ast.dump(call.args[-1]),ast.dump(ast.parse("request['focusTid']",mode='eval').body))
        self.assertEqual(call.args[0].value,'hook')
        self.assertEqual(call.args[2].value,4)

    def test_pipe_descriptor_and_oversized_regular_input_are_rejected(self):
        read,write=os.pipe()
        try:
            with self.assertRaises(w.Failure): w._regular(read)
        finally:os.close(read);os.close(write)
        import tempfile
        with tempfile.TemporaryFile() as stream:
            stream.write(b'x'*4097);stream.seek(0)
            with self.assertRaises(w.Failure): w._regular(stream.fileno())

    @unittest.skipUnless(shutil.which('c++'),'Portable C++ expression compiler unavailable')
    def test_portable_config_abi_and_foreign_stale_expired_negative_expressions(self):
        source='''#include "wire.h"
using namespace opengeul_tsf;
constexpr Config c{kMagic,1,kWireBytes,0xaa64,300,100,101,200,201,301,
  1300,1000,1100,1200,0x10000000001ULL,0x10000000002ULL,5000,35000,3,7};
static_assert(ValidConfig(c,5000));
static_assert(!ValidConfig(c,4999));
static_assert(!ValidConfig(c,35000));
constexpr bool rejected(){auto x=c;x.workerPid=100;return !ValidConfig(x,5000);}
static_assert(rejected());
constexpr bool born(){auto x=c;x.focusThreadCreated=1099;return !ValidConfig(x,5000);}
static_assert(born());
constexpr bool renewed(){auto x=c;x.deadlineTick=35001;return !ValidConfig(x,5000);}
static_assert(renewed());
constexpr bool nonce(){auto x=c;x.nonce0=x.nonce1=0;return !ValidConfig(x,5000);}
static_assert(nonce());
'''
        result=subprocess.run([shutil.which('c++'),'-std=c++17','-Wall','-Wextra','-Werror','-fsyntax-only',
            '-x','c++','-I',str(FOLDER),'-'],input=source.encode(),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10)
        self.assertEqual(result.returncode,0,'Portable wire expressions failed; no native application was executed')


if __name__=='__main__':unittest.main()
