"""Bind final-input reconciliation to the exact public 0.9.2 composition entry."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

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
        text = self.path.read_text()
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).hexdigest(), composition.OUTPUT_SHA256)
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
