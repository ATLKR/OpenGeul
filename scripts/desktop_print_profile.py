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
INPUT_SOURCE_SHA256 = {
    DIALOG: 'c4647c50c70ed2e483dfff9d055fcb099ed5a2732580bec9c0cfa76ada0ba35b',
    HOST_TEST: 'd8e0f06e1e6765689eab870dd4dc2675adabda79b2155d02c5749c6ac270a890',
}
OUTPUT_SOURCE_SHA256 = {
    DIALOG: 'df92b8e6d3e218a93d0ebb63787cb85e10a35b64d7ceb0fb98d2cde91e192d7d',
    HOST_TEST: 'd7ee563279fd9e98cdcd3fb6c3e558ae69a97f7cb1fb330d3ef7239cee18d456',
}
REPLACEMENTS = {
    DIALOG: (
        ('  renderPageSvg(pageNum: number): string;',
         "  renderPageSvgWithProfile(pageNum: number, profile: 'print'): string;", 1),
        ('    appendPrintPage(root, document.renderPageSvg(i));',
         "    appendPrintPage(root, document.renderPageSvgWithProfile(i, 'print'));", 1),
    ),
    HOST_TEST: (
        ('renderPageSvg', 'renderPageSvgWithProfile', 12),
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
