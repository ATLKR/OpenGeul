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
import stored_lineseg_origin as origin

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

class StoredLineSegOriginPolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.source = Path(self.temp.name)
        self.before = {}; self.after = {}
        for name, changes in origin.REPLACEMENTS.items():
            pairs = (changes,) if isinstance(changes[0], str) else changes
            raw = ('// isolated policy fixture\n'+'\n'.join(old for old, _ in pairs)+'\n').encode()
            path = self.source/name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(raw)
            self.before[name] = sha(raw)
            value = raw
            for old, new in pairs:
                value = value.replace(old.encode(), new.encode())
            self.after[name] = sha(value)
        self.addCleanup(patch.stopall)
        patch.object(origin,'INPUT_SOURCE_SHA256',self.before).start()
        patch.object(origin,'OUTPUT_SOURCE_SHA256',self.after).start()

    def applied(self):
        proof = origin.apply(self.source)
        helpers = {origin.HELPER: sha((ROOT/origin.HELPER).read_bytes())}
        return proof,helpers

    def test_real_public_regression_is_mandatory_in_native_graph(self):
        sys.path.insert(0,str(ROOT/'scripts'))
        import prepare_native_tests
        self.assertEqual(prepare_native_tests.TARGETS.get('opengeul_stored_lineseg_origin'),'opengeul_stored_lineseg_tests.rs')
        body=(ROOT/'scripts/build-msix.ps1').read_text()
        self.assertIn('cargo test --locked --target $target --test opengeul_stored_lineseg_origin --features native-skia',body)

    def test_exact_origin_and_fresh_source_proof_and_owned_helper(self):
        self.assertEqual(len(origin.SOURCE_FILES), 6)
        self.assertEqual(set(origin.SOURCE_FILES),set(origin.INPUT_SOURCE_SHA256))
        self.assertEqual(set(origin.SOURCE_FILES),set(origin.OUTPUT_SOURCE_SHA256))
        self.assertEqual(origin.SOURCE_FILES[-1],'third_party/rhwp/src/serializer/line_cache.rs')
        self.assertIn('third_party/rhwp/src/renderer/composer/line_breaking.rs', origin.SOURCE_FILES)
        proof,helpers=self.applied()
        self.assertEqual(set(proof), {'beforeSha256','afterSha256','helperSha256'})
        self.assertEqual(proof['beforeSha256'],self.before)
        self.assertEqual(proof['afterSha256'],self.after)
        origin.validate_contract(proof,self.after,helpers)
        for name in origin.SOURCE_FILES:self.assertEqual(sha((self.source/name).read_bytes()),self.after[name])

    def test_any_missing_source_is_rejected_before_other_files_change(self):
        name=origin.SOURCE_FILES[-1];(self.source/name).unlink()
        with self.assertRaises(ValueError):origin.apply(self.source)
        for name in origin.SOURCE_FILES[:-1]:self.assertEqual(sha((self.source/name).read_bytes()),self.before[name])

    def test_any_pristine_source_drift_is_rejected_before_any_write(self):
        name=origin.SOURCE_FILES[-1];(self.source/name).write_bytes((self.source/name).read_bytes()+b'// drift\n')
        with self.assertRaises(ValueError):origin.apply(self.source)
        for name in origin.SOURCE_FILES[:-1]:self.assertEqual(sha((self.source/name).read_bytes()),self.before[name])

    def test_duplicate_patch_anchor_is_not_admitted(self):
        name=origin.SOURCE_FILES[0];changes=origin.REPLACEMENTS[name];old,_=changes if isinstance(changes[0],str) else changes[0];raw=(old+old).encode();(self.source/name).write_bytes(raw);self.before[name]=sha(raw)
        with self.assertRaises(ValueError):origin.apply(self.source)

    def test_fresh_row_late_anchor_drift_rejects_all_writes(self):
        name = 'third_party/rhwp/src/renderer/composer/line_breaking.rs'
        self.assertIn(name, origin.REPLACEMENTS)
        changes = origin.REPLACEMENTS[name]
        self.assertEqual(len(changes), 3)
        old, _ = changes[-1]
        raw = (self.source/name).read_bytes().replace(old.encode(), b'// changed fresh producer anchor')
        (self.source/name).write_bytes(raw)
        self.before[name] = sha(raw)
        with self.assertRaises(ValueError):
            origin.apply(self.source)
        for other in origin.SOURCE_FILES[:-1]:
            self.assertEqual(sha((self.source/other).read_bytes()), self.before[other])

    def test_reapplication_cannot_refresh_or_repair_a_prior_proof(self):
        self.applied()
        with self.assertRaises(ValueError):origin.apply(self.source)

    def test_coherent_legacy_after_source_and_proof_are_rejected(self):
        proof,helpers=self.applied();old=copy.deepcopy(proof);old['afterSha256']=dict(self.before)
        with self.assertRaises(ValueError):origin.validate_contract(old,self.before,helpers)

    def test_missing_extra_wrong_pin_and_wrong_helper_proofs_are_rejected(self):
        proof,helpers=self.applied()
        variants=[]
        for field in proof:
            bad=copy.deepcopy(proof);bad.pop(field);variants.append(bad)
        bad=copy.deepcopy(proof);bad['unexpected']=True;variants.append(bad)
        for field in ('beforeSha256','afterSha256'):
            bad=copy.deepcopy(proof);bad[field][origin.SOURCE_FILES[0]]='0'*64;variants.append(bad)
        bad=copy.deepcopy(proof);bad['helperSha256']='0'*64;variants.append(bad)
        for bad in variants:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):origin.validate_contract(bad,self.after,helpers)
        with self.assertRaises(ValueError):origin.validate_contract(proof,self.after,{origin.HELPER:'0'*64})
        missing=dict(self.after);missing.pop(origin.SOURCE_FILES[0])
        with self.assertRaises(ValueError):origin.validate_contract(proof,missing,helpers)

    def test_new_sixth_source_is_required_in_each_proof_and_compiled_inventory(self):
        name='third_party/rhwp/src/serializer/line_cache.rs';proof,helpers=self.applied()
        self.assertIn(name,proof['beforeSha256']);self.assertIn(name,proof['afterSha256'])
        for field in ('beforeSha256','afterSha256'):
            bad=copy.deepcopy(proof);bad[field].pop(name)
            with self.subTest(field=field),self.assertRaises(ValueError):origin.validate_contract(bad,self.after,helpers)
        for digest in (None,'0'*64):
            bad=dict(self.after)
            if digest is None:bad.pop(name)
            else:bad[name]=digest
            with self.subTest(digestKnown=digest is not None),self.assertRaises(ValueError):origin.validate_contract(proof,bad,helpers)

    def test_sixth_anchor_mutation_or_duplication_cannot_change_the_other_five(self):
        name='third_party/rhwp/src/serializer/line_cache.rs'
        old,_=origin.REPLACEMENTS[name][0]
        for raw in (b'// missing source-position boundary\n',(old+old).encode()):
            (self.source/name).write_bytes(raw);self.before[name]=sha(raw)
            with self.assertRaises(ValueError):origin.apply(self.source)
            for other in origin.SOURCE_FILES[:-1]:
                self.assertEqual(sha((self.source/other).read_bytes()),self.before[other])

class PinnedPrefixBoundaryTests(unittest.TestCase):
    CACHE='third_party/rhwp/src/serializer/line_cache.rs'
    RAW='c086890c5dd602226c883454e80a82d47de157ce7bd1c4b29d48d6e24668ea52'
    AFTER='ff7cc90c0dcf3b3a3e0d29fbff466cce2ee99847cc81c10410f0af8278c32fe2'
    BEFORE_LINE='        .filter(|positions| positions.len() == para.line_segs.len())\n'
    AFTER_LINE='        .filter(|positions| positions.len() == para.serializable_line_segs().len())\n'

    def cache(self):
        # A tracked public fixture keeps these checks mandatory in fresh CI;
        # preparation of .work or availability of Git objects is not required.
        raw=(ROOT/'tests/fixtures/rhwp-0.9.2-line_cache.rs').read_bytes()
        self.assertEqual(sha(raw),self.RAW)
        self.assertEqual(hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest(),
            'd277b0564e4a7aa47218edccc411e0091475e4e3')
        return raw

    def inverse(self,raw):
        # Admit only this one reviewed immutable c520 delta, never a new hash
        # or a generic replacement that could hide a changed body-frame guard.
        if sha(raw)!=self.AFTER or raw.count(self.AFTER_LINE.encode())!=1:
            raise ValueError('Unreviewed prefix boundary')
        raw=raw.replace(self.AFTER_LINE.encode(),self.BEFORE_LINE.encode(),1)
        if sha(raw)!=self.RAW:raise ValueError('Original c520 boundary was not restored')
        return raw

    def test_cached_public_fixture_requires_sha_and_blob_without_worktree_reads(self):
        import subprocess
        fixture=ROOT/'tests/fixtures/rhwp-0.9.2-line_cache.rs';raw=fixture.read_bytes();seen=[]
        def only_fixture(path):
            self.assertEqual(path,fixture,'The mandatory boundary cannot read mutable .work sources')
            seen.append(1);return raw
        with patch.object(Path,'read_bytes',only_fixture),patch.object(subprocess,'run',side_effect=AssertionError('Mandatory fixture checks cannot invoke Git')):
            self.assertEqual(self.cache(),raw)
        self.assertEqual(seen,[1])
        with patch.object(Path,'read_bytes',return_value=raw+b'\n'),self.assertRaises(AssertionError):self.cache()
        with patch.object(hashlib,'sha1') as blob:
            blob.return_value.hexdigest.return_value='0'*40
            with self.assertRaises(AssertionError):self.cache()

    def test_fixed_sixth_source_one_guard_inverse_restores_exact_c520_bytes(self):
        raw=self.cache();self.assertEqual(raw.count(self.BEFORE_LINE.encode()),1)
        self.assertEqual(origin.REPLACEMENTS[self.CACHE],((self.BEFORE_LINE,self.AFTER_LINE),))
        after=raw.replace(self.BEFORE_LINE.encode(),self.AFTER_LINE.encode(),1)
        self.assertEqual(sha(after),self.AFTER);self.assertEqual(self.inverse(after),raw)
        self.assertEqual(origin.INPUT_SOURCE_SHA256[self.CACHE],self.RAW)
        self.assertEqual(origin.OUTPUT_SOURCE_SHA256[self.CACHE],self.AFTER)
        self.assertIn(b'&& (!body_uses_source_frames || source_vertical_positions(para).is_some())',after)

    def test_exact_inverse_rejects_missing_duplicate_changed_guard_or_extra_source(self):
        raw=self.cache().replace(self.BEFORE_LINE.encode(),self.AFTER_LINE.encode(),1)
        for damaged in (raw.replace(self.AFTER_LINE.encode(),b''),
                raw.replace(self.AFTER_LINE.encode(),2*self.AFTER_LINE.encode()),
                raw.replace(self.AFTER_LINE.encode(),b'        .filter(|positions| true)\n'),
                raw.replace(b'!body_uses_source_frames',b'body_uses_source_frames'),
                raw+b'\n// unreviewed extra source\n'):
            with self.assertRaises(ValueError):self.inverse(damaged)

    def test_original_five_and_historical_pin_families_cannot_be_relabelled(self):
        def canonical(value):return sha(json.dumps(value,sort_keys=True,separators=(',',':')).encode())
        current=dict(origin.INPUT_SOURCE_SHA256);current.pop(self.CACHE)
        self.assertEqual(canonical(current),'0e3e3163c45efff77d981e0f43bf3457d9b52f331dadf0db3922486f946c3e91')
        current=dict(origin.OUTPUT_SOURCE_SHA256);current.pop(self.CACHE)
        current['third_party/rhwp/src/serializer/hwpx/section.rs']='361f58fdb930f072c731c4a746f56a2674f67087915459ce0d46f10d21400655'
        current['third_party/rhwp/src/serializer/hwpx/roundtrip/export_cache.rs']='4e44962d791b4df7e44241f30a7dc86ba3b401e2c96215f25ab647855eaaf9e7'
        self.assertEqual(canonical(current),'7e8c49613e9a170c85680b46ab57242df4eead6ed85018a329e062f72f1e595c')
        self.assertEqual(canonical(origin.RHWP_091_INPUT_SOURCE_SHA256),'b64bab05fd7ab475bb7a3a532348cddc5e749ac43d4fd594411c16429a178135')
        self.assertEqual(canonical(origin.RHWP_091_OUTPUT_SOURCE_SHA256),'eeb99e592f9fbacd712d3cefc51df9618db4d56e52dedbcf4f44bf8d38ce01af')

    def test_writer_and_independent_oracle_require_exact_owned_prefix(self):
        import hwpx_persistence_verification as policy
        for body in (origin._AFTER_2,origin._AFTER_3):
            self.assertEqual(body.count('v.len() == serializable_line_segs.len()'),2)
            self.assertNotIn('v.len() == para.line_segs.len()',body)
            self.assertNotIn('.min(',body)
        self.assertIn('positions.len() == serializable.len()',policy.LINE_CACHE_PROJECTION)
        self.assertNotIn('positions.len() == para.line_segs.len()',policy.LINE_CACHE_PROJECTION)
        self.assertIn('&& (!body_uses_source_frames || source_vpos.is_some())',policy.LINE_CACHE_PROJECTION)
        self.assertIn('can_serialize_hwpx_line_partition(para, body_uses_source_frames)',origin._AFTER_3)
        self.assertEqual(policy.OWNER_POLICY.count('v.len() == serializable_line_segs.len()'),1)


if __name__=='__main__':unittest.main()
