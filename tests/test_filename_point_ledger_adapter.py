"""Exact new diagnostic removal before the unchanged historic byte ledgers."""
from copy import deepcopy
import hashlib
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tests'))
import test_clipboard_callback_observation as ledger

BASE={'native_document_windows.py':'44e6a1da5f4e55fd22c4c9821fddda8ac4b502435c663c4206b15706293844cb',
    'native_document_policy.py':'c97769f7ea5eb4bb9f94ba294243707511b36873983e5bc5928e921e66c9d572'}
POST={'native_document_windows.py':'8d1f9d93175ca576a9aa5461dae57a837043dced4bf3f5520f19c12173bba76a',
    'native_document_policy.py':'dcf8524668a96dc73217d40ae33997b9973f3801bbfaa42cc2b7c11f52f6bf5b'}

def sha(raw):return hashlib.sha256(raw).hexdigest()


class FilenamePointLedgerAdapterTests(unittest.TestCase):
    def live(self,name):return(ROOT/'e2e'/name).read_bytes()

    def test_live_new_delta_is_required_and_restores_exact_git8a_before_old_chain(self):
        for name in BASE:
            raw=self.live(name);self.assertEqual(sha(raw),POST[name])
            baseline=ledger.without_reviewed_filename_point_failure_delta(name,raw)
            self.assertEqual(sha(baseline),BASE[name])
            with self.assertRaises(ValueError):ledger.without_reviewed_filename_point_failure_delta(name,baseline)
            old=ledger.without_reviewed_filename_point_foreground(name,baseline)
            self.assertEqual(old,ledger.without_reviewed_filename_point_foreground(name,raw))
            self.assertEqual(ledger.FILENAME_POINT_FOREGROUND_INVERSE[name]['afterSha256'],BASE[name])

    def test_missing_duplicate_partial_or_changed_new_block_rejects(self):
        for name in BASE:
            raw=self.live(name);row=ledger.FILENAME_POINT_FAILURE_DELTA_INVERSE[name]
            begin=row['begin'].encode();end=row['end'].encode()
            first=raw.index(begin);last=raw.index(end,first)+len(end);block=raw[first:last]
            variants=(raw[:first]+raw[last:],raw[:first]+block+block+raw[last:],
                raw.replace(begin,b'',1),raw.replace(end,b'',1),raw.replace(block,block+b'\n',1),
                raw.replace(block,block.replace(b'\n',b' \n',1),1))
            for index,changed in enumerate(variants):
                with self.subTest(file=name,mutation=index),self.assertRaises(ValueError):
                    ledger.without_reviewed_filename_point_failure_delta(name,changed)

    def test_unreviewed_outer_bytes_reach_no_accepted_baseline(self):
        for name in BASE:
            raw=self.live(name)
            for changed in(raw+b'\n',b'\n'+raw):
                with self.assertRaises(ValueError):ledger.without_reviewed_filename_point_failure_delta(name,changed)
                with self.assertRaises(ValueError):ledger.without_reviewed_filename_point_foreground(name,changed)
            baseline=ledger.without_reviewed_filename_point_failure_delta(name,raw)
            with self.assertRaises(ValueError):ledger.without_reviewed_filename_point_foreground(name,baseline+b'\n')

    def test_markerless_history_remains_owned_by_the_old_immutable_hashes(self):
        for name in BASE:
            baseline=ledger.without_reviewed_filename_point_failure_delta(name,self.live(name))
            self.assertIs(ledger._normalize_reviewed_filename_point_failure_delta(name,baseline),baseline)
            previous=ledger.without_reviewed_filename_point_foreground(name,baseline)
            self.assertIs(ledger.without_reviewed_filename_point_foreground(name,previous),previous)
            with self.assertRaises(ValueError):ledger.without_reviewed_filename_point_foreground(name,previous+b'\n')

    def test_old_ledger_still_rejects_drift_even_if_new_inverse_pins_are_forged(self):
        for name in BASE:
            raw=self.live(name);baseline=ledger.without_reviewed_filename_point_failure_delta(name,raw)
            row=deepcopy(ledger.FILENAME_POINT_FAILURE_DELTA_INVERSE[name])
            changed=raw+b'\n';restored=baseline+b'\n'
            row.update(afterBytes=len(changed),afterSha256=sha(changed),beforeBytes=len(restored),beforeSha256=sha(restored))
            with patch.dict(ledger.FILENAME_POINT_FAILURE_DELTA_INVERSE,{name:row}):
                self.assertEqual(ledger.without_reviewed_filename_point_failure_delta(name,changed),restored)
                with self.assertRaises(ValueError):ledger.without_reviewed_filename_point_foreground(name,changed)
            self.assertEqual(ledger.FILENAME_POINT_FOREGROUND_INVERSE[name]['afterSha256'],BASE[name])

    def test_removing_both_markers_without_removing_body_cannot_bypass_old_ledger(self):
        for name in BASE:
            raw=self.live(name);row=ledger.FILENAME_POINT_FAILURE_DELTA_INVERSE[name]
            changed=raw.replace(row['begin'].encode(),b'',1).replace(row['end'].encode(),b'',1)
            with self.assertRaises(ValueError):ledger.without_reviewed_filename_point_foreground(name,changed)

    def test_nonowned_routes_are_identical_and_bad_types_never_coerce(self):
        marker=b'SYNTHETIC_NONOWNED'
        self.assertIs(ledger.without_reviewed_filename_point_failure_delta('driver.py',marker),marker)
        self.assertIs(ledger._normalize_reviewed_filename_point_failure_delta('driver.py',marker),marker)
        for name in BASE:
            for value in(None,bytearray(self.live(name)),self.live(name).decode()):
                with self.assertRaises(ValueError):ledger.without_reviewed_filename_point_failure_delta(name,value)


if __name__=='__main__':unittest.main()
