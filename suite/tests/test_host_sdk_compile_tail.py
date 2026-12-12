"""One retained diagnostic sample, never a certification of a member or exit."""
import unittest
from unittest.mock import patch

if __package__:
    from .test_host_sdk_compile_boundary import diagnostic, observe, receipt, sample, sdk_definitions
else:
    from test_host_sdk_compile_boundary import diagnostic, observe, receipt, sample, sdk_definitions


def stalled(image=r'C:\Synthetic\vctip.exe'):
    raw = receipt()
    stage = raw['stages'][-1]
    stage['samples'][-1]['observedAt'] = 45.25
    stage['remainingMemberDiagnostic'] = item = diagnostic()
    item['triggerSample'] = dict(sample(), observedAt=20.0)
    item['members'][0]['image'] = image
    return raw


class CompileTailTests(unittest.TestCase):
    def observe(self, raw):
        _, module = sdk_definitions()
        original = observe(module, raw, TimeoutError())
        module._boundary_cache_tail(raw)
        tail = module._boundary_closed_tail()
        self.assertEqual(original, module.closed_cached_compile_boundary())
        self.assertEqual(original['naturalExitQualified'], 0)
        self.assertEqual(set(tail), {'schemaVersion', 'diagnosticOnly', 'authority', 'acceptanceEligible',
            'reportedPathCode', 'sampleKnown', 'firstActive', 'lastActive', 'elapsedMs'})
        self.assertTrue(all(type(v) is int for v in tail.values()))
        self.assertEqual((tail['authority'], tail['acceptanceEligible'], tail['diagnosticOnly']), (0, 0, 1))
        return tail

    def test_only_fixed_siblings_and_existing_separate_observations(self):
        for path, code in ((r'c:\SYNTHETIC\VCTIP.EXE', 1), (r'C:\Synthetic\mspdbsrv.exe', 2),
                           (r'C:\Windows\System32\conhost.exe', 3), (r'C:\Other\vctip.exe', 0),
                           (r'C:\Synthetic\sub\..\vctip.exe', 0), (r'C:\Synthetic\vctip.exe:alternate', 0)):
            tail = self.observe(stalled(path))
            self.assertEqual((tail['sampleKnown'], tail['reportedPathCode'], tail['elapsedMs'],
                              tail['firstActive'], tail['lastActive']), (1, code, 25250, 1, 1))

    def test_ambiguous_identity_malformed_sample_and_missing_cleanup_are_unknown(self):
        for category in ('scope', 'handle', 'census', 'extra', 'first', 'last', 'deadline', 'root', 'tools', 'member'):
            raw = stalled()
            stage = raw['stages'][-1]
            item = stage['remainingMemberDiagnostic']
            member = item['members'][0]
            if category == 'scope': member['membershipAfter']['inOwnedJob'] = False
            if category == 'handle': member['handleClosed'] = False
            if category == 'census': item['identityEnumerationComplete'] = False
            if category == 'extra': item['members'].append(dict(member))
            if category == 'first': item['triggerSample']['activeProcesses'] = True
            if category == 'last': stage['samples'][0]['observedAt'] = float('nan')
            if category == 'deadline': stage['samples'][0]['observedAt'] = 51.
            if category == 'root': item['triggerSample']['root']['waitResult'] = 258
            if category == 'tools': raw['compiler']['before']['link.exe']['path'] = r'D:\different\link.exe'
            if category == 'member': member['state']['waitResult'] = 0
            tail = self.observe(raw)
            self.assertEqual(sum(tail[k] for k in ('sampleKnown','reportedPathCode','elapsedMs','firstActive','lastActive')), 0, category)

    def test_capture_cannot_change_original_failure_or_leak_between_attempts(self):
        _, module = sdk_definitions()
        raw = stalled()
        original = observe(module, raw, TimeoutError())
        module._boundary_cache_tail(raw)
        raw['stages'][-1].clear()
        result = module._boundary_closed_tail()
        self.assertEqual(result['reportedPathCode'], 1)
        result['reportedPathCode'] = 5
        self.assertEqual(module._boundary_closed_tail()['reportedPathCode'], 1)
        with patch.object(module, '_boundary_tail', side_effect=KeyboardInterrupt):
            other = stalled()
            self.assertEqual(observe(module, other, TimeoutError()), original)
            module._boundary_cache_tail(other)
        self.assertEqual(module._boundary_closed_tail()['sampleKnown'], 0)
        other = receipt(0)
        observe(module, other, None)
        module._boundary_cache_tail(other)
        self.assertEqual(module._boundary_closed_tail()['sampleKnown'], 0)
