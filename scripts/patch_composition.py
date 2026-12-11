"""Preserve final composition input before upstream clears the textarea on compositionend."""
from pathlib import Path
import argparse, hashlib, json
ROOT = Path(__file__).resolve().parents[1]
INPUT_SHA256 = '41ff509a11b5c295716b974c25190ff4f86b4422a975729ac2c8beb62730385c'
OUTPUT_SHA256 = '1e72b6a7b400e877f9d8d2e75182175ff9e5d429c94e2b6365de507bd99acc5b'
def patch(source: Path):
    directory = source/'third_party/rhwp/rhwp-studio/src/engine'
    target = directory/'input-handler-text.ts'
    original = target.read_text(encoding='utf-8')
    if hashlib.sha256(original.encode()).hexdigest() != INPUT_SHA256:
        raise ValueError('Composition source is not the reviewed 0.9.2 input')
    # Run after the upstream cell-block IME guard has rejected shortcut followups.
    # Flush before capturing the area offset: onInput may adjust that offset for
    # header/footer or footnote composition, and upstream clears it immediately.
    old = '  const anchor = this.compositionAnchor;\n  const areaStart = this.compositionAreaTextStart ?? anchor?.charOffset;\n  this.compositionAreaTextStart = null;\n  const finalLength = this.compositionLength;'
    new = '  settleFinalComposition(this, () => onInput.call(this));\n' + old
    if original.count(old) != 1: raise ValueError('Composition patch does not match pinned source')
    updated = "import { settleFinalComposition } from './opengeul-composition-final';\n" + original.replace(old,new)
    if hashlib.sha256(updated.encode()).hexdigest() != OUTPUT_SHA256:
        raise ValueError('Composition output does not match the reviewed source')
    helper = (ROOT/'overlay/composition-final.ts').read_bytes()
    ledger = source/'.opengeul-overlay.json'
    value=json.loads(ledger.read_text())
    target.write_text(updated,encoding='utf-8')
    (directory/'opengeul-composition-final.ts').write_bytes(helper)
    value['compositionFix']={'beforeSha256':hashlib.sha256(original.encode()).hexdigest(),'afterSha256':hashlib.sha256(updated.encode()).hexdigest(),'helperSha256':hashlib.sha256((directory/'opengeul-composition-final.ts').read_bytes()).hexdigest(),'evidence':'Firefox trusted compositionend precedes final input: run 37334337631'}
    ledger.write_text(json.dumps(value,indent=2)+'\n')
    print('Applied final composition reconciliation; no browser-specific bypass.')
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('source',type=Path);patch(p.parse_args().source.resolve())
