// Isolate the actual prepared handlers. The stand-in document can fail between
// delete and insert. This suite does not exercise an OS IME or attest event trust.
import {readFileSync} from 'node:fs';
import {stripTypeScriptTypes} from 'node:module';

const source = readFileSync(process.argv[2], 'utf8');
const helper = readFileSync(process.argv[3], 'utf8');
const first = source.indexOf('function clearCellBlockLetterImeFollowup(');
const plain = source.indexOf('  // 일반 입력 (비조합) → Command로 실행', first);
const last = source.indexOf('  // 머리말/꼬리말 편집 모드', plain);
if (first < 0 || plain <= first || last <= plain) throw new Error('Unrecognized composition handler boundary');
const handlers = stripTypeScriptTypes(helper + '\n' + source.slice(first, last) + '\n  return true;\n}')
  .replaceAll('export function', 'function');
class Insert {
  type = 'insertText';
  timestamp = 0;
  constructor(pos, text, _time, _format, covered, fragments) {
    Object.assign(this, {pos, text, covered, fragments});
  }
  execute(wasm) {
    const backup = wasm.captureDeleteRange();
    try {
      const result = wasm.replaceDirect(this.pos, this.covered, this.text);
      this.fragments = [backup];
      return result;
    } catch (error) { wasm.discardDeleteFragment(backup); throw error; }
  }
  undo(wasm) {
    ok(this.fragments.length === 1);
    wasm.restoreDeleteFragment(this.fragments.pop());
  }
}
const {start, input, end, begin, wrap} = new Function(
  'InsertTextCommand', 'captureTextFragment', 'normalizeTextNewlines', 'charCount',
  'IMMEDIATE_TEXT_MUTATION_EFFECTS', handlers + `
  return {start:onCompositionStart, input:onInput, end:onCompositionEnd,
          begin:beginBodyReplacement, wrap:independentReplacement};
`)(Insert, w => w.captureDeleteRange(), x => x, x => Array.from(x).length, {});

const ok = condition => { if (!condition) throw new Error('Unexpected state'); };
function mustThrow(fn) {
  try { fn(); } catch { return; }
  throw new Error('Invalid state unexpectedly accepted');
}
const at = charOffset => ({sectionIndex: 0, paragraphIndex: 0, charOffset});
const noop = () => {};
const yes = () => true;
const no = () => false;

function editor() {
  const stored = new Map(), handle = {};
  let next = 1, restored = 0, dropped = 0, text = 'a'.repeat(17), position = at(0);
  let selection = {anchor: at(17), focus: at(0)}, unchanged = true;
  const wasm = {
    getParagraphLength: () => [...text].length, getLogicalLength: () => [...text].length,
    getFieldList: () => [], getMemoAnchors: () => [], getHyperlinkContext: () => ({links: []}),
    documentGeneration: 2, borrowDocumentHandle: () => handle, clearActiveField: noop,
    captureDeleteRange() { stored.set(next, text); return next++; },
    restoreDeleteFragment(id) {
      ok(stored.has(id));
      text = stored.get(id);
      restored++;
      stored.delete(id);
    },
    discardDeleteFragment(id) { ok(stored.delete(id)); dropped++; },
    failAfterDelete() { text = ''; throw new Error('Injected insertion failure'); },
  };
  const cursor = {
    isInCellSelectionMode: no, isInTableObjectSelection: no, isInPictureObjectSelection: no,
    isInHeaderFooter: no, isInFootnote: no, hasSelection: () => !!selection,
    getPosition: () => position, getSelection: () => selection,
    getSelectionOrdered: () => selection ? {start: at(0), end: at(17)} : null,
    blockSelectionPhase: () => 2,
    clearSelection() { selection = null; },
    moveTo(p) { position = p; },
    resetPreferredX: noop, getRect: () => null,
    selectRange(anchor, focus, phase) {
      ok(phase === 2 && anchor.charOffset === 17 && focus.charOffset === 0);
      selection = {anchor, focus};
      return true;
    },
  };
  return {
    active: true, editMode: 'normal', history: {recoveryCheckpoint: () => () => unchanged},
    cursor, wasm, textarea: {value: ''}, _compositionFragment: null,
    _lastCompositionText: '', _lastComposedText: '', compositionLength: 0,
    compositionAnchor: null, isComposing: false,
    getTextAt: (p, n) => [...text].slice(p.charOffset, p.charOffset + n).join(''),
    canInsertTextInFormMode: yes, canDeleteTextInFormMode: yes, canDeleteSelectionInFormMode: yes,
    resetRawTextMutationEffects: noop, consumeRawTextMutationBeforeCursor: noop,
    prepareTextMutationBeforeCursor: noop, afterTextInputEdit: noop, flushDeferredPaginationIfNeeded: noop,
    updateCaret: noop, afterEdit: noop, caret: {hideComposition: noop},
    replaceTextAtRaw(p, n, value) {
      const chars = [...text];
      chars.splice(p.charOffset, n, ...value);
      text = chars.join('');
    },
    recorded() { unchanged = false; },
    mutate() { unchanged = false; text = 'bb'; },
    apply(value) { this.textarea.value = value; input.call(this); },
    expect(length, live, restores, discards, selected) {
      ok([...text].length === length && stored.size === live && restored === restores &&
         dropped === discards && !!selection === selected);
    },
  };
}

let cases = 0;
function check(test) {
  cases++;
  test(editor());
}

try {
  // No first input, cancellation, and partial mutation failure.
  check(h => {
    start.call(h); end.call(h);
    h.expect(17, 0, 0, 0, true);
    ok(!h.isComposing);
  });
  check(h => {
    start.call(h); h.apply('x');
    h.expect(1, 1, 0, 0, false);
    h.apply(''); end.call(h);
    h.expect(17, 0, 1, 0, true);
  });
  check(h => {
    start.call(h); h.replaceTextAtRaw = h.wasm.failAfterDelete;
    mustThrow(() => h.apply('x'));
    h.expect(17, 0, 1, 0, true);
    h.apply('z'); end.call(h);
    h.expect(17, 0, 1, 0, true);
    ok(!h.isComposing);
  });

  // Neither a history change nor a replacement document can receive an old fragment.
  for (const active of [true, false]) {
    check(h => {
      start.call(h); h.apply('x'); h.active = active; h.mutate();
      mustThrow(() => end.call(h));
      h.expect(2, 0, 0, 1, false);
      ok(!h.isComposing);
    });
    for (const change of [w => w.documentGeneration++, w => { w.borrowDocumentHandle = () => ({}); }]) {
      check(h => {
        start.call(h); h.apply('x'); h.active = active; change(h.wasm);
        mustThrow(() => end.call(h));
        h.expect(1, 1, 0, 0, false);
        ok(!h.isComposing);
      });
    }
  }
  check(h => {
    start.call(h); h.apply('x'); h.getTextAt = () => '';
    mustThrow(() => end.call(h));
    h.expect(17, 0, 1, 0, true);
  });
  check(h => {
    h.canDeleteSelectionInFormMode = no;
    start.call(h); h.apply('x'); end.call(h);
    h.expect(17, 0, 0, 0, true);
    ok(!h.isComposing);
  });
  check(h => {
    start.call(h); h.cursor.clearSelection();
    mustThrow(() => h.apply('x'));
    h.expect(17, 0, 0, 0, false);
  });
  check(h => {
    let reads = 0;
    h.getPendingCharShape = () => ++reads;
    h.pendingCharShapeAnchor = at(0);
    ok(begin(h) === null && reads === 0);
  });

  // Long-range redo may fail after deletion. Success releases the backup.
  check(h => {
    const command = wrap({execute: w => w.failAfterDelete()}, at(0));
    mustThrow(() => command.execute(h.wasm));
    h.expect(17, 0, 1, 0, true);
  });
  check(h => {
    const command = wrap({execute: () => at(1)}, at(0));
    ok(command.execute(h.wasm).charOffset === 1 && command.mergeWith({}) === null);
    h.expect(17, 0, 0, 1, true);
  });
  for (const exclude of [
    h => { h.cursor.getSelectionOrdered = () => ({start: at(0), end: {...at(2), paragraphIndex: 1}}); },
    h => { h.cursor.isInCellSelectionMode = yes; },
    h => { h.editMode = 'form'; },
    h => { h.wasm.getLogicalLength = () => 20; },
    h => { h.wasm.getFieldList = () => [{location: {sectionIndex: 0, paraIndex: 0}}]; },
  ]) check(h => { exclude(h); ok(begin(h) === null); });

  // Firefox order. A failed end-time flush must not poison the next sequence.
  check(h => {
    start.call(h);
    const replace = h.replaceTextAtRaw;
    h.replaceTextAtRaw = h.wasm.failAfterDelete;
    h.textarea.value = 'x';
    mustThrow(() => end.call(h));
    h.expect(17, 0, 1, 0, true);
    ok(!h.isComposing && !h.compositionAnchor);
    h.replaceTextAtRaw = replace;
    start.call(h); h.apply('x');
    h.expect(1, 1, 1, 0, false);
    h.apply(''); end.call(h);
    h.expect(17, 0, 2, 0, true);
  });
  check(h => {
    start.call(h); h.apply('x');
    let reads = 0, records = 0;
    h.getTextAt = () => ++reads === 1 ? 'x' : '';
    h.executeOperation = op => {
      ok(op.kind === 'record' && !(op.command instanceof Insert) && op.command.mergeWith({}) === null);
      records++;
    };
    end.call(h);
    ok(reads === 1 && records === 1 && !h.isComposing);
  });
  check(h => {
    start.call(h); h.wasm.documentGeneration++;
    mustThrow(() => h.apply('x'));
    h.expect(17, 0, 0, 0, true);
    mustThrow(() => end.call(h));
    ok(!h.isComposing);
  });
  check(h => {
    start.call(h); h.apply('x'); h._pendingNavAfterIME = {code: 'Escape'};
    h.apply(''); end.call(h);
    h.expect(17, 0, 1, 0, true);
    ok(!h._pendingNavAfterIME);
  });
  check(h => {
    start.call(h); h.apply('x'); h.active = false;
    mustThrow(() => end.call(h));
    h.expect(17, 0, 1, 0, true);
    ok(!h.isComposing && !h.compositionAnchor && !h.active);
    h.active = true;
    start.call(h); h.apply('x'); h.expect(1, 1, 1, 0, false);
    h.apply(''); end.call(h); h.expect(17, 0, 2, 0, true);
  });
  for (const refuse of [
    h => { h.getTextAt = () => ''; },
    h => { h.wasm.borrowDocumentHandle = () => null; },
    h => { h.getTextAt = () => 'a'.repeat(16); },
  ]) check(h => {
    let deletes = 0;
    h.deleteSelection = () => deletes++;
    refuse(h);
    mustThrow(() => start.call(h));
    h.apply('x'); end.call(h);
    h.expect(17, 0, 0, 0, true);
    ok(!h.isComposing && deletes === 0);
  });
  check(h => {
    start.call(h);
    const next = at(7);
    h.replaceTextAtRaw = () => {
      h.compositionAnchor = next;
      h.compositionLength = 7;
      throw new Error('Interrupted by another anchor');
    };
    h.textarea.value = 'x';
    mustThrow(() => end.call(h));
    ok(h.compositionAnchor === next && h.compositionLength === 7);
  });
  // Finalization owns the fragment until either history takes it or the
  // original selection has been restored. UI listeners may synchronously fail.
  const fail = () => { throw new Error('Injected observer failure'); };
  check(h => {
    start.call(h); h.apply('x');
    let command;
    h.executeOperation = op => { command = op.command; h.recorded(); };
    h.updateCaret = fail;
    mustThrow(() => end.call(h));
    h.expect(1, 1, 0, 0, false);
    ok(command && !h.isComposing && h._compositionFragment === null);
    command.undo(h.wasm);
    h.expect(17, 0, 1, 0, false);
  });
  check(h => {
    start.call(h); h.apply('x'); h.apply('');
    h.updateCaret = fail;
    h.afterEdit = () => h.updateCaret();
    mustThrow(() => end.call(h));
    h.expect(17, 0, 1, 0, true);
    ok(!h.isComposing);
  });
  for (const when of ['read', 'before-record', 'before-record-and-refresh']) {
    check(h => {
      start.call(h); h.apply('x');
      if (when === 'read') h.getTextAt = fail;
      h.executeOperation = fail;
      if (when === 'before-record-and-refresh') h.afterEdit = fail;
      mustThrow(() => end.call(h));
      h.expect(17, 0, 1, 0, true);
      ok(!h.isComposing && !h.compositionAnchor && h._compositionFragment === null);
    });
  }
  // recordWithoutExecute can fail *after* undoStack.push, e.g. on redo cleanup.
  check(h => {
    start.call(h); h.apply('x');
    let command;
    h.executeOperation = op => { command = op.command; h.recorded(); fail(); };
    mustThrow(() => end.call(h));
    h.expect(1, 1, 0, 0, false);
    ok(command && !h.isComposing && h._compositionFragment === null);
    command.undo(h.wasm);
    h.expect(17, 0, 1, 0, false);
  });
  check(h => {
    start.call(h); h.apply('x');
    h.executeOperation = () => { h.wasm.documentGeneration++; fail(); };
    mustThrow(() => end.call(h));
    h.expect(1, 1, 0, 0, false);
    ok(!h.isComposing && !h.compositionAnchor);
  });
  check(h => {
    start.call(h); h.apply('x');
    const next = at(7);
    h.executeOperation = () => { h.compositionAnchor = next; h.compositionLength = 7; fail(); };
    mustThrow(() => end.call(h));
    ok(h.compositionAnchor === next && h.compositionLength === 7);
    h.expect(1, 1, 0, 0, false);
  });
  // Stop just past the duplicate guard. "true" denotes normal input routing,
  // not synthetic proof of an OS-trusted event. No sleeps or real keyboard.
  for (const mode of [
    'fresh', 'key-first', 'same-task', 'untrusted-key', 'ime-key', 'control-key',
    'no-before', 'noncancelable', 'canceled', 'untrusted-before', 'untrusted-input',
    'composing-before', 'composing-input', 'paste', 'replay', 'ime-commit',
    'nonempty', 'blur', 'other-document', 'other-target', 'different-data',
    'missing-event', 'no-frame', 'inactive', 'different-text',
    'key-release', 'restore', 'same-turn-release', 'held',
    'wrong-release', 'untrusted-release', 'composing-release', 'other-release',
    'different-modifier', 'restore-invalid', 'restore-old', 'restore-other',
    'pause-mid', 'pause-then-new', 'pause-then-compose', 'resume-key',
    'release-mid', 'restore-no-paint', 'restore-after-paint', 'resume-twice',
    'process-pair', 'process-normal', 'process-held',
    'process-wrong', 'process-untrusted-up', 'process-ime-up',
    'process-ime-down', 'process-cancel-up', 'process-cancel-down',
    'process-no-code', 'process-no-name', 'process-other',
    'process-no-paint', 'process-no-paint-held', 'process-interrupted',
    'process-false-up', 'process-false-before', 'process-interrupted-held',
    'process-blur', 'process-old', 'process-mid',
    'unauthenticated', 'unauthenticated-pair', 'unauthenticated-mid',
  ]) {
    check(h => {
      const listeners = new Map(), frames = new Map();
      const area = h.textarea;
      area.addEventListener = (kind, fn) => { ok(!listeners.has(kind)); listeners.set(kind, fn); };
      area.removeEventListener = (kind, fn) => {
        if (listeners.get(kind) === fn) listeners.delete(kind);
      };
      const view = {
        requestAnimationFrame(fn) { frames.set(1, fn); return 1; },
        cancelAnimationFrame(id) { frames.delete(id); },
      };
      if (mode === 'no-frame') delete view.requestAnimationFrame;
      area.ownerDocument = {activeElement: area, defaultView: view};
      h.executeOperation = () => h.recorded();
      start.call(h); h.apply('x'); end.call(h);
      h.expect(1, 1, 0, 0, false);
      const paint = () => {
        for (const [id, frame] of [...frames]) { frames.delete(id); frame(); }
      };
      const owner = {target: area, currentTarget: area, isTrusted: true, isComposing: false};
      const shift = {...owner, key: 'Shift', code: 'ShiftLeft'};
      const pause = () => {
        area.ownerDocument.activeElement = null;
        listeners.get('blur')?.(owner);
      };
      const resume = () => {
        area.ownerDocument.activeElement = area;
        listeners.get('focus')?.({...owner, isTrusted: mode !== 'restore-invalid',
          target: mode === 'restore-other' ? {} : area});
      };
      // A Process key can own a release but cannot authorize text insertion.
      // Synthetic events cannot manufacture a key, replace it, or release it.
      if (mode.startsWith('process-')) {
        const code = mode === 'process-no-code' ? '' : mode === 'process-no-name' ? 'Unidentified' : 'KeyX';
        const processKey = {...owner, code, key: 'x', keyCode: 229};
        listeners.get('keydown')?.({...processKey, isComposing: mode === 'process-ime-down',
          defaultPrevented: mode === 'process-cancel-down'});
        if (mode === 'process-interrupted' || mode === 'process-interrupted-held')
          listeners.get('keydown')?.({...shift, isTrusted: false});
        if (mode === 'process-false-up') listeners.get('keyup')?.({...processKey, isTrusted: false});
        if (mode === 'process-false-before') listeners.get('beforeinput')?.({
          ...owner, isTrusted: false, inputType: 'insertText', data: 'x', cancelable: true,
        });
        if (mode === 'process-blur') { pause(); resume(); }
        if (mode === 'process-old') h.wasm.documentGeneration++;
        if (!mode.endsWith('-held') && !['process-false-up', 'process-false-before'].includes(mode))
          listeners.get('keyup')?.({...processKey, keyCode: mode === 'process-normal' ? 88 : 229,
            code: mode === 'process-wrong' ? 'KeyY' : code, target: mode === 'process-other' ? {} : area,
            isTrusted: mode !== 'process-untrusted-up', isComposing: mode === 'process-ime-up',
            defaultPrevented: mode === 'process-cancel-up'});
      }
      if (mode === 'unauthenticated' || mode === 'unauthenticated-pair') {
        listeners.get('keydown')?.({...shift, isTrusted: false});
        if (mode === 'unauthenticated-pair') listeners.get('keyup')?.({...shift, isTrusted: false});
      }
      if (mode.endsWith('-release') || mode === 'held' || mode === 'different-modifier') {
        listeners.get('keydown')?.(shift);
        if (mode !== 'held') listeners.get('keyup')?.({...shift,
          code: mode === 'wrong-release' ? 'ShiftRight' : shift.code,
          isTrusted: mode !== 'untrusted-release', isComposing: mode === 'composing-release',
          target: mode === 'other-release' ? {} : area});
        if (mode === 'different-modifier') listeners.get('keydown')?.({...shift, key: 'Control', code: 'ControlLeft'});
      }
      if (mode.startsWith('restore') || mode.startsWith('resume') || mode === 'pause-then-compose') {
        if (mode === 'restore-after-paint') paint();
        pause();
        if (mode === 'pause-then-compose') {
          start.call(h);
          ok(h.isComposing && !listeners.size && !frames.size);
          return;
        }
        if (mode === 'restore-old') h.wasm.documentGeneration++;
        resume();
        if (mode === 'resume-twice') { pause(); resume(); }
      }
      const key = ['resume-key', 'key-first', 'untrusted-key', 'ime-key', 'control-key'].includes(mode);
      if (!key && !['same-task', 'same-turn-release', 'restore-no-paint', 'restore-after-paint',
        'process-no-paint', 'process-no-paint-held'].includes(mode)) paint();
      if (key) listeners.get('keydown')?.({
        target: area, currentTarget: area, key: 'x', isTrusted: mode !== 'untrusted-key',
        isComposing: mode === 'ime-key', ctrlKey: mode === 'control-key',
      });
      const type = {paste: 'insertFromPaste', replay: 'insertCompositionText',
        'ime-commit': 'insertFromComposition'}[mode] ?? 'insertText';
      const evt = {
        target: area, currentTarget: area, inputType: type, data: 'x',
        isTrusted: true, isComposing: false, defaultPrevented: false,
      };
      if (mode === 'nonempty') area.value = 'x';
      if (mode !== 'no-before') listeners.get('beforeinput')?.({
        ...evt, type: 'beforeinput', cancelable: mode !== 'noncancelable',
        defaultPrevented: mode === 'canceled', isTrusted: mode !== 'untrusted-before',
        isComposing: mode === 'composing-before',
      });
      if (mode === 'process-mid') listeners.get('keydown')?.({...owner, key: 'x', keyCode: 229, code: 'KeyX'});
      if (mode === 'unauthenticated-mid') listeners.get('keydown')?.({...shift, isTrusted: false});
      if (mode === 'blur') pause();
      if (mode === 'release-mid') listeners.get('keyup')?.(shift);
      if (mode === 'pause-mid' || mode === 'pause-then-new') {
        pause(); resume(); paint();
        if (mode === 'pause-then-new')
          listeners.get('beforeinput')?.({...evt, type: 'beforeinput', cancelable: true});
      }
      if (mode === 'other-document') h.wasm.documentGeneration++;
      if (mode === 'inactive') area.ownerDocument.activeElement = {};
      area.value = mode === 'different-text' ? 'y' : 'x';
      const routed = input.call(h, mode === 'missing-event' ? undefined : {
        ...evt, type: 'input', isTrusted: mode !== 'untrusted-input',
        isComposing: mode === 'composing-input', data: mode === 'different-data' ? 'z' : 'x',
        target: mode === 'other-target' ? {} : area,
      });
      ok(!!routed === ['fresh', 'key-first', 'different-text', 'key-release', 'restore',
        'pause-then-new', 'resume-key', 'restore-after-paint', 'resume-twice',
        'process-pair', 'process-normal', 'process-interrupted', 'process-blur',
        'unauthenticated', 'unauthenticated-pair'].includes(mode));
      ok(!h._lastComposedText && !area.value && !listeners.size && !frames.size);
    });
  }
  // A new keyboard selection after a composition may be replaced by the
  // same syllable. The supplementary prefix takes one engine offset.
  for (const mode of [
    'backward', 'forward', 'select-all', 'not-released', 'no-gesture', 'synthetic-key',
    'synthetic-before', 'synthetic-input', 'blur', 'pending-style', 'role-changed',
    'reversed', 'lost', 'range-changed', 'history', 'generation', 'permission',
    'failed-replace', 'no-paint', 'paste', 'ime-key', 'different-selection', 'expired', 'handle',
    'matching-key', 'key-no-paint', 'fake-no-paint', 'process', 'other-key', 'key-changed-range',
    'read-failed', 'read-before-input-failed',
  ]) {
    check(h => {
      const area = h.textarea, events = new Map(), prefix = String.fromCodePoint(0x1f642);
      let paint, current = true, cmd, calls = 0;
      area.ownerDocument = {activeElement: area, defaultView: {
        requestAnimationFrame(fn) { paint = fn; return 1; },
        cancelAnimationFrame() { paint = null; },
      }};
      area.addEventListener = (type, fn) => events.set(type, fn);
      area.removeEventListener = type => events.delete(type);
      const owner = {isTrusted: true, target: area, currentTarget: area, isComposing: false};
      let range = {anchor: at(17), focus: at(1)};
      h.replaceTextAtRaw(at(0), 1, prefix);
      h.cursor.getSelection = () => range;
      h.cursor.hasSelection = () => !!range;
      h.cursor.getSelectionOrdered = () => range && (range.anchor.charOffset < range.focus.charOffset
        ? {start: range.anchor, end: range.focus} : {start: range.focus, end: range.anchor});
      h.cursor.clearSelection = () => { range = null; };
      h.cursor.selectRange = (anchor, focus, phase) => {
        ok(phase === 2); range = {anchor, focus}; return true;
      };
      h.executeOperation = op => ok(op.kind === 'record');
      start.call(h); h.apply('x'); end.call(h);
      ok(!range && h.getTextAt(at(0), 2) === prefix + 'x' && h.cursor.getPosition().charOffset === 2);
      h.history.recoveryCheckpoint = () => () => current;
      h.wasm.replaceDirect = (pos, covered, text) => {
        ok(pos.charOffset === 0 && covered === prefix + 'x' && text === 'x');
        if (mode === 'failed-replace') h.wasm.failAfterDelete();
        h.replaceTextAtRaw(pos, [...covered].length, text);
        return at(1);
      };
      h.executeOperation = op => {
        calls++;
        ok(!range && op.kind === 'command' && op.command.mergeWith({}) === null);
        cmd = op.command; h.cursor.moveTo(cmd.execute(h.wasm)); current = false;
      };
      const key = mode === 'forward' ? 'End' : mode === 'select-all' ? 'a' : 'Home';
      const gesture = {...owner, key, code: key === 'a' ? 'KeyA' : key, keyCode: mode === 'ime-key' ? 229 : 36,
        shiftKey: key !== 'a', ctrlKey: key === 'a', isTrusted: mode !== 'synthetic-key'};
      if (mode !== 'no-gesture') events.get('keydown')(gesture);
      range = mode === 'forward' ? {anchor: at(0), focus: at(2)} : {anchor: at(2), focus: at(0)};
      h.cursor.moveTo(range.focus);
      if (!['not-released', 'no-gesture'].includes(mode)) events.get('keyup')(gesture);
      if (!mode.endsWith('no-paint')) paint();
      if (['matching-key', 'key-no-paint', 'fake-no-paint', 'process', 'other-key', 'key-changed-range'].includes(mode)) {
        events.get('keydown')({...owner, isTrusted: mode !== 'fake-no-paint', key: mode === 'other-key' ? 'y' : 'x',
          code: mode === 'other-key' ? 'KeyY' : 'KeyX', keyCode: mode === 'process' ? 229 : 88});
      }
      if (mode === 'key-changed-range' || mode === 'different-selection') range = {anchor: range.focus, focus: range.anchor};
      const evt = {...owner, data: 'x', inputType: mode === 'paste' ? 'insertFromPaste' : 'insertText'};
      events.get('beforeinput')({...evt, cancelable: true, isTrusted: mode !== 'synthetic-before'});
      if (mode === 'blur') { events.get('blur')(owner); events.get('focus')(owner); }
      if (mode === 'expired') paint();
      if (mode === 'handle') h.wasm.borrowDocumentHandle = () => ({});
      if (mode === 'pending-style') h.pendingCharShape = {};
      if (mode === 'role-changed') h.cursor.isInFootnote = yes;
      if (mode === 'reversed') range = {anchor: range.focus, focus: range.anchor};
      if (mode === 'lost') range = null;
      if (mode === 'range-changed') range = {anchor: at(2), focus: at(1)};
      if (mode === 'history') current = false;
      if (mode === 'generation') h.wasm.documentGeneration++;
      if (mode === 'permission') h.canDeleteSelectionInFormMode = no;
      const get = h.getTextAt;
      if (mode === 'read-failed') h.getTextAt = () => '';
      if (mode === 'read-before-input-failed') h.wasm.borrowDocumentHandle = () => { throw new Error('read'); };
      area.value = 'x';
      const send = () => input.call(h, {...evt, isTrusted: mode !== 'synthetic-input'});
      if (mode === 'read-failed' || mode === 'read-before-input-failed') {
        mustThrow(send);
        h.getTextAt = get;
        ok(!calls && !h._lastComposedText && range.anchor.charOffset === 2 && range.focus.charOffset === 0);
      } else if (mode === 'failed-replace') {
        mustThrow(send);
        ok(calls === 1 && range.anchor.charOffset === 2 && range.focus.charOffset === 0);
      } else {
        ok(!send());
        if (['forward', 'backward', 'select-all', 'matching-key', 'key-no-paint'].includes(mode)) {
          ok(calls === 1 && !range && h.getTextAt(at(0), 2) === 'x' && h.cursor.getPosition().charOffset === 1);
          cmd.undo(h.wasm);
        } else ok(!calls);
      }
      ok(!events.size && !paint && area.value === '' && h.getTextAt(at(0), 2) === prefix + 'x');
    });
  }
  console.log(JSON.stringify({cases, failedCase: 0}));
} catch {
  console.log(JSON.stringify({cases, failedCase: cases}));
  process.exitCode = 1;
}
