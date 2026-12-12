"""Exercise the exact public 0.9.2 native PDF source policy before compilation."""
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import prepare_upstream as policy


class NativePdfPolicySourceTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        self.source=Path(temporary.name)
        self.path=self.source/'third_party/rhwp/src/renderer/pdf.rs'
        self.path.parent.mkdir(parents=True)
        self.raw=(ROOT/'tests/fixtures/rhwp-0.9.2-pdf.rs').read_bytes()
        self.path.write_bytes(self.raw)

    def test_reported_pages_fail_closed_and_both_direct_entries_preserve_the_font_gate(self):
        policy.install_pdf_policy(self.source)
        text=self.path.read_text()
        wrapper=text.split('pub fn layer_trees_to_pdf_with_annotations(',1)[1].split('\n}',1)[0]
        sink=text.split('pub(crate) fn write_layer_trees_pdf_with_annotations(',1)[1].split('\n}',1)[0]
        self.assertIn('opengeul_pdf_guard::reject_direct_export()?;',wrapper)
        self.assertIn('opengeul_pdf_guard::reject_direct_export()',sink)
        self.assertLess(sink.index('opengeul_pdf_guard::reject_direct_export()'),sink.index('let DirectPdfNavigation'))
        self.assertIn('DirectPdfFailure::new(DirectPdfFailureStage::Preflight, error)',sink)
        self.assertIn('return Err(opengeul_pdf_guard::incomplete_page_error(page_index));',text)
        self.assertNotIn('            continue;\n        };\n        page_reports.push(SvgPdfPageReport',text)
        self.assertIn('    opengeul_pdf_guard::enforce(&mut fontdb, svg_pages)?;',text)
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).hexdigest(),policy.NATIVE_PDF_POLICY_OUTPUT_SHA256)

    def test_unknown_and_reapplied_complete_source_cannot_be_partially_written(self):
        raw=self.raw+b'// unreviewed drift\n';self.path.write_bytes(raw)
        with self.assertRaises(ValueError):policy.install_pdf_policy(self.source)
        self.assertEqual(self.path.read_bytes(),raw)
        self.path.write_bytes(self.raw);policy.install_pdf_policy(self.source);after=self.path.read_bytes()
        with self.assertRaises(ValueError):policy.install_pdf_policy(self.source)
        self.assertEqual(self.path.read_bytes(),after)


if __name__=='__main__':unittest.main()
