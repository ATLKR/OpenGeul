"""Keep exact COM compiler prefix and mandatory four-target suffix boundaries."""
from pathlib import Path
import copy
import hashlib
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
import com_source_contract as contract
import prepare_native_tests

# Current 0.9.2/c520 Cargo roles, independently derived by the fixed public
# fixture and real COM/native-test producers in test_com_source_contract_reference.
CURRENT_ORIGINAL = 'ef0d64a8e32e2eac4a74902ae0226f5bfb5ae482a6a69956f2c8a5c2f09df1f7'
CURRENT_PATCHED = '9cf8407a6749e76a0d54938c353e86b2800d85f30e65fb63ef401eeeb01dd43b'
NEW_PINS = ('c7736c2143f56214aa18bc6506d131f81dfaaeb6da0687218ea26f7eb2f40f7b',
            'e110e844f7691a6ee4bd28e96c4142319b1a0a0886123e8f771fbcb5f5cb9bc6')
PREVIOUS_091_PINS = ('1ff93f936143ecba8dcce0153a8477cbecdf53e52ba3b565a74ec00d6f830698',
                     'f90dceb621acad5ae70a166480de408b118f3602036c84ac9ed8fd28bcbea1d9')
PREVIOUS_091_CARGO = ('b00948c9aa1b8801d8731908d2c80a4e9174ddb9e292729dd0e5cca2166db81e',
                      'b309371ae72e44fa4bb9cffc587ff0986c19b79025a254e3de4bbe4f553b3307')
OLD_PINS = ('5edcc9bd774878379521fefd9a1e7b509aa7571a478858550ef61b5d5afc186d',
            '80350e8f958a063ddd13731bb3defd059e3144a252a016bbb699ead22190a12a',
            '839947cf430e2c3587c235a4ef8980195be1c78f9f8ef68e9f60f9968a1e01c6',
            '8895d687ba3eae0602f2003e0078420b5a844c19f090162b7f4e5315ad262b6c',
            '8fbbc05a985091264101cf14fc4d01563eacef548fd9f7f02e68993e8aebc5e3',
            'db5bb7fa8f838c3597aaed8e4f85ba9acaa5d0f1eca290fe8240d3b045c093a3')

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def materials():
    helpers = {name:sha(ROOT/name) for name in (
        'scripts/com_worker.py','overlay/com-worker/Cargo.toml','overlay/cli-cargo.lock.toml',
        *('overlay/com-worker/src/'+name for name in contract.FILES))}
    config = {'helpers':helpers, 'upstream':{'rhwp':{'version':'0.9.2',
              'commit':'c5208776a4d6c53eb228ad240a5253f79934eb19'}}}
    copied = {'src/opengeul_com_worker/'+name:helpers['overlay/com-worker/src/'+name] for name in contract.FILES}
    ledger = {'formatVersion':1,'fixedClsid':contract.FIXED_CLSID,
        'helperSha256':contract.HELPER_SHA256,
        'originalFiles':copy.deepcopy(contract.REFERENCE['originalFiles']),
        'patchedFiles':copy.deepcopy(contract.REFERENCE['patchedFiles']),
        'copiedFiles':copied,'windowsDependencies':contract._dependencies(config),'qualification':False}
    ledger['originalFiles']['Cargo.toml'] = CURRENT_ORIGINAL
    ledger['patchedFiles']['Cargo.toml'] = CURRENT_PATCHED
    prepared = {contract.CORE+'/'+name:value for name,value in copied.items()}
    prepared.update({contract.CORE+'/'+name:ledger['patchedFiles'][name] for name in ('src/main.rs','src/mcp_serve.rs')})
    prepared[contract.CORE+'/Cargo.lock']=helpers['overlay/cli-cargo.lock.toml']
    prepared[contract.LEDGER_PATH]=hashlib.sha256(contract.ledger_bytes(ledger,config)).hexdigest()
    return {'ledger':ledger},prepared,{'originalManifestSha256':ledger['patchedFiles']['Cargo.toml']},config

class ComNativeManifestTests(unittest.TestCase):
    def test_current_manifest_only_accepts_exact_four_target_lf_crlf_pins(self):
        self.assertEqual(tuple(contract.REFERENCE['preparedManifestSha256']),NEW_PINS)
        record,prepared,native,config=materials()
        for pin in NEW_PINS:
            prepared[contract.CORE+'/Cargo.toml']=pin
            contract.validate(record,prepared,native,config)
        for pin in (*OLD_PINS,*PREVIOUS_091_PINS,'0'*64):
            prepared[contract.CORE+'/Cargo.toml']=pin
            with self.subTest(pin=pin),self.assertRaisesRegex(ValueError,'compiled native-test manifest'):
                contract.validate(record,prepared,native,config)

    def test_current_original_and_com_patched_prefix_digests_are_required(self):
        self.assertEqual(contract.REFERENCE['originalFiles']['Cargo.toml'],CURRENT_ORIGINAL)
        self.assertEqual(contract.REFERENCE['patchedFiles']['Cargo.toml'],CURRENT_PATCHED)
        record,prepared,native,config=materials();prepared[contract.CORE+'/Cargo.toml']=NEW_PINS[0]
        for key in ('originalFiles','patchedFiles'):
            bad=copy.deepcopy(record);bad['ledger'][key]['Cargo.toml']='0'*64
            with self.subTest(key=key),self.assertRaises(ValueError):contract.validate(bad,prepared,native,config)
        with self.assertRaises(ValueError):contract.validate(record,prepared,{'originalManifestSha256':'0'*64},config)

    def test_previous_091_cargo_family_is_rejected_even_with_coherent_rehashed_metadata(self):
        record,prepared,native,config=materials()
        record['ledger']['originalFiles']['Cargo.toml'] = PREVIOUS_091_CARGO[0]
        record['ledger']['patchedFiles']['Cargo.toml'] = PREVIOUS_091_CARGO[1]
        native['originalManifestSha256'] = PREVIOUS_091_CARGO[1]
        prepared[contract.CORE+'/Cargo.toml'] = PREVIOUS_091_PINS[0]
        prepared[contract.LEDGER_PATH] = hashlib.sha256(contract.ledger_bytes(record['ledger'],config)).hexdigest()
        with self.assertRaisesRegex(ValueError,'originalFiles source inventory mismatch'):
            contract.validate(record,prepared,native,config)

    def capture_fixture(self, change=None):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        source=Path(temp.name);core=source/contract.CORE;core.mkdir(parents=True)
        prefix='[package]\nname = "rhwp"\nversion = "0.8.7"\nautotests = false\n'
        (core/'Cargo.toml').write_text(prefix)
        prepare_native_tests.prepare(core)
        record,prepared,native,config=materials()
        # This isolated capture fixture probes actual file suffix parsing. The
        # independent validate tests above retain the real immutable COM pins.
        record['ledger']['patchedFiles']['Cargo.toml']=hashlib.sha256(prefix.encode()).hexdigest()
        native['originalManifestSha256']=record['ledger']['patchedFiles']['Cargo.toml']
        manifest=core/'Cargo.toml';body=manifest.read_text()
        if change:body=change(body)
        manifest.write_text(body)
        for name in ('src/main.rs','src/mcp_serve.rs','Cargo.lock'):
            path=core/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('capture fixture\n')
            prepared[contract.CORE+'/'+name]=sha(path)
        prepared[contract.CORE+'/Cargo.toml']=sha(manifest)
        raw=contract.ledger_bytes(record['ledger'],config);(source/contract.LEDGER_PATH).write_bytes(raw)
        prepared[contract.LEDGER_PATH]=hashlib.sha256(raw).hexdigest()
        inventory={name:{'sha256':record['ledger']['copiedFiles']['src/opengeul_com_worker/'+name]} for name in contract.FILES}
        with patch.object(contract,'validate') as validate:
            value=contract.capture(source,prepared,native,config,
                read_json=lambda p:json.loads(p.read_text()),tree=lambda *args:(inventory,[]),sha=sha)
            validate.assert_called_once_with(record,prepared,native,config)
        return value

    def test_capture_accepts_actual_registered_fourth_native_skia_target(self):
        self.capture_fixture()

    def test_capture_rejects_legacy_two_targets_and_missing_required_native_feature(self):
        third='\n[[test]]\nname = "opengeul_stored_lineseg_origin"\npath = "tests/opengeul_stored_lineseg_origin.rs"\nrequired-features = ["native-skia"]\n'
        for change in (lambda body:body.replace(third,''),
                       lambda body:body.replace(third,third.replace('required-features = ["native-skia"]\n','')),
                       lambda body:body+'\n[[test]]\nname = "bypass"\npath = "tests/bypass.rs"\n'):
            with self.subTest(change=change),self.assertRaisesRegex(ValueError,'native-test suffix'):
                self.capture_fixture(change)

    def test_capture_rejects_legacy_three_targets_or_missing_font_native_feature(self):
        fourth='\n[[test]]\nname = "opengeul_pdf_font_resolution"\npath = "tests/opengeul_pdf_font_resolution.rs"\nrequired-features = ["native-skia"]\n'
        for change in (lambda body:body.replace(fourth,''),
                       lambda body:body.replace(fourth,fourth.replace('required-features = ["native-skia"]\n',''))):
            with self.subTest(change=change),self.assertRaisesRegex(ValueError,'native-test suffix'):
                self.capture_fixture(change)

    def test_capture_rejects_coherent_changed_prefix_and_duplicate_marker(self):
        for change in (lambda body:body.replace('version = "0.8.7"','version = "0.8.8"'),
                       lambda body:body+contract.NATIVE_MARKER):
            with self.subTest(change=change),self.assertRaises(ValueError):self.capture_fixture(change)

if __name__=='__main__':unittest.main()
