// Narrow to plain body selections. Keep the original order as well as the ordered
// range so a backwards selection survives cancellation. This state is owned by
// the composition anchor, never by a global document or by the next composition.
interface SelectedComposition {
  anchor: DocumentPosition;
  focus: DocumentPosition;
  phase: number | null;
  generation: number;
  handle: object;
  unchanged: () => boolean;
  fragment: number | null;
  abandoned: boolean;
  count: number;
}
const selections = new WeakMap<DocumentPosition, SelectedComposition>();
const rejectedSelections = new WeakSet<object>();

// If a *supported* selection cannot be checked, the rest of its input sequence
// must not fall through to ordinary text insertion and eagerly delete the body.
function rejectSelection(h: any): void {
  rejectedSelections.add(h);
  h.isComposing = true;
  h.compositionAnchor = null;
  h.compositionLength = 0;
  h.textarea.value = '';
  h._lastCompositionText = '';
  h._pendingNavAfterIME = null;
}

function bodyPosition(a: DocumentPosition): boolean {
  return a.parentParaIndex === undefined && !a.cellPath?.length && !a.isTextBox && a.cellIndex === undefined;
}

function sameBodyLocation(a: DocumentPosition | undefined, b: DocumentPosition): boolean {
  return !!a && bodyPosition(a) && a.sectionIndex === b.sectionIndex && a.paragraphIndex === b.paragraphIndex && a.charOffset === b.charOffset;
}

function beginBodyReplacement(h: any): DocumentPosition | null {
  if (!h.active || h.editMode !== 'normal' || h.cursor.isInHeaderFooter() || h.cursor.isInFootnote()
    || h.cursor.isInCellSelectionMode() || h.cursor.isInTableObjectSelection() || h.cursor.isInPictureObjectSelection()) return null;
  const range = h.cursor.getSelectionOrdered();
  const original = h.cursor.getSelection();
  if (!range || !original) throw new Error('IME selection unavailable');
  const { start, end } = range;
  if (start.sectionIndex !== end.sectionIndex || start.paragraphIndex !== end.paragraphIndex
    || !bodyPosition(start) || !bodyPosition(end)) return null;
  const { sectionIndex: sec, paragraphIndex: para, charOffset: offset } = start;
  const count = end.charOffset - offset;
  const handle = h.wasm.borrowDocumentHandle();
  if (!handle || !Number.isSafeInteger(h.wasm.documentGeneration) || h._compositionFragment !== null
    || ![sec, para, offset, end.charOffset].every(n => Number.isSafeInteger(n) && n >= 0 && n <= 0xffffffff)
    || count < 0 || end.charOffset > h.wasm.getParagraphLength(sec, para))
    throw new Error('IME selection ownership unavailable');
  if (count === 0) return null;
  if (h.wasm.getLogicalLength(sec, para) !== h.wasm.getParagraphLength(sec, para)
    || h.wasm.getFieldList().some((f: any) => f.location.sectionIndex === sec && f.location.paraIndex === para)
    || h.wasm.getHyperlinkContext({section: sec, para, cellPath: []}).links.length
    || h.wasm.getMemoAnchors().some((m: any) => m.sectionIndex === sec && m.paraIndex === para)
    || h.pendingCharShape || h.pendingCharShapeAnchor) return null;
  if (!h.canInsertTextInFormMode(start) || !h.canDeleteTextInFormMode(start, count))
    throw new Error('IME selection is read-only');
  const covered = h.getTextAt(start, count);
  if (charCount(covered) !== count) throw new Error('IME selected text unavailable');
  if (/[\r\n\t]/.test(covered)) return null;
  const key = { ...start };
  selections.set(key, {
    anchor: original.anchor, focus: original.focus, phase: h.cursor.blockSelectionPhase(),
    generation: h.wasm.documentGeneration, handle, unchanged: h.history.recoveryCheckpoint(),
    fragment: null, abandoned: false, count,
  });
  return key;
}

function selectionCurrent(h: any, selected: SelectedComposition): boolean {
  return h.active && h.editMode === 'normal' && h.wasm.documentGeneration === selected.generation
    && h.wasm.borrowDocumentHandle() === selected.handle && selected.unchanged()
    && !h.cursor.isInHeaderFooter() && !h.cursor.isInFootnote()
    && !h.cursor.isInCellSelectionMode() && !h.cursor.isInTableObjectSelection()
    && !h.cursor.isInPictureObjectSelection() && bodyPosition(h.cursor.getPosition());
}

type BodyRange = Pick<SelectedComposition, 'anchor' | 'focus' | 'phase'>;
function sameRange(h: any, state: BodyRange): boolean {
  const live = h.cursor.getSelection();
  return sameBodyLocation(live?.anchor, state.anchor) && sameBodyLocation(live?.focus, state.focus)
    && h.cursor.blockSelectionPhase() === state.phase;
}

function verifiedSelectionText(h: any, pos: DocumentPosition, state: SelectedComposition): string | null {
  const covered = h.getTextAt(pos, state.count);
  if (!sameRange(h, state) || !h.canDeleteSelectionInFormMode()
    || !h.canInsertTextInFormMode(pos) || !h.canDeleteTextInFormMode(pos, state.count)
    || h._compositionFragment !== null || charCount(covered) !== state.count)
    return null;
  return covered;
}

function prepareBodyReplacement(h: any, pos: DocumentPosition, state: SelectedComposition, text: string): boolean {
  if (state.abandoned) return false;
  if (!selectionCurrent(h, state) || h._compositionFragment !== state.fragment)
    throw new Error('IME composition no longer owns the selection');
  if (state.fragment !== null) return true;
  if (!text) return false;
  const covered = verifiedSelectionText(h, pos, state);
  if (covered === null) throw new Error('IME selection changed');
  const fragment = captureTextFragment(h.wasm, pos);
  if (fragment === null || !Number.isSafeInteger(fragment) || fragment < 0) throw new Error('IME selection capture failed');
  h._compositionFragment = fragment;
  h._compositionCovered = covered;
  h._compositionOutsideField = true;
  h.compositionLength = state.count;
  state.fragment = fragment;
  h.cursor.clearSelection();
  h.cursor.moveTo(pos);
  h.cursor.resetPreferredX();
  return true;
}

// Suppress the rest of this failed sequence. Never restore a fragment into another
// document or over a history mutation. Live rollback is the only mutating case.
function abandonReplacement(h: any, state: SelectedComposition): void {
  if (state.abandoned) return;
  state.abandoned = true;
  const owned = h.wasm.documentGeneration === state.generation && h.wasm.borrowDocumentHandle() === state.handle;
  const fragment = state.fragment;
  const matched = fragment !== null && fragment === h._compositionFragment;
  state.fragment = null;
  if (matched) h._compositionFragment = null;
  h._compositionCovered = '';
  h._lastCompositionText = '';
  h.compositionLength = 0;
  h.textarea.value = '';
  h._pendingNavAfterIME = null;
  h._imeNavigationGuard?.reset();
  if (!owned || !matched) return;
  // Inactivity prevents a commit. It does not revoke the exact original
  // document's rollback when no history entry has changed.
  if (!state.unchanged()) {
    h.wasm.discardDeleteFragment(fragment);
    return;
  }
  h.flushDeferredPaginationIfNeeded('before-undo', false);
  h.wasm.restoreDeleteFragment(fragment);
  h.resetRawTextMutationEffects();
  h.prepareTextMutationBeforeCursor(IMMEDIATE_TEXT_MUTATION_EFFECTS);
  const ok = h.cursor.selectRange(state.anchor, state.focus, state.phase);
  h.afterEdit();
  if (!ok) throw new Error('IME failed to restore the selection');
}

// Keep both boundaries. A subclass would still let the previous InsertTextCommand
// absorb this replacement via instanceof when both commands hold fragments.
function independentReplacement(cmd: InsertTextCommand, anchor: DocumentPosition): import('./command').EditCommand {
  return {
    type: cmd.type, timestamp: cmd.timestamp, mergeWith: () => null,
    execute(wasm) {
      // A long replacement can delete and insert separately. InsertTextCommand
      // releases its own fragment on a failed redo, so protect that boundary.
      const backup = captureTextFragment(wasm, anchor);
      if (backup === null) throw new Error('IME redo checkpoint unavailable');
      let result: DocumentPosition;
      try { result = cmd.execute(wasm); }
      catch (error) {
        wasm.restoreDeleteFragment(backup);
        throw error;
      }
      wasm.discardDeleteFragment(backup);
      return result;
    },
    undo: wasm => cmd.undo(wasm), discard: wasm => cmd.discard(wasm),
    consumeTextMutationEffects: () => cmd.consumeTextMutationEffects(),
    getPageLocalTextEditOptions: () => cmd.getPageLocalTextEditOptions(),
  };
}

// The next input may be an IME echo, or an independent insertion of the
// same syllable. Only bypass the echo guard on a fresh plain-text edit.
// Do not retain an event, document handle, or a second copy of the text.
const followups = new WeakMap<object, (e?: InputEvent) => boolean | ((text: string) => void)>();

// This was an independent insertText, not another composition. Replace the
// newly selected range in one undo step without first issuing a delete.
function replaceFollowup(h: any, pos: DocumentPosition, text: string): void {
  const state = selections.get(pos);
  selections.delete(pos);
  if (!state || !selectionCurrent(h, state) || h.pendingCharShape || h.pendingCharShapeAnchor) return;
  const covered = verifiedSelectionText(h, pos, state);
  if (!covered) return;
  const command = independentReplacement(new InsertTextCommand(pos, text, undefined, undefined, covered), pos);
  h.cursor.clearSelection();
  try { h.executeOperation({kind: 'command', command}); }
  catch (error) {
    if (selectionCurrent(h, state)) h.cursor.selectRange(state.anchor, state.focus, state.phase);
    throw error;
  }
}

function watchBodyFollowup(h: any, anchor: DocumentPosition | null): void {
  const area: HTMLTextAreaElement = h.textarea;
  const view = area.ownerDocument?.defaultView;
  if (!view?.requestAnimationFrame || !anchor || !bodyPosition(anchor) || !h._lastComposedText ||
    h._isIOS || h.isComposing || h._pendingNavAfterIME || h.editMode !== 'normal' ||
    h.cursor.isInHeaderFooter() || h.cursor.isInFootnote() || !h.active) return;
  const generation = h.wasm.documentGeneration;
  if (!Number.isSafeInteger(generation)) return;
  const same = (e: Event) => e.isTrusted && e.target === area && e.currentTarget === area &&
    h.textarea === area && h.active && !h.isComposing && h.wasm.documentGeneration === generation;
  const direct = (e: InputEvent) => same(e) && !e.isComposing && !e.defaultPrevented &&
    area.ownerDocument.activeElement === area && e.inputType === 'insertText' &&
    e.data === h._lastComposedText;
  // A matching new keystroke need not wait for a paint. Without a key,
  // keep suppressing same-task echoes until the next rendering opportunity.
  let key: boolean | undefined, held = '', fresh = false, advanced = false;
  let selecting = false, selected: BodyRange | null = null;
  let check: (() => boolean) | undefined;
  let expiry: number | undefined;
  const frame = view.requestAnimationFrame(() => { advanced = true; });
  const expire = () => {
    if (expiry !== undefined) view.cancelAnimationFrame(expiry);
    expiry = undefined;
    check = undefined;
    fresh = false;
  };
  const down = (e: KeyboardEvent) => {
    expire();
    if (!same(e)) return;
    // A Process key (229) identifies a physical release, never a direct edit.
    const trackable = !e.isComposing && !e.defaultPrevented;
    held = trackable && e.code !== 'Unidentified' ? e.code : '';
    selecting = !!held && e.keyCode !== 229 && !e.altKey && !e.metaKey && !h.cursor.hasSelection() &&
      ((e.shiftKey && ['Home', 'End', 'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(e.key)) ||
       (e.ctrlKey && !e.shiftKey && e.code === 'KeyA'));
    key = trackable && e.keyCode !== 229 && !e.ctrlKey && !e.metaKey && !e.altKey &&
      e.key === h._lastComposedText;
    if (!key || !held) selected = null;
  };
  const up = (e: KeyboardEvent) => {
    expire();
    // Releasing a matching key only permits the existing paint/insertText check.
    if (held && e.code === held && same(e) && !e.isComposing && !e.defaultPrevented) {
      const live = selecting && h.cursor.getSelection();
      selected = live ? { ...live, phase: h.cursor.blockSelectionPhase() } : null;
      selecting = false;
      held = '';
      key = undefined;
    }
  };
  const before = (e: InputEvent) => {
    expire();
    const picked = selected;
    selected = null;
    fresh = (key ?? advanced) && e.cancelable && !area.value && direct(e);
    if (fresh && (picked || h.cursor.hasSelection())) {
      fresh = false;
      if (picked && sameRange(h, picked) && !/[\r\n\t]/.test(h._lastComposedText)) {
        const handle = h.wasm.borrowDocumentHandle();
        if (!handle) return;
        const owner = new WeakSet([handle]);
        const unchanged = h.history.recoveryCheckpoint();
        check = () => owner.has(h.wasm.borrowDocumentHandle()) && unchanged() && sameRange(h, picked);
        // A cancelled beforeinput must not arm a later independent input.
        expiry = view.requestAnimationFrame(expire);
        fresh = true;
      }
    }
    if (!same(e) || key === false) return;
    held = '';
    key = undefined;
  };
  const listen = () => {
    area.addEventListener('keydown', down, true);
    area.addEventListener('keyup', up, true);
    area.addEventListener('beforeinput', before, true);
    area.addEventListener('blur', pause, true);
  };
  const detach = () => {
    area.removeEventListener('keydown', down, true);
    area.removeEventListener('keyup', up, true);
    area.removeEventListener('beforeinput', before, true);
    area.removeEventListener('blur', pause, true);
  };
  const stop = () => {
    followups.delete(h);
    view.cancelAnimationFrame(frame);
    if (expiry !== undefined) view.cancelAnimationFrame(expiry);
    detach();
    area.removeEventListener('focus', resume, true);
  };
  const pause = (e: FocusEvent) => {
    // A beforeinput/input pair may never straddle a focus change.
    expire();
    key = undefined;
    held = '';
    selecting = false;
    selected = null;
    if (!same(e)) return stop();
    detach();
    area.addEventListener('focus', resume, true);
  };
  const resume = (e: FocusEvent) => {
    if (!same(e) || area.ownerDocument.activeElement !== area || !h._lastComposedText) return stop();
    area.removeEventListener('focus', resume, true);
    listen();
  };
  followups.set(h, e => {
    stop();
    if (!e || !fresh || !direct(e) || area.value !== e.data || h.editMode !== 'normal' ||
      h.cursor.isInHeaderFooter() || h.cursor.isInFootnote() || !bodyPosition(h.cursor.getPosition())) return false;
    if (check) return (text: string) => {
      if (!check?.() || !h.canDeleteSelectionInFormMode?.()) return;
      const pos = beginBodyReplacement(h);
      if (pos) replaceFollowup(h, pos, text);
    };
    return !h.cursor.hasSelection();
  });
  listen();
}
