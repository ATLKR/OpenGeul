"""Real unittest runner regressions using only synthetic cases and messages."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import time
import unittest
from unittest import mock

BASE=Path(__file__).resolve().parents[1]


def runner_module():
    with mock.patch.object(sys,'path',[str(BASE/'e2e'),*sys.path]):
        spec=importlib.util.spec_from_file_location('fixed_e2e_subtest_runner',BASE/'e2e/run.py')
        value=importlib.util.module_from_spec(spec);spec.loader.exec_module(value)
    return value


class SubtestEvidenceTests(unittest.TestCase):
    def run_cases(self,case,*names,failfast=False):
        module=runner_module();stream=io.StringIO()
        suite=unittest.TestSuite(case(name)for name in names)
        result=unittest.TextTestRunner(stream=stream,resultclass=module.EvidenceResult,
            verbosity=2,failfast=failfast).run(suite)
        self.assertEqual(len(result.records),result.testsRun)
        return result,stream.getvalue()

    def test_assertion_subtest_retains_parent_failure_traceback(self):
        class Case(unittest.TestCase):
            def test_case(self):
                self.supported_checks={'synthetic-paste':True}
                with self.subTest(transport='menu'):
                    self.fail('SYNTHETIC_FIRST_ASSERTION')
        result,output=self.run_cases(Case,'test_case')
        self.assertEqual((result.testsRun,len(result.failures),len(result.errors)),(1,1,0))
        self.assertFalse(result.wasSuccessful());record=result.records[0]
        self.assertEqual((record['test'],record['status'],record['checks']),
            (Case('test_case').id(),'failed',{'synthetic-paste':True}))
        self.assertIn('SYNTHETIC_FIRST_ASSERTION',record['message'])
        self.assertIn('Traceback (most recent call last):',record['message'])
        self.assertNotIn('No result recorded',record['message'])
        self.assertIn('FAIL',output)

    def test_error_subtest_retains_parent_error_traceback(self):
        class Case(unittest.TestCase):
            def test_case(self):
                with self.subTest(transport='keyboard'):
                    raise ValueError('SYNTHETIC_FIRST_ERROR')
        result,output=self.run_cases(Case,'test_case')
        self.assertEqual((result.testsRun,len(result.failures),len(result.errors)),(1,0,1))
        self.assertEqual(result.records[0]['status'],'error')
        self.assertIn('ValueError: SYNTHETIC_FIRST_ERROR',result.records[0]['message'])
        self.assertNotIn('No result recorded',result.records[0]['message'])
        self.assertFalse(result.wasSuccessful());self.assertIn('ERROR',output)

    def test_multiple_problems_and_later_success_keep_all_causes_and_error_severity(self):
        class Case(unittest.TestCase):
            def test_case(self):
                for kind in('assert-first','error','assert-last','pass'):
                    with self.subTest(kind=kind):
                        if kind=='error':raise ValueError('SYNTHETIC_MIDDLE_ERROR')
                        if kind.startswith('assert'):self.fail('SYNTHETIC_'+kind)
        result,_=self.run_cases(Case,'test_case')
        self.assertEqual((result.testsRun,len(result.failures),len(result.errors)),(1,2,1))
        record=result.records[0];self.assertEqual(record['status'],'error')
        first=record['message'].index('SYNTHETIC_assert-first')
        middle=record['message'].index('SYNTHETIC_MIDDLE_ERROR')
        last=record['message'].index('SYNTHETIC_assert-last')
        self.assertLess(first,middle);self.assertLess(middle,last)

    def test_all_passing_subtests_are_one_successful_parent(self):
        class Case(unittest.TestCase):
            def test_case(self):
                for transport in('menu','keyboard'):
                    with self.subTest(transport=transport):self.assertTrue(True)
        result,_=self.run_cases(Case,'test_case')
        self.assertTrue(result.wasSuccessful())
        self.assertEqual((result.testsRun,result.records[0]['status'],result.records[0]['message']),(1,'passed',''))

    def test_teardown_error_preserves_earlier_subtest_failure(self):
        class Case(unittest.TestCase):
            def test_case(self):
                with self.subTest(stage='body'):self.fail('SYNTHETIC_BODY_ASSERTION')
            def tearDown(self):raise RuntimeError('SYNTHETIC_TEARDOWN_ERROR')
        result,_=self.run_cases(Case,'test_case');record=result.records[0]
        self.assertEqual((len(result.failures),len(result.errors),record['status']),(1,1,'error'))
        self.assertIn('SYNTHETIC_BODY_ASSERTION',record['message'])
        self.assertIn('SYNTHETIC_TEARDOWN_ERROR',record['message'])

    def test_teardown_failure_cannot_downgrade_subtest_error(self):
        class Case(unittest.TestCase):
            def test_case(self):
                with self.subTest(stage='body'):raise ValueError('SYNTHETIC_BODY_ERROR')
            def tearDown(self):self.fail('SYNTHETIC_TEARDOWN_ASSERTION')
        result,_=self.run_cases(Case,'test_case');record=result.records[0]
        self.assertEqual((len(result.failures),len(result.errors),record['status']),(1,1,'error'))
        self.assertIn('SYNTHETIC_BODY_ERROR',record['message'])
        self.assertIn('SYNTHETIC_TEARDOWN_ASSERTION',record['message'])

    def test_subtest_skip_is_recorded_without_hiding_failure_or_error(self):
        class Case(unittest.TestCase):
            def test_skip(self):
                with self.subTest(stage='skip'):self.skipTest('SYNTHETIC_SKIP')
                with self.subTest(stage='pass'):self.assertTrue(True)
            def test_failure_then_skip(self):
                with self.subTest(stage='fail'):self.fail('SYNTHETIC_FAILURE_BEFORE_SKIP')
                with self.subTest(stage='skip'):self.skipTest('SYNTHETIC_SKIP_AFTER_FAILURE')
        result,_=self.run_cases(Case,'test_skip','test_failure_then_skip')
        self.assertEqual((result.testsRun,len(result.skipped),len(result.failures)),(2,2,1))
        self.assertEqual([r['status']for r in result.records],['skipped','failed'])
        self.assertIn('SYNTHETIC_SKIP',result.records[0]['message'])
        self.assertIn('SYNTHETIC_FAILURE_BEFORE_SKIP',result.records[1]['message'])
        self.assertIn('SYNTHETIC_SKIP_AFTER_FAILURE',result.records[1]['message'])

    def test_failfast_stops_later_subtest_and_next_parent(self):
        reached=[]
        class Case(unittest.TestCase):
            def test_first(self):
                with self.subTest(stage='failure'):self.fail('SYNTHETIC_FAILFAST')
                reached.append('later-subtest')
            def test_second(self):reached.append('next-parent')
        result,output=self.run_cases(Case,'test_first','test_second',failfast=True)
        self.assertEqual(reached,[]);self.assertTrue(result.shouldStop)
        self.assertEqual((result.testsRun,len(result.failures),len(result.errors)),(1,1,0))
        self.assertEqual(result.records[0]['status'],'failed');self.assertIn('FAIL',output)

    def test_ordinary_outcomes_and_dynamic_helper_binding_are_unchanged(self):
        class Case(unittest.TestCase):
            def test_failure(self):self.fail('SYNTHETIC_ORDINARY_FAILURE')
            def test_error(self):raise ValueError('SYNTHETIC_ORDINARY_ERROR')
            def test_skip(self):self.skipTest('SYNTHETIC_ORDINARY_SKIP')
        result,_=self.run_cases(Case,'test_failure','test_error','test_skip')
        self.assertEqual((result.testsRun,len(result.failures),len(result.errors),len(result.skipped)),(3,1,1,1))
        self.assertEqual([r['status']for r in result.records],['failed','error','skipped'])
        module=runner_module()
        self.assertEqual(len(module.manifest('native')),42)
        self.assertEqual(module.helper_hashes(BASE)['e2e/run.py'],hashlib.sha256((BASE/'e2e/run.py').read_bytes()).hexdigest())


class NumericResult(unittest.TestResult):
    def __init__(self):super().__init__();self.closed=[]
    def addError(self,test,err):self.errors.append((test,''));self.closed.append(dict(test=test._testMethodName,kind=1,errorType=err[0].__name__))
    def addFailure(self,test,err):self.failures.append((test,''));self.closed.append(dict(test=test._testMethodName,kind=2,errorType=err[0].__name__))
    def addSubTest(self,test,subtest,err):
        if err is not None:self.addFailure(test,err)if issubclass(err[0],test.failureException)else self.addError(test,err)


if __name__=='__main__':
    if sys.argv[1:]==['--red']:
        suite=unittest.TestSuite(SubtestEvidenceTests(name)for name in(
            'test_assertion_subtest_retains_parent_failure_traceback',
            'test_error_subtest_retains_parent_error_traceback'))
    elif not sys.argv[1:]:suite=unittest.defaultTestLoader.loadTestsFromTestCase(SubtestEvidenceTests)
    else:raise SystemExit(2)
    started=time.monotonic();result=NumericResult()
    with mock.patch.object(os,'environ',{'E2E_MODE':'native','SYNTHETIC_ONLY':'1'}):suite.run(result)
    print(json.dumps(dict(tests=result.testsRun,failures=len(result.failures),errors=len(result.errors),
        skipped=len(result.skipped),seconds=round(time.monotonic()-started,3),descriptors=result.closed),separators=(',',':')))
    raise SystemExit(0 if result.wasSuccessful()else 1)
