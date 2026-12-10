"""Synthetic selection routing; actual TSF authority belongs to the native adapter."""
from pathlib import Path
import json
import sys
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'e2e'))
import windows_ime as ime_module
from native_ime_cases import NativeImeCases
import native_tsf_profile_adapter as profile_module

HKL = 0x04120412


class Keyboard:
    def __init__(self, *, layout=HKL, layouts=None, returned=1):
        self.layout, self.installed = layout, [HKL] if layouts is None else layouts
        self.calls = []; self.binding = {'synthetic': True}
        def select(hwnd, message, zero, target, flags, timeout, result):
            self.calls.append((hwnd, message, zero, target, flags, timeout))
            self.layout = target
            return returned
        self.user = SimpleNamespace(SendMessageTimeoutW=select)
    def layouts(self): return self.installed
    def ready(self, **unused): return {'layout': self.layout, 'focus': 99}
    def send(self, keys, **options):
        self.calls.append((tuple(keys), options)); return {'synthetic': True}


class Attestor:
    def __init__(self, keyboard, *, error=None, observed=HKL):
        self.calls = 0; self.keyboard, self.error, self.observed = keyboard, error, observed
    def active_profile(self):
        self.calls += 1
        if self.error is not None: raise self.error
        return {'focus': {'layout': self.observed},
            'profile': {'layout': self.observed, 'profileBackend': 'native TSF active input thread'},
            'sourceQualified': False}


class TsfImeTests(unittest.TestCase):
    def subject(self, keyboard, attestor):
        implementation = getattr(ime_module, 'MicrosoftKoreanTsfIme', None)
        self.assertTrue(callable(implementation), 'Explicit native TSF backend is missing')
        return implementation(keyboard, attestor=attestor)

    def test_installed_selection_requires_a_fresh_actual_ack_even_when_hkl_is_already_korean(self):
        keyboard = Keyboard(); attestor = Attestor(keyboard)
        ime = self.subject(keyboard, attestor)
        profile = ime.select_installed_profile()
        self.assertEqual(profile['layout'], HKL); self.assertEqual(attestor.calls, 1)
        self.assertEqual(keyboard.calls, [])

    def test_official_selection_uses_only_the_unique_installed_layout_then_attests(self):
        keyboard = Keyboard(layout=0x04090409); attestor = Attestor(keyboard)
        profile = self.subject(keyboard, attestor).select_installed_profile()
        self.assertEqual(keyboard.calls, [(99, 0x50, 0, HKL, 0x3, 1000)])
        self.assertEqual(attestor.calls, 1); self.assertEqual(profile['layout'], HKL)

    def test_missing_duplicate_foreign_or_untyped_layout_inventory_never_requests_selection(self):
        for layouts in ([], [0x04090409], [HKL, HKL], [HKL, 0x12340412], [True], [str(HKL)]):
            with self.subTest(count=len(layouts)):
                keyboard = Keyboard(layouts=layouts); attestor = Attestor(keyboard)
                with self.assertRaises(AssertionError): self.subject(keyboard, attestor).select_installed_profile()
                self.assertEqual(keyboard.calls, []); self.assertEqual(attestor.calls, 0)

    def test_selection_failure_cannot_be_replaced_by_an_active_profile(self):
        keyboard = Keyboard(layout=0x04090409, returned=0); attestor = Attestor(keyboard)
        with self.assertRaises(OSError): self.subject(keyboard, attestor).select_installed_profile()
        self.assertEqual(attestor.calls, 0)

    def test_native_failure_never_falls_back_to_imm_or_prerequisites(self):
        primary = RuntimeError(); keyboard = Keyboard(); attestor = Attestor(keyboard, error=primary)
        with self.assertRaises(RuntimeError) as caught:
            self.subject(keyboard, attestor).select_installed_profile()
        self.assertIs(caught.exception, primary); self.assertEqual(attestor.calls, 1)

    def test_another_active_hkl_cannot_satisfy_the_requested_selection(self):
        keyboard = Keyboard(); attestor = Attestor(keyboard, observed=0x12340412)
        with self.assertRaises(AssertionError): self.subject(keyboard, attestor).select_installed_profile()

    def test_active_profile_is_the_adapter_result_without_a_late_keyboard_query(self):
        keyboard = Keyboard(); attestor = Attestor(keyboard)
        ime = self.subject(keyboard, attestor)
        keyboard.ready = lambda **unused: (_ for _ in ()).throw(AssertionError('Late query'))
        profile = ime.active_profile()
        self.assertEqual(profile['profile']['layout'], HKL); self.assertEqual(attestor.calls, 1)
        self.assertEqual(keyboard.calls, [])

    def test_genuine_hangul_key_path_is_shared_with_the_original_imm_backend(self):
        keyboard = Keyboard(); ime = self.subject(keyboard, Attestor(keyboard))
        receipt = ime.toggle_mode()
        self.assertEqual(keyboard.calls, [(('HANGUL',), {'language': 0x0412})])
        self.assertIs(receipt['modeResultVerified'], False)
        self.assertIs(ime_module.MicrosoftKoreanTsfIme.toggle_mode, ime_module.MicrosoftKoreanIme.toggle_mode)

    def test_real_native_case_explicitly_selects_tsf_in_all_three_document_phases(self):
        source=(ROOT/'e2e/native_ime_cases.py').read_text()
        self.assertEqual(source.count('ime=MicrosoftKoreanTsfIme(keyboard)'),3)
        self.assertNotIn('ime=MicrosoftKoreanIme(keyboard)',source)


class TsfFailureArtifactTests(unittest.TestCase):
    class Harness(NativeImeCases):
        def __init__(self, folder): self.folder=Path(folder)

    def subject(self, *, layouts=None, stale=False):
        keyboard=Keyboard(layouts=layouts)
        primary=RuntimeError('SYNTHETIC_PRIVATE_ERROR')
        class ObservedAttestor:
            def active_profile(self):
                token,unused=self._failure_observation
                row=profile_module.failure_observation_empty();row['stageCode']=7;row['failureCode']=7
                self._failure_observation=(object() if stale else token,row)
                raise primary
        attestor=ObservedAttestor()
        return ime_module.MicrosoftKoreanTsfIme(keyboard,attestor=attestor),primary

    def test_real_case_writes_separate_bounded_numeric_tsf_artifact_and_preserves_primary(self):
        for phase in (1,2):
            with self.subTest(phase=phase),tempfile.TemporaryDirectory() as folder:
                ime,primary=self.subject()
                with self.assertRaises(RuntimeError) as caught:self.Harness(folder)._ime_profile_call(ime,phase)
                self.assertIs(caught.exception,primary)
                raw=(Path(folder)/'tsf-profile-failure.numeric.json').read_bytes()
                self.assertLessEqual(len(raw),4096);self.assertNotIn(b'PRIVATE',raw)
                row=json.loads(raw);self.assertEqual((row['phaseCode'],row['stageCode']),(phase,7))
                self.assertEqual((row['sourceQualified'],row['acceptanceEligible']),(0,0))
                self.assertFalse((Path(folder)/'ime-profile-failure.numeric.json').exists())

    def test_pre_adapter_failure_cannot_reuse_a_previous_native_record(self):
        with tempfile.TemporaryDirectory() as folder:
            ime,unused=self.subject(layouts=[])
            previous=profile_module.failure_observation_empty();previous['stageCode']=9
            ime.attestor._failure_observation=(object(),previous)
            with self.assertRaises(AssertionError):self.Harness(folder)._ime_profile_call(ime,1)
            row=json.loads((Path(folder)/'tsf-profile-failure.numeric.json').read_bytes())
            self.assertEqual((row['phaseCode'],row['stageCode'],row['knownMask']),(1,0,0))

    def test_stale_native_token_and_wrong_phase_never_emit_or_replace_primary(self):
        with tempfile.TemporaryDirectory() as folder:
            ime,primary=self.subject(stale=True)
            with self.assertRaises(RuntimeError) as caught:self.Harness(folder)._ime_profile_call(ime,2)
            self.assertIs(caught.exception,primary)
            self.assertFalse((Path(folder)/'tsf-profile-failure.numeric.json').exists())
        ime,unused=self.subject();token=object();ime.begin_profile_observation(token,1)
        with self.assertRaises(ValueError):ime.profile_failure_packet(token,2)
        with self.assertRaises(ValueError):ime.profile_failure_packet(object(),1)

    def test_artifact_is_exclusive_and_writer_fault_never_changes_the_primary(self):
        with tempfile.TemporaryDirectory() as folder:
            target=Path(folder)/'tsf-profile-failure.numeric.json';target.write_bytes(b'first')
            ime,primary=self.subject()
            with self.assertRaises(RuntimeError) as caught:self.Harness(folder)._ime_profile_call(ime,2)
            self.assertIs(caught.exception,primary);self.assertEqual(target.read_bytes(),b'first')

    def test_success_writes_no_failure_packet(self):
        keyboard=Keyboard();ime=ime_module.MicrosoftKoreanTsfIme(keyboard,attestor=Attestor(keyboard))
        with tempfile.TemporaryDirectory() as folder:
            self.Harness(folder)._ime_profile_call(ime,2)
            self.assertEqual(list(Path(folder).iterdir()),[])


if __name__ == '__main__': unittest.main()
