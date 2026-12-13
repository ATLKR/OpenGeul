"""Apply checked HWPX extensions to the pinned HOP build tree, not the vendor Git history."""
from __future__ import annotations
import argparse
import json
import hashlib
from pathlib import Path
import shutil
import subprocess
from prepare_upstream import FONT_MAIN, validate_async_font_selection_proof
import menu_clipboard
from stored_lineseg_origin import apply as apply_stored_lineseg_origin
from picture_line_segment_owner import apply as apply_picture_line_segment_owner
from virtual_picture_layout_admission import apply as apply_virtual_picture_layout_admission
from hwpx_persistence_verification import apply as apply_hwpx_persistence_verification

ROOT = Path(__file__).resolve().parents[1]

DOCUMENT_CANCELLATION_TESTS = """  it.each([
    ['file:open', 'openDocumentFromDialog', '파일 열기 중...', '파일 열기 취소'],
    ['file:save-as', 'saveDocumentAsFromCommand', '다른 이름으로 저장 중...', '다른 이름으로 저장 취소'],
  ])('reports cancelled %s only after the document operation completes', async (id, method, pending, cancelled) => {
    let cancel!: (value: null) => void;
    let operationPending = true;
    const selected = new Promise<null>((resolve) => { cancel = resolve; });
    const eventBus = { emit: vi.fn((event: string, message: unknown) => {
      if (event === 'desktop-status' && message === cancelled) {
        expect(operationPending).toBe(false);
      }
    }) };
    const wasm = desktopBridge({
      [method]: vi.fn(async () => {
        try {
          return await selected;
        } finally {
          operationPending = false;
        }
      }),
    });
    const saving = command(id).execute(services({ wasm, eventBus }) as never);

    await Promise.resolve();
    expect(eventBus.emit.mock.calls).toEqual([['desktop-status', pending]]);
    expect(operationPending).toBe(true);

    cancel(null);
    await saving;
    expect(eventBus.emit.mock.calls).toEqual([
      ['desktop-status', pending],
      ['desktop-status', cancelled],
    ]);
    expect(globalThis.alert).not.toHaveBeenCalled();
  });

  it('reports failed Save As without claiming cancellation completed', async () => {
    const eventBus = { emit: vi.fn() };
    const wasm = desktopBridge({
      saveDocumentAsFromCommand: vi.fn().mockRejectedValue(new Error('disk full')),
    });

    await command('file:save-as').execute(services({ wasm, eventBus }) as never);

    expect(eventBus.emit.mock.calls).toEqual([
      ['desktop-status', '다른 이름으로 저장 중...'],
      ['desktop-status', '다른 이름으로 저장 실패: disk full'],
    ]);
    expect(globalThis.alert).toHaveBeenCalledWith('다른 이름으로 저장에 실패했습니다:\\ndisk full');
  });

"""

CLOSE_CANCELLATION_TEST = """  it('reports cancelled close only after the close request settles', async () => {
    const { getCloseHandler } = installTauriMocks();
    (globalThis as { window?: unknown }).window = { __TAURI_INTERNALS__: {} };
    installDocumentStub();
    let cancel!: (value: boolean) => void;
    let operationPending = true;
    const decision = new Promise<boolean>((resolve) => { cancel = resolve; });
    const setMessage = vi.fn(() => { expect(operationPending).toBe(false); });
    const bridge = {
      takePendingOpenPaths: vi.fn().mockResolvedValue([]),
      confirmWindowClose: vi.fn(async () => {
        try {
          return await decision;
        } finally {
          operationPending = false;
        }
      }),
      destroyCurrentWindow: vi.fn(),
    };
    await setupDesktopEvents({
      bridge,
      dispatcher: { dispatch: vi.fn() } as never,
      eventBus: { emit: vi.fn() } as never,
      setMessage,
      onUpdateState: vi.fn(),
    });
    const preventDefault = vi.fn();
    const closing = getCloseHandler()?.({ preventDefault });
    await Promise.resolve();
    expect(preventDefault).toHaveBeenCalledOnce();
    expect(setMessage).not.toHaveBeenCalled();
    expect(bridge.destroyCurrentWindow).not.toHaveBeenCalled();

    cancel(false);
    await closing;
    expect(setMessage.mock.calls).toEqual([['창 닫기 취소']]);
    expect(bridge.destroyCurrentWindow).not.toHaveBeenCalled();
  });

"""

def replace(path: Path, old: str, new: str, count: int = 1) -> None:
    text = path.read_text(encoding='utf-8')
    actual = text.count(old)
    if actual != count:
        raise ValueError(f'{path}: expected {count} anchors, found {actual}: {old[:75]!r}')
    path.write_text(text.replace(old, new), encoding='utf-8')

def patch_document_cancellation(host: Path) -> None:
    command = host/'src/command/commands/file.ts'
    replace(command, """      const payload = await desktop.openDocumentFromDialog();
      if (payload) services.eventBus.emit('desktop-document-loaded', payload);""",
        """      emitStatus(services, '파일 열기 중...');
      const payload = await desktop.openDocumentFromDialog();
      if (payload === null) emitStatus(services, '파일 열기 취소');
      if (payload) services.eventBus.emit('desktop-document-loaded', payload);""")
    replace(command, """      const result = await desktop.saveDocumentAsFromCommand();
      if (result) {""",
        """      const result = await desktop.saveDocumentAsFromCommand();
      if (result === null) emitStatus(services, '다른 이름으로 저장 취소');
      if (result) {""")
    replace(host/'src/core/desktop-events.ts', """    } else {
      await onCancel?.();
    }
  } catch (error) {""", """    } else {
      await onCancel?.();
      if (context === 'close request') setMessage('창 닫기 취소');
    }
  } catch (error) {""")
    replace(host/'src/core/desktop-events.ts', """    if (!desktop.hasUnsavedChanges?.()) {
      await desktop.destroyCurrentWindow();
    } else {""", """    if (!desktop.hasUnsavedChanges?.()) {
      try {
        await desktop.destroyCurrentWindow();
      } catch (fallbackError) {
        setMessage(`${errorPrefix}: ${fallbackError}`);
        await onCancel?.();
      }
    } else {""")
    anchor = "  it('uses desktop print integration when available', async () => {"
    replace(host/'src/command/commands/file.test.ts', anchor, DOCUMENT_CANCELLATION_TESTS + anchor)
    anchor = "  it('routes app quit requests through the existing close guard and cancels on refusal', async () => {"
    replace(host/'src/core/desktop-events.test.ts', anchor, CLOSE_CANCELLATION_TEST
        + (ROOT/'overlay/desktop-close-failure-tests.txt').read_text(encoding='utf-8') + anchor)

def patch_document_editor(host: Path) -> None:
    core = host/'src/core/document-open.ts'
    anchor = "// Upstream's open orchestration is private to its main.ts."
    replace(core, anchor, """// The pinned editor has no public table-drag cancellation API. Keep its
// private fields type-checked here. Finishing the drag would record A in B.
function retireTableMove(input: import('@/upstream/editor').InputHandler | null): void {
  if (!input || !input['isMoveDragging']) return;
  input['isMoveDragging'] = false;
  input['moveDragState'] = null;
  document.removeEventListener('mouseup', input['onMouseUpBound']);
  if (input['dragRafId']) {
    cancelAnimationFrame(input['dragRafId']);
    input['dragRafId'] = 0;
  }
  input['container'].style.cursor = '';
}

// WASM commits before desktop cleanup, recent-file IPC and font loading finish.
// A blank document can reuse the handle. Save As can notify without replacing it.
export function bindDocumentEditor(
  wasm: Pick<WasmBridge, 'documentGeneration' | 'borrowDocumentHandle' | 'onFileNameChanged'>,
  retire: () => void,
  getInput: () => import('@/upstream/editor').InputHandler | null,
) {
  function capture() {
    const generation = wasm.documentGeneration;
    const handle = wasm.borrowDocumentHandle();
    return () => wasm.documentGeneration === generation && wasm.borrowDocumentHandle() === handle;
  }
  let owner = capture();
  let ready = true;
  let failure: { error: unknown } | undefined;
  const observe = () => {
    if (owner()) return;
    ready = false;
    failure = undefined;
    const next = capture();
    owner = next;
    try {
      retireTableMove(getInput());
      retire();
    } catch (error) {
      // Propagate through initialization, outside the native candidate rollback.
      if (owner === next) failure = { error };
    }
  };
  const notify = wasm.onFileNameChanged;
  wasm.onFileNameChanged = name => {
    observe();
    notify?.call(wasm, name);
  };
  return {
    current: () => ready && owner(),
    begin() {
      observe();
      if (failure) throw failure.error;
      const next = owner;
      const matches = () => owner === next && next();
      return {
        matches,
        publish(activate: () => void) {
          if (!matches()) return false;
          activate();
          if (!matches()) return false;
          ready = true;
          return true;
        },
      };
    },
  };
}

""" + anchor)
    main = host/'src/main.ts'
    replace(main, "import { loadDocumentForOpen }", "import { bindDocumentEditor, loadDocumentForOpen }")
    replace(main, 'const commandRuntime = createCommandRuntime({',
        """function suspendEditorControls(): void {
  const viewport = document.getElementById('scroll-container');
  if (viewport && !viewport.classList.contains('home-visible')) viewport.inert = true;
  toolbar?.setEnabled(false);
}
const documentEditor = bindDocumentEditor(wasm, () => {
  suspendEditorControls();
  eventBus.emit('document-swapped');
  canvasView?.prepareDocumentLoad();
  inputHandler?.deactivate();
}, () => inputHandler);
const commandRuntime = createCommandRuntime({""")
    anchor = 'const { dispatcher, registry, services: commandServices } = commandRuntime;'
    replace(main, anchor, anchor + """
const editorContext = commandServices.getContext;
commandServices.getContext = () => {
  const context = editorContext();
  return documentEditor.current() ? context : { ...context, hasDocument: false, isEditable: false };
};""")
    replace(main, '    inputHandler.setEditMode(commandRuntime.getEditMode());',
        """    inputHandler.setEditMode(commandRuntime.getEditMode());
    // A deactivated handler still listens for IME and clipboard events.
    const inputHost = container.closest('main') ?? document.body;
    const blockRetiredInput = (event: Event) => {
      if (documentEditor.current()) return;
      if (event instanceof KeyboardEvent && event.key === 'Escape') return;
      const target = event.target;
      if (!(target instanceof HTMLElement) || target.parentElement !== inputHost ||
        !target.matches('[aria-label="문서 편집 입력"]')) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      if (target instanceof HTMLTextAreaElement) target.value = '';
      else if (target.isContentEditable) target.textContent = '';
    };
    for (const type of ['keydown', 'beforeinput', 'input', 'compositionstart', 'compositionend', 'copy', 'cut', 'paste']) {
      inputHost.addEventListener(type, blockRetiredInput, true);
    }""")
    replace(main, '  getInputHandler: () => inputHandler,',
        '  getInputHandler: () => documentEditor.current() ? inputHandler : null,')
    anchor = '  displayName: string,\n): Promise<void> {\n  const msg = sbMessage();'
    replace(main, anchor, anchor + '\n  let ownsInitialization = () => true;')
    replace(main, "    eventBus.emit('document-swapped');\n    canvasView?.prepareDocumentLoad();",
        '    const editor = documentEditor.begin();\n    ownsInitialization = editor.matches;')
    replace(main, "        msg.textContent = t('hop.status.loadingFonts',",
        "        if (editor.matches()) msg.textContent = t('hop.status.loadingFonts',")
    replace(main, '    msg.textContent = displayName;',
        '    if (!editor.matches()) return;\n    msg.textContent = displayName;')
    replace(main, '    inputHandler?.deactivate();\n', '')
    replace(main, '    await canvasView?.loadDocument();',
        '    await canvasView?.loadDocument();\n    if (!editor.matches()) return;')
    replace(main, '    toolbar?.setEnabled(true);\n', '')
    replace(main, '    inputHandler?.activateWithCaretPosition();',
        """    if (!editor.publish(() => inputHandler?.activateWithCaretPosition())) return;
    const viewport = document.getElementById('scroll-container');
    if (viewport) viewport.inert = false;
    toolbar?.setEnabled(true);""")
    replace(main, "    console.error('[initDoc] 오류:', error);",
        """    if (!ownsInitialization()) return;
    if (!documentEditor.current()) suspendEditorControls();
    msg.textContent = t('hop.status.initError', { error: String(error) });
    console.error('[initDoc] 오류:', error);""")

def patch_clipboard_document_guard(host: Path) -> None:
    command = host/'src/command/commands/edit.ts'
    replace(command, '  void writeSelectedText(services, inputHandler)',
        '  const documentGeneration = services.wasm.documentGeneration;\n  void writeSelectedText(services, inputHandler)')
    replace(command, "        action === 'cut' &&\n        copiedSelection !== null &&",
        "        action === 'cut' &&\n        services.wasm.documentGeneration === documentGeneration &&\n        copiedSelection !== null &&")
    anchor = "  it('delegates object copy and cut to the upstream input handler paths', () => {"
    replace(host/'src/command/commands/edit.test.ts', anchor,
        (ROOT/'overlay/clipboard-document-tests.txt').read_text(encoding='utf-8') + anchor)

def patch_close_session_acceptance(host: Path, native: Path) -> None:
    bridge = host/'src/core/tauri-bridge.ts'
    replace(bridge, "await this.invoke<void>('destroy_current_window');",
        "await this.invoke<void>('destroy_current_window', { docId: this.docId });")
    replace(bridge, """      const canClose = await this.confirmReadyForDocumentReplacement();
      if (canClose) await this.releaseCurrentNativeDocument();
      return canClose;""", """      // Consent does not release a document: native destruction can still fail.
      return this.confirmReadyForDocumentReplacement();""")
    replace(native/'commands.rs', """pub fn destroy_current_window(window: WebviewWindow) -> Result<(), String> {
    window
        .destroy()
        .map_err(|e| crate::ui_text::text_with("window.closeFailed", &[&e]))
}""", """pub fn destroy_current_window(
    window: WebviewWindow,
    doc_id: Option<String>,
    state: State<'_, AppState>,
) -> Result<(), String> {
    // Acquire cleanup access before destroying the WebView. Destroyed callbacks
    // use pending-open/quit state, never this document-session mutex.
    let mut sessions = state
        .sessions
        .lock()
        .map_err(|_| crate::ui_text::text("session.lockFailed").to_string())?;
    window
        .destroy()
        .map_err(|e| crate::ui_text::text_with("window.closeFailed", &[&e]))?;
    // JavaScript may never resume after accepted destruction. Keep failed
    // closes intact; an already-absent session needs no further cleanup.
    if let Some(doc_id) = doc_id {
        let _ = sessions.close_document(&doc_id);
    }
    Ok(())
}""")
    test = host/'src/core/tauri-bridge.test.ts'
    replace(test, "    if (accept) expect(invokeMock).toHaveBeenCalledWith('close_document', { docId: 'doc-1' });\n    else {",
        "    expect(invokeMock).not.toHaveBeenCalledWith('close_document', expect.anything());\n    if (!accept) {")
    shutil.copy2(ROOT/'overlay/desktop-close-session.test.ts', host/'src/core/desktop-close-session.test.ts')

def red_probe(source: Path) -> None:
    path = source / 'apps/studio-host/src/core/tauri-bridge.test.ts'
    original = path.read_bytes()
    try:
        replace(path,
            "await expect(bridge.saveDocumentFromCommand()).rejects.toThrow('HWPX 원본 저장은 아직 안전하게 지원하지 않습니다');",
            'await expect(bridge.saveDocumentFromCommand()).resolves.toBeDefined();')
        node = shutil.which('node')
        cli = source/'apps/studio-host/node_modules/vitest/vitest.mjs'
        if not node or not cli.is_file():
            raise RuntimeError('Node and installed Vitest are required for the baseline RED probe')
        command = [node, str(cli), 'run', 'src/core/tauri-bridge.test.ts']
        result = subprocess.run(command, cwd=source/'apps/studio-host', text=True,
            encoding='utf-8', errors='replace', stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=180)
        print(result.stdout)
        if result.returncode == 0 or 'HWPX 원본 저장은 아직 안전하게 지원하지 않습니다' not in result.stdout:
            raise RuntimeError('Baseline did not fail for the expected HWPX save rejection')
        print('EXPECTED RED: unchanged application rejects HWPX direct saving; original test restored.')
    finally:
        path.write_bytes(original)

def patch(source: Path) -> None:
    ledger = source/'.opengeul-overlay.json'
    if not ledger.is_file(): raise ValueError('Apply the distribution overlay before HWPX extensions')
    value = json.loads(ledger.read_text(encoding='utf-8'))
    if value.get('hwpxSaveV1'): raise ValueError('HWPX extension already applied')
    font_proof = value.get('asyncFontSelectionGuard')
    validate_async_font_selection_proof(source, font_proof)
    menu_proof = value.get('menuClipboardPaste')
    menu_clipboard.validate(source, menu_proof)
    native = source/'apps/desktop/src-tauri/src'
    core = source/'apps/studio-host/src/core'
    host = source/'apps/studio-host'
    for name in ('opengeul_hwpx_commands.rs','opengeul_hwpx_state.rs','opengeul_hwpx_state_tests.rs','opengeul_hwp_staging_tests.rs'):
        shutil.copy2(ROOT/'overlay'/name, native/name)
    shutil.copy2(ROOT/'overlay/save-format.ts', core/'save-format.ts')
    replace(native/'commands.rs', 'use crate::font_catalog::LocalFontEntry;',
        '#[path = "opengeul_hwpx_commands.rs"]\npub mod opengeul_hwpx;\n\nuse crate::font_catalog::LocalFontEntry;')
    replace(native/'state.rs', 'use crate::pending_open::PendingOpenPaths;',
        '#[path = "opengeul_hwpx_state.rs"]\nmod opengeul_hwpx;\n\nuse crate::pending_open::PendingOpenPaths;')
    replace(native/'state.rs', '        let bytes = std::fs::read(&staged_path).map_err(|e| {',
        '        opengeul_hwpx::validate_staging_path(&staged_path, &target_path)?;\n        let bytes = std::fs::read(&staged_path).map_err(|e| {')
    replace(native/'state.rs', '''        let core = editable_core_from_bytes(
            &bytes,
            crate::ui_text::text("save.verifyFailed"),
            crate::ui_text::text("save.convertFailed"),
        )?;
        session.finish_hwp_save''', '''        let core = editable_core_from_bytes(
            &bytes,
            crate::ui_text::text("save.verifyFailed"),
            crate::ui_text::text("save.convertFailed"),
        )?;
        #[cfg(test)]
        opengeul_hwpx::run_hwp_save_parse_hook();
        if !allow_external_overwrite {
            session.check_external_modification_for_path(&target_path)?;
        }
        session.finish_hwp_save''')
    replace(native/'state.rs', '        let staged_path = dir.path().join("save.tmp");\n        let target_path = dir.path().join("saved.hwp");',
        '        let target_path = dir.path().join("saved.hwp");\n        let staged_path = target_path.with_file_name(format!("saved.hwp.hop-save-{}.tmp", Uuid::new_v4().simple()));')
    replace(native/'lib.rs', 'tauri::generate_handler![',
        'tauri::generate_handler![\n            commands::opengeul_hwpx::prepare_staged_hwpx_save,\n            commands::opengeul_hwpx::commit_staged_hwpx_save,')
    bridge = core/'tauri-bridge.ts'
    replace(bridge, "type DocumentFormat = 'hwp' | 'hwpx';", "import { resolveSavePath } from './save-format';\n\ntype DocumentFormat = 'hwp' | 'hwpx';")
    replace(bridge, '  private dirty = false;', '  private dirty = false;\n  private editGeneration = 0;\n  private saveInProgress = false;')
    # Consent covers the edits present at that moment, not later typing while
    # native preparation/read/create awaits. Check before replacing WASM content;
    # the existing catch releases only the newly allocated native session.
    replace(bridge, '    if (!(await this.confirmReadyForDocumentReplacement())) return null;',
        '    if (!(await this.confirmReadyForDocumentReplacement())) return null;\n    const replacementGeneration = this.editGeneration;', count=2)
    replace(bridge, '      const info = await loadDocumentForOpen(this, bytes, result.fileName);',
        """      const info = await loadDocumentForOpen(
        this, bytes, result.fileName,
        () => this.assertDocumentReplacementGeneration(replacementGeneration),
      );""")
    replace(bridge, '      const info = super.createNewDocument();',
        '      this.assertDocumentReplacementGeneration(replacementGeneration);\n      const info = super.createNewDocument();')
    # Password prompts can also defer replacement. Keep guard failures outside
    # the password-error translator, including every incorrect-password retry.
    document_open = core/'document-open.ts'
    replace(document_open, '  wasm: DocumentLoader, bytes: Uint8Array, fileName: string,',
        '  wasm: DocumentLoader, bytes: Uint8Array, fileName: string,\n  beforeReplace: () => void = () => undefined,')
    replace(document_open, '): Promise<DocumentInfo | null> {\n  try {',
        '): Promise<DocumentInfo | null> {\n  beforeReplace();\n  try {')
    replace(document_open, '    if (password === null) return null;\n    try {',
        '    if (password === null) return null;\n    beforeReplace();\n    try {')
    replace(bridge, """    if (this.sourceFormat === 'hwpx') {
      throw new Error(t('hop.save.hwpxInPlace'));
    }
    return this.saveHwpThroughStaging(docId, null);""", """    const target = resolveSavePath(this.sourcePath, this.sourceFormat);
    if (target.format !== this.sourceFormat) return this.saveDocumentAs();
    return this.saveHwpThroughStaging(docId, null, target.format);""")
    replace(bridge, """    const targetPath = await this.selectSavePath(this.suggestedHwpName(), t('hop.save.filterHwp'), ['hwp']);
    if (!targetPath) return null;""", """    const { save } = await import('@tauri-apps/plugin-dialog');
    const formats: DocumentFormat[] = this.sourceFormat === 'hwpx' ? ['hwpx', 'hwp'] : ['hwp', 'hwpx'];
    const targetPath = await save({
      defaultPath: this.suggestedHwpName().replace(/\\.hwp$/i, `.${this.sourceFormat}`),
      filters: formats.map((format) => ({
        name: t('hop.save.filterHwp').replace(/\\bHWP\\b/g, format.toUpperCase()), extensions: [format],
      })),
    });
    if (!targetPath) return null;
    const target = resolveSavePath(targetPath, this.sourceFormat);""")
    # Keep upstream's cleartext consent and private operation methods inside its lock.
    replace(bridge, "return this.saveHwpThroughStaging(docId, this.withExtension(targetPath, 'hwp'));",
        "return this.saveHwpThroughStaging(docId, target.path, target.format);")
    replace(bridge, "t('hop.save.withoutPasswordPrompt')",
        "t('hop.save.withoutPasswordPrompt').replace(/\\bHWP\\b/g, target.format.toUpperCase())")
    replace(bridge, '    if (!this.docId || this.dirty) return;', '    if (!this.docId) return;\n    this.editGeneration += 1;\n    if (this.dirty) return;')
    start = bridge.read_text(encoding='utf-8')
    old = start[start.index('  private async saveHwpThroughStaging('):start.index('  private async confirmExternalOverwriteIfNeeded(')]
    replace(bridge, old, """  private async saveHwpThroughStaging(
    docId: string,
    targetPath: string | null,
    format: DocumentFormat = 'hwp',
  ): Promise<DesktopSaveResult | null> {
    if (this.saveInProgress) throw new Error('저장이 진행 중입니다. 완료 후 다시 시도하세요.');
    const finalPath = targetPath ?? this.sourcePath;
    if (!finalPath) throw new Error('새 문서는 저장 경로가 필요합니다');
    this.saveInProgress = true;
    let stagedPath: string | null = null;
    try {
      const allowExternalOverwrite = await this.confirmExternalOverwriteIfNeeded(docId, finalPath);
      if (allowExternalOverwrite === null) return null;
      const bytes = format === 'hwpx' ? super.exportHwpx() : super.exportHwp();
      const generation = this.editGeneration;
      const revision = this.revision;
      stagedPath = await this.invoke<string>(`prepare_staged_${format}_save`, { targetPath: finalPath });
      await writeFileInChunks(stagedPath, bytes);
      const committed = await this.invoke<DesktopSaveResult>(`commit_staged_${format}_save`, {
        docId, stagedPath, targetPath: finalPath, expectedRevision: revision, allowExternalOverwrite,
      });
      await this.noteFinderRecentDocument(finalPath);
      // Finish every asynchronous cleanup before computing the final clean/dirty state.
      await remove(stagedPath).catch(() => undefined);
      stagedPath = null;
      const result = { ...committed, dirty: this.editGeneration !== generation };
      this.applyNativeSaveResult(result);
      this.requiresPasswordForSave = false;
      if (result.dirty) await this.invoke<void>('mark_document_dirty', { docId });
      return result;
    } finally {
      if (stagedPath) await remove(stagedPath).catch(() => undefined);
      this.saveInProgress = false;
    }
  }

""")
    replace(bridge, """    if (this.sourceFormat === 'hwpx' || this.requiresPasswordForSave) {
      return this.saveDocumentAs();
    }
    return this.saveDocument();""", """    if (this.requiresPasswordForSave) return this.saveDocumentAs();
    return this.saveDocument();""")
    replace(bridge, '  private async confirmReadyForDocumentReplacement(): Promise<boolean> {',
        """  private assertDocumentReplacementGeneration(generation: number): void {
    if (this.editGeneration !== generation) {
      throw new Error('문서 교체를 준비하는 동안 현재 문서가 변경되었습니다. 편집 내용을 보존했으니 다시 시도하세요.');
    }
  }

  private async confirmReadyForDocumentReplacement(): Promise<boolean> {
    if (this.saveInProgress) return false;""")
    replace(bridge, '      return result !== null;', '      return result !== null && !result.dirty;')
    for reason in ('document-changed', 'document-mutated'):
        replace(host/'src/main.ts',
            f"    documentState.markDirty(typeof reason === 'string' ? reason : '{reason}');",
            f"    documentState.markDirty(typeof reason === 'string' ? reason : '{reason}');\n    (wasm as DirtyAwareBridge).markDocumentDirty?.();")
    replace(host/'src/main.ts', """eventBus.on('desktop-document-saved', () => {
  documentState.markClean('save');
  sbMessage().textContent = t('hop.status.saved');
});""", """eventBus.on('desktop-document-saved', (payload) => {
  const stillDirty = Boolean((payload as { dirty?: boolean } | null)?.dirty);
  if (!stillDirty) documentState.markClean('save');
  sbMessage().textContent = stillDirty ? '이전 변경 저장 완료 — 추가 변경 미저장' : t('hop.status.saved');
});""")
    replace(host/'src/command/commands/file.ts', "emitStatus(services, t('hop.status.saved'));",
        "emitStatus(services, result.dirty ? '이전 변경 저장 완료 — 추가 변경 미저장' : t('hop.status.saved'));", count=2)
    patch_document_cancellation(host)
    patch_document_editor(host)
    patch_clipboard_document_guard(host)
    test = core/'tauri-bridge.test.ts'
    replace(test, "import { TauriBridge } from './tauri-bridge';",
        "import { TauriBridge } from './tauri-bridge';\nimport { bindDocumentEditor } from './document-open';")
    replace(test, "    exportHwpMock = vi.fn(() => new Uint8Array([1, 2, 3]));",
        "    exportHwpMock = vi.fn(() => new Uint8Array([1, 2, 3]));\n    exportHwpxMock = vi.fn(() => new Uint8Array([0x50, 0x4b, 3]));\n    exportHwpx() { return this.exportHwpxMock(); }")
    text = test.read_text(encoding='utf-8')
    begin = text.index("  it('blocks direct save for HWPX sources'")
    end = text.index("  it.each([false, true])('saves HWP bytes through native state", begin)
    replace(test, text[begin:end], (ROOT/'overlay/hwpx-bridge-tests.txt').read_text(encoding='utf-8')+'\n')
    replace(test, "name: 'loadDocumentMock' | 'createNewDocumentMock' | 'exportHwpMock'",
        "name: 'loadDocumentMock' | 'createNewDocumentMock' | 'exportHwpMock' | 'exportHwpxMock'")
    patch_close_session_acceptance(host, native)
    examples = source/'apps/desktop/src-tauri/examples'
    examples.mkdir(exist_ok=True)
    shutil.copy2(ROOT/'e2e/generate-fixtures.rs', examples/'opengeul-fixtures.rs')
    shutil.copy2(ROOT/'e2e/structured_cli_mcp/generate_structured.rs', examples/'opengeul-structured-fixtures.rs')
    value['baselinePreservedFiles'] = dict(value.get('preservedFiles', {}))
    value['preservedFiles'] = {name: digest for name, digest in value['baselinePreservedFiles'].items()
        if hashlib.sha256((source/name).read_bytes()).hexdigest() == digest}
    value['hwpxSaveV1'] = True
    value['changes'] += ['HWPX native staged save and reopen validation','format-aware WASM export','async-save dirty-state preservation','native-dialog cancellation completion status','async Cut document replacement guard','async document replacement edit preservation','editor history bound to published document','native session cleanup after accepted window destruction']
    value['extendedFiles'] = ['commands.rs','state.rs','lib.rs','tauri-bridge.ts','main.ts','file.ts','desktop-events.ts','edit.ts','document-open.ts']
    font_proof['afterSha256'][FONT_MAIN] = hashlib.sha256((source/FONT_MAIN).read_bytes()).hexdigest()
    validate_async_font_selection_proof(source, font_proof)
    menu_clipboard.refresh_hwpx_lib(source, menu_proof)
    value['storedLineSegmentOrigin'] = apply_stored_lineseg_origin(source)
    value['changes'].append('stored parser line segment origin and unchanged source-row preservation')
    value['pictureLineSegmentOwner'] = apply_picture_line_segment_owner(source)
    value['changes'].append('picture text-as-character replacement invalidates stored line segment ownership')
    value['virtualPictureLayoutAdmission'] = apply_virtual_picture_layout_admission(source)
    value['changes'].append('virtual picture layout admission excludes non-body indices from body-only picture band scanning')
    value['hwpxPersistenceVerification'] = apply_hwpx_persistence_verification(source)
    value['changes'].append('HWPX persistence verification compares independently expected and reloaded content with pinned readonly dependencies')
    ledger.write_text(json.dumps(value,indent=2)+'\n',encoding='utf-8')
    print('Applied checked HWPX extensions. Runtime/round-trip validation must pass separately.')

if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('source', type=Path)
    parser.add_argument('--red-probe', action='store_true')
    args=parser.parse_args()
    (red_probe if args.red_probe else patch)(args.source.resolve())
