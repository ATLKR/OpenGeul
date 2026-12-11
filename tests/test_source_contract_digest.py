"""Source identity retains its original canonical hash inside transport bounds."""
import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import windows_components as components


def large_contract():
    return {'coreSourceFiles':{f'src/owned-{index:04}.rs':'a'*64 for index in range(5800)}}


class SourceContractDigestTests(unittest.TestCase):
    def test_existing_unicode_order_and_final_newline_identity_is_unchanged(self):
        value={'z':['한글😀',{'b':'β','a':'\n'}],'a':17}
        pretty=(json.dumps(value,sort_keys=True,indent=2)+'\n').encode()
        expected=hashlib.sha256(pretty).hexdigest()
        self.assertEqual(components.source_contract_sha256(value),expected)
        self.assertEqual(components.source_contract_sha256(dict(reversed(tuple(value.items())))),expected)
        self.assertEqual(components.encoded(value),pretty)
        self.assertNotEqual(expected,hashlib.sha256(pretty[:-1]).hexdigest())

    def test_compact_bounded_contract_keeps_pretty_hash_above_pretty_transport_cap(self):
        value=large_contract();pretty=(json.dumps(value,sort_keys=True,indent=2)+'\n').encode()
        compact=components.encoded(value,compact=True)
        self.assertGreater(len(pretty),components.MAX_METADATA)
        self.assertLessEqual(len(compact),components.MAX_METADATA)
        with self.assertRaisesRegex(ValueError,'metadata exceeds cap'):components.encoded(value)
        self.assertEqual(components.source_contract_sha256(value),hashlib.sha256(pretty).hexdigest())
        self.assertNotEqual(components.source_contract_sha256(value),hashlib.sha256(compact).hexdigest())

    def test_compact_over_cap_still_rejects_before_hash_work(self):
        value={'owned':'x'*components.MAX_METADATA}
        with self.assertRaisesRegex(ValueError,'metadata exceeds cap'):components.encoded(value,compact=True)
        with patch.object(components.hashlib,'sha256',side_effect=AssertionError('Hash must not start before bounds')):
            with self.assertRaisesRegex(ValueError,'metadata exceeds cap'):components.source_contract_sha256(value)


if __name__=='__main__':unittest.main()
