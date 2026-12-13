"""Apply the reviewed rhwp IME changes before building the editor."""
from pathlib import Path
import argparse
import hashlib
import json

ROOT = Path(__file__).resolve().parents[1]
ENGINE = 'third_party/rhwp/rhwp-studio/src/engine/'
FINAL = 'overlay/composition-final.ts'
SELECTION = 'overlay/composition-selection.ts'
INPUT_SHA256 = '41ff509a11b5c295716b974c25190ff4f86b4422a975729ac2c8beb62730385c'
RECONCILED_SHA256 = '1e72b6a7b400e877f9d8d2e75182175ff9e5d429c94e2b6365de507bd99acc5b'
FINAL_SHA256 = 'b7e72aa6e5cd01c49ff01fc9c1b44e9670646a314b35261032fa6369f228a4cb'
SELECTION_SHA256 = '474f12c99a2b2d5b163904b8b982088b740851b9bdc3efef4d8c7a46cfdcfebc'
OUTPUT_SHA256 = 'b613c6b4c8d055670a7bff5e9b7da9dbf3ec93e698cd7b8bed5cbab5298dc21d'
WINDOWS_OUTPUT_SHA256 = '970f700adbc4037d42d1c676d8e1e23cd9991aaf216c5740bc4992e58e8e5b6c'


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def apply_selection(text: str, selection: str) -> str:
    # Inline the reviewed helper beside its existing imports and raw editing methods.
    def change(before, after):
        nonlocal text
        if text.count(before) != 1:
            raise ValueError('Selection composition anchor does not match the reviewed source')
        text = text.replace(before, after, 1)

    start='export function onCompositionStart(this: any): void {'
    change(start,selection+'\n'+start+'''
  if (this.compositionAnchor && selections.has(this.compositionAnchor)) return;
  followups.get(this)?.();
  rejectedSelections.delete(this);
  let selectedStart: DocumentPosition | null = null;''')
    change('''    if (!this.canDeleteSelectionInFormMode?.()) {
      this.textarea.value = '';
      return;
    }
    this.deleteSelection();''','''    if (!this.canDeleteSelectionInFormMode?.()) {
      rejectSelection(this);
      return;
    }
    this.deleteSelection();''')
    change('''    this.deleteSelection();
  }
  let basePos''','''    if (!this.active) return;
    try { selectedStart = beginBodyReplacement(this); }
    catch (error) {
      rejectSelection(this);
      throw error;
    }
    if (!selectedStart) this.deleteSelection();
  }
  let basePos''')
    change('''    basePos = this.prepareClickHereInputPosition?.() ?? basePos;''','''    basePos = selectedStart ?? this.prepareClickHereInputPosition?.() ?? basePos;''')
    change('''  settleFinalComposition(this, () => onInput.call(this));''','''  const ending = this.compositionAnchor;
  try {
    settleFinalComposition(this, () => onInput.call(this));
  } catch (error) {
    // Firefox may deliver the final input here. No later compositionend is owed.
    const key = ending;
    const interrupted = key && key === this.compositionAnchor && selections.get(key);
    if (interrupted) {
      selections.delete(key);
      try { abandonReplacement(this, interrupted); }
      finally { if (key === this.compositionAnchor) clearCellBlockLetterImeFollowup.call(this); }
    }
    throw error;
  }
  if (this.compositionAnchor !== ending) return;''')
    change('''  const bodyLogical = this.compositionBodyLogical;''','''  const bodyLogical = this.compositionBodyLogical;
  if (rejectedSelections.delete(this)) {
    clearCellBlockLetterImeFollowup.call(this);
    return;
  }
  const selected = anchor && selections.get(anchor);
  if (selected) {
    selections.delete(anchor);
    let recording = false;
    try {
      const confirmed = finalLength > 0 ? this._lastCompositionText : '';
      if (!selectionCurrent(this, selected) || selected.fragment !== this._compositionFragment ||
        (finalLength > 0 && (selected.fragment === null || charCount(confirmed) !== finalLength ||
          this.getTextAt(anchor, finalLength) !== confirmed)))
        throw new Error('IME selection confirmation failed');
      if (selected.abandoned) {
        clearCellBlockLetterImeFollowup.call(this);
        return;
      }
      if (finalLength > 0) {
        // Transfer the live fragment before notifying caret subscribers. They
        // can throw or synchronously start a different edit.
        const cmd = new InsertTextCommand(anchor, confirmed, undefined, undefined,
          this._compositionCovered, [selected.fragment!]);
        recording = true;
        this.executeOperation({ kind: 'record', command: independentReplacement(cmd, anchor) });
      }
    } catch (error) {
      if (this.compositionAnchor !== anchor) throw error;
      try {
        // A record may push and then throw while clearing redo or enforcing
        // the budget. Never consume a fragment that history may already own.
        if (!recording || selected.unchanged()) abandonReplacement(this, selected);
        else if (this._compositionFragment === selected.fragment) {
          this._compositionFragment = null;
          this._compositionCovered = '';
          this._pendingNavAfterIME = null;
        }
      } catch (rollback) {
        throw new AggregateError([error, rollback], 'IME selection recovery failed');
      } finally {
        if (this.compositionAnchor === anchor) clearCellBlockLetterImeFollowup.call(this);
      }
      throw error;
    }
  }''')
    change('''      this.wasm.restoreDeleteFragment(fragmentId);
      this.prepareTextMutationBeforeCursor(IMMEDIATE_TEXT_MUTATION_EFFECTS);''','''      this.wasm.restoreDeleteFragment(fragmentId);
      this.prepareTextMutationBeforeCursor(IMMEDIATE_TEXT_MUTATION_EFFECTS);
      if (selected && !this.cursor.selectRange(selected.anchor, selected.focus, selected.phase))
        throw new Error('IME selection could not be restored');''')
    change('''  this.caret.hideComposition();
  this.updateCaret();
  this.resetRawTextMutationEffects();

  // [#7489]''','''  this.caret.hideComposition();
  // A cancelled selection must be restored first. afterEdit refreshes its caret.
  if (!(selected && finalLength === 0 && fragmentId !== null)) this.updateCaret();
  this.resetRawTextMutationEffects();

  // [#7489]''')
    change('''  if (anchor && finalLength > 0 && !headerFooterSelectionComposition) {''','''  if (!selected && anchor && finalLength > 0 && !headerFooterSelectionComposition) {''')
    change('''    if (processPendingNav.call(this, nav)) {''','''    if ((selected && finalLength === 0 && (nav.code || nav.key) === 'Escape') || processPendingNav.call(this, nav)) {''')
    change("  const text = normalizeTextNewlines(this.textarea.value);","""  if (this.isComposing && rejectedSelections.has(this)) {
    this.textarea.value = '';
    return;
  }
  const text = normalizeTextNewlines(this.textarea.value);""")
    change('''    const covering = this._compositionCovered === null && text;''','''    const selected = selections.get(anchor);
    if (selected) {
      try { if (!prepareBodyReplacement(this, anchor, selected, text)) return; }
      catch (error) {
        if (this.compositionAnchor === anchor) abandonReplacement(this, selected);
        throw error;
      }
    }
    const covering = this._compositionCovered === null && text;''')
    change('''      if (this.compositionBodyLogical) {
        // 이 경로''','''      if (selected) {
        if (this.compositionAnchor === anchor) abandonReplacement(this, selected);
        throw err;
      }
      if (this.compositionBodyLogical) {
        // 이 경로''')
    change("  // 조합 종료 후 대기 중인 탐색 키 처리 (IME 조합 중 방향키 등)",
           "  watchBodyFollowup(this, anchor);\n  // 조합 종료 후 대기 중인 탐색 키 처리 (IME 조합 중 방향키 등)")
    change("  if (this._lastComposedText && text === this._lastComposedText) {",
           """  const independent = followups.get(this)?.(e);
  if (typeof independent === 'function') {
    this._lastComposedText = '';
    this.textarea.value = '';
    independent(text);
    return;
  }
  if (this._lastComposedText && text === this._lastComposedText && !independent) {""")
    return text


def validate_prepared(files: dict, text_sha256: str, helpers: dict) -> None:
    if (text_sha256 != OUTPUT_SHA256
            or files.get(ENGINE + 'input-handler-text.ts') not in (OUTPUT_SHA256, WINDOWS_OUTPUT_SHA256)
            or files.get(ENGINE + 'opengeul-composition-final.ts') != FINAL_SHA256
            or helpers.get(FINAL) != FINAL_SHA256 or helpers.get(SELECTION) != SELECTION_SHA256):
        raise ValueError('Incomplete composition source ledger')


def validate_contract(proof: dict, files: dict, text_sha256: str, helpers: dict) -> None:
    validate_prepared(files, text_sha256, helpers)
    if (not isinstance(proof, dict)
            or proof.get('beforeSha256') != INPUT_SHA256 or proof.get('afterSha256') != OUTPUT_SHA256
            or proof.get('helperSha256') != FINAL_SHA256 or proof.get('selectionSha256') != SELECTION_SHA256):
        raise ValueError('Incomplete composition source ledger')


def patch(source: Path):
    directory = source / ENGINE
    target = directory / 'input-handler-text.ts'
    original = target.read_text(encoding='utf-8')
    if digest(original.encode()) != INPUT_SHA256:
        raise ValueError('Composition source is not the reviewed 0.9.2 input')
    # Run after the upstream cell-block IME guard has rejected shortcut followups.
    # Flush before capturing the area offset: onInput may adjust that offset for
    # header/footer or footnote composition, and upstream clears it immediately.
    old = '  const anchor = this.compositionAnchor;\n  const areaStart = this.compositionAreaTextStart ?? anchor?.charOffset;\n  this.compositionAreaTextStart = null;\n  const finalLength = this.compositionLength;'
    new = '  settleFinalComposition(this, () => onInput.call(this));\n' + old
    if original.count(old) != 1:
        raise ValueError('Composition patch does not match pinned source')
    reconciled = "import { settleFinalComposition } from './opengeul-composition-final';\n" + original.replace(old, new)
    if digest(reconciled.encode()) != RECONCILED_SHA256:
        raise ValueError('Composition reconciliation does not match the reviewed source')
    helper = (ROOT / FINAL).read_bytes()
    selection = (ROOT / SELECTION).read_bytes()
    if digest(helper) != FINAL_SHA256 or digest(selection) != SELECTION_SHA256:
        raise ValueError('Composition helper does not match the reviewed source')
    updated = apply_selection(reconciled, selection.decode('utf-8'))
    if digest(updated.encode()) != OUTPUT_SHA256:
        raise ValueError('Composition output does not match the reviewed source')

    ledger = source / '.opengeul-overlay.json'
    value = json.loads(ledger.read_bytes())
    value['compositionFix'] = {
        'beforeSha256': digest(original.encode()), 'afterSha256': digest(updated.encode()),
        'helperSha256': digest(helper), 'selectionSha256': digest(selection),
        'evidence': 'Firefox trusted compositionend precedes final input: run 37334337631',
    }
    target.write_text(updated, encoding='utf-8')
    (directory / 'opengeul-composition-final.ts').write_bytes(helper)
    ledger.write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('source', type=Path)
    patch(parser.parse_args().source.resolve())
    print('Applied final composition reconciliation and selection history.')
