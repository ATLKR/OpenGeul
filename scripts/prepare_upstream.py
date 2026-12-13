"""Fetch exact public upstream versions, then apply OpenGeul overlays. Never resets user files."""
from __future__ import annotations
import argparse
import fnmatch
import json
import hashlib
import os
import posixpath
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tomllib
from buildkit import ROOT, FONT_EXTENSIONS, make_assets, package_version, replace_once, tauri_config
from native_activation import apply as apply_native_activation
from com_worker import apply as apply_com_worker
from pdf_search_text import apply as apply_pdf_search_text
from pdf_font_resolution import apply as apply_pdf_font_resolution
from renderer_font_candidates import apply as apply_renderer_font_candidates
from equation_dialog_focus import apply as apply_equation_dialog_focus
from menu_clipboard import apply as apply_menu_clipboard
from shape_creation_history import apply as apply_shape_creation_history
from nested_line_navigation import apply as apply_nested_line_navigation
from desktop_print_profile import apply as apply_desktop_print_profile
from frontend_dependencies import pin_frontend_dependencies


TAURI_VERSION = "2.12.5"
DESKTOP_LOCK = ROOT / "overlay/desktop-cargo.lock.toml"
UPDATE_DEPENDENCIES = '''reqwest = { version = "=0.13.5", default-features = false, features = ["rustls-no-provider"] }
tokio = { version = "=1.54.1", features = ["time", "sync"] }
rustls = { version = "=0.23.46", default-features = false, features = ["ring", "std", "tls12"] }
'''
ASYNC_CLIPBOARD_SOURCE_SHA256 = {
    'input-handler-keyboard.ts': '07e71a3394e4193b15eedbf34b0f93155461f409d1f9edf5224e58b5764d540d',
    'input-handler.ts': '01721b5a7744c0383fa4faca5f839df836585c0d2f3de2c7bd33568f85a666ed',
}
IMAGE_INSERTION_SOURCE_SHA256 = {
    'command/commands/insert.ts': 'a44bb75fcff0c17dd73db66b56c59bd4ec3525cb30efed332bb0674550ce9497',
    'engine/input-handler.ts': ASYNC_CLIPBOARD_SOURCE_SHA256['input-handler.ts'],
}
# This second transformation must start with the reviewed Task 1 lifecycle bytes.
IMAGE_INSERTION_CLIPBOARD_HANDLER_SHA256 = 'a744100dcb91dd0c1d0cb8742b30b08dfe089becbc3069100079f2b9436ab727'
ASYNC_FONT_SOURCE_SHA256 = {
    'apps/studio-host/src/main.ts': '6f5cc142debf3714ae8e50339711240efb460b04fff223c46cbd22c93872f8c4',
    'apps/studio-host/src/ui/toolbar.ts': 'c5e17e20f61afe066954cc429d6866037b8c95a417acbd1974860ac6db91e28f',
    **{'third_party/rhwp/rhwp-studio/src/engine/'+name: digest
       for name, digest in ASYNC_CLIPBOARD_SOURCE_SHA256.items()},
}
ASYNC_FONT_INPUT_SHA256 = {
    **ASYNC_FONT_SOURCE_SHA256,
    'third_party/rhwp/rhwp-studio/src/engine/input-handler-keyboard.ts': '0130ced6609c51bd3fb972a3b6ad90316ec499213a705cfa8b5a252c03720524',
    'third_party/rhwp/rhwp-studio/src/engine/input-handler.ts': '61d13f1e8257952922aefaac55d9fd79b607a1d26ab5774a4fc8c4a8f7b22a89',
}
FONT_TOOLBAR_TEST_SHA256 = 'e48357f3a39095b06800aa8b75fb9727a3367015f2857243ea6de0b57c2e5f5c'
FONT_MAIN = 'apps/studio-host/src/main.ts'
# rhwp 0.9.1 and 0.9.2 exclude this vendored crate from the workspace and never enable
# its signatures feature, even through the root's --all-features graph. Its
# standalone dependency unit tests refer to a certificate not shipped in Git.
# This exact reviewed source/manifest pair is not a product or workspace test
# target. Never fabricate the certificate or exempt another missing include.
NON_TARGET_VENDOR_TEST_INPUTS = ({
    'manifestSha256': 'b00948c9aa1b8801d8731908d2c80a4e9174ddb9e292729dd0e5cca2166db81e',
    'source': 'vendor/rhwp-pdf-import-backend/src/signatures/pades/ess.rs',
    'sourceSha256': 'f53c1a9c85ea4f8d215ac4df293c97b9bd71f1305c6f66148de66443046dff4d',
    'input': 'vendor/rhwp-pdf-import-backend/tests/fixtures/test_signing_cert.pem',
    'reason': 'Excluded dependency cfg(test) module behind an unselected signatures feature; not a workspace test target.',
}, {
    # c5208776 keeps the same cfg(test) source; only the reviewed root manifest
    # changed. Its excluded dependency still has default-features=false and no
    # root feature selects pdf_oxide/signatures, including --all-features.
    'manifestSha256': 'ef0d64a8e32e2eac4a74902ae0226f5bfb5ae482a6a69956f2c8a5c2f09df1f7',
    'source': 'vendor/rhwp-pdf-import-backend/src/signatures/pades/ess.rs',
    'sourceSha256': 'f53c1a9c85ea4f8d215ac4df293c97b9bd71f1305c6f66148de66443046dff4d',
    'input': 'vendor/rhwp-pdf-import-backend/tests/fixtures/test_signing_cert.pem',
    'reason': 'Excluded dependency cfg(test) module behind an unselected signatures feature; not a workspace test target.',
},)


def run(*args: str, cwd: Path) -> str:
    result=subprocess.run(list(args),cwd=cwd,check=True,text=True,encoding="utf-8",stdout=subprocess.PIPE)
    return result.stdout.strip()


def pin_package_manager(source: Path, version: str) -> None:
    """Select the reviewed installer before unpatched upstream tests install files."""
    stable = r'(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)'
    if type(version) is not str or not re.fullmatch(stable, version):
        raise ValueError('The package manager requires an exact stable version')
    path = source / 'package.json'
    if path.is_symlink() or not path.is_file():
        raise ValueError('The package manager requires a regular upstream manifest')
    value = json.loads(path.read_text(encoding='utf-8'))
    if (type(value) is not dict or type(value.get('packageManager')) is not str
            or not re.fullmatch('pnpm@' + stable, value['packageManager'])):
        raise ValueError('The upstream manifest must select pnpm')
    selected = 'pnpm@' + version
    if value['packageManager'] != selected:
        value['packageManager'] = selected
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def replace_file(path: Path, old: str, new: str, expected: int = 1, *, newline: str | None = None) -> None:
    path.write_text(replace_once(path.read_text(encoding='utf-8'),old,new,expected=expected),encoding='utf-8',newline=newline)


def checkout_rhwp(destination: Path, repository: str, commit: str) -> None:
    """고정 소스·샘플·시험 입력을 유지하고 대용량 개발 참조만 제외한다."""
    if not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise ValueError('rhwp checkout requires an exact commit')
    if destination.exists() and any(destination.iterdir()):
        raise ValueError('Refusing to overwrite a nonempty rhwp checkout')
    destination.mkdir(parents=True, exist_ok=True)
    run('git', 'init', '--quiet', str(destination), cwd=ROOT)
    run('git', 'config', 'core.autocrlf', 'false', cwd=destination)
    run('git', 'config', 'core.longpaths', 'true', cwd=destination)
    run('git', 'remote', 'add', 'origin', repository, cwd=destination)
    run('git', 'fetch', '--filter=blob:none', '--depth=1', 'origin', commit, cwd=destination)
    if run('git', 'rev-parse', 'FETCH_HEAD', cwd=destination) != commit:
        raise ValueError('rhwp fetched commit does not match the lock')
    directories = run('git', 'ls-tree', '-d', '-z', '--name-only', 'FETCH_HEAD', cwd=destination).split('\0')
    selected = [name for name in directories if name and name not in ('mydocs', 'pdf', 'tools')]
    manual = run('git', 'ls-tree', '-d', '-z', '--name-only', 'FETCH_HEAD:mydocs', cwd=destination).split('\0')
    selected += ['mydocs/' + name for name in manual if name and name not in ('pr', 'report')]
    # Cargo resolves every workspace member before building a selected target.
    # Tools are not uniformly reference data: retain their required source and
    # local dependency closure, even when those directories are otherwise sparse.
    selected += cargo_source_directories(destination, 'FETCH_HEAD')
    if any('\n' in name or '\r' in name for name in selected):
        raise ValueError('Unsupported upstream directory name')
    run('git', 'sparse-checkout', 'init', '--cone', cwd=destination)
    subprocess.run(['git', 'sparse-checkout', 'set', '--stdin'], cwd=destination,
                   input='\n'.join(selected) + '\n', text=True, encoding='utf-8', check=True)
    run('git', 'checkout', '--detach', 'FETCH_HEAD', cwd=destination)
    restore_compile_inputs(destination)


def cargo_source_directories(source: Path, revision: str) -> list[str]:
    tracked = set(run('git', 'ls-tree', '-r', '-z', '--name-only', revision, cwd=source).split('\0'))
    manifests = {name for name in tracked if name == 'Cargo.toml' or name.endswith('/Cargo.toml')}
    if 'Cargo.toml' not in manifests:
        raise ValueError('Pinned rhwp source has no root Cargo manifest')
    queue = ['Cargo.toml']
    seen = set()
    target_directories = set()

    def dependency_tables(value):
        for key, table in value.items():
            if not isinstance(table, dict):
                continue
            if key in ('dependencies', 'build-dependencies', 'dev-dependencies'):
                yield table
            else:
                yield from dependency_tables(table)

    while queue:
        name = queue.pop()
        if name in seen:
            continue
        if name not in manifests:
            raise ValueError('Missing local Cargo manifest: ' + name)
        seen.add(name)
        size = int(run('git', 'cat-file', '-s', revision + ':' + name, cwd=source))
        if not 0 < size <= 1024 * 1024:
            raise ValueError('Cargo manifest exceeds the source inspection bound')
        value = tomllib.loads(run('git', 'show', revision + ':' + name, cwd=source))
        directory = posixpath.dirname(name)
        for member in value.get('workspace', {}).get('members', []):
            pattern = posixpath.normpath(posixpath.join(directory, member))
            matches = [path for path in manifests if fnmatch.fnmatchcase(posixpath.dirname(path) or '.', pattern)]
            if not matches:
                raise ValueError('Missing Cargo workspace member: ' + pattern)
            queue.extend(matches)
        for table in dependency_tables(value):
            for dependency in table.values():
                if not isinstance(dependency, dict) or 'path' not in dependency:
                    continue
                path = dependency['path']
                if not isinstance(path, str) or '\\' in path or posixpath.isabs(path):
                    raise ValueError('Unsupported local Cargo dependency path')
                path = posixpath.normpath(posixpath.join(directory, path))
                if path == '..' or path.startswith('../'):
                    raise ValueError('Cargo dependency escapes the upstream checkout')
                queue.append(posixpath.normpath(posixpath.join(path, 'Cargo.toml')))
        # Explicit Cargo target paths may point outside the member directory.
        for kind in ('bin', 'test', 'bench', 'example'):
            for target in value.get(kind, []):
                if not isinstance(target, dict) or 'path' not in target:
                    continue
                path = posixpath.normpath(posixpath.join(directory, target['path']))
                if path == '..' or path.startswith('../') or posixpath.isabs(path):
                    raise ValueError('Cargo target source escapes the checkout: ' + path)
                # Some original targets are generated by upstream scripts and
                # are absent even in a complete Git checkout. Keep that original
                # build contract; sparse checkout must retain all tracked ones.
                if path not in tracked:
                    continue
                parent = posixpath.dirname(path)
                if parent:
                    target_directories.add(parent)
    return sorted({posixpath.dirname(name) for name in seen if posixpath.dirname(name)} | target_directories)


def restore_compile_inputs(source: Path) -> None:
    """희소 경로의 literal include 입력도 원래 Git blob으로 복원한다."""
    manifest_sha = hashlib.sha256((source/'Cargo.toml').read_bytes()).hexdigest()
    non_targets = []
    names = run('git', 'ls-files', '-z', '*.rs', cwd=source).split('\0')
    for name in names:
        rust = source / name
        if not name or not rust.is_file():
            continue
        text = rust.read_text(encoding='utf-8')
        for relative in re.findall(r'\binclude_(?:bytes|str)!\s*\(\s*"([^"\n]+)"', text):
            if '\\' in relative:
                raise ValueError('Unsupported escaped Rust include input')
            target = (rust.parent / relative).resolve()
            try:
                path = target.relative_to(source.resolve()).as_posix()
            except ValueError:
                raise ValueError('Rust include input escapes the upstream checkout') from None
            if target.is_file():
                continue
            reviewed = next((entry for entry in NON_TARGET_VENDOR_TEST_INPUTS
                             if entry['source'] == name and entry['input'] == path
                             and entry['manifestSha256'] == manifest_sha
                             and entry['sourceSha256'] == hashlib.sha256(rust.read_bytes()).hexdigest()), None)
            if reviewed is not None:
                non_targets.append(reviewed)
                continue
            # A missing fixture is a preparation failure, never a skipped test.
            try:
                size = int(run('git', 'cat-file', '-s', 'HEAD:' + path, cwd=source))
                kind = run('git', 'cat-file', '-t', 'HEAD:' + path, cwd=source)
            except subprocess.CalledProcessError:
                raise ValueError('Missing tracked Rust include input: ' + path) from None
            if kind != 'blob' or not 0 <= size <= 64 * 1024 * 1024:
                raise ValueError('Unsupported Rust include input: ' + path)
            data = subprocess.check_output(['git', 'show', 'HEAD:' + path], cwd=source)
            if len(data) != size:
                raise ValueError('Rust include blob size changed')
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    (source/'.opengeul-compile-inputs.json').write_text(json.dumps({
        'formatVersion': 1, 'nonTargetVendorTestInputs': non_targets,
    }, indent=2)+'\n', encoding='utf-8')


STORE_MENU_LOCALE_SOURCE_SHA256 = {
    'ko': 'e604175926ca41a61d66d9ffc5d0953fff827e445159dfd0dcfc0daa137000b3',
    'en': '3f98594a777a569e6995581ffdc8963820f5cb2874975050cec6383affa0c0dc',
}
STORE_MENU_LOCALE_OUTPUT_SHA256 = {
    'ko': '401c5ef93827c223f6597ef104c9e8ea4e2494dd314a60fab85e8537e5b66520',
    'en': '3c7307bda126e06700cd91133c023612e4ef7fea6ff5a426bce00776e4a2f369',
}


def install_store_menu_translations(source: Path) -> None:
    """Extend the pinned real catalogs without changing Store commands or access."""
    entries = {
        'ko': ('새 창', 'Store 업데이트 확인', 'Store 업데이트 자동 확인'),
        'en': ('New Window', 'Check for Store Updates', 'Check for Store Updates Automatically'),
    }
    pending = {}
    for language, (new_window, check, auto_check) in entries.items():
        path = source/f'apps/studio-host/src/hop-i18n/locales/{language}.ts'
        if path.is_symlink() or not path.is_file():
            raise ValueError('Pinned Store menu locale source required')
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != STORE_MENU_LOCALE_SOURCE_SHA256[language]:
            raise ValueError('Pinned Store menu locale source changed')
        anchor = f'  "hop.menu.newWindow": "{new_window}",'
        extra = (f'\n  "hop.menu.checkStoreUpdate": "{check}",'
                 f'\n  "hop.menu.autoCheckStoreUpdate": "{auto_check}",')
        value = replace_once(raw.decode('utf-8'), anchor, anchor+extra).encode('utf-8')
        if hashlib.sha256(value).hexdigest() != STORE_MENU_LOCALE_OUTPUT_SHA256[language]:
            raise ValueError('Pinned Store menu locale output changed')
        pending[path] = value
    for path, value in pending.items():
        path.write_bytes(value)


def install_store_updates(source: Path) -> None:
    """고정 Store 공개 메타데이터 확인과 사용자가 선택하는 Store 링크만 연결한다."""
    integration = json.loads((ROOT/'overlay/store-update-integration.json').read_text(encoding='utf-8'))
    install_store_menu_translations(source)
    for local, target in integration['copies'].items():
        destination = source/target
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT/local, destination)
    for item in integration['replacements']:
        replace_file(source/item['file'], item['old'], item['new'])


def install_product_information(source: Path) -> None:
    """기존 정보 화면에 제품 신원과 복사 가능한 연락처만 표시한다."""
    target = source/'apps/studio-host/src/ui/about-dialog.ts'
    original_sha = 'c5e116871de4ce7cd13bb94a1be757164468153e7bcab21bbca4134df0b044af'
    if hashlib.sha256(target.read_bytes()).hexdigest() != original_sha:
        raise ValueError('Upstream product information source changed')
    text = (ROOT/'overlay/about-dialog.ts').read_text(encoding='utf-8')
    match = re.search(r"^const HOP_BASE_VERSION = '([^']+)';$", text, re.MULTILINE)
    pinned = json.loads((ROOT/'config/upstream.lock.json').read_text(encoding='utf-8'))['hop']['version']
    if match is None or match[1] != pinned:
        raise ValueError('Reviewed HOP attribution version does not match the upstream lock')
    shutil.copy2(ROOT/'overlay/about-dialog.ts', target)
    shutil.copy2(ROOT/'overlay/about-dialog.test.ts', target.with_name('about-dialog.test.ts'))


def install_async_clipboard_guard(source: Path) -> dict:
    """고정 clipboard 경로의 대기 작업을 원래 문서·편집 문맥에만 적용한다."""
    engine = source/'third_party/rhwp/rhwp-studio/src/engine'
    expected = ASYNC_CLIPBOARD_SOURCE_SHA256
    original = {name: (engine/name).read_bytes() for name in expected}
    if any(hashlib.sha256(original[name]).hexdigest() != digest for name, digest in expected.items()):
        raise ValueError('Upstream async clipboard source changed')
    keyboard = original['input-handler-keyboard.ts'].decode('utf-8')
    helper = '''/** A pending clipboard conversion owns one document and editing context. */
function captureAsyncClipboardContext(self: any): { isCurrent(): boolean; dispose(): void } {
  const wasm = self.wasm;
  const cursor = self.cursor;
  const generation = wasm.documentGeneration;
  const document = wasm.borrowDocumentHandle?.();
  const readContext = () => JSON.stringify([
    cursor.getPosition(), cursor.getSelection?.(),
    cursor.getFootnoteSelection?.(), cursor.getHeaderFooterSelectionOrdered?.(),
    cursor.captureCellSelection?.(), cursor.blockSelectionPhase?.(),
    cursor.getSelectedPictureRefs?.(), cursor.getSelectedTableRef?.(),
    cursor.headerFooterMode, cursor.hfSectionIdx, cursor.hfApplyTo,
    cursor.hfParaIdx, cursor.hfCharOffset, cursor.hfPreviewPage,
    cursor.isInFootnote?.(), cursor.fnSectionIdx, cursor.fnParaIdx,
    cursor.fnControlIdx, cursor.fnInnerParaIdx, cursor.fnCharOffset,
    self.isFormMode?.(), self.isComposing === true,
  ], (key, value) => key === 'cursorRect' ? undefined : value);
  const context = readContext();
  let cancelled = false;
  const subscriptions: Array<() => void> = [];
  const dispose = () => { for (const off of subscriptions.splice(0)) off(); };
  const cancel = () => { cancelled = true; dispose(); };
  const isCurrent = () => !cancelled && self.active && self.wasm === wasm
    && self.cursor === cursor && wasm.documentGeneration === generation
    && wasm.borrowDocumentHandle?.() === document && readContext() === context;
  // InputHandler publishes selection refreshes on click, drag and navigation.
  // A changed selection stays cancelled even if the user moves back before decode.
  const checkContext = () => { if (!isCurrent()) cancel(); };
  for (const event of [
    'clipboard-context-changed', 'command-state-changed',
    'picture-object-selection-changed', 'table-object-selection-changed',
    'headerFooterModeChanged', 'footnoteModeChanged',
    'cursor-rect-updated', 'editing-page-changed',
  ]) subscriptions.push(self.eventBus.on(event, checkContext));
  // Resumable completion publishes old layout work, not a new content edit.
  subscriptions.push(self.eventBus.on('document-mutated', (reason: unknown) => {
    if (reason === 'input-handler-resumable-pagination') checkContext();
    else cancel();
  }));
  // Older property/format commands publish only document-changed.
  subscriptions.push(self.eventBus.on('document-changed', (reason: unknown) => {
    if (reason === 'deferred-pagination-complete'
      || (typeof reason === 'string' && reason.startsWith('deferred-pagination-flush:'))) checkContext();
    else cancel();
  }));
  subscriptions.push(self.eventBus.on('clipboard-context-invalidated', cancel));
  return { isCurrent, dispose };
}

'''
    keyboard = replace_once(keyboard, 'export function onPaste(this: any, e: ClipboardEvent): void {',
                            helper + 'export function onPaste(this: any, e: ClipboardEvent): void {')
    keyboard = replace_once(keyboard, '''      void (async () => {
        let merged = html;
        try {
          merged = await inlineOfficeClipboardImages(html, rtf);
        } catch (error) {
          console.warn('[paste] RTF 그림 삽입 실패 — 그림 없이 붙여넣기:', error);
        }
        pasteExternalHtml.call(this, merged, text, hasSelection);
      })();''', '''      const clipboardContext = captureAsyncClipboardContext(this);
      void (async () => {
        try {
          let merged = html;
          try {
            merged = await inlineOfficeClipboardImages(html, rtf);
          } catch (error) {
            console.warn('[paste] RTF 그림 삽입 실패 — 그림 없이 붙여넣기:', error);
          }
          if (!clipboardContext.isCurrent()) return;
          clipboardContext.dispose();
          pasteExternalHtml.call(this, merged, text, hasSelection);
        } finally {
          clipboardContext.dispose();
        }
      })();''')
    keyboard = replace_once(keyboard, '''async function pasteImageFile(this: any, file: File, hasSelection: boolean): Promise<void> {
  try {
    const data = new Uint8Array(await file.arrayBuffer());''', '''async function pasteImageFile(this: any, file: File, hasSelection: boolean): Promise<void> {
  const clipboardContext = captureAsyncClipboardContext(this);
  try {
    const data = new Uint8Array(await file.arrayBuffer());
    if (!clipboardContext.isCurrent()) return;''')
    keyboard = replace_once(keyboard, '''      URL.revokeObjectURL(url);
    }

    // px → HWPUNIT''', '''      URL.revokeObjectURL(url);
    }
    if (!clipboardContext.isCurrent()) return;
    clipboardContext.dispose();

    // px → HWPUNIT''')
    keyboard = replace_once(keyboard, '''      if (hasSelection) this.deleteSelection();
      const p = this.cursor.getPosition();
      // 표 셀 안 paste''', '''      if (hasSelection) this.deleteSelection({ deferRecord: true });
      const p = this.cursor.getPosition();
      // 표 셀 안 paste''')
    keyboard = replace_once(keyboard, '''    console.warn('[InputHandler] 클립보드 이미지 삽입 실패:', err);
  }
}''', '''    console.warn('[InputHandler] 클립보드 이미지 삽입 실패:', err);
  } finally {
    clipboardContext.dispose();
  }
}''')
    handler = original['input-handler.ts'].decode('utf-8')
    for anchor, event in [
        ('  private updateSelection(): void {', 'clipboard-context-changed'),
        ('  private updateCellSelection(): void {', 'clipboard-context-changed'),
        ('  deactivate(): void {', 'clipboard-context-invalidated'),
        ('  dispose(): void {', 'clipboard-context-invalidated'),
    ]:
        handler = replace_once(handler, anchor, anchor + f"\n    this.eventBus.emit('{event}');")
    prepared = {'input-handler-keyboard.ts': keyboard, 'input-handler.ts': handler}
    # All contracts and replacements pass before either product file is written.
    for name, text in prepared.items():
        (engine/name).write_text(text, encoding='utf-8', newline='\n')
    return {'beforeSha256': expected,
            'afterSha256': {name: hashlib.sha256(text.encode('utf-8')).hexdigest()
                            for name, text in prepared.items()}}


def install_image_insertion_guard(source: Path, clipboard_proof: dict) -> dict:
    """파일 선택부터 실제 배치까지 원래 문서와 IH 수명에 귀속한다."""
    root = source/'third_party/rhwp/rhwp-studio/src'
    original = {name: (root/name).read_bytes() for name in IMAGE_INSERTION_SOURCE_SHA256}
    expected = {**IMAGE_INSERTION_SOURCE_SHA256,
                'engine/input-handler.ts': IMAGE_INSERTION_CLIPBOARD_HANDLER_SHA256}
    if any(hashlib.sha256(original[name]).hexdigest() != digest for name, digest in expected.items()):
        raise ValueError('Upstream image insertion source changed')
    if (set(clipboard_proof) != {'beforeSha256', 'afterSha256'}
            or clipboard_proof['beforeSha256'] != ASYNC_CLIPBOARD_SOURCE_SHA256
            or set(clipboard_proof['afterSha256']) != set(ASYNC_CLIPBOARD_SOURCE_SHA256)
            or any(clipboard_proof['afterSha256'][name] != hashlib.sha256((root/'engine'/name).read_bytes()).hexdigest()
                   for name in ASYNC_CLIPBOARD_SOURCE_SHA256)):
        raise ValueError('Image insertion requires the current async clipboard proof')
    insert = original['command/commands/insert.ts'].decode('utf-8')
    insert = replace_once(insert, '''      const input = document.createElement('input');
      input.type = 'file';''', '''      const imageContext = ih.captureImageInsertionContext(() => services.getInputHandler() === ih);
      const input = document.createElement('input');
      input.type = 'file';''')
    insert = replace_once(insert, '''        if (!file) return;
        let objectUrl = '';''', '''        if (!file || !imageContext.isCurrent()) return;
        let objectUrl = '';''')
    insert = replace_once(insert, '''          const data = new Uint8Array(await file.arrayBuffer());
          const ext''', '''          const data = new Uint8Array(await file.arrayBuffer());
          if (!imageContext.isCurrent()) return;
          const ext''')
    insert = replace_once(insert, '''          ih.enterImagePlacementMode(data, ext, img.naturalWidth, img.naturalHeight, file.name);''', '''          if (!imageContext.isCurrent()) return;
          ih.enterImagePlacementMode(data, ext, img.naturalWidth, img.naturalHeight, file.name, imageContext);''')
    insert = replace_once(insert, '''        } catch (err) {
          const msg = err instanceof Error ? err.message : String(err);
          console.warn('[insert:image]''', '''        } catch (err) {
          if (!imageContext.isCurrent()) return;
          const msg = err instanceof Error ? err.message : String(err);
          console.warn('[insert:image]''')
    handler = original['engine/input-handler.ts'].decode('utf-8')
    handler = replace_once(handler, '''  private imagePlacementMode = false;''', '''  private imageInsertionLifecycle = 0;
  private imagePlacementContext: { isCurrent(): boolean } | null = null;
  private imagePlacementMode = false;''')
    handler = replace_once(handler, '''  /** 그림 배치 모드 진입: 파일 선택 후 호출. 마우스로 영역 지정 대기 */
  enterImagePlacementMode(data: Uint8Array, ext: string, naturalWidth: number, naturalHeight: number, fileName: string = ''): void {
    this.imagePlacementMode = true;''', '''  /** Own the document and IH lifetime; the follow-up hitTest chooses the position. */
  captureImageInsertionContext(isCurrentHandler: () => boolean = () => true): { isCurrent(): boolean } {
    const wasm = this.wasm;
    const generation = wasm.documentGeneration;
    const document = wasm.borrowDocumentHandle();
    const lifecycle = this.imageInsertionLifecycle;
    return { isCurrent: () => this.active && this.wasm === wasm
      && this.imageInsertionLifecycle === lifecycle
      && wasm.documentGeneration === generation
      && wasm.borrowDocumentHandle() === document && isCurrentHandler() };
  }

  /** 그림 배치 모드 진입: 파일 선택 후 호출. 마우스로 영역 지정 대기 */
  enterImagePlacementMode(data: Uint8Array, ext: string, naturalWidth: number, naturalHeight: number, fileName: string = '', context = this.captureImageInsertionContext()): void {
    if (!context.isCurrent()) return;
    this.cancelImagePlacement();
    this.imagePlacementContext = context;
    this.imagePlacementMode = true;''')
    handler = replace_once(handler, '''  private cancelImagePlacement(): void {
    _table.cancelImagePlacement.call(this);''', '''  private cancelImagePlacement(): void {
    if (this.imagePlacementDrag) document.removeEventListener('mouseup', this.onMouseUpBound);
    this.imagePlacementContext = null;
    _table.cancelImagePlacement.call(this);''')
    handler = replace_once(handler, '''  private finishImagePlacement(e: MouseEvent): void {
    _table.finishImagePlacement.call(this, e);
  }''', '''  private finishImagePlacement(e: MouseEvent): void {
    if (!this.imagePlacementContext?.isCurrent()) {
      this.cancelImagePlacement();
      return;
    }
    try { _table.finishImagePlacement.call(this, e); }
    finally { if (!this.imagePlacementMode) this.imagePlacementContext = null; }
  }''')
    for anchor in ('  deactivate(): void {', '  dispose(): void {'):
        handler = replace_once(handler, anchor, anchor + '''
    this.imageInsertionLifecycle++;
    if (this.imagePlacementMode || this.imagePlacementData || this.imagePlacementDrag || this.imagePlacementOverlay) {
      this.cancelImagePlacement();
    }''')
    prepared = {'command/commands/insert.ts': insert, 'engine/input-handler.ts': handler}
    # Verify every pinned byte and replacement before either source is written.
    for name, text in prepared.items():
        (root/name).write_text(text, encoding='utf-8', newline='\n')
    after = {name: hashlib.sha256((root/name).read_bytes()).hexdigest() for name in prepared}
    # Both ledgers own the final shared handler, including this second transform.
    clipboard_proof['afterSha256']['input-handler.ts'] = after['engine/input-handler.ts']
    return {'beforeSha256': IMAGE_INSERTION_SOURCE_SHA256, 'afterSha256': after}


def install_async_font_selection_guard(source: Path, clipboard_proof: dict, image_proof: dict) -> dict:
    """설치 글꼴의 await와 실제 main provider를 원래 편집 문맥에 연결한다."""
    originals = {name: (source/name).read_bytes() for name in ASYNC_FONT_INPUT_SHA256}
    test_name = 'apps/studio-host/src/ui/toolbar.test.ts'
    test_original = (source/test_name).read_bytes()
    if (any(hashlib.sha256(originals[name]).hexdigest() != digest for name, digest in ASYNC_FONT_INPUT_SHA256.items())
            or hashlib.sha256(test_original).hexdigest() != FONT_TOOLBAR_TEST_SHA256):
        raise ValueError('Upstream async font selection source changed')
    for proof, pins, prefix in (
            (clipboard_proof, ASYNC_CLIPBOARD_SOURCE_SHA256, 'third_party/rhwp/rhwp-studio/src/engine/'),
            (image_proof, IMAGE_INSERTION_SOURCE_SHA256, 'third_party/rhwp/rhwp-studio/src/')):
        if (set(proof) != {'beforeSha256', 'afterSha256'} or proof['beforeSha256'] != pins
                or set(proof['afterSha256']) != set(pins)
                or any(proof['afterSha256'][name] != hashlib.sha256((source/(prefix+name)).read_bytes()).hexdigest() for name in pins)):
            raise ValueError('Async font selection requires the current clipboard and image proofs')
    keyboard_name = 'third_party/rhwp/rhwp-studio/src/engine/input-handler-keyboard.ts'
    handler_name = 'third_party/rhwp/rhwp-studio/src/engine/input-handler.ts'
    toolbar_name = 'apps/studio-host/src/ui/toolbar.ts'
    prepared = {name: data.decode('utf-8') for name, data in originals.items()}
    prepared[keyboard_name] = replace_once(prepared[keyboard_name],
        'function captureAsyncClipboardContext(self: any):', 'export function captureAsyncClipboardContext(self: any):')
    prepared[handler_name] = replace_once(prepared[handler_name],
        '  captureImageInsertionContext(', '''  captureAsyncFormattingContext(isCurrentHandler: () => boolean = () => true): { isCurrent(): boolean; dispose(): void } {
    const context = _keyboard.captureAsyncClipboardContext(this);
    return { isCurrent: () => !this.isFormMode() && isCurrentHandler() && context.isCurrent(), dispose: context.dispose };
  }

  captureImageInsertionContext(''')
    prepared[FONT_MAIN] = replace_once(prepared[FONT_MAIN],
        "    toolbar = new Toolbar(document.getElementById('style-bar')!, wasm, eventBus, dispatcher);", '''    toolbar = new Toolbar(document.getElementById('style-bar')!, wasm, eventBus, dispatcher, () => {
      const handler = inputHandler;
      return handler?.captureAsyncFormattingContext(() => inputHandler === handler) ?? null;
    });''')
    toolbar = prepared[toolbar_name]
    toolbar = replace_once(toolbar, '  private fontApplyRequestId = 0;', '''  private fontApplyRequestId = 0;
  private fontApplyContext: { isCurrent(): boolean; dispose(): void } | null = null;''')
    toolbar = replace_once(toolbar, '    private dispatcher: CommandDispatcher,', '''    private dispatcher: CommandDispatcher,
    private captureFontApplyContext: () => { isCurrent(): boolean; dispose(): void } | null = () => null,''')
    toolbar = replace_once(toolbar, "    this.fontLang.addEventListener('change', () => {\n      this.updateFontNameByLang();", "    this.fontLang.addEventListener('change', () => {\n      this.beginFontApplyRequest();\n      this.updateFontNameByLang();")
    toolbar = replace_once(toolbar, '  private beginFontApplyRequest(): number {', '''  private beginFontApplyRequest(): number {
    this.fontApplyContext?.dispose();
    this.fontApplyContext = null;''')
    toolbar = replace_once(toolbar, '  /** 대표 글꼴 세트를 7개 언어에 일괄 적용 */\n  private async applyFontSelection', '''  /** Await installed fonts while retaining the initiating document and editing context. */
  private async applyFontsInContext(fonts: string[], apply: () => void): Promise<void> {
    const requestId = this.beginFontApplyRequest();
    const context = this.captureFontApplyContext();
    if (!context) return;
    this.fontApplyContext = context;
    try {
      if (!context.isCurrent()) return;
      await loadWebFonts(fonts).catch(() => undefined);
      if (!this.isLatestFontApplyRequest(requestId) || !context.isCurrent()) return;
      // Formatting publishes document mutation itself; stop observing before commit.
      context.dispose();
      apply();
    } finally {
      context.dispose();
      if (this.fontApplyContext === context) this.fontApplyContext = null;
    }
  }

  private async applyFontSelection''')
    toolbar = replace_once(toolbar, '''    const requestId = this.beginFontApplyRequest();
    const authoringName = sanitizeAuthoringFontFamily(name);
    await loadWebFonts([authoringName]).catch(() => undefined);
    if (!this.isLatestFontApplyRequest(requestId)) return;

    const langVal = this.fontLang.value;''', '''    const authoringName = sanitizeAuthoringFontFamily(name);
    const langVal = this.fontLang.value;
    const families = this.lastFontFamilies?.slice();
    await this.applyFontsInContext([authoringName], () => {''')
    toolbar = replace_once(toolbar, '    if (fontId >= 0 && this.lastFontFamilies) {', '    if (fontId >= 0 && families) {')
    toolbar = replace_once(toolbar, '          const existingName = this.lastFontFamilies[i] || this.lastFontFamilies[0];', '          const existingName = families[i] || families[0];')
    toolbar = replace_once(toolbar, '''    }
  }

  private async applyFontSet(fs: FontSet): Promise<void> {
    const requestId = this.beginFontApplyRequest();''', '''    }
    });
  }

  private async applyFontSet(fs: FontSet): Promise<void> {''')
    toolbar = replace_once(toolbar, '''    await loadWebFonts(authoringFonts).catch(() => undefined);
    if (!this.isLatestFontApplyRequest(requestId)) return;
    const ids: number[] = [];''', '''    await this.applyFontsInContext(authoringFonts, () => {
    const ids: number[] = [];''')
    toolbar = replace_once(toolbar, "    this.eventBus.emit('format-char', { fontIds: ids } as CharProperties);\n  }\n}", "    this.eventBus.emit('format-char', { fontIds: ids } as CharProperties);\n    });\n  }\n}")
    toolbar, indented = re.subn(r'(    await this\.applyFontsInContext\([^\n]*, \(\) => \{\n)(.*?)(    \}\);)',
        lambda match: match[1] + ''.join('  '+line if line.strip() else line for line in match[2].splitlines(keepends=True)) + match[3],
        toolbar, flags=re.DOTALL)
    if indented != 2:
        raise ValueError('Unexpected async font callback boundaries')
    prepared[toolbar_name] = toolbar
    host_test = replace_once(test_original.decode('utf-8'), '    fontApplyRequestId: 0,', '''    fontApplyRequestId: 0,
    captureFontApplyContext: () => ({ isCurrent: () => true, dispose: vi.fn() }),
    applyFontsInContext: (Toolbar.prototype as unknown as Record<string, (fonts: string[], apply: () => void) => Promise<void>>).applyFontsInContext,''')
    host_test += '''

describe('Toolbar initiating font context', () => {
  const apply = (Toolbar.prototype as unknown as Record<string, (this: object, name: string) => Promise<void>>).applyFontSelection;
  it('checks context before creating font IDs and disposes after cancellation', async () => {
    const wait = createDeferred();
    loadWebFontsMock.mockReturnValueOnce(wait.promise);
    const { toolbar, emit, wasm } = createToolbarHarness();
    let current = true;
    const dispose = vi.fn();
    toolbar.captureFontApplyContext = () => ({ isCurrent: () => current, dispose });
    const work = apply.call(toolbar, 'Older');
    current = false;
    wait.resolve();
    await work;
    expect(wasm.findOrCreateFontId).not.toHaveBeenCalled();
    expect(emit).not.toHaveBeenCalled();
    expect(dispose).toHaveBeenCalled();
  });
  it('disposes a successful context and still applies one format event', async () => {
    loadWebFontsMock.mockResolvedValueOnce(undefined);
    const { toolbar, emit, wasm } = createToolbarHarness();
    const dispose = vi.fn();
    toolbar.captureFontApplyContext = () => ({ isCurrent: () => true, dispose });
    await apply.call(toolbar, 'Newest');
    expect(wasm.findOrCreateFontId).toHaveBeenCalledOnce();
    expect(emit).toHaveBeenCalledOnce();
    expect(dispose).toHaveBeenCalled();
  });
  it('real language change listener cancels even after language returns', async () => {
    const wait = createDeferred();
    loadWebFontsMock.mockReturnValueOnce(wait.promise);
    const { toolbar, emit, wasm } = createToolbarHarness();
    const listeners = new Map<string, () => void>();
    const control = { value: 'all', addEventListener: (name: string, listener: () => void) => listeners.set(name, listener) };
    const controls = Object.assign(toolbar, {
      fontLang: control, fontName: { addEventListener: vi.fn() }, fontSize: { addEventListener: vi.fn() },
      btnSizeUp: { addEventListener: vi.fn() }, btnSizeDown: { addEventListener: vi.fn() },
      populateFontSetOptions: vi.fn(), populateLocalFontOptions: vi.fn(), updateFontNameByLang: vi.fn(),
    });
    (Toolbar.prototype as unknown as Record<string, (this: object) => void>).setupFontControls.call(controls);
    const dispose = vi.fn();
    toolbar.captureFontApplyContext = () => ({ isCurrent: () => true, dispose });
    const work = apply.call(toolbar, 'Older');
    control.value = '1'; listeners.get('change')!();
    control.value = 'all'; listeners.get('change')!();
    expect(dispose).toHaveBeenCalled();
    wait.resolve(); await work;
    expect(wasm.findOrCreateFontId).not.toHaveBeenCalled();
    expect(emit).not.toHaveBeenCalled();
  });
});
'''
    prepared[test_name] = host_test
    # Pin and replace every source before any write, including the original host tests.
    for name, text in prepared.items():
        (source/name).write_text(text, encoding='utf-8', newline='\n')
    after = {name: hashlib.sha256((source/name).read_bytes()).hexdigest() for name in ASYNC_FONT_SOURCE_SHA256}
    for name in ASYNC_CLIPBOARD_SOURCE_SHA256:
        clipboard_proof['afterSha256'][name] = after['third_party/rhwp/rhwp-studio/src/engine/'+name]
    image_proof['afterSha256']['engine/input-handler.ts'] = after[handler_name]
    return {'beforeSha256': dict(ASYNC_FONT_SOURCE_SHA256), 'afterSha256': after}


def validate_async_font_selection_proof(source: Path, proof: dict) -> None:
    if (not isinstance(proof, dict) or set(proof) != {'beforeSha256', 'afterSha256'}
            or proof['beforeSha256'] != ASYNC_FONT_SOURCE_SHA256
            or not isinstance(proof['afterSha256'], dict) or set(proof['afterSha256']) != set(ASYNC_FONT_SOURCE_SHA256)
            or any(proof['afterSha256'][name] != hashlib.sha256((source/name).read_bytes()).hexdigest() for name in ASYNC_FONT_SOURCE_SHA256)):
        raise ValueError('Async font selection prepared source hash mismatch')


NATIVE_WEB_LINKS_SOURCE_SHA256 = 'ae5370eeaae6bafda077cad6fbde3213a04af63a4fe1e77725e913285adf71b5'
NATIVE_WEB_LINKS_OUTPUT_SHA256 = 'b56b407e316a0c87f10d62b356ffda274a735b4e1305865b79621fc32e31c97f'


def install_native_web_links(source: Path) -> None:
    path = source/'apps/desktop/src-tauri/src/web_links.rs'
    if path.is_symlink() or not path.is_file():
        raise ValueError('Pinned native web links source required')
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != NATIVE_WEB_LINKS_SOURCE_SHA256:
        raise ValueError('Pinned native web links source changed')
    before = '    open::that_detached(url.as_str())\n        .map_err(|_| crate::ui_text::text("link.openFailed").to_string())'
    after = '''    // The Windows shim completes only OS activation acceptance, never the
    // external application's lifetime. Preserve the existing error result.
    #[cfg(windows)]
    let result = open::that(url.as_str());
    #[cfg(not(windows))]
    let result = open::that_detached(url.as_str());
    result.map_err(|_| crate::ui_text::text("link.openFailed").to_string())'''
    value = replace_once(raw.decode('utf-8'), before, after).encode('utf-8')
    if hashlib.sha256(value).hexdigest() != NATIVE_WEB_LINKS_OUTPUT_SHA256:
        raise ValueError('Pinned native web links output changed')
    path.write_bytes(value)


NATIVE_PDF_POLICY_SOURCE_SHA256 = 'cc76381700b24dd58fe194bb97c03605ce01a283d8210e819d4469f49c93ee72'
NATIVE_PDF_POLICY_OUTPUT_SHA256 = 'bc8e266c69c775b6031d2a3db17cfe19fee6c4b9ca449418b38b801d094fd25b'


def install_pdf_policy(source: Path) -> None:
    pdf=source/'third_party/rhwp/src/renderer/pdf.rs'
    if pdf.is_symlink() or not pdf.is_file():
        raise ValueError('Pinned native PDF source required')
    if hashlib.sha256(pdf.read_bytes()).hexdigest() != NATIVE_PDF_POLICY_SOURCE_SHA256:
        raise ValueError('Pinned native PDF source changed')
    value=pdf.read_text(encoding='utf-8')
    anchor='/// Native PDF implementation selected by callers such as `export-pdf`.'
    value=replace_once(value,anchor,'#[cfg(not(target_arch = "wasm32"))]\nmod opengeul_pdf_guard;\n\n'+anchor)
    value=replace_once(value,'    let fontdb = create_fontdb(export_options);','    let mut fontdb = create_fontdb(export_options);\n    opengeul_pdf_guard::enforce(&mut fontdb, svg_pages)?;')
    incomplete='''        let Some(ConvertedSvgPage {
            chunk,
            svg_ref,
            status,
        }) = convert_page_chunk(&tree, export_options.embed_text, page_index, &mut to_chunk)?
        else {
            page_reports.push(SvgPdfPageReport {
                request_index: page_index,
                output_index: None,
                status: SvgPdfPageStatus::SkippedSubsetError,
            });
            continue;
        };'''
    value=replace_once(value,incomplete,incomplete.replace('            continue;',
        '            return Err(opengeul_pdf_guard::incomplete_page_error(page_index));'))
    value=replace_once(value,' — 이 페이지만 건너뛰고 PDF 를 계속합니다.',
        ' — PDF 내보내기를 중단합니다.',expected=2)
    value=replace_once(value,'    crate::renderer::font_paths::load_into_fontdb(&mut fontdb, &options.font_paths);','    for dir in &options.font_paths { fontdb.load_fonts_dir(dir); }')
    direct='''pub fn layer_trees_to_pdf_with_annotations(
    layer_trees: &[crate::paint::PageLayerTree],
    links: &[Vec<super::hyperlinks::PdfLink>],
    destinations: &[Vec<super::hyperlinks::PdfNamedDestination>],
    options: &DirectPdfExportOptions,
) -> Result<Vec<u8>, String> {'''
    value=replace_once(value,direct,direct+'\n    opengeul_pdf_guard::reject_direct_export()?;')
    sink='''pub(crate) fn write_layer_trees_pdf_with_annotations(
    layer_trees: &[impl std::borrow::Borrow<crate::paint::PageLayerTree>],
    links: &[Vec<super::hyperlinks::PdfLink>],
    navigation: DirectPdfNavigation<'_>,
    options: &DirectPdfExportOptions,
    output: &mut impl std::io::Write,
    create_renderer: impl FnOnce() -> crate::renderer::skia::SkiaLayerRenderer,
) -> Result<(), DirectPdfFailure> {'''
    value=replace_once(value,sink,sink+'''
    opengeul_pdf_guard::reject_direct_export()
        .map_err(|error| DirectPdfFailure::new(DirectPdfFailureStage::Preflight, error))?;''')
    # The subsequent byte-pinned root geometry patch consumes identical input on Windows.
    if hashlib.sha256(value.encode('utf-8')).hexdigest() != NATIVE_PDF_POLICY_OUTPUT_SHA256:
        raise ValueError('Pinned native PDF policy output changed')
    pdf.write_text(value,encoding='utf-8',newline='\n')


def patch(source: Path, version: str) -> None:
    package_version(version)
    protected = ['apps/desktop/src-tauri/src/' + x for x in ('commands.rs','state.rs','pdf_export.rs','pending_open.rs','app_quit.rs','recent_documents.rs')]
    protected += ['apps/studio-host/hop-overrides.ts']
    original = {name: hashlib.sha256((source/name).read_bytes()).hexdigest() for name in protected}
    native=source/'apps/desktop/src-tauri'
    host=source/'apps/studio-host'
    upstream=source/'third_party/rhwp'
    build=native/'build.rs'
    if build.read_text(encoding='utf-8') != 'fn main() {\n    tauri_build::build();\n}\n':
        raise ValueError('Upstream native build script changed')
    build.write_text('''fn main() {
    let windows = tauri_build::WindowsAttributes::new()
        .app_manifest(include_str!("windows-app-manifest.xml"));
    let attrs = tauri_build::Attributes::new().windows_attributes(windows);
    tauri_build::try_build(attrs).expect("failed to run Tauri build");
}
''',encoding='utf-8')
    shutil.copy2(ROOT/'overlay/windows-app-manifest.xml',native/'windows-app-manifest.xml')
    replace_file(native/'windows-app-manifest.xml', '@VERSION@', package_version(version))
    cfg=native/'tauri.conf.json'
    cfg.write_text(json.dumps(tauri_config(json.loads(cfg.read_text(encoding='utf-8')),version),ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    win=native/'tauri.windows.conf.json'
    w=json.loads(win.read_text(encoding='utf-8'))
    for window in w.get('app',{}).get('windows',[]): window['title']='OpenGeul'
    win.write_text(json.dumps(w,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    for rel in ('package.json','apps/desktop/package.json'):
        path=source/rel; value=json.loads(path.read_text(encoding='utf-8')); value['version']=version
        if rel == 'package.json':
            value['packageManager'] = 'pnpm@' + json.loads((ROOT/'config/upstream.lock.json').read_text(encoding='utf-8'))['pnpm']
        path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    hop_version=json.loads((ROOT/'config/upstream.lock.json').read_text(encoding='utf-8'))['hop']['version']
    # Tauri rewrites this manifest with LF in the editor build. Prepare identical
    # bytes for the CLI producer so the strict source contract survives that rewrite.
    replace_file(native/'Cargo.toml',f'version = "{hop_version}"',f'version = "{version}"',newline='\n')
    # GHSA-7gmj-67g7-phm9: 로컬 IPC 출처 판별 수정이 포함된 버전을 정확히 고정한다.
    # .toml 확장자로 보안 잠금 입력도 기존 구성 요소 증명의 helper 해시에 포함한다.
    replace_file(native/'Cargo.toml', 'tauri = { version = "2", features = [] }',
                 f'tauri = {{ version = "={TAURI_VERSION}", features = [] }}\n'+UPDATE_DEPENDENCIES.rstrip(), newline='\n')
    lock = DESKTOP_LOCK.read_text(encoding='utf-8')
    selected = [p['version'] for p in tomllib.loads(lock)['package'] if p['name'] == 'tauri']
    if selected != [TAURI_VERSION]:
        raise ValueError('검토한 Tauri 보안 수정 버전과 데스크톱 잠금 파일이 다릅니다')
    lock = replace_once(lock, f'name = "hop-desktop"\nversion = "{hop_version}"',
                        f'name = "hop-desktop"\nversion = "{version}"')
    (native/'Cargo.lock').write_text(lock, encoding='utf-8', newline='\n')
    com_proof = apply_com_worker(source)
    shutil.copy2(ROOT/'overlay/cli-cargo.lock.toml', upstream/'Cargo.lock')
    activation_proof = apply_native_activation(source)
    install_native_web_links(source)
    for component in ('Preview','Thumbnail'):
        path=source/f'apps/desktop/quicklook/Resources/{component}/Info.plist'
        if path.is_file():
            value=path.read_text(encoding='utf-8'); value,n=re.subn(r'(<key>CFBundleShortVersionString</key>\s*<string>)[^<]+',lambda m:m[1]+version,value)
            if n!=1: raise ValueError('Unexpected Quick Look version metadata')
            path.write_text(value,encoding='utf-8')
    replace_file(native/'src/lib.rs','        .plugin(tauri_plugin_updater::Builder::new().build())\n','')
    replace_file(native/'src/lib.rs','mod app_quit;','mod app_quit;\nmod opengeul_font_resources;\n#[cfg(windows)]\nmod opengeul_runtime;')
    replace_file(native/'src/lib.rs','pub fn run() {','pub fn run() {\n    #[cfg(windows)]\n    if !opengeul_runtime::ready() { return; }')
    shutil.copy2(ROOT/'overlay/opengeul_runtime.rs',native/'src/opengeul_runtime.rs')
    replace_file(native/'src/lib.rs','tauri::generate_handler![','tauri::generate_handler![\n            opengeul_font_resources::open_font_resource,')
    shutil.copy2(ROOT/'overlay/updates.rs',native/'src/updates.rs')
    # Native font scanning remains restricted to installed system/per-user font directories.
    font=native/'src/font_catalog.rs'
    replace_file(font,'use tauri::{AppHandle, Manager};','use tauri::AppHandle;')
    replace_file(font,'''pub fn pdf_font_dirs(app: &AppHandle) -> Vec<PathBuf> {
    let mut dirs = Vec::new();
    if let Ok(resource_dir) = app.path().resource_dir() {
        dirs.push(resource_dir.join("fonts/pdf"));
    }
    dirs.extend(desktop_extra_font_dirs());
    dedupe_existing_dirs(dirs)
}''','''pub fn pdf_font_dirs(_app: &AppHandle) -> Vec<PathBuf> {
    desktop_extra_font_dirs()
}''')
    replace_file(font, '    let allowed_roots = desktop_extra_font_dirs();', '''    let mut allowed_roots = desktop_extra_font_dirs();
    #[cfg(windows)]
    if let Some(windir) = env_path("WINDIR") {
        allowed_roots.extend(dedupe_existing_dirs(vec![windir.join("Fonts")]));
    }''')
    shutil.copy2(ROOT/'overlay/font-catalog.ts',host/'src/core/font-catalog.ts')
    renderer_font_candidates_proof = apply_renderer_font_candidates(source)
    # Keep proper names while making user-facing version and comparison labels Korean-first.
    ui=upstream/'rhwp-studio/src/ui'
    replace_file(ui/'about-dialog.ts', "titleEn.textContent = 'HWP/HWPX Compatible Module for Rust';",
        "titleEn.textContent = 'Rust용 HWP/HWPX 호환 모듈';")
    replace_file(ui/'about-dialog.ts', 'version.textContent = `Version ${__APP_VERSION__}`;',
        'version.textContent = `버전 ${__APP_VERSION__}`;')
    install_product_information(source)
    # HOP 0.5.6 mirrors document.title into the actual native window title.
    # Preserve dirty/document state while presenting the distribution identity.
    replace_file(host/'src/core/tauri-bridge.ts',
                 "`${this.dirty ? '• ' : ''}${this.fileName || t('hop.window.untitled')} - HOP`",
                 "`${this.dirty ? '• ' : ''}${this.fileName || t('hop.window.untitled')} - OpenGeul`")
    replace_file(host/'src/core/tauri-bridge.ts', ": 'HOP';", ": 'OpenGeul';")
    replace_file(host/'src/core/tauri-bridge.test.ts', " - HOP'", " - OpenGeul'", expected=5)
    async_clipboard_proof = install_async_clipboard_guard(source)
    image_insertion_proof = install_image_insertion_guard(source, async_clipboard_proof)
    async_font_proof = install_async_font_selection_guard(source, async_clipboard_proof, image_insertion_proof)
    validate_async_font_selection_proof(source, async_font_proof)
    install_store_updates(source)
    # Store integration is the only later upstream preparation transform of main.
    async_font_proof['afterSha256'][FONT_MAIN] = hashlib.sha256((source/FONT_MAIN).read_bytes()).hexdigest()
    replace_file(ui/'compare-dialog.ts', 'L: ${this.escape(leftPreview)} / R: ${this.escape(rightPreview)}',
        '왼쪽: ${this.escape(leftPreview)} / 오른쪽: ${this.escape(rightPreview)}')
    replace_file(ui/'history-dialog.ts', 'L: ${this.escape(leftText)} / R: ${this.escape(rightText)}',
        '이력: ${this.escape(leftText)} / 현재: ${this.escape(rightText)}')
    # Migrate the earlier OpenGeul visibility choice into HOP's native preference.
    # A newer explicit HOP choice wins, and storage denial must not break the UI.
    replace_file(host/'src/host/toolbar-labels.ts',
        "  try { return localStorage.getItem(STORAGE_KEY) !== 'hidden'; }", """  try {
    const current = localStorage.getItem(STORAGE_KEY);
    if (current !== null) return current !== 'hidden';
    if (localStorage.getItem('opengeul.toolbar.labels.visible') === 'false') {
      try { localStorage.setItem(STORAGE_KEY, 'hidden'); } catch { /* Current view remains usable. */ }
      return false;
    }
    return true;
  }""")
    # Keep the Vite asset directory, but remove font programs before frontend build.
    for path in (source/'assets/fonts').rglob('*'):
        if path.is_file() and path.suffix.lower() in FONT_EXTENSIONS: path.unlink()
    make_assets(source/'assets/opengeul')
    index=host/'index.html'
    replace_file(index,'<title>HOP</title>','<title>OpenGeul</title>')
    replace_file(index,'href="/favicon.ico"','href="/opengeul.ico"')
    (host/'public').mkdir(exist_ok=True)
    shutil.copy2(source/'assets/opengeul/app.ico',host/'public/opengeul.ico')
    replace_file(index,'</body>','<script type="module" src="/src/opengeul-font-help.ts"></script>\n</body>')
    # Do not rename upstream technical identifiers or credits indiscriminately.
    windows=native/'src/windows.rs'
    content=windows.read_text(encoding='utf-8').replace('"HOP"','"OpenGeul"').replace(' — HOP',' — OpenGeul').replace(' - HOP',' - OpenGeul')
    windows.write_text(content,encoding='utf-8')
    resources=json.loads((ROOT/'config/font-resources.json').read_text(encoding='utf-8'))
    native_lines=['#[tauri::command]','pub fn open_font_resource(resource: String) -> Result<(), String> {','    let target = match resource.as_str() {']
    for item in resources: native_lines.append(f'        {json.dumps(item["id"])} => {json.dumps(item["url"])},')
    native_lines += ['        _ => return Err("허용되지 않은 글꼴 리소스입니다.".into()),','    };','    open::that(target).map_err(|error| error.to_string())','}']
    (native/'src/opengeul_font_resources.rs').write_text('\n'.join(native_lines)+'\n',encoding='utf-8')
    shutil.copy2(ROOT/'overlay/opengeul-font-help.ts',host/'src/opengeul-font-help.ts')
    (host/'src/opengeul-font-resources.ts').write_text('export default '+json.dumps(resources,ensure_ascii=False)+' as const;\n',encoding='utf-8')
    # Do not silently allow the upstream PDF backend to embed every installed font.
    pdf=upstream/'src/renderer/pdf.rs'
    install_pdf_policy(source)
    module_dir=upstream/'src/renderer/pdf'; module_dir.mkdir(exist_ok=True)
    shutil.copy2(ROOT/'overlay/opengeul_pdf_guard.rs',module_dir/'opengeul_pdf_guard.rs')
    shutil.copy2(ROOT/'overlay/font_policy.rs',module_dir/'opengeul_font_policy.rs')
    pdf_search_text_proof = apply_pdf_search_text(source)
    pdf_font_resolution_proof = apply_pdf_font_resolution(source)
    adapter=source/'apps/desktop/rhwp-adapter/src/lib.rs'
    text=adapter.read_text(encoding='utf-8')
    text=replace_once(text,'"Noto Sans KR".to_string()','"Malgun Gothic".to_string()',expected=3)
    adapter.write_text(text,encoding='utf-8')
    menu_clipboard_proof = apply_menu_clipboard(source, async_clipboard_proof,
                                              image_insertion_proof, async_font_proof)
    shape_creation_history_proof = apply_shape_creation_history(source, async_clipboard_proof,
        image_insertion_proof, async_font_proof, menu_clipboard_proof)
    nested_line_navigation_proof = apply_nested_line_navigation(source)
    equation_dialog_focus_proof = apply_equation_dialog_focus(source)
    desktop_print_profile_proof = apply_desktop_print_profile(source)
    for name, digest in original.items():
        if hashlib.sha256((source/name).read_bytes()).hexdigest() != digest:
            raise ValueError('A protected upstream Windows capability was changed: '+name)
    (source/'.opengeul-overlay.json').write_text(json.dumps({'version':version,'source':'OpenGeul distribution overlays','preservedFiles':original,'nativeActivation':activation_proof,'comWorker':com_proof,'asyncClipboardGuard':async_clipboard_proof,'imageInsertionGuard':image_insertion_proof,'asyncFontSelectionGuard':async_font_proof,'pdfSearchText':pdf_search_text_proof,'pdfFontResolution':pdf_font_resolution_proof,'rendererFontCandidates':renderer_font_candidates_proof,'equationDialogFocus':equation_dialog_focus_proof,'menuClipboardPaste':menu_clipboard_proof,'shapeCreationHistory':shape_creation_history_proof,'nestedLineNavigation':nested_line_navigation_proof,'desktopPrintProfile':desktop_print_profile_proof,'changes':['branding','installed-only fonts','font help','Windows system-font read allowlist','PDF metadata guard','unreviewed direct Skia PDF embedding denied','legacy toolbar preference migration','disabled upstream updater','Korean-first version and comparison labels','pinned Tauri origin-confusion fix','Windows 기본 앱의 네이티브 활성화와 검증한 Tauri 소스 패치','MCP의 별도 COM 작업자와 원본 표준입출력·실패 격리 유지','asynchronous clipboard document and editing context guard','image file insertion document and lifecycle guard','installed font selection document and editing context guard','GUI PDF searchable text root coordinates','native menu clipboard fallback and atomic plain-text paste','public shape creation history and document lifecycle guard','full-path nested cell visual-line Home and End navigation','desktop print uses explicit portable Print render profile']},indent=2),encoding='utf-8')


def port_windows_contract_test(dest: Path) -> None:
    # Windows baseline run 37290548163 reproduced this separator-only false positive.
    replace_file(dest/'tests/rhwp-boundary.test.mjs',
                 'const relativePath = relative(studioRoot, file);',
                 "const relativePath = relative(studioRoot, file).replaceAll('\\\\', '/');")


BASELINE_HOP_COMMIT='c298160120c9ffbfca7e72f13dc2e7060ddff7fe'


def original_baseline_lock(current: dict) -> dict:
    """Keep the historical HOP oracle independent of the current release input."""
    if (current['hop']['repository'] != 'https://github.com/golbin/hop.git'
            or current['rhwp']['repository'] != 'https://github.com/edwardkim/rhwp.git'
            or (current['hop']['version'], current['hop']['commit']) not in (
                ('0.5.3', BASELINE_HOP_COMMIT),
                ('0.5.6', '17dcacfae0a01e5b8ce16b035c2fa9cbc4971d89'))):
        raise ValueError('Unreviewed current input for the historical HOP baseline')
    selected = dict(current)
    selected['hop'] = dict(current['hop'], version='0.5.3', commit=BASELINE_HOP_COMMIT)
    return selected


BASELINE_SOURCE_SHA256={
    'config/rhwp-upstream.json':'e749f290a9cea63182ddcc0bee9731039a2cdd9a75ed9010103c30eafccf78a8',
    'tests/rhwp-baseline.test.mjs':'d55c4ddc456f87748ccf20f0dd646c57d4b921f4d1f76c74d960cd98148aae79',
    'tests/rhwp-boundary.test.mjs':'23203f09dd48bec95b5ec8994be7a2afc6c5f56a14ea37734a464d03d461ad1c',
}


# c909 enclosed-pua.ts imports this tracked JSON outside the selected Node trees.
# Restore its exact Git blob, never the surrounding font directory or a current
# overlay. No generator/install script produces this original baseline input.
BASELINE_NODE_INPUTS={
    'assets/fonts/enclosed-pua-metrics.json':(
        2412,'c2b3049172cf20f9065506b51804b0e12f08af98ab5c364a050c2f0e2f4902a1',
        '1902fb1401222137a2e0f639ca3d7adacd96e188'),
}


def restore_original_baseline_node_inputs(destination: Path) -> None:
    destination=Path(destination)
    if not destination.is_absolute() or '..' in destination.parts:
        raise ValueError('Original Node input requires its absolute checkout')

    def directory_identity(path):
        info=path.lstat()
        if (not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode)
                or getattr(info,'st_file_attributes',0)&0x400):
            raise ValueError('Original Node input parent has a path alias')
        return info.st_dev,info.st_ino

    parents={path:directory_identity(path) for path in (destination,*destination.parents)}
    def recheck_parents():
        if any(directory_identity(path)!=identity for path,identity in parents.items()):
            raise ValueError('Original Node input parent changed')

    for name,(size,digest,blob) in BASELINE_NODE_INPUTS.items():
        if (type(name)is not str or not name or '\\' in name or ':' in name or '\0' in name
                or posixpath.isabs(name) or posixpath.normpath(name)!=name
                or any(part in ('','.','..') for part in name.split('/'))):
            raise ValueError('Original Node literal input path differs')
        target=destination/name
        parent=destination
        for part in name.split('/')[:-1]:
            recheck_parents()
            parent=parent/part
            try:parent.lstat()
            except FileNotFoundError:parent.mkdir()
            parents[parent]=directory_identity(parent)
        try:target.lstat()
        except FileNotFoundError:pass
        else:raise ValueError('Refusing to replace an existing original Node input')
        if (run('git','rev-parse','HEAD:'+name,cwd=destination)!=blob
                or run('git','cat-file','-t',blob,cwd=destination)!='blob'
                or run('git','cat-file','-s',blob,cwd=destination)!=str(size)):
            raise ValueError('Original Node literal input object differs')
        data=subprocess.check_output(['git','cat-file','blob',blob],cwd=destination)
        if len(data)!=size or hashlib.sha256(data).hexdigest()!=digest:
            raise ValueError('Original Node literal input bytes differ')
        recheck_parents()
        # Exclusive creation also rejects a leaf introduced after lstat. Never
        # truncate, follow a leaf alias, or delete a pre-existing target on error.
        with target.open('xb') as stream:
            opened=os.fstat(stream.fileno())
            stream.write(data)
        recheck_parents()
        final=target.lstat()
        if (not stat.S_ISREG(final.st_mode) or stat.S_ISLNK(final.st_mode)
                or getattr(final,'st_file_attributes',0)&0x400 or final.st_nlink!=1
                or (final.st_dev,final.st_ino)!=(opened.st_dev,opened.st_ino)
                or final.st_size!=size):
            raise ValueError('Original Node literal output identity differs')


def checkout_original_baseline(destination: Path, repository: str, commit: str) -> None:
    """Keep original Node/studio inputs; Rust is built only from the current tree."""
    if (repository!='https://github.com/edwardkim/rhwp.git'
            or commit!='c9095c5f67632e6721e800ccc7fb43ea49d26682'):
        raise ValueError('Unreviewed original baseline checkout')
    if destination.is_symlink() or (destination.exists() and any(destination.iterdir())):
        raise ValueError('Refusing to replace an original baseline checkout')
    destination.mkdir(parents=True,exist_ok=True)
    run('git','init','--quiet',str(destination),cwd=ROOT)
    run('git','config','core.autocrlf','false',cwd=destination)
    run('git','config','core.longpaths','true',cwd=destination)
    run('git','remote','add','origin',repository,cwd=destination)
    run('git','fetch','--filter=blob:none','--depth=1','origin',commit,cwd=destination)
    if run('git','rev-parse','FETCH_HEAD',cwd=destination)!=commit:
        raise ValueError('Original baseline fetch differs')
    roots=('rhwp-studio','rhwp-shared','ttfs')
    for name in roots:
        if run('git','cat-file','-t','FETCH_HEAD:'+name,cwd=destination)!='tree':
            raise ValueError('Original Node/studio input tree differs')
    run('git','sparse-checkout','init','--cone',cwd=destination)
    run('git','sparse-checkout','set',*roots,cwd=destination)
    run('git','checkout','--detach','FETCH_HEAD',cwd=destination)
    restore_original_baseline_node_inputs(destination)


def original_baseline_rhwp(source: Path, lock: dict) -> dict:
    """Authenticate HOP's own baseline without claiming it qualifies the upgrade."""
    from frontend_dependencies import _read
    if lock['hop']['commit']!=BASELINE_HOP_COMMIT:
        raise ValueError('Unreviewed HOP baseline source')
    original={name:_read(source/name) for name in BASELINE_SOURCE_SHA256}
    if any(hashlib.sha256(raw).hexdigest()!=BASELINE_SOURCE_SHA256[name]
           for name,raw in original.items()):
        raise ValueError('Original HOP baseline source changed')
    baseline=json.loads(original['config/rhwp-upstream.json'])
    if (baseline['source']!='https://github.com/edwardkim/rhwp'
            or lock['rhwp']['repository']!='https://github.com/edwardkim/rhwp.git' or baseline['version']!='0.9.0'
            or baseline['tag']!='v0.9.0'
            or baseline['commit']!='c9095c5f67632e6721e800ccc7fb43ea49d26682'):
        raise ValueError('Original HOP baseline metadata differs')
    return {'repository':lock['rhwp']['repository'],'version':baseline['version'],'commit':baseline['commit']}


def main() -> None:
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',type=Path,default=ROOT/'.work/hop')
    parser.add_argument('--fetch-only',action='store_true')
    parser.add_argument('--patch-only',action='store_true')
    parser.add_argument('--baseline-only',action='store_true')
    args=parser.parse_args();dest=args.directory.resolve()
    if sum((args.fetch_only,args.patch_only,args.baseline_only))>1:raise ValueError('Select one preparation mode')
    if args.baseline_only and dest==(ROOT/'.work/hop').resolve():
        raise ValueError('Original baseline requires a separate source directory')
    lock=json.loads((ROOT/'config/upstream.lock.json').read_text(encoding='utf-8'))
    if args.baseline_only:lock=original_baseline_lock(lock)
    version=json.loads((ROOT/'config/product.json').read_text(encoding='utf-8'))['version']
    if not args.patch_only:
        if dest.exists() and any(dest.iterdir()):raise ValueError(f'Refusing to reset nonempty work directory: {dest}')
        dest.mkdir(parents=True,exist_ok=True)
        os.environ['GIT_LFS_SKIP_SMUDGE']='1'
        run('git','init',str(dest),cwd=ROOT)
        run('git','config','core.autocrlf','false',cwd=dest)
        run('git','config','core.longpaths','true',cwd=dest)
        run('git','remote','add','origin',lock['hop']['repository'],cwd=dest)
        run('git','-c','core.autocrlf=false','fetch','--depth=1','origin',lock['hop']['commit'],cwd=dest)
        run('git','-c','core.autocrlf=false','checkout','--detach','FETCH_HEAD',cwd=dest)
    if run('git','rev-parse','HEAD',cwd=dest)!=lock['hop']['commit']:raise ValueError('HOP commit mismatch')
    selected=original_baseline_rhwp(dest,lock) if args.baseline_only else lock['rhwp']
    if not args.patch_only:
        # The locked rhwp tree contains gigabytes of development screenshots and
        # reference PDFs. Native ARM runners have 14 GiB; retain all source,
        # samples, tests and literal compile inputs without fetching those blobs.
        run('git', 'submodule', 'init', 'third_party/rhwp', cwd=dest)
        checkout=checkout_original_baseline if args.baseline_only else checkout_rhwp
        checkout(dest/'third_party/rhwp', selected['repository'], selected['commit'])
    if run('git','rev-parse','HEAD',cwd=dest/'third_party/rhwp')!=selected['commit']:raise ValueError('rhwp submodule mismatch')
    if not args.patch_only:port_windows_contract_test(dest)
    # Corepack reads this before the first Windows pnpm install. Changing it
    # only in patch() leaves .modules.yaml on the old upstream installer.
    pin_package_manager(dest, lock['pnpm'])
    pin_frontend_dependencies(dest,baseline=args.baseline_only)
    if not (args.fetch_only or args.baseline_only):patch(dest,version)
    phase='original HOP baseline' if args.baseline_only else 'OpenGeul current source'
    print(f'Prepared {phase}: HOP {lock["hop"]["commit"]}; rhwp {selected["commit"]}; {dest}. Compilation and runtime verification are separate gates.')

if __name__=='__main__':
    try:main()
    except (ValueError,OSError,subprocess.CalledProcessError) as error:
        print(f'ERROR: {error}',file=sys.stderr);sys.exit(1)
