"""Portable wire checks; only Windows runs the compiled SDK/provider fixture."""
import ctypes
import re
import sys
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
E2E = ROOT / 'suite/e2e'
HEADER = E2E / 'native_uia_sdk_protocol.h'
CORE = E2E / 'native_uia_sdk.cpp'
FIXTURE = ROOT / 'suite/tests/native_uia_sdk_fixture.cpp'

ABI = ('magic version wireBytes machine pointerBytes hresultBytes boolBytes longBytes '
       'compareWireBytes runtimeWireBytes idlIntegerBytes reserved').split()
COMPARE = ('magic version wireBytes machine attempted returned hresultKnown hresultBits '
           'boolKnown boolBits reserved').split()
RUNTIME = ('magic version wireBytes machine attempted returned hresultKnown hresultBits '
    'arrayPointerKnown arrayPresent dimensionsKnown dimensions vartypeAttempted vartypeHresultKnown '
    'vartypeHresultBits vartype elementSizeKnown elementSize lowerAttempted lowerHresultKnown '
    'lowerHresultBits lowerBound upperAttempted upperHresultKnown upperHresultBits upperBound '
    'countKnown count copiedCount elementHresultKnown elementHresultBits elementFailedIndexPlus1 '
    'destroyAttempted destroyHresultKnown destroyHresultBits shapeAccepted reserved values').split()


def wire(name):
    source = HEADER.read_text(encoding='utf-8')
    found = re.search(r'\bstruct\s+' + name + r'\s*\{([^}]+)\};', source, re.S)
    if found is None: raise AssertionError('The fixed SDK wire declaration is missing')
    body = re.sub(r'//[^\n]*', '', found[1])
    entries = re.findall(r'std::(u?int32_t)\s+(\w+)\s*(?:\[(\d+)\])?\s*;', body)
    residue = re.sub(r'std::u?int32_t\s+\w+\s*(?:\[\d+\])?\s*;', '', body)
    if residue.strip(): raise AssertionError('The SDK wire contains an unreviewed field type')
    fields = []
    for kind, field, count in entries:
        primitive = ctypes.c_uint32 if kind == 'uint32_t' else ctypes.c_int32
        fields.append((field, primitive * int(count) if count else primitive))
    return type(name, (ctypes.LittleEndianStructure,), {'_pack_': 4, '_fields_': fields})


class SdkWireContractTests(unittest.TestCase):
    def test_fixed_wire_sizes_order_signed_fields_and_offsets(self):
        self.assertTrue(HEADER.is_file(), 'Missing fixed SDK protocol source')
        for name, names, size in (('AbiWire', ABI, 64), ('CompareWire', COMPARE, 64),
                                  ('RuntimeWire', RUNTIME, 416)):
            with self.subTest(wire=name):
                kind = wire(name)
                self.assertEqual([key for key, field in kind._fields_], names)
                self.assertEqual(ctypes.sizeof(kind), size)
                self.assertEqual(ctypes.alignment(kind), 4)
        runtime = wire('RuntimeWire')
        self.assertEqual(runtime.lowerBound.offset, 84)
        self.assertEqual(runtime.upperBound.offset, 100)
        self.assertEqual(runtime.values.offset, 160)
        value = runtime()
        value.lowerBound = -1; value.upperBound = -2147483648
        value.values[0] = -2147483648; value.values[63] = 2147483647
        raw = bytes(value)
        self.assertEqual(raw[84:88], b'\xff\xff\xff\xff')
        self.assertEqual(raw[100:104], b'\x00\x00\x00\x80')
        self.assertEqual(raw[160:164], b'\x00\x00\x00\x80')
        self.assertEqual(raw[412:416], b'\xff\xff\xff\x7f')
        self.assertEqual(bytes(wire('CompareWire')())[40:], bytes(24))
        self.assertEqual(bytes(wire('AbiWire')())[44:], bytes(20))

    def test_core_has_one_sdk_call_per_operation_and_no_com_ownership_or_thread_changes(self):
        self.assertTrue(CORE.is_file(), 'Missing direct Windows SDK implementation')
        source = CORE.read_text(encoding='utf-8')
        self.assertEqual(len(re.findall(r'->\s*CompareElements\s*\(', source)), 1)
        self.assertEqual(len(re.findall(r'->\s*GetRuntimeId\s*\(', source)), 1)
        self.assertEqual(len(re.findall(r'\bSafeArrayDestroy\s*\(', source)), 1)
        forbidden = (r'\bQueryInterface\s*\(', r'->\s*AddRef\s*\(', r'->\s*Release\s*\(',
            r'\bCoInitialize\w*\s*\(', r'\bCoUninitialize\s*\(', r'\bCreateThread\s*\(',
            r'\bGetProcAddress\s*\(', r'\breinterpret_cast\s*<', r'\bSafeArrayUnlock\s*\(')
        for expression in forbidden:
            with self.subTest(expression=expression): self.assertNotRegex(source, expression)

    def test_windows_fixture_uses_sdk_named_interfaces_and_declares_its_synthetic_scope(self):
        self.assertTrue(FIXTURE.is_file(), 'Missing Windows SDK fixture')
        source = FIXTURE.read_text(encoding='utf-8')
        self.assertIn('IUIAutomationVtbl', source)
        self.assertIn('IUIAutomationElementVtbl', source)
        self.assertIn('.CompareElements', source)
        self.assertIn('.GetRuntimeId', source)
        self.assertNotRegex(source, r'\bCoInitialize\w*\s*\(')
        self.assertNotIn('GetEnvironmentVariable', source)
        self.assertNotIn('GetCommandLine', source)


@unittest.skipUnless(sys.platform == 'win32', 'Actual Windows SDK/MSVC fixture is Windows-only')
class CompiledWindowsSdkFixtureTests(unittest.TestCase):
    def test_compiled_sdk_fixture_checks_actual_safearray_prefix_and_borrowed_interfaces(self):
        sys.path.insert(0, str(E2E))
        from native_uia_sdk_preparation import prepare_fixture
        with tempfile.TemporaryDirectory() as temporary:
            receipt = prepare_fixture(Path(temporary) / 'sdk-fixture')
        row = receipt['fixture']
        self.assertIs(type(row), dict)
        self.assertEqual(set(row), {'schemaVersion', 'checks', 'failures'})
        self.assertTrue(all(type(value) is int for value in row.values()))
        self.assertEqual((row['schemaVersion'], row['failures']), (1, 0))
        self.assertGreaterEqual(row['checks'], 80)


if __name__ == '__main__': unittest.main()
