"""Synthetic Skia inventory; real PowerShell checks isolated process controls only."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def load():
    spec = importlib.util.spec_from_file_location('native_skia_toolchain', ROOT/'scripts/native_skia_toolchain.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ToolchainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool = load()

    def pair(self, name='a', *, clang=22, minimum=22, known=True, same=True, source=True):
        return {'key': name, 'llvm': name, 'vc': name, 'toolset': '14.52.12345',
                'clang': (clang, 1, 0), 'lld': (clang, 1, 0), 'libclang': (clang, 1, 0),
                'resource': (clang, 1, 0), 'minimum': minimum, 'machine': 0x8664,
                'known': known, 'sameRoot': same, 'unchanged': source}

    def test_rejects_actual_clang_below_header_minimum_without_disabling_guard(self):
        result = self.tool.select(None, [self.pair(clang=20)], '')
        self.assertEqual(result['reasonCode'], self.tool.NO_COMPATIBLE)
        self.assertIsNone(result['selected'])

    def test_compatible_current_pair_is_preserved_even_if_newer_candidate_exists(self):
        current = self.pair('current', clang=20, minimum=19)
        result = self.tool.select(current, [current, self.pair('new')], '')
        self.assertEqual(result['reasonCode'], self.tool.PRESERVED)
        self.assertIsNone(result['selected'])

    def test_unknown_arm_current_preserves_the_existing_cache_and_cargo_path(self):
        result=self.tool.select(None,[self.pair()],'',preserve_unknown=True)
        self.assertEqual(result['reasonCode'],self.tool.UNKNOWN_CURRENT)
        self.assertIsNone(result['selected'])

    def test_selects_only_one_fully_verified_installed_pair(self):
        bad = self.pair('bad', clang=20)
        good = self.pair('good')
        result = self.tool.select(bad, [bad, good], '')
        self.assertEqual(result['reasonCode'], self.tool.SELECTED)
        self.assertEqual(result['selected'], good)

    def test_missing_unknown_mixed_or_ambiguous_never_selects(self):
        for rows in ([], [self.pair(known=False)], [self.pair(same=False)],
                     [self.pair(source=False)], [self.pair('a'), self.pair('b')]):
            with self.subTest(count=len(rows)):
                self.assertIsNone(self.tool.select(None, rows, '')['selected'])

    def test_versions_resource_and_native_machines_must_match(self):
        for key, value in [('lld', (21, 1, 0)), ('libclang', (21, 1, 0)),
                           ('resource', (21, 0, 0)), ('minimum', 0), ('machine', 0)]:
            row = self.pair(); row[key] = value
            with self.subTest(field=key):
                self.assertIsNone(self.tool.select(None, [row], '')['selected'])

    def test_existing_nonselector_gn_args_are_never_replaced(self):
        for args in ('skia_use_pdf=false', 'win_vc="other"', 'not valid args'):
            with self.subTest(length=len(args)):
                self.assertEqual(self.tool.select(None, [self.pair()], args)['reasonCode'],
                                 self.tool.EXISTING_ARGUMENTS)

    def test_inventory_rejects_gn_interpolation_in_verified_vc_path_before_override(self):
        row=self.pair(); row.update({'vc':r'C:\Synthetic$Root\VC','llvm':r'C:\LLVM','pins':{}})
        # Drive only the final interpolation boundary; no native command/DLL is run.
        with mock.patch.object(self.tool,'os',SimpleNamespace(name='nt')), \
                mock.patch.object(self.tool,'pin',return_value=(1,2,3,4,'a'*64)), \
                mock.patch.object(self.tool,'machine',return_value=0x8664), \
                mock.patch.object(self.tool,'command',return_value=b'[]'), \
                mock.patch.object(self.tool,'require_pin'), \
                mock.patch.object(self.tool,'select',return_value={'reasonCode':self.tool.SELECTED,'selected':row}):
            with self.assertRaises(ValueError):
                self.tool.inventory('x64',{'LLVM_HOME':None,'LIBCLANG_PATH':None,'SKIA_GN_ARGS':None},self.tool.Budget(5))

    def test_header_parser_requires_real_guard_and_rejects_unknown(self):
        header = '#elif defined(__clang__)\n#if __clang_major__ < 22\n_EMIT_STL_ERROR(STL1000, "Unexpected compiler version, expected Clang 22 or newer.");\n#endif\n'
        self.assertEqual(self.tool.header_minimum(header), 22)
        for invalid in ('', header.replace('22 or', '23 or'),
                        header.replace('__clang_major__', 'OTHER'), header+header):
            with self.subTest(size=len(invalid)), self.assertRaises(ValueError):
                self.tool.header_minimum(invalid)

    def test_version_parser_has_closed_tool_specific_shapes_and_caps(self):
        self.assertEqual(self.tool.version(b'clang version 22.1.3\nTarget: x86_64-pc-windows-msvc\n', 'clang'), (22,1,3))
        self.assertEqual(self.tool.version(b'LLD 22.1.3\n', 'lld'), (22,1,3))
        for data, kind in [(b'arbitrary 22.1.3', 'clang'), (b'x'*4097, 'clang'),
                           (b'clang version 22.1.3\nclang version 21.0.0', 'clang')]:
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                self.tool.version(data, kind)

    def test_reads_only_three_known_environment_names_without_copy_or_enumeration(self):
        class OnlyKnown:
            def get(inner, key):
                self.assertIn(key, ('LLVM_HOME','LIBCLANG_PATH','SKIA_GN_ARGS'))
                return None
            def __iter__(inner):
                raise AssertionError('Environment enumeration prohibited')
            def copy(inner):
                raise AssertionError('Environment copy prohibited')
        self.assertEqual(self.tool.settings(OnlyKnown()), {'LLVM_HOME':None,'LIBCLANG_PATH':None,'SKIA_GN_ARGS':None})

    def test_source_and_files_are_rechecked_before_overrides_are_returned(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'tool'; path.write_bytes(b'first')
            budget=self.tool.Budget(10)
            pinned=self.tool.pin(path,budget)
            self.tool.require_pin(path,pinned,budget)
            path.write_bytes(b'other')
            with self.assertRaises(ValueError): self.tool.require_pin(path,pinned,budget)

    def test_expired_budget_does_not_start_subprocess_or_read_file(self):
        budget=self.tool.Budget(0)
        with mock.patch.object(self.tool.subprocess,'Popen') as popen:
            with self.assertRaises(TimeoutError): self.tool.command(['unused'],budget)
            popen.assert_not_called()
        with self.assertRaises(TimeoutError): self.tool.pin(Path('unused'),budget)

    def test_query_child_receives_only_explicit_os_allowlist_without_copy_or_iteration(self):
        expected={'SystemRoot':r'C:\Windows','WINDIR':r'C:\Windows',
                  'TEMP':r'C:\SyntheticTemp','TMP':r'C:\SyntheticTemp'}
        accesses=[]
        class SyntheticGuardMapping:
            def get(inner,key):
                self.assertIn(key,expected)
                accesses.append(key)
                return expected[key]
            def __iter__(inner): raise AssertionError('No environment iteration')
            def copy(inner): raise AssertionError('No environment copy')
            def items(inner): raise AssertionError('No environment items')
            def keys(inner): raise AssertionError('No environment keys')
        process=mock.Mock(); process.wait.return_value=0; process.poll.return_value=0
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(self.tool,'ROOT',Path(folder)), \
                mock.patch.object(self.tool.os,'environ',SyntheticGuardMapping()), \
                mock.patch.object(self.tool.subprocess,'Popen',return_value=process) as popen:
            self.tool.command(['fixed'],self.tool.Budget(5))
            self.assertEqual(popen.call_args.kwargs.get('env'),expected)
        self.assertEqual(accesses,['SystemRoot','WINDIR','TEMP','TMP'])

    def test_missing_or_invalid_system_root_never_falls_back_to_parent_environment(self):
        process=mock.Mock(); process.wait.return_value=0; process.poll.return_value=0
        for invalid in (None,'','C:\\',r'C:Windows',r'\\server\Windows','C:\\Windows\n',True):
            with self.subTest(valueType=type(invalid).__name__), tempfile.TemporaryDirectory() as folder, \
                    mock.patch.object(self.tool,'ROOT',Path(folder)), \
                    mock.patch.object(self.tool.os,'environ',{'SystemRoot':invalid}), \
                    mock.patch.object(self.tool.subprocess,'Popen',return_value=process) as popen:
                with self.assertRaises(ValueError): self.tool.command(['fixed'],self.tool.Budget(5))
                popen.assert_not_called()

    def test_standard_pe_and_coff_archive_isa_are_read_without_executing_them(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); pe=bytearray(128)
            pe[:2]=b'MZ'; struct.pack_into('<I',pe,60,64); pe[64:68]=b'PE\0\0'
            struct.pack_into('<H',pe,68,0x8664)
            image=root/'synthetic.exe'; image.write_bytes(pe)
            self.assertEqual(self.tool.machine(image,self.tool.Budget(10)),0x8664)
            header=b'member.obj/     '+b'0           '+b'0     '+b'0     '+b'0       '+b'20        '+b'`\n'
            self.assertEqual(len(header),60)
            lib=root/'synthetic.lib'; lib.write_bytes(b'!<arch>\n'+header+struct.pack('<H',0xAA64)+b'\0'*18)
            self.assertEqual(self.tool.library_machine(lib,self.tool.Budget(10)),0xAA64)

    def test_regular_stdout_query_and_oversize_and_timeout_keep_cleanup_bounded(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(self.tool,'ROOT',Path(folder)):
            raw=self.tool.command([sys.executable,'-I','-S','-c','print(17)'],self.tool.Budget(5),env={'SystemRoot':r'C:\Windows'})
            self.assertEqual(raw.strip(),b'17')
            with self.assertRaises(ValueError):
                self.tool.command([sys.executable,'-I','-S','-c','print("0"*4097)'],self.tool.Budget(5),env={'SystemRoot':r'C:\Windows'})
        process=mock.Mock(); process.wait.side_effect=[subprocess.TimeoutExpired(['fixed'],1),0]
        process.poll.return_value=None
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(self.tool,'ROOT',Path(folder)), \
                mock.patch.object(self.tool.subprocess,'Popen',return_value=process) as popen:
            with self.assertRaises(subprocess.TimeoutExpired): self.tool.command(['fixed'],self.tool.Budget(5),env={'SystemRoot':r'C:\Windows'})
            process.kill.assert_called_once_with()
            self.assertEqual(process.wait.call_count,2)
            self.assertIs(popen.call_args.kwargs['stderr'],subprocess.DEVNULL)
            self.assertNotEqual(popen.call_args.kwargs['stdout'],subprocess.PIPE)

    def test_unconfirmed_query_retirement_is_not_a_recoverable_candidate_failure(self):
        process=mock.Mock(); process.wait.side_effect=subprocess.TimeoutExpired(['fixed'],1)
        process.poll.return_value=None
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(self.tool,'ROOT',Path(folder)), \
                mock.patch.object(self.tool.subprocess,'Popen',return_value=process):
            with self.assertRaises(self.tool.RetirementUnknown):
                self.tool.command(['fixed'],self.tool.Budget(5),env={'SystemRoot':r'C:\Windows'})
            self.assertFalse(issubclass(self.tool.RetirementUnknown,(OSError,subprocess.SubprocessError)))

    def test_numeric_receipt_has_no_paths_and_never_qualifies_build(self):
        result=self.tool.select(None,[self.pair('secret-like-tool-path')],'')
        row=self.tool.summary(result,[self.pair('secret-like-tool-path')],current_known=False)
        raw=json.dumps(row,separators=(',',':'))
        self.assertNotIn('secret-like',raw)
        self.assertLessEqual(len(raw),4096)
        self.assertEqual(row['sourceQualified'],0)
        self.assertEqual(row['buildQualified'],0)
        self.assertTrue(all(type(v) is int for k,v in row.items() if k!='candidates'))

    def test_ps_entry_restores_only_process_settings_and_keeps_original_cargo_features(self):
        text=(ROOT/'scripts/build-msix.ps1').read_text()
        self.assertIn('native_skia_toolchain.py',text)
        self.assertIn('Restore-NativeSkiaToolchain',text)
        common = text.index("Push-Location $source\n$nativeSkiaSettings = $null\ntry {")
        self.assertGreater(common,text.index('$env:OPENGEUL_TABLE_FIXTURES = $tableFixtures'))
        self.assertEqual(text.count('$nativeSkiaSettings = $null'),1)
        self.assertEqual(text.count('Set-NativeSkiaToolchain }'),1)
        for token in ('--test opengeul_pdf_policy --features native-skia',
                      '--test opengeul_stored_lineseg_origin --features native-skia',
                      '--test opengeul_pdf_font_resolution --features native-skia',
                      '--package rhwp --bin rhwp --features native-skia'):
            self.assertIn(token,text)
        self.assertNotIn('_ALLOW_COMPILER_AND_STL_VERSION_MISMATCH',text)

    def test_missing_windows_powershell_is_a_failure_instead_of_a_skip(self):
        method=self.test_real_powershell_parser_and_synthetic_process_settings_restore
        with mock.patch.object(shutil,'which',return_value=None), \
                mock.patch.dict(method.__func__.__globals__,{'os':SimpleNamespace(name='nt')}):
            with self.assertRaises(self.failureException): method()

    def test_missing_nonwindows_powershell_has_an_explicit_unsupported_host_skip(self):
        method=self.test_real_powershell_parser_and_synthetic_process_settings_restore
        with mock.patch.object(shutil,'which',return_value=None), \
                mock.patch.dict(method.__func__.__globals__,{'os':SimpleNamespace(name='posix')}):
            with self.assertRaises(unittest.SkipTest): method()

    def test_real_powershell_parser_and_synthetic_process_settings_restore(self):
        executable=shutil.which('pwsh')
        if executable is None:
            if os.name=='nt': self.fail('Preinstalled PowerShell is required on Windows')
            self.skipTest('PowerShell is unavailable on this non-Windows host')
        pwsh=Path(executable)
        source=(ROOT/'scripts/build-msix.ps1').read_text()
        with tempfile.TemporaryDirectory() as folder:
            temp=Path(folder); (temp/'scripts').mkdir()
            helper=temp/'scripts/native_skia_toolchain.py'; helper.write_text('synthetic only\n')
            script=temp/'check.ps1'
            script.write_text(r'''param($Source,$SyntheticRoot)
$ErrorActionPreference='Stop'; Set-StrictMode -Version Latest
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Source,[ref]$tokens,[ref]$errors)
if ($errors.Count -ne 0) { throw 'Parser failed.' }
$functions=$ast.FindAll({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -in @('Set-NativeSkiaToolchain','Restore-NativeSkiaToolchain')},$true)
if ($functions.Count -ne 2) { throw 'Wrong functions.' }
. ([scriptblock]::Create(($functions.Extent.Text -join "`n")))
$root=$SyntheticRoot; $Architecture='x64'
function global:python { $global:LASTEXITCODE=$script:ExitCode; return $script:Control }
$names=@('LLVM_HOME','LIBCLANG_PATH','SKIA_GN_ARGS')
foreach($name in $names) { [Environment]::SetEnvironmentVariable($name,'synthetic-original','Process') }
$row=@{schemaVersion=1;reasonCode=1;overrideSelected=1;currentKnown=0;candidateCount=0;candidates=@();sourceQualified=0;buildQualified=0}
$hash=(Get-FileHash (Join-Path $root 'scripts/native_skia_toolchain.py') -Algorithm SHA256).Hash.ToLowerInvariant()
$replacement=@{LLVM_HOME='synthetic-new';LIBCLANG_PATH='synthetic-new';SKIA_GN_ARGS='synthetic-new'}
$script:ExitCode=0
$script:Control=@{summary=$row;override=$replacement;helperSha256=$hash}|ConvertTo-Json -Depth 5 -Compress
$saved=Set-NativeSkiaToolchain
foreach($name in $names) { if([Environment]::GetEnvironmentVariable($name,'Process') -cne 'synthetic-new') {throw 'Not applied.'} }
Restore-NativeSkiaToolchain $saved
foreach($name in $names) { if([Environment]::GetEnvironmentVariable($name,'Process') -cne 'synthetic-original') {throw 'Not restored.'} }
$noOverride=@{schemaVersion=1;reasonCode=6;overrideSelected=0;currentKnown=0;candidateCount=0;candidates=@();sourceQualified=0;buildQualified=0}
foreach($empty in @(@{},0,@(),$null)) {
    $script:Control=@{summary=$noOverride;override=$empty;helperSha256=$hash}|ConvertTo-Json -Depth 5 -Compress
    $saved=Set-NativeSkiaToolchain
    if($null -ne $saved) {throw 'No-override response returned settings.'}
    foreach($name in $names) { if([Environment]::GetEnvironmentVariable($name,'Process') -cne 'synthetic-original') {throw 'No-override response mutated settings.'} }
}
$script:Control=@{summary=$row;override=$replacement;helperSha256=('0'*64)}|ConvertTo-Json -Depth 5 -Compress
$saved=Set-NativeSkiaToolchain
if($null -ne $saved) {throw 'Foreign source applied.'}
foreach($name in $names) { if([Environment]::GetEnvironmentVariable($name,'Process') -cne 'synthetic-original') {throw 'Foreign mutation.'} }
$script:Control='not-json-synthetic-marker'
$saved=Set-NativeSkiaToolchain
if($null -ne $saved) {throw 'Malformed response applied.'}
$script:ExitCode=1
$saved=Set-NativeSkiaToolchain
if($null -ne $saved) {throw 'Failed response applied.'}
Write-Output '{"syntheticChecks":8,"passed":1}'
''')
            result=subprocess.run([str(pwsh),'-NoLogo','-NoProfile','-File',str(script),
                                   str(ROOT/'scripts/build-msix.ps1'),str(temp)],
                                  stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20,
                                  env={'PATH':'/usr/local/bin:/usr/bin:/bin'})
            # Never expose interpreter diagnostics/parameters on assertion failure.
            self.assertEqual(result.returncode,0,'Synthetic PowerShell checks failed')
            self.assertNotIn(b'synthetic-new',result.stdout)
            self.assertNotIn(b'synthetic-marker',result.stdout)
            lines=result.stdout.decode().splitlines()
            self.assertEqual(json.loads(lines[-1]),{'syntheticChecks':8,'passed':1})
            reasons=[json.loads(line)['reasonCode'] for line in lines[:-1]]
            self.assertEqual(reasons,[1,6,5,5,5,5,5,5],
                             'Valid empty object must preserve reason 6; malformed overrides must stay rejected')


if __name__ == '__main__': unittest.main()
