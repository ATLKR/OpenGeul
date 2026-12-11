"""Keep the existing Store command identities while using both real HOP locales."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import prepare_upstream as preparation


class StoreMenuLocalizationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.source = Path(temporary.name)
        self.paths = {}
        for language in ('ko', 'en'):
            target = self.source / f'apps/studio-host/src/hop-i18n/locales/{language}.ts'
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((ROOT / f'tests/fixtures/hop-0.5.6-locale-{language}.ts').read_bytes())
            self.paths[language] = target

    def test_both_real_catalogs_and_html_bind_the_existing_menu_commands(self):
        preparation.install_store_menu_translations(self.source)
        labels = {
            'ko': ('Store 업데이트 확인', 'Store 업데이트 자동 확인'),
            'en': ('Check for Store Updates', 'Check for Store Updates Automatically'),
        }
        for language, values in labels.items():
            text = self.paths[language].read_text()
            self.assertIn(f'"hop.menu.checkStoreUpdate": "{values[0]}"', text)
            self.assertIn(f'"hop.menu.autoCheckStoreUpdate": "{values[1]}"', text)
            self.assertEqual(hashlib.sha256(self.paths[language].read_bytes()).hexdigest(),
                             preparation.STORE_MENU_LOCALE_OUTPUT_SHA256[language])
        integration = json.loads((ROOT / 'overlay/store-update-integration.json').read_text())
        row = next(r for r in integration['replacements'] if r['file'] == 'apps/studio-host/index.html')
        self.assertIn('data-cmd="file:check-update"', row['new'])
        self.assertIn('data-cmd="file:auto-check-update" role="menuitemcheckbox" aria-checked="true"', row['new'])
        self.assertIn('data-i18n="hop.menu.checkStoreUpdate">Store 업데이트 확인', row['new'])
        self.assertIn('data-i18n="hop.menu.autoCheckStoreUpdate">Store 업데이트 자동 확인', row['new'])

    def test_foreign_catalog_and_reapplication_cannot_partially_modify_either_locale(self):
        original = {lang: p.read_bytes() for lang, p in self.paths.items()}
        self.paths['en'].write_bytes(original['en'] + b'// unreviewed drift\n')
        before = {lang: p.read_bytes() for lang, p in self.paths.items()}
        with self.assertRaises(ValueError):
            preparation.install_store_menu_translations(self.source)
        self.assertEqual({lang: p.read_bytes() for lang, p in self.paths.items()}, before)
        self.paths['en'].write_bytes(original['en'])
        preparation.install_store_menu_translations(self.source)
        after = {lang: p.read_bytes() for lang, p in self.paths.items()}
        with self.assertRaises(ValueError):
            preparation.install_store_menu_translations(self.source)
        self.assertEqual({lang: p.read_bytes() for lang, p in self.paths.items()}, after)


if __name__ == '__main__':
    unittest.main()
