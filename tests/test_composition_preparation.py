"""Bind final-input reconciliation to the exact public 0.9.2 composition entry."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import patch_composition as composition


class CompositionPreparationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.source = Path(temporary.name)
        self.path = self.source / 'third_party/rhwp/rhwp-studio/src/engine/input-handler-text.ts'
        self.path.parent.mkdir(parents=True)
        self.raw = (ROOT / 'tests/fixtures/rhwp-0.9.2-input-handler-text.ts').read_bytes()
        self.path.write_bytes(self.raw)
        self.ledger = self.source / '.opengeul-overlay.json'
        self.ledger.write_text('{}\n')

    def test_exact_source_settles_before_capturing_the_new_area_offset(self):
        composition.patch(self.source)
        text = self.path.read_text(encoding='utf-8')
        self.assertEqual(hashlib.sha256(text.encode()).hexdigest(), composition.OUTPUT_SHA256)
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).hexdigest(),
                         composition.WINDOWS_OUTPUT_SHA256 if sys.platform == 'win32' else composition.OUTPUT_SHA256)
        proof = json.loads(self.ledger.read_text())['compositionFix']
        self.assertEqual(proof['beforeSha256'], hashlib.sha256(self.raw).hexdigest())
        node = shutil.which('node')
        self.assertIsNotNone(node, 'The existing source harness requires Node')
        entry = self.source / 'check.mjs'
        entry.write_text('''import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {stripTypeScriptTypes} from 'node:module';
const source=readFileSync(process.argv[2],'utf8');
const helper=readFileSync(process.argv[3],'utf8');
const finalize=new Function(stripTypeScriptTypes(helper).replace('export function','return function'))();
const begin=source.indexOf('export function onCompositionEnd(');
const end=source.indexOf('  const bodyLogical =',begin);
assert.ok(begin>=0 && end>begin);
const prefix=source.slice(begin,end)+'  return {anchor,areaStart,finalLength};\\n}';
let flushes=0,clears=0;
const onInput=function(){flushes++;this.compositionAreaTextStart=11;this.compositionLength=3;};
const clear=function(){clears++;};
const endComposition=new Function('settleFinalComposition','onInput','clearCellBlockLetterImeFollowup',stripTypeScriptTypes(prefix).replace('export function','return function'))(finalize,onInput,clear);
const state=()=>({active:true,isComposing:true,compositionAnchor:{charOffset:7},compositionAreaTextStart:5,compositionLength:0,_lastCompositionText:'',textarea:{value:'합성'},_cellBlockLetterImeGuard:{consume:()=>false}});
const live=state();const captured=endComposition.call(live);
assert.equal(flushes,1);assert.equal(captured.areaStart,11);assert.equal(captured.finalLength,3);assert.equal(live.compositionAreaTextStart,null);
const blocked=state();blocked._cellBlockLetterImeGuard.consume=()=>true;
assert.equal(endComposition.call(blocked),undefined);assert.equal(flushes,1);assert.equal(clears,1);assert.equal(blocked.compositionAreaTextStart,5);
console.log(JSON.stringify({checks:8,failures:0}));
''')
        result = subprocess.run([node, str(entry), str(self.path), str(ROOT / 'overlay/composition-final.ts')],
                                env={'PATH': str(Path(node).parent)}, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        self.assertEqual(result.returncode, 0, 'Actual composition prefix must preserve guard and offset ordering')
        self.assertEqual(json.loads(result.stdout), {'checks': 8, 'failures': 0})

    def test_same_module_selection_helper_is_inlined_and_both_helpers_are_bound(self):
        composition.patch(self.source)
        prepared = self.path.read_text(encoding='utf-8')
        selection = (ROOT / 'overlay/composition-selection.ts').read_bytes()
        actual = self.path.parent / 'opengeul-composition-final.ts'
        self.assertEqual(actual.read_bytes(), (ROOT / 'overlay/composition-final.ts').read_bytes())
        self.assertFalse((self.path.parent / 'opengeul-composition-selection.ts').exists())
        self.assertEqual(prepared.count(selection.decode('utf-8')), 1)
        self.assertEqual(prepared.count('settleFinalComposition(this, () => onInput.call(this));'), 1)
        proof = json.loads(self.ledger.read_bytes())['compositionFix']
        self.assertEqual(proof['selectionSha256'], hashlib.sha256(selection).hexdigest())
        self.assertEqual(proof['helperSha256'], hashlib.sha256(actual.read_bytes()).hexdigest())
        self.assertEqual(proof['afterSha256'], hashlib.sha256(prepared.encode()).hexdigest())
        self.assertEqual(proof['beforeSha256'], composition.INPUT_SHA256)

    def test_helper_drift_and_unreviewed_final_transform_fail_before_writing(self):
        overlay = self.source / 'overlay'
        overlay.mkdir()
        names = ('composition-final.ts', 'composition-selection.ts')
        for name in names:
            (overlay / name).write_bytes((ROOT / 'overlay' / name).read_bytes())
        original = self.ledger.read_bytes()
        with patch.object(composition, 'ROOT', self.source):
            for name in names:
                path = overlay / name
                data = path.read_bytes()
                path.write_bytes(data + b'// drift\n')
                with self.subTest(name=name), self.assertRaises(ValueError):
                    composition.patch(self.source)
                path.write_bytes(data)
                self.assertEqual(self.path.read_bytes(), self.raw)
                self.assertEqual(self.ledger.read_bytes(), original)
                self.assertFalse((self.path.parent / 'opengeul-composition-final.ts').exists())
            transform = composition.apply_selection
            with patch.object(composition, 'apply_selection', lambda *args: transform(*args) + '\n'):
                with self.assertRaises(ValueError):
                    composition.patch(self.source)
            self.assertEqual(self.path.read_bytes(), self.raw)
            self.assertEqual(self.ledger.read_bytes(), original)
            self.assertFalse((self.path.parent / 'opengeul-composition-final.ts').exists())

    def test_exact_prepared_hashes_and_windows_newlines_reject_rehashed_drift(self):
        self.path.write_bytes(self.raw.replace(b'\n', b'\r\n'))
        composition.patch(self.source)
        proof = json.loads(self.ledger.read_bytes())['compositionFix']
        prepared = self.path.read_text(encoding='utf-8')
        final = self.path.parent / 'opengeul-composition-final.ts'
        helpers = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                   for name in ('overlay/composition-final.ts', 'overlay/composition-selection.ts')}
        for ending in ('\n', '\r\n'):
            raw = prepared.replace('\n', ending).encode()
            files = {self.path.relative_to(self.source).as_posix(): hashlib.sha256(raw).hexdigest(),
                     final.relative_to(self.source).as_posix(): hashlib.sha256(final.read_bytes()).hexdigest()}
            composition.validate_contract(proof, files, proof['afterSha256'], helpers)
            for key in ('beforeSha256', 'afterSha256', 'helperSha256', 'selectionSha256'):
                with self.subTest(ending=ending, key=key), self.assertRaises(ValueError):
                    composition.validate_contract({**proof, key: 'a' * 64}, files, proof['afterSha256'], helpers)
            for key in files:
                with self.subTest(ending=ending, key=key), self.assertRaises(ValueError):
                    composition.validate_contract(proof, {**files, key: 'a' * 64}, proof['afterSha256'], helpers)
            for key, field in [('overlay/composition-final.ts', 'helperSha256'),
                               ('overlay/composition-selection.ts', 'selectionSha256')]:
                with self.subTest(ending=ending, key=key), self.assertRaises(ValueError):
                    composition.validate_contract({**proof, field: 'a' * 64}, files, proof['afterSha256'], {**helpers, key: 'a' * 64})
            drift = hashlib.sha256(raw + b'// unreviewed\n').hexdigest()
            bad_files = {**files, self.path.relative_to(self.source).as_posix(): drift}
            with self.assertRaises(ValueError):
                composition.validate_contract({**proof, 'afterSha256': drift}, bad_files, drift, helpers)

    def test_unknown_source_and_reapplication_fail_before_any_write(self):
        before_ledger = self.ledger.read_bytes()
        drift = self.raw + b'// unreviewed public source drift\n'
        self.path.write_bytes(drift)
        with self.assertRaises(ValueError):
            composition.patch(self.source)
        self.assertEqual(self.path.read_bytes(), drift)
        self.assertEqual(self.ledger.read_bytes(), before_ledger)
        self.assertFalse((self.path.parent / 'opengeul-composition-final.ts').exists())
        self.path.write_bytes(self.raw)
        composition.patch(self.source)
        after = self.path.read_bytes(); after_ledger = self.ledger.read_bytes()
        with self.assertRaises(ValueError):
            composition.patch(self.source)
        self.assertEqual(self.path.read_bytes(), after)
        self.assertEqual(self.ledger.read_bytes(), after_ledger)


if __name__ == '__main__':
    unittest.main()
