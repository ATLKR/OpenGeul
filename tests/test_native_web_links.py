"""Keep HOP's strict URI admission while using the Windows OS activation shim."""
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import prepare_upstream


class NativeWebLinksTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.source = Path(self.temporary.name)
        self.path = self.source / 'apps/desktop/src-tauri/src/web_links.rs'
        self.path.parent.mkdir(parents=True)
        self.raw = (ROOT / 'tests/fixtures/hop-0.5.6-web-links.rs').read_bytes()
        self.path.write_bytes(self.raw)

    def test_fixed_source_keeps_uri_admission_error_translation_and_nonwindows_detached_open(self):
        prepare_upstream.install_native_web_links(self.source)
        after = self.path.read_text()
        original = self.raw.decode()
        self.assertEqual(after.split('#[tauri::command]')[0], original.split('#[tauri::command]')[0])
        self.assertEqual(after.split('#[cfg(test)]')[1], original.split('#[cfg(test)]')[1])
        self.assertIn('#[cfg(windows)]\n    let result = open::that(url.as_str());', after)
        self.assertIn('#[cfg(not(windows))]\n    let result = open::that_detached(url.as_str());', after)
        self.assertIn('result.map_err(|_| crate::ui_text::text("link.openFailed").to_string())', after)
        self.assertNotIn('std::thread', after)
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).hexdigest(),
                         prepare_upstream.NATIVE_WEB_LINKS_OUTPUT_SHA256)

    def test_foreign_duplicate_reapplication_and_unsupported_uri_changes_reject_without_write(self):
        for changed in (self.raw + b'// foreign change\n',
                        self.raw.replace(b'"http" | "https"', b'"http" | "https" | "file"'),
                        self.raw.replace(b'open::that_detached(url.as_str())',
                                         b'open::that_detached(url.as_str()); open::that_detached(url.as_str())')):
            self.path.write_bytes(changed)
            with self.assertRaises(ValueError):prepare_upstream.install_native_web_links(self.source)
            self.assertEqual(self.path.read_bytes(), changed)
        self.path.write_bytes(self.raw)
        prepare_upstream.install_native_web_links(self.source)
        after = self.path.read_bytes()
        with self.assertRaises(ValueError):prepare_upstream.install_native_web_links(self.source)
        self.assertEqual(self.path.read_bytes(), after)


if __name__ == '__main__': unittest.main()
