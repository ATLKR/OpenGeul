"""Pinned host print transformation guards; actual entry runs in tests/hop."""
import copy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import desktop_print_profile as printing


class DesktopPrintProfileTests(unittest.TestCase):
    def setUp(self):
        helper = printing.digest((ROOT / printing.HELPER).read_bytes())
        self.proof = {'beforeSha256': dict(printing.INPUT_SOURCE_SHA256),
                      'afterSha256': dict(printing.OUTPUT_SOURCE_SHA256), 'helperSha256': helper}
        self.helpers = {printing.HELPER: helper}

    def test_exact_host_inputs_and_distinct_outputs_are_pinned(self):
        self.assertEqual(printing.SOURCE_FILES, (printing.DIALOG, printing.HOST_TEST))
        self.assertEqual(printing.HOP_053_INPUT_SOURCE_SHA256, {
            printing.DIALOG: 'c4647c50c70ed2e483dfff9d055fcb099ed5a2732580bec9c0cfa76ada0ba35b',
            printing.HOST_TEST: 'd8e0f06e1e6765689eab870dd4dc2675adabda79b2155d02c5749c6ac270a890'})
        self.assertEqual(printing.INPUT_SOURCE_SHA256, {'apps/studio-host/src/ui/print-dialog.ts': '80868c3721d43ed84912c36abbb81183c5e653ddda53d889c37c79907cd4ea2c',
 'apps/studio-host/src/ui/print-dialog.test.ts': 'e23d09a367842ef64c6f8fe28f6ff874ef787734065690dfc9d4207db11af5f1'})
        self.assertTrue(all(printing.INPUT_SOURCE_SHA256[name] != printing.OUTPUT_SOURCE_SHA256[name]
                            for name in printing.SOURCE_FILES))
        printing.validate_contract(self.proof, printing.OUTPUT_SOURCE_SHA256, self.helpers)

    def test_unknown_tampered_and_already_prepared_source_are_rejected(self):
        for name in printing.SOURCE_FILES:
            for raw in (b'', b'owned source\n', printing.REPLACEMENTS[name][0][0].encode()):
                with self.subTest(name=name, raw=raw), self.assertRaisesRegex(ValueError, 'input changed'):
                    printing.transformed_source(name, raw)
        with self.assertRaises(ValueError):
            printing.transformed_source('unknown.ts', b'')

    def test_missing_and_duplicate_anchors_are_rejected_even_with_matching_input_digest(self):
        for name in printing.SOURCE_FILES:
            for count_change in (-1, 1):
                steps = printing.REPLACEMENTS[name]
                raw = '\n'.join(old for old, _, count in steps for _ in range(count + count_change)).encode()
                with patch.dict(printing.INPUT_SOURCE_SHA256, {name: printing.digest(raw)}):
                    with self.assertRaisesRegex(ValueError, 'anchor count changed'):
                        printing.transformed_source(name, raw)

    def test_unreviewed_output_is_rejected_after_all_anchors_match(self):
        name = printing.DIALOG
        raw = '\n'.join(old for old, _, count in printing.REPLACEMENTS[name] for _ in range(count)).encode()
        with patch.dict(printing.INPUT_SOURCE_SHA256, {name: printing.digest(raw)}):
            with self.assertRaisesRegex(ValueError, 'output changed'):
                printing.transformed_source(name, raw)

    def test_later_file_failure_cannot_write_first_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            for name in printing.SOURCE_FILES:
                path = source / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'owned source\n')
            with patch.object(printing, 'transformed_source', side_effect=[b'prepared\n', ValueError('later failure')]):
                with self.assertRaisesRegex(ValueError, 'later failure'):
                    printing.apply(source)
            self.assertTrue(all((source / name).read_bytes() == b'owned source\n' for name in printing.SOURCE_FILES))

    def test_missing_tampered_and_symlink_inputs_are_not_overwritten(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            path = source / printing.DIALOG
            with self.assertRaisesRegex(ValueError, 'regular'):
                printing.apply(source)
            path.parent.mkdir(parents=True)
            path.write_bytes(b'owned source\n')
            with self.assertRaisesRegex(ValueError, 'input changed'):
                printing.apply(source)
            self.assertEqual(path.read_bytes(), b'owned source\n')
            target = source / 'owned.ts'
            path.rename(target)
            path.symlink_to(target)
            with self.assertRaisesRegex(ValueError, 'regular'):
                printing.apply(source)
            self.assertEqual(target.read_bytes(), b'owned source\n')

    def test_each_prepared_file_and_current_helper_are_required(self):
        for name in printing.SOURCE_FILES:
            files = dict(printing.OUTPUT_SOURCE_SHA256)
            files.pop(name)
            with self.assertRaisesRegex(ValueError, 'prepared'):
                printing.validate_contract(self.proof, files, self.helpers)
            files[name] = '0' * 64
            with self.assertRaisesRegex(ValueError, 'prepared'):
                printing.validate_contract(self.proof, files, self.helpers)
        with self.assertRaisesRegex(ValueError, 'helper'):
            printing.validate_contract(self.proof, printing.OUTPUT_SOURCE_SHA256, {})

    def test_missing_extra_and_coordinated_forged_proofs_are_rejected(self):
        for key in self.proof:
            proof = copy.deepcopy(self.proof)
            proof.pop(key)
            with self.assertRaises(ValueError):
                printing.validate_contract(proof, printing.OUTPUT_SOURCE_SHA256, self.helpers)
        with self.assertRaises(ValueError):
            printing.validate_contract({**self.proof, 'extra': True}, printing.OUTPUT_SOURCE_SHA256, self.helpers)
        for field in ('beforeSha256', 'afterSha256'):
            proof = copy.deepcopy(self.proof)
            proof[field][printing.DIALOG] = '0' * 64
            with self.assertRaisesRegex(ValueError, 'reviewed'):
                printing.validate_contract(proof, {printing.DIALOG: '0' * 64}, self.helpers)
        proof = {**self.proof, 'helperSha256': '0' * 64}
        with self.assertRaisesRegex(ValueError, 'helper'):
            printing.validate_contract(proof, printing.OUTPUT_SOURCE_SHA256, {printing.HELPER: '0' * 64})


if __name__ == '__main__':
    unittest.main(verbosity=2)
