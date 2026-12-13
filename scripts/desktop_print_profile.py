"""Select the existing portable Print renderer at the host print-dialog entry."""
from __future__ import annotations
import hashlib
from pathlib import Path
from buildkit import replace_once

ROOT = Path(__file__).resolve().parents[1]
HELPER = 'scripts/desktop_print_profile.py'
DIALOG = 'apps/studio-host/src/ui/print-dialog.ts'
HOST_TEST = 'apps/studio-host/src/ui/print-dialog.test.ts'
SOURCE_FILES = (DIALOG, HOST_TEST)
HOP_053_INPUT_SOURCE_SHA256 = {
    DIALOG: 'c4647c50c70ed2e483dfff9d055fcb099ed5a2732580bec9c0cfa76ada0ba35b',
    HOST_TEST: 'd8e0f06e1e6765689eab870dd4dc2675adabda79b2155d02c5749c6ac270a890',
}
HOP_053_OUTPUT_SOURCE_SHA256 = {
    DIALOG: 'df92b8e6d3e218a93d0ebb63787cb85e10a35b64d7ceb0fb98d2cde91e192d7d',
    HOST_TEST: 'd7ee563279fd9e98cdcd3fb6c3e558ae69a97f7cb1fb330d3ef7239cee18d456',
}
INPUT_SOURCE_SHA256 = {'apps/studio-host/src/ui/print-dialog.ts': '80868c3721d43ed84912c36abbb81183c5e653ddda53d889c37c79907cd4ea2c',
 'apps/studio-host/src/ui/print-dialog.test.ts': 'e23d09a367842ef64c6f8fe28f6ff874ef787734065690dfc9d4207db11af5f1'}
OUTPUT_SOURCE_SHA256 = {'apps/studio-host/src/ui/print-dialog.ts': '23ebfa2a57315599e27b6127c3ce40ad184c311b427a51392c0b12d2a6a0693a',
 'apps/studio-host/src/ui/print-dialog.test.ts': 'e0508fcf0016dcb457d364cf132c1448bffc8433b229dfafaee663f0b9a13c33'}

REPLACEMENTS = {
    DIALOG: (
        ('  pageCount: number;',
         """  readonly documentGeneration: number;
  borrowDocumentHandle(): object | null;
  withPortableMetrics<T>(read: () => T): T;
  pageCount: number;""", 1),
        ("""  const pageCount = document.pageCount;
  if (pageCount === 0) return;

  const pageInfo = document.getPageInfo(0);""",
         """  // A new document can reuse the bridge and even the underlying handle.
  // Only compare the borrowed handle by identity. The bridge owns its lifetime.
  const generation = document.documentGeneration;
  const handle = document.borrowDocumentHandle();
  if (!Number.isSafeInteger(generation) || generation < 0 || handle === null || typeof handle !== 'object') return;
  const sameDocument = () =>
    document.documentGeneration === generation && document.borrowDocumentHandle() === handle;

  // Read count and paper from the same layout as Print SVGs. Restore the
  // screen before rendering individual pages or yielding to the event loop.
  const layout = document.withPortableMetrics(() => {
    const pageCount = document.pageCount;
    if (pageCount === 0 || !sameDocument()) return null;
    return { pageCount, pageInfo: document.getPageInfo(0) };
  });
  if (layout === null || !sameDocument()) return;
  const { pageCount, pageInfo } = layout;""", 1),
        ('  renderPageSvg(pageNum: number): string;',
         "  renderPageSvgWithProfile(pageNum: number, profile: 'print'): string;", 1),
        ("""  try {
    for (let i = 0; i < pageCount; i += 1) {""",
         """  const current = () => root.isConnected && style.isConnected && sameDocument();
  try {
    for (let i = 0; i < pageCount; i += 1) {
      if (!current()) return cleanup();""", 1),
        ('      appendPrintPage(root, document.renderPageSvg(i));',
         """      if (!current()) return cleanup();
      const svg = document.renderPageSvgWithProfile(i, 'print');
      if (!current()) return cleanup();
      appendPrintPage(root, svg);""", 1),
        ('if (!root.isConnected) return;', 'if (!current()) return cleanup();', 2),
        ("    options.onStatus?.(t('hop.status.openingPrintDialog'));",
         """    if (!current()) return cleanup();
    options.onStatus?.(t('hop.status.openingPrintDialog'));
    if (!current()) return cleanup();""", 1),
        ('    if (options.print) await options.print();',
         """    if (!current()) return cleanup();
    if (options.print) await options.print();""", 1),
    ),
    HOST_TEST: (
        ('function pageInfo(overrides: Partial<PageInfo> = {}): PageInfo {',
         """function borrowDocumentHandle(this: object): object {
  return this;
}

function withPortableMetrics<T>(read: () => T): T {
  return read();
}

function pageInfo(overrides: Partial<PageInfo> = {}): PageInfo {""", 1),
        ('    const doc = {\n', '    const doc = {\n      documentGeneration: 1, borrowDocumentHandle, withPortableMetrics,\n', 5),
        ('    const doc = { ', '    const doc = { documentGeneration: 1, borrowDocumentHandle, withPortableMetrics, ', 3),
        ('renderPageSvg', 'renderPageSvgWithProfile', 15),
        ('toHaveBeenCalledWith(0);', "toHaveBeenCalledWith(0, 'print');", 1),
        ('toHaveBeenCalledWith(1);', "toHaveBeenCalledWith(1, 'print');", 1),
        ('toHaveBeenCalledWith(2);', "toHaveBeenCalledWith(2, 'print');", 1),
    ),
}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def transformed_source(name: str, data: bytes) -> bytes:
    if name not in SOURCE_FILES or digest(data) != INPUT_SOURCE_SHA256[name]:
        raise ValueError('Desktop print reviewed source input changed')
    text = data.decode('utf-8')
    for old, new, count in REPLACEMENTS[name]:
        text = replace_once(text, old, new, expected=count)
    output = text.encode('utf-8')
    if digest(output) != OUTPUT_SOURCE_SHA256[name]:
        raise ValueError('Desktop print reviewed source output changed')
    return output


def apply(source: Path) -> dict:
    outputs = {}
    for name in SOURCE_FILES:
        path = source / name
        if path.is_symlink() or not path.is_file():
            raise ValueError('Desktop print requires regular reviewed sources')
        outputs[name] = transformed_source(name, path.read_bytes())
    proof = {'beforeSha256': dict(INPUT_SOURCE_SHA256),
             'afterSha256': dict(OUTPUT_SOURCE_SHA256),
             'helperSha256': digest((ROOT / HELPER).read_bytes())}
    validate_contract(proof, {name: digest(data) for name, data in outputs.items()},
                      {HELPER: proof['helperSha256']})
    for name, data in outputs.items():
        (source / name).write_bytes(data)
    return proof


def validate_contract(proof: dict, prepared_files: dict, helpers: dict) -> None:
    if not isinstance(proof, dict) or set(proof) != {'beforeSha256', 'afterSha256', 'helperSha256'}:
        raise ValueError('Incomplete desktop print proof')
    if proof['beforeSha256'] != INPUT_SOURCE_SHA256 or proof['afterSha256'] != OUTPUT_SOURCE_SHA256:
        raise ValueError('Desktop print reviewed source proof mismatch')
    if not isinstance(prepared_files, dict) or any(
            prepared_files.get(name) != sha for name, sha in OUTPUT_SOURCE_SHA256.items()):
        raise ValueError('Desktop print prepared source mismatch')
    expected = helpers.get(HELPER) if isinstance(helpers, dict) else None
    if expected != digest((ROOT / HELPER).read_bytes()) or proof['helperSha256'] != expected:
        raise ValueError('Desktop print helper proof mismatch')
