"""Install the reviewed menu paste path after the three clipboard lifecycle guards."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

from buildkit import ROOT, replace_once

ENGINE = 'third_party/rhwp/rhwp-studio/src/engine/'
HANDLER = ENGINE + 'input-handler.ts'
KEYBOARD = ENGINE + 'input-handler-keyboard.ts'
HELPER = ENGINE + 'opengeul-menu-clipboard.ts'
LIB = 'apps/desktop/src-tauri/src/lib.rs'
WINDOWS = 'apps/desktop/src-tauri/src/windows.rs'
CONFIG = 'apps/desktop/src-tauri/tauri.windows.conf.json'
INPUT_SOURCE_SHA256 = {
    HANDLER: 'f029addbc657044203ab266ef8c525f9097dde0a4259cf9cfad69bb975dc97eb',
    KEYBOARD: '8a9987386c68fe97c9203cdeb66035792375cc803f6cf33dc91ecf7bff5ecc11',
}
SOURCE_FILES = (HANDLER, KEYBOARD, LIB, WINDOWS, CONFIG)
INPUT_NATIVE_SHA256 = {
    LIB: 'c633f6ecdab9cb922edca9fb2ddffa08851497eabfb7cfd41900286982522e63',
    WINDOWS: 'c6fa1a4b4611740c11a8b93ca971d806dab241089ed0b8f943013b9a804c163c',
    CONFIG: 'f5f3375de3e0c5763183e1d488a73272d44ef5598051515031d34c2f2d62004d',
}
LIB_HWPX_INPUT_SHA256 = 'da068ac83e1687fbfda1a9d7053bf2ac2292c3babb82c9bc6a14cfc17a3f95e2'
INPUT_NATIVE_CRLF_SHA256 = {
    LIB: 'b42c1763a8f9443dcda377a4f543708259fd664224916991acc77988a2e9a739',
    WINDOWS: 'c7b232c435bbe4542f4cb334afff5fb2e242ad324bd2ee401a7fa4f1cc2aad78',
    CONFIG: '12cfb90e024deab346830c5341c54efec7c0e4410ec20ab63873d402720282d1',
}
LIB_HWPX_CRLF_INPUT_SHA256 = '8d540c1e8bdb4abae06a22418024601c1631b408d86db898a22dfcff83fdfcc0'
PHASE_SOURCE_SHA256 = {
    'prepared': {
        HANDLER: 'd72b4d188e55049df4deeee32853a3dacf991b40f90f9dd9e8c8166a21ff260a',
        KEYBOARD: '673be362e586ebba733170c58b11135fcaedb317aa6bde599cc3bc4a67741b1d',
        LIB: 'c63257e678b049dac07413844f257eb38739c8bda15de92c2614c665854942af',
        WINDOWS: 'bbb7cc6890f2539fe48847782df6bb02974418d672e066b91a5c423c939c7380',
        CONFIG: 'd01152999d6a0454488c13b6447a2a63e86674ae8f69f98ca42ea8953c1feec0',
    },
}
PHASE_SOURCE_SHA256['hwpx'] = {
    **PHASE_SOURCE_SHA256['prepared'],
    LIB: '0a1e17879565d8d64428f832671043eb8e51e3f4ee76a988aef5bd736d6f3d74',
}
PHASE_SOURCE_SHA256['hwpx-windows'] = {
    **PHASE_SOURCE_SHA256['hwpx'],
    LIB: 'dde738881c0b0cebcca911e39321fad6a1307ecbf315826d9d6ed691bc44cbdb',
}
# The shape transform consumes the original prepared handler above. Its exact
# output is a separate phase, never an alternative input to the menu transform.
SHAPE_HANDLER_SHA256 = '6bfa1e62d98a4e5caf536b3a53392fe079d6f72295195b7c49aec75b5ca4b685'
for _phase in ('prepared', 'hwpx', 'hwpx-windows'):
    PHASE_SOURCE_SHA256[_phase + '-shape-history'] = {
        **PHASE_SOURCE_SHA256[_phase], HANDLER: SHAPE_HANDLER_SHA256,
    }
RHWP_091_INPUT_SOURCE_SHA256 = INPUT_SOURCE_SHA256
RHWP_091_INPUT_NATIVE_SHA256 = INPUT_NATIVE_SHA256
RHWP_091_INPUT_NATIVE_CRLF_SHA256 = INPUT_NATIVE_CRLF_SHA256
RHWP_091_LIB_HWPX_INPUT_SHA256 = LIB_HWPX_INPUT_SHA256
RHWP_091_LIB_HWPX_CRLF_INPUT_SHA256 = LIB_HWPX_CRLF_INPUT_SHA256
RHWP_091_PHASE_SOURCE_SHA256 = {name:dict(pins) for name,pins in PHASE_SOURCE_SHA256.items()}
RHWP_091_SHAPE_HANDLER_SHA256 = SHAPE_HANDLER_SHA256
INPUT_SOURCE_SHA256 = {'third_party/rhwp/rhwp-studio/src/engine/input-handler.ts': '47597dc94a3db6322b5df5a479e9666fc4d43a0f7ec970af071e553964000c18',
 'third_party/rhwp/rhwp-studio/src/engine/input-handler-keyboard.ts': 'eedaea6c927b4412ed8166c83e1ea1a8c6f5abce11715ec6f78a642e9a6bf136'}
INPUT_NATIVE_SHA256 = {'apps/desktop/src-tauri/src/lib.rs': '22a773e839298a09f35d886fc4dfddb174f9054be864c9dc08fcd5589f7fe11c',
 'apps/desktop/src-tauri/src/windows.rs': '716fa646d9ae2fc85d3c9de61b9fe463444d9128fe5bc40867a45fab1760d2f1',
 'apps/desktop/src-tauri/tauri.windows.conf.json': 'f5f3375de3e0c5763183e1d488a73272d44ef5598051515031d34c2f2d62004d'}
INPUT_NATIVE_CRLF_SHA256 = {'apps/desktop/src-tauri/src/lib.rs': '25706706f0ba425d6ba5e89dadd3dd0058e641dffc516334080d7bbc60c80156',
 'apps/desktop/src-tauri/src/windows.rs': 'a4dccf1260bd68ffcdc1d0fd884505732bd34d729350dde3dc9fee2624e082e1',
 'apps/desktop/src-tauri/tauri.windows.conf.json': '12cfb90e024deab346830c5341c54efec7c0e4410ec20ab63873d402720282d1'}
LIB_HWPX_INPUT_SHA256 = 'fbfc450c929747830d8164c875b26056d3bc3849ba765506b584eeea8f3b2df2'
LIB_HWPX_CRLF_INPUT_SHA256 = '26421aaf51e10ca82be54e49dc55d8958c7a8e4acd2bd3de14a11a6bfaeb5625'
PHASE_SOURCE_SHA256 = {'prepared': {'third_party/rhwp/rhwp-studio/src/engine/input-handler.ts': 'e4a2d4b167b1f01f3022add619263dc6e1430a1e661a0e8d4adcccfca60c971e',
              'third_party/rhwp/rhwp-studio/src/engine/input-handler-keyboard.ts': '05e1915971bbc8127bab55ece3dc56c71a7d8eda638941208561214fb1816ff2',
              'apps/desktop/src-tauri/src/lib.rs': '707e4b1d4caa86a6483548ba4b8717085b8b88edb746f0419daf43a042c169a3',
              'apps/desktop/src-tauri/src/windows.rs': '7b2b32682220534dad483d641c9a9eafad0d20f3fee997c8b8fa7b287a8e641a',
              'apps/desktop/src-tauri/tauri.windows.conf.json': 'd01152999d6a0454488c13b6447a2a63e86674ae8f69f98ca42ea8953c1feec0'},
 'hwpx': {'third_party/rhwp/rhwp-studio/src/engine/input-handler.ts': 'e4a2d4b167b1f01f3022add619263dc6e1430a1e661a0e8d4adcccfca60c971e',
          'third_party/rhwp/rhwp-studio/src/engine/input-handler-keyboard.ts': '05e1915971bbc8127bab55ece3dc56c71a7d8eda638941208561214fb1816ff2',
          'apps/desktop/src-tauri/src/lib.rs': 'd9f713f115186f1ad0c0d081ce105cdcc899c0f9473f3552adf2521f4d98617b',
          'apps/desktop/src-tauri/src/windows.rs': '7b2b32682220534dad483d641c9a9eafad0d20f3fee997c8b8fa7b287a8e641a',
          'apps/desktop/src-tauri/tauri.windows.conf.json': 'd01152999d6a0454488c13b6447a2a63e86674ae8f69f98ca42ea8953c1feec0'},
 'hwpx-windows': {'third_party/rhwp/rhwp-studio/src/engine/input-handler.ts': 'e4a2d4b167b1f01f3022add619263dc6e1430a1e661a0e8d4adcccfca60c971e',
                  'third_party/rhwp/rhwp-studio/src/engine/input-handler-keyboard.ts': '05e1915971bbc8127bab55ece3dc56c71a7d8eda638941208561214fb1816ff2',
                  'apps/desktop/src-tauri/src/lib.rs': '81aea7559035eb3753baa03cd15ae59bebf7ff483691bb9a36a76860459b930d',
                  'apps/desktop/src-tauri/src/windows.rs': '7b2b32682220534dad483d641c9a9eafad0d20f3fee997c8b8fa7b287a8e641a',
                  'apps/desktop/src-tauri/tauri.windows.conf.json': 'd01152999d6a0454488c13b6447a2a63e86674ae8f69f98ca42ea8953c1feec0'},
 'prepared-shape-history': {'third_party/rhwp/rhwp-studio/src/engine/input-handler.ts': '652b0e8e0a18d13fc6852bfd319c60d82855a21521d64e73a8d3d6f3b083bd08',
                            'third_party/rhwp/rhwp-studio/src/engine/input-handler-keyboard.ts': '05e1915971bbc8127bab55ece3dc56c71a7d8eda638941208561214fb1816ff2',
                            'apps/desktop/src-tauri/src/lib.rs': '707e4b1d4caa86a6483548ba4b8717085b8b88edb746f0419daf43a042c169a3',
                            'apps/desktop/src-tauri/src/windows.rs': '7b2b32682220534dad483d641c9a9eafad0d20f3fee997c8b8fa7b287a8e641a',
                            'apps/desktop/src-tauri/tauri.windows.conf.json': 'd01152999d6a0454488c13b6447a2a63e86674ae8f69f98ca42ea8953c1feec0'},
 'hwpx-shape-history': {'third_party/rhwp/rhwp-studio/src/engine/input-handler.ts': '652b0e8e0a18d13fc6852bfd319c60d82855a21521d64e73a8d3d6f3b083bd08',
                        'third_party/rhwp/rhwp-studio/src/engine/input-handler-keyboard.ts': '05e1915971bbc8127bab55ece3dc56c71a7d8eda638941208561214fb1816ff2',
                        'apps/desktop/src-tauri/src/lib.rs': 'd9f713f115186f1ad0c0d081ce105cdcc899c0f9473f3552adf2521f4d98617b',
                        'apps/desktop/src-tauri/src/windows.rs': '7b2b32682220534dad483d641c9a9eafad0d20f3fee997c8b8fa7b287a8e641a',
                        'apps/desktop/src-tauri/tauri.windows.conf.json': 'd01152999d6a0454488c13b6447a2a63e86674ae8f69f98ca42ea8953c1feec0'},
 'hwpx-windows-shape-history': {'third_party/rhwp/rhwp-studio/src/engine/input-handler.ts': '652b0e8e0a18d13fc6852bfd319c60d82855a21521d64e73a8d3d6f3b083bd08',
                                'third_party/rhwp/rhwp-studio/src/engine/input-handler-keyboard.ts': '05e1915971bbc8127bab55ece3dc56c71a7d8eda638941208561214fb1816ff2',
                                'apps/desktop/src-tauri/src/lib.rs': '81aea7559035eb3753baa03cd15ae59bebf7ff483691bb9a36a76860459b930d',
                                'apps/desktop/src-tauri/src/windows.rs': '7b2b32682220534dad483d641c9a9eafad0d20f3fee997c8b8fa7b287a8e641a',
                                'apps/desktop/src-tauri/tauri.windows.conf.json': 'd01152999d6a0454488c13b6447a2a63e86674ae8f69f98ca42ea8953c1feec0'}}
SHAPE_HANDLER_SHA256 = '652b0e8e0a18d13fc6852bfd319c60d82855a21521d64e73a8d3d6f3b083bd08'

SHAPE_PHASES = frozenset(('prepared-shape-history', 'hwpx-shape-history', 'hwpx-windows-shape-history'))
FINAL_PHASES = frozenset(('hwpx', 'hwpx-windows', 'hwpx-shape-history', 'hwpx-windows-shape-history'))
SHA = re.compile(r'[0-9a-f]{64}\Z')

HANDLER_IMPORT = "import * as _keyboard from './input-handler-keyboard';"
OLD_MENU_PASTE = '''  performPaste(): boolean {
    if (this.editMode === 'form') return false;
    this.focusTextarea();
    return document.execCommand('paste');
  }'''
NEW_MENU_PASTE = '''  performPaste(): Promise<boolean> {
    return performMenuPaste(this);
  }'''
OLD_PLAIN_PASTE = '''function pastePlainText(this: any, text: string, hasSelection: boolean): void {
  if (hasSelection) {
    this.deleteSelection({ deferRecord: true });
  }
  if (!text) return;

  const lines = text.split(/\\r?\\n/);
  for (let i = 0; i < lines.length; i++) {
    if (lines[i]) {
      this.executeOperation({ kind: 'command', command: new InsertTextCommand(this.cursor.getPosition(), lines[i]) });
    }
    if (i < lines.length - 1) {
      const position = this.cursor.getPosition();
      const command = this.cursor.isInCell()
        ? new SplitParagraphInCellCommand(position)
        : new SplitParagraphCommand(position);
      this.executeOperation({ kind: 'command', command });
    }
  }
}'''
RHWP_091_OLD_PLAIN_PASTE = OLD_PLAIN_PASTE
# Preserve the existing one-snapshot paste transaction rather than the new
# upstream per-command history fast path. No body-paste speedup is claimed.
OLD_PLAIN_PASTE = "function pastePlainText(this: any, text: string, hasSelection: boolean): void {\n  if (hasSelection) {\n    this.deleteSelection({ deferRecord: true });\n  }\n  if (!text) return;\n\n  const lines = text.split(/\\r?\\n/);\n  if (!hasSelection && lines.length > 1 && this.tryPasteBodyParagraphs(lines)) return;\n  for (let i = 0; i < lines.length; i++) {\n    if (lines[i]) {\n      this.executeOperation({ kind: 'command', command: new InsertTextCommand(this.cursor.getPosition(), lines[i]) });\n    }\n    if (i < lines.length - 1) {\n      const position = this.cursor.getPosition();\n      const command = this.cursor.isInCell()\n        ? new SplitParagraphInCellCommand(position)\n        : new SplitParagraphCommand(position);\n      this.executeOperation({ kind: 'command', command });\n    }\n  }\n}"

NEW_PLAIN_PASTE = '''function pastePlainText(this: any, text: string, hasSelection: boolean): void {
  // An empty clipboard leaves the selection and history unchanged.
  if (!text) return;
  const lines = text.split(/\\r?\\n/);
  // Replacement and all pasted lines form one undo step, separate from prior typing.
  this.executeOperation({ kind: 'snapshot', operationType: 'pastePlainText', operation: (wasm: WasmBridge) => {
    if (hasSelection) this.deleteSelection({ deferRecord: true });
    for (let i = 0; i < lines.length; i++) {
      if (lines[i]) {
        const position = this.cursor.getPosition();
        const keepFieldStartOutside = this.isExitedFieldStartPosition(position);
        if (keepFieldStartOutside) wasm.clearActiveField();
        const command = new InsertTextCommand(position, lines[i]);
        const after = command.execute(wasm);
        this.prepareTextMutationBeforeCursor(command.consumeTextMutationEffects());
        this.cursor.moveTo(after);
        this.cursor.resetPreferredX();
        this.advancePendingCharShapeAnchor(position, after);
        if (keepFieldStartOutside) this.markCurrentFieldStartOutside();
      }
      if (i < lines.length - 1) {
        const position = this.cursor.getPosition();
        const command = this.cursor.isInCell()
          ? new SplitParagraphInCellCommand(position)
          : new SplitParagraphCommand(position);
        this.cursor.moveTo(command.execute(wasm));
        this.cursor.resetPreferredX();
      }
    }
    return this.cursor.getPosition();
  }});
}'''
LIB_ANCHOR = '        .setup(|app| {\n'
MAIN_BUILDER = '''            #[cfg(windows)]
            {
                // Build from the complete merged main config, including window-state options.
                let config = app.config().app.windows.iter()
                    .find(|config| config.label == "main")
                    .ok_or("main 창 설정이 없습니다")?.clone();
                tauri::WebviewWindowBuilder::from_config(app, &config)?
                    .enable_clipboard_access()
                    .build()?;
            }
'''
WINDOWS_ANCHOR = '    let builder = builder.zoom_hotkeys_enabled(true);'
WINDOWS_BUILDER = '    let builder = builder.zoom_hotkeys_enabled(true).enable_clipboard_access();'


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _validate_predecessor(source: Path, proof: dict, pins: dict, prefix: str) -> None:
    if (not isinstance(proof, dict) or set(proof) != {'beforeSha256', 'afterSha256'}
            or proof['beforeSha256'] != pins
            or not isinstance(proof['afterSha256'], dict)
            or set(proof['afterSha256']) != set(pins)
            or any(proof['afterSha256'][name] != digest((source/(prefix+name)).read_bytes())
                   for name in pins)):
        raise ValueError('Menu clipboard requires the current clipboard, image and font proofs')


def apply(source: Path, clipboard_proof: dict, image_proof: dict, font_proof: dict) -> dict:
    """Validate every input and replacement before writing any file or proof."""
    from prepare_upstream import (ASYNC_CLIPBOARD_SOURCE_SHA256,
                                  IMAGE_INSERTION_SOURCE_SHA256, ASYNC_FONT_SOURCE_SHA256)
    for proof, pins, prefix in (
            (clipboard_proof, ASYNC_CLIPBOARD_SOURCE_SHA256, ENGINE),
            (image_proof, IMAGE_INSERTION_SOURCE_SHA256, 'third_party/rhwp/rhwp-studio/src/'),
            (font_proof, ASYNC_FONT_SOURCE_SHA256, '')):
        _validate_predecessor(source, proof, pins, prefix)
    original = {name: (source/name).read_bytes() for name in SOURCE_FILES}
    if any(digest(original[name]) != expected for name, expected in INPUT_SOURCE_SHA256.items()):
        raise ValueError('Reviewed menu clipboard source changed')
    if any(digest(original[name]) not in (expected, INPUT_NATIVE_CRLF_SHA256[name]) for name, expected in INPUT_NATIVE_SHA256.items()
           if name != LIB):
        raise ValueError('Reviewed menu clipboard native source changed')
    lib_input = digest(original[LIB])
    if lib_input not in (INPUT_NATIVE_SHA256[LIB], INPUT_NATIVE_CRLF_SHA256[LIB],
                         LIB_HWPX_INPUT_SHA256, LIB_HWPX_CRLF_INPUT_SHA256):
        raise ValueError('Reviewed menu clipboard native source changed')
    phase = 'hwpx' if lib_input in (LIB_HWPX_INPUT_SHA256, LIB_HWPX_CRLF_INPUT_SHA256) else 'prepared'
    if (source/HELPER).exists():
        raise ValueError('Menu clipboard helper already exists')
    # Only the exact reviewed Windows writer variants above may normalize to LF.
    prepared = {name: data.decode('utf-8').replace('\r\n', '\n') for name, data in original.items()}
    prepared[HANDLER] = replace_once(prepared[HANDLER], HANDLER_IMPORT,
        HANDLER_IMPORT + "\nimport { performMenuPaste } from './opengeul-menu-clipboard';")
    prepared[HANDLER] = replace_once(prepared[HANDLER], OLD_MENU_PASTE, NEW_MENU_PASTE)
    prepared[KEYBOARD] = replace_once(prepared[KEYBOARD], OLD_PLAIN_PASTE, NEW_PLAIN_PASTE)
    prepared[LIB] = replace_once(prepared[LIB], LIB_ANCHOR, LIB_ANCHOR + MAIN_BUILDER)
    prepared[WINDOWS] = replace_once(prepared[WINDOWS], WINDOWS_ANCHOR, WINDOWS_BUILDER)
    config = json.loads(prepared[CONFIG])
    windows = config.get('app', {}).get('windows', [])
    main = [window for window in windows if window.get('label') == 'main']
    if len(main) != 1 or main[0].get('create', True) is not True:
        raise ValueError('Reviewed main window clipboard configuration changed')
    main[0]['create'] = False
    prepared[CONFIG] = json.dumps(config, ensure_ascii=False, indent=2) + '\n'
    helper = (ROOT/'overlay/menu-clipboard.ts').read_bytes()
    if {name: digest(value.encode('utf-8')) for name, value in prepared.items()} != PHASE_SOURCE_SHA256[phase]:
        raise ValueError('Reviewed menu clipboard output changed')
    # All bytes and anchors are checked before the first product write.
    for name, value in prepared.items():
        (source/name).write_text(value, encoding='utf-8', newline='\n')
    (source/HELPER).write_bytes(helper)
    after = {name: digest((source/name).read_bytes()) for name in SOURCE_FILES}
    clipboard_proof['afterSha256'].update({name: after[ENGINE+name]
                                         for name in ASYNC_CLIPBOARD_SOURCE_SHA256})
    image_proof['afterSha256']['engine/input-handler.ts'] = after[HANDLER]
    font_proof['afterSha256'].update({name: after[name] for name in INPUT_SOURCE_SHA256})
    return {'beforeSha256': {name: digest(data) for name, data in original.items()},
            'afterSha256': after, 'helperSha256': digest(helper),
            'hwpxPatcherSha256': digest((ROOT/'scripts/prepare_hwpx.py').read_bytes()) if phase == 'hwpx' else None}


def validate(source: Path, proof: dict) -> None:
    helpers = {name: digest((ROOT/name).read_bytes()) for name in
               ('overlay/menu-clipboard.ts', 'scripts/prepare_hwpx.py')}
    files = {name: digest((source/name).read_bytes()) for name in (*SOURCE_FILES, HELPER)}
    validate_contract(proof, files, helpers, final=False)


def validate_contract(proof: dict, prepared_files: dict, helpers: dict, *, final: bool = True,
                      shape_required: bool = False) -> None:
    """Validate copied source bytes against reviewed outputs, including coordinated forgeries."""
    if not isinstance(prepared_files, dict) or not isinstance(helpers, dict):
        raise ValueError('Incomplete menu clipboard contract inputs')
    if not isinstance(proof, dict) or set(proof) != {'beforeSha256', 'afterSha256', 'helperSha256', 'hwpxPatcherSha256'}:
        raise ValueError('Incomplete menu clipboard source proof')
    for key in ('beforeSha256', 'afterSha256'):
        values = proof[key]
        if (not isinstance(values, dict) or set(values) != set(SOURCE_FILES)
                or any(not isinstance(value, str) or not SHA.fullmatch(value) for value in values.values())):
            raise ValueError('Incomplete menu clipboard source proof')
    if any(proof['beforeSha256'][name] != expected for name, expected in INPUT_SOURCE_SHA256.items()):
        raise ValueError('Menu clipboard reviewed source proof mismatch')
    if (any(proof['beforeSha256'][name] not in (expected, INPUT_NATIVE_CRLF_SHA256[name]) for name, expected in INPUT_NATIVE_SHA256.items() if name != LIB)
            or proof['beforeSha256'][LIB] not in (INPUT_NATIVE_SHA256[LIB], INPUT_NATIVE_CRLF_SHA256[LIB],
                                                LIB_HWPX_INPUT_SHA256, LIB_HWPX_CRLF_INPUT_SHA256)):
        raise ValueError('Menu clipboard reviewed native proof mismatch')
    phase = next((name for name, values in PHASE_SOURCE_SHA256.items()
                  if proof['afterSha256'] == values), None)
    if (phase is None or (final and phase not in FINAL_PHASES)
            or (shape_required and phase not in SHAPE_PHASES)):
        raise ValueError('Menu clipboard reviewed output proof mismatch')
    if any(proof['afterSha256'][name] != prepared_files.get(name) for name in SOURCE_FILES):
        raise ValueError('Menu clipboard prepared source proof mismatch')
    helper = helpers.get('overlay/menu-clipboard.ts')
    if (not isinstance(helper, str) or not SHA.fullmatch(helper)
            or proof['helperSha256'] != helper or prepared_files.get(HELPER) != helper):
        raise ValueError('Menu clipboard helper proof mismatch')
    patcher = helpers.get('scripts/prepare_hwpx.py')
    if phase in FINAL_PHASES:
        if not isinstance(patcher, str) or not SHA.fullmatch(patcher) or proof['hwpxPatcherSha256'] != patcher:
            raise ValueError('Menu clipboard HWPX patcher proof mismatch')
    elif proof['hwpxPatcherSha256'] is not None:
        raise ValueError('Menu clipboard premature HWPX patcher proof')


def refresh_hwpx_lib(source: Path, proof: dict) -> None:
    """Accept only the reviewed subsequent HWPX handler registrations in native lib."""
    if not isinstance(proof, dict):
        raise ValueError('Incomplete menu clipboard source proof')
    helpers = {name: digest((ROOT/name).read_bytes()) for name in
               ('overlay/menu-clipboard.ts', 'scripts/prepare_hwpx.py')}
    files = {name: digest((source/name).read_bytes()) for name in (*SOURCE_FILES, HELPER)}
    prior_phase = next((name for name in ('prepared', 'prepared-shape-history')
                        if proof.get('afterSha256') == PHASE_SOURCE_SHA256.get(name)), None)
    if prior_phase is None:
        raise ValueError('Unreviewed HWPX clipboard native transform')
    old_files = {**files, LIB: PHASE_SOURCE_SHA256[prior_phase][LIB]}
    validate_contract(proof, old_files, helpers, final=False)
    next_phases = (('hwpx-shape-history', 'hwpx-windows-shape-history')
                   if prior_phase == 'prepared-shape-history' else ('hwpx', 'hwpx-windows'))
    phase = next((name for name in next_phases
                  if files == {**PHASE_SOURCE_SHA256[name], HELPER: helpers['overlay/menu-clipboard.ts']}), None)
    if phase is None:
        raise ValueError('Unreviewed HWPX clipboard native transform')
    updated = {**proof, 'afterSha256': dict(PHASE_SOURCE_SHA256[phase]),
               'hwpxPatcherSha256': helpers['scripts/prepare_hwpx.py']}
    validate_contract(updated, files, helpers, shape_required=prior_phase == 'prepared-shape-history')
    proof.update(updated)
