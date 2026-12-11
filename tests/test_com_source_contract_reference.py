"""Bind the COM manifest contract to the exact current public upstream source."""
from pathlib import Path
import contextlib
import copy
import hashlib
import io
import json
import sys
import tempfile
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
import com_source_contract as contract
import com_worker
import prepare_native_tests

VERSION = '0.9.2'
COMMIT = 'c5208776a4d6c53eb228ad240a5253f79934eb19'
GIT_BLOB = '82e01aac52ef1dcad62ce26d91e972fdb9b04cb2'
ORIGINAL_CARGO = 'ef0d64a8e32e2eac4a74902ae0226f5bfb5ae482a6a69956f2c8a5c2f09df1f7'
PATCHED_CARGO = '9cf8407a6749e76a0d54938c353e86b2800d85f30e65fb63ef401eeeb01dd43b'
PREPARED_CARGO = (
    'c7736c2143f56214aa18bc6506d131f81dfaaeb6da0687218ea26f7eb2f40f7b',
    'e110e844f7691a6ee4bd28e96c4142319b1a0a0886123e8f771fbcb5f5cb9bc6',
)
OLD_CARGO = (
    'b00948c9aa1b8801d8731908d2c80a4e9174ddb9e292729dd0e5cca2166db81e',
    'b309371ae72e44fa4bb9cffc587ff0986c19b79025a254e3de4bbe4f553b3307',
    '1ff93f936143ecba8dcce0153a8477cbecdf53e52ba3b565a74ec00d6f830698',
)
CLI_REFERENCES = {
    'originalFiles': {
        'src/main.rs': '9df55a4840ea40d2f0f3764a3c3f783f9e7470e936d62bd6598fed44cae10be9',
        'src/mcp_serve.rs': '2d62d3d328b941444688ba8284736f1bc458eb510bbd8c49e5770f3991f8781c',
    },
    'patchedFiles': {
        'src/main.rs': 'a7562754434ef56be16d91bdc7e61860035debdd1364431ece14ecbd04cbc3d6',
        'src/mcp_serve.rs': 'ef54ab0fb50ad8d4bab71eb9a84d58097f3bbf23734702f2f92e3790c52301f1',
    },
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


class ComSourceContractReferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = (ROOT/'tests/fixtures/com-source-contract/rhwp-c520-Cargo.toml').read_bytes()
        if digest(cls.raw) != ORIGINAL_CARGO:
            raise AssertionError('Reviewed public Cargo fixture hash changed')
        git_blob = hashlib.sha1(b'blob '+str(len(cls.raw)).encode()+b'\0'+cls.raw).hexdigest()
        if git_blob != GIT_BLOB:
            raise AssertionError('Reviewed public Cargo Git blob changed')
        if tomllib.loads(cls.raw.decode())['package']['version'] != VERSION:
            raise AssertionError('Reviewed public Cargo version changed')
        # Exercise the unchanged real COM and native-test producers. The tiny CLI
        # parser inputs isolate this manifest test; full source_contract separately
        # verifies the real pinned main/mcp bytes without replacing REFERENCE.
        with tempfile.TemporaryDirectory() as temporary:
            hop = Path(temporary)/'hop'
            core = hop/'third_party/rhwp'
            (core/'src').mkdir(parents=True)
            (core/'Cargo.toml').write_bytes(cls.raw)
            (core/'src/main.rs').write_text('mod mcp_serve;\nfn main() {\n    let raw_args: Vec<String> = env::args().collect();\n}\n', encoding='utf-8')
            (core/'src/mcp_serve.rs').write_text(com_worker.OLD_TRANSPORT, encoding='utf-8')
            cls.producer = com_worker.apply(hop)
            cls.patched = (core/'Cargo.toml').read_bytes()
            with contextlib.redirect_stdout(io.StringIO()):
                prepare_native_tests.prepare(core)
            cls.prepared = (core/'Cargo.toml').read_text(encoding='utf-8').encode('utf-8')

    def setUp(self):
        helpers = {name: digest((ROOT/name).read_bytes()) for name in (
            'scripts/com_worker.py', 'overlay/com-worker/Cargo.toml',
            'overlay/com-worker/src/mod.rs', 'overlay/com-worker/src/wire.rs',
            'overlay/com-worker/src/windows.rs', 'overlay/cli-cargo.lock.toml')}
        self.config = {'upstream': {'rhwp': {'version': VERSION, 'commit': COMMIT}},
                       'helpers': helpers}
        self.ledger = {
            'formatVersion': 1, 'qualification': False,
            'fixedClsid': 'c6c4d247-b4f0-563d-a649-4765796e3164',
            'helperSha256': helpers['scripts/com_worker.py'],
            'originalFiles': {**CLI_REFERENCES['originalFiles'], 'Cargo.toml': ORIGINAL_CARGO},
            'patchedFiles': {**CLI_REFERENCES['patchedFiles'], 'Cargo.toml': PATCHED_CARGO},
            'copiedFiles': {'src/opengeul_com_worker/'+name: helpers['overlay/com-worker/src/'+name]
                            for name in ('mod.rs', 'wire.rs', 'windows.rs')},
            'windowsDependencies': self.producer['windowsDependencies'],
        }
        self.files = {'third_party/rhwp/'+name: value
                      for name, value in self.ledger['patchedFiles'].items() if name != 'Cargo.toml'}
        self.files.update({'third_party/rhwp/'+name: value for name, value in self.ledger['copiedFiles'].items()})
        self.files['third_party/rhwp/Cargo.toml'] = PREPARED_CARGO[0]
        self.files['third_party/rhwp/Cargo.lock'] = helpers['overlay/cli-cargo.lock.toml']
        self.native = {'originalManifestSha256': PATCHED_CARGO}
        self.rehash()

    def rehash(self):
        self.files[contract.LEDGER_PATH] = digest(contract.ledger_bytes(self.ledger, self.config))

    def validate(self):
        contract.validate({'ledger': self.ledger}, self.files, self.native, self.config)

    def test_exact_upstream_commit_version_and_cargo_role_references(self):
        self.assertEqual(getattr(contract, 'UPSTREAM_VERSION', None), VERSION)
        self.assertEqual(getattr(contract, 'UPSTREAM_COMMIT', None), COMMIT)
        self.assertEqual(contract.REFERENCE['originalFiles']['Cargo.toml'], ORIGINAL_CARGO)
        self.assertEqual(contract.REFERENCE['patchedFiles']['Cargo.toml'], PATCHED_CARGO)
        self.assertEqual(contract.REFERENCE['preparedManifestSha256'], PREPARED_CARGO)
        for role, values in CLI_REFERENCES.items():
            self.assertEqual({name: contract.REFERENCE[role][name] for name in values}, values)

    def test_real_producers_generate_current_cargo_chain(self):
        self.assertEqual(self.producer['originalFiles']['Cargo.toml'], ORIGINAL_CARGO)
        self.assertEqual(self.producer['patchedFiles']['Cargo.toml'], PATCHED_CARGO)
        self.assertEqual(digest(self.patched), PATCHED_CARGO)
        self.assertEqual(digest(self.prepared), PREPARED_CARGO[0])
        self.assertEqual(digest(self.prepared.decode().replace('\n', '\r\n').encode()), PREPARED_CARGO[1])

    def test_current_lock_pin_equals_the_reviewed_public_source(self):
        lock = json.loads((ROOT/'config/upstream.lock.json').read_text(encoding='utf-8'))
        self.assertEqual((lock['rhwp']['version'], lock['rhwp']['commit']), (VERSION, COMMIT))

    def test_current_cargo_chain_is_accepted_without_reference_replacement(self):
        self.validate()

    def test_exact_lf_and_crlf_prepared_manifests_are_accepted(self):
        for prepared in PREPARED_CARGO:
            with self.subTest(newlineRole=PREPARED_CARGO.index(prepared)):
                self.files['third_party/rhwp/Cargo.toml'] = prepared
                self.validate()

    def test_wrong_upstream_version_or_commit_is_rejected(self):
        for version, commit in (('0.9.1', COMMIT), (VERSION, '981ce66b4183b13c1a3b5907e04a8969c8c42034'),
                                ('0.9.1', '981ce66b4183b13c1a3b5907e04a8969c8c42034'), (VERSION, '0'*40)):
            with self.subTest(version=version, commitKnown=commit != '0'*40):
                self.config['upstream']['rhwp'] = {'version': version, 'commit': commit}
                with self.assertRaisesRegex(ValueError, 'COM worker upstream source pin mismatch'):
                    self.validate()

    def test_old_cargo_reference_family_is_not_also_accepted(self):
        self.ledger['originalFiles']['Cargo.toml'] = OLD_CARGO[0]
        self.ledger['patchedFiles']['Cargo.toml'] = OLD_CARGO[1]
        self.files['third_party/rhwp/Cargo.toml'] = OLD_CARGO[2]
        self.native['originalManifestSha256'] = OLD_CARGO[1]
        self.rehash()
        with self.assertRaisesRegex(ValueError, 'originalFiles source inventory mismatch'):
            self.validate()

    def test_rehashed_original_or_patched_cargo_mutation_is_rejected(self):
        original = copy.deepcopy(self.ledger)
        for role in ('originalFiles', 'patchedFiles'):
            with self.subTest(role=role):
                self.ledger = copy.deepcopy(original)
                self.ledger[role]['Cargo.toml'] = digest(self.raw+b'\n# synthetic unreviewed change\n')
                self.rehash()
                with self.assertRaisesRegex(ValueError, role+' source inventory mismatch'):
                    self.validate()

    def test_prepared_cargo_mutation_is_rejected(self):
        self.files['third_party/rhwp/Cargo.toml'] = digest(self.prepared+b'\n# synthetic unreviewed change\n')
        with self.assertRaisesRegex(ValueError, 'compiled native-test manifest mismatch'):
            self.validate()

    def test_original_native_manifest_identity_is_not_weakened(self):
        self.native['originalManifestSha256'] = OLD_CARGO[1]
        with self.assertRaisesRegex(ValueError, 'native-test original manifest mismatch'):
            self.validate()

    def test_original_cli_and_helper_qualification_guards_remain_required(self):
        self.files['third_party/rhwp/src/main.rs'] = '0'*64
        with self.assertRaisesRegex(ValueError, 'typed CLI dispatch source mismatch'):
            self.validate()
        self.files['third_party/rhwp/src/main.rs'] = CLI_REFERENCES['patchedFiles']['src/main.rs']
        self.ledger['qualification'] = True
        self.rehash()
        with self.assertRaisesRegex(ValueError, 'source proof cannot claim qualification'):
            self.validate()


if __name__ == '__main__':
    unittest.main()
