"""고정 CLI 원문·COM 대체 경계와 컴파일한 작업자 모듈을 필수 증명한다."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import tomllib

from buildkit import ROOT
from prepare_native_tests import TARGETS

CORE = 'third_party/rhwp'
LEDGER_PATH = CORE + '/.opengeul-com-worker.json'
FILES = ('mod.rs', 'wire.rs', 'windows.rs')
PATCHED_PATHS = ('src/main.rs', 'src/mcp_serve.rs', 'Cargo.toml')
FIXED_CLSID = 'c6c4d247-b4f0-563d-a649-4765796e3164'
HELPER_SHA256 = 'b27f6029d64308773a63a9ea70620b0d51ef7eb1ddb928658c3c1d3946e99bae'
NATIVE_MARKER = '\n# OpenGeul distribution-only integration gates.\n'
MAX_LEDGER = 64 * 1024
MAX_SOURCE = 4 * 1024 * 1024
UPSTREAM_VERSION = '0.9.2'
UPSTREAM_COMMIT = 'c5208776a4d6c53eb228ad240a5253f79934eb19'
REFERENCE = {
    'originalFiles': {
        'src/main.rs': '9df55a4840ea40d2f0f3764a3c3f783f9e7470e936d62bd6598fed44cae10be9',
        'src/mcp_serve.rs': '2d62d3d328b941444688ba8284736f1bc458eb510bbd8c49e5770f3991f8781c',
        'Cargo.toml': 'ef0d64a8e32e2eac4a74902ae0226f5bfb5ae482a6a69956f2c8a5c2f09df1f7',
    },
    'patchedFiles': {
        'src/main.rs': 'a7562754434ef56be16d91bdc7e61860035debdd1364431ece14ecbd04cbc3d6',
        'src/mcp_serve.rs': 'ef54ab0fb50ad8d4bab71eb9a84d58097f3bbf23734702f2f92e3790c52301f1',
        'Cargo.toml': '9cf8407a6749e76a0d54938c353e86b2800d85f30e65fb63ef401eeeb01dd43b',
    },
    # prepare_native_tests writes host newlines after appending the exact four
    # integration targets to the pinned COM-patched manifest.
    'preparedManifestSha256': (
        'c7736c2143f56214aa18bc6506d131f81dfaaeb6da0687218ea26f7eb2f40f7b',
        'e110e844f7691a6ee4bd28e96c4142319b1a0a0886123e8f771fbcb5f5cb9bc6',
    ),
}


def _require(value, message):
    if not value:
        raise ValueError(message)


def _shape(value, keys):
    _require(isinstance(value, dict) and set(value) == set(keys), 'Invalid COM worker source ledger fields')


def _dependencies(config):
    raw = (ROOT/'overlay/com-worker/Cargo.toml').read_bytes()
    _require(len(raw) <= MAX_LEDGER and hashlib.sha256(raw).hexdigest() ==
             config['helpers'].get('overlay/com-worker/Cargo.toml'), 'COM worker dependency helper mismatch')
    result = tomllib.loads(raw.decode('utf-8'))['target']['cfg(windows)']['dependencies']
    _shape(result, {'windows-core', 'windows'})
    _shape(result['windows'], {'version', 'features'})
    _require(result['windows-core'] == '=0.61.2' and result['windows']['version'] == '=0.61.3',
             'COM worker Windows dependency version mismatch')
    return result


def ledger_bytes(ledger, config):
    fields = ('formatVersion', 'fixedClsid', 'helperSha256', 'originalFiles',
              'patchedFiles', 'copiedFiles', 'windowsDependencies', 'qualification')
    _shape(ledger, fields)
    result = {key: ledger[key] for key in fields}
    for key in ('originalFiles', 'patchedFiles'):
        result[key] = {name: ledger[key][name] for name in PATCHED_PATHS}
    result['copiedFiles'] = {'src/opengeul_com_worker/'+name:
                             ledger['copiedFiles']['src/opengeul_com_worker/'+name] for name in FILES}
    # The helper's TOML parser preserves source key order, whereas public
    # component metadata sorts nested keys. Recreate the exact helper bytes.
    result['windowsDependencies'] = _dependencies(config)
    raw = (json.dumps(result, ensure_ascii=False, indent=2)+'\n').encode('utf-8')
    _require(len(raw) <= MAX_LEDGER, 'COM worker source ledger exceeds cap')
    return raw


def validate(record, prepared_files, native_tests, config):
    upstream = config.get('upstream')
    rhwp = upstream.get('rhwp') if isinstance(upstream, dict) else None
    _require(isinstance(rhwp, dict) and rhwp.get('version') == UPSTREAM_VERSION and
             rhwp.get('commit') == UPSTREAM_COMMIT, 'COM worker upstream source pin mismatch')
    _shape(record, {'ledger'});ledger = record['ledger']
    _shape(ledger, {'formatVersion','fixedClsid','helperSha256','originalFiles',
                   'patchedFiles','copiedFiles','windowsDependencies','qualification'})
    _require(type(ledger['formatVersion']) is int and ledger['formatVersion'] == 1 and
             ledger['qualification'] is False, 'COM worker source proof cannot claim qualification')
    _require(ledger['fixedClsid'] == FIXED_CLSID and ledger['helperSha256'] == HELPER_SHA256 ==
             config['helpers'].get('scripts/com_worker.py'), 'COM worker activation/helper identity mismatch')
    for name in ('originalFiles','patchedFiles'):
        _require(ledger[name] == REFERENCE[name], 'COM worker '+name+' source inventory mismatch')
    copied = {'src/opengeul_com_worker/'+name: config['helpers'].get('overlay/com-worker/src/'+name)
              for name in FILES}
    _require(ledger['copiedFiles'] == copied, 'COM worker copied helper source mismatch')
    for name, digest in copied.items():
        _require(prepared_files.get(CORE+'/'+name) == digest, 'COM worker compiled module source mismatch')
    for name in ('src/main.rs','src/mcp_serve.rs'):
        _require(prepared_files.get(CORE+'/'+name) == ledger['patchedFiles'][name],
                 'COM worker typed CLI dispatch source mismatch')
    _require(native_tests.get('originalManifestSha256') == ledger['patchedFiles']['Cargo.toml'],
             'COM worker and native-test original manifest mismatch')
    _require(prepared_files.get(CORE+'/Cargo.toml') in REFERENCE['preparedManifestSha256'],
             'COM worker compiled native-test manifest mismatch')
    _require(ledger['windowsDependencies'] == _dependencies(config), 'COM worker Windows dependency source mismatch')
    _require(prepared_files.get(CORE+'/Cargo.lock') == config['helpers'].get('overlay/cli-cargo.lock.toml'),
             'COM worker exact CLI lock source mismatch')
    _require(hashlib.sha256(ledger_bytes(ledger, config)).hexdigest() == prepared_files.get(LEDGER_PATH),
             'COM worker raw source ledger digest mismatch')


def capture(source: Path, prepared_files, native_tests, config, *, read_json, tree, sha):
    path = source/LEDGER_PATH;record = {'ledger': read_json(path)}
    validate(record, prepared_files, native_tests, config)
    _require(sha(path) == hashlib.sha256(ledger_bytes(record['ledger'], config)).hexdigest(),
             'COM worker source ledger changed during capture')
    root = source/CORE/'src/opengeul_com_worker'
    inventory, directories = tree(root, MAX_SOURCE)
    expected = {name: record['ledger']['copiedFiles']['src/opengeul_com_worker/'+name] for name in FILES}
    _require({name: item['sha256'] for name,item in inventory.items()} == expected and not directories,
             'COM worker complete module source inventory mismatch')
    for name in ('src/main.rs','src/mcp_serve.rs','Cargo.toml','Cargo.lock'):
        _require(sha(source/CORE/name) == prepared_files[CORE+'/'+name],
                 'COM worker compiler input changed during capture')
    manifest = (source/CORE/'Cargo.toml').read_text(encoding='utf-8')
    _require(manifest.count(NATIVE_MARKER) == 1, 'COM worker native-test manifest marker mismatch')
    before, after = manifest.split(NATIVE_MARKER)
    expected_tests = ''
    for name in TARGETS:
        expected_tests += '\n[[test]]\nname = "'+name+'"\npath = "tests/'+name+'.rs"\n'
        if name in ('opengeul_pdf_policy', 'opengeul_stored_lineseg_origin', 'opengeul_pdf_font_resolution'):
            expected_tests += 'required-features = ["native-skia"]\n'
    _require(hashlib.sha256(before.encode('utf-8')).hexdigest() == record['ledger']['patchedFiles']['Cargo.toml']
             and after == expected_tests, 'COM worker compiler manifest or native-test suffix mismatch')
    return record
