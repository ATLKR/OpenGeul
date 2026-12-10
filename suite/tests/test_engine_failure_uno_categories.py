"""Exact UNO class identities in closed supplemental engine metadata only."""
import copy
import importlib.util
import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[2]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


smoke = load('uno_category_producer', ROOT / 'suite/e2e/engine_smoke.py')
publisher = load('uno_category_publisher', ROOT / 'suite/scripts/publish-engine-failure-summary.py')
UNO_CLASSES = (
    ('com.sun.star.lang.DisposedException', 'DisposedException'),
    ('com.sun.star.io.IOException', 'IOException'),
    ('com.sun.star.util.CloseVetoException', 'CloseVetoException'),
    ('com.sun.star.connection.NoConnectException', 'NoConnectException'),
    ('com.sun.star.lang.IllegalArgumentException', 'IllegalArgumentException'),
    ('com.sun.star.deployment.DeploymentException', 'DeploymentException'),
)
BARE_CATEGORIES = ('AssertionError', 'RuntimeError', 'ValueError', 'TypeError',
    'OSError', 'PermissionError', 'FileNotFoundError', 'FileExistsError', 'TimeoutError',
    'AttributeError', 'KeyError', 'DisposedException', 'IOException', 'CloseVetoException',
    'NoConnectException', 'IllegalArgumentException', 'DeploymentException')
PRIVATE = 'SYNTHETIC-PRIVATE-UNO-CATEGORY'


def results(primary, cleanup_type='RuntimeError'):
    rows = [dict(module=module, status='passed') for module in smoke.FILES]
    rows[0].update(status='failed', failureStage='load-factory',
        error=dict(type=primary, message=PRIVATE, traceback=PRIVATE),
        cleanupErrors=[PRIVATE],
        engineCleanup=dict(gracefulQualified=False, forcedTermination=False,
            jobEmptyVerified=True, launcherExitCode=0,
            errors=[dict(stage='desktop termination', type=cleanup_type, message=PRIVATE)]))
    return rows


class EqualitySpoof:
    def __init__(self, target):
        self.target = target
        self.calls = []

    def __hash__(self):
        self.calls.append('hash')
        return hash(self.target)

    def __eq__(self, other):
        self.calls.append('equality')
        return type(other) is str and other == self.target


class StringProbe(str):
    def __new__(cls, value):
        instance = super().__new__(cls, value)
        instance.calls = []
        return instance

    def __hash__(self):
        self.calls.append('hash')
        return str.__hash__(self)

    def __eq__(self, other):
        self.calls.append('equality')
        return str.__eq__(self, other)


class UnoCategoryTests(unittest.TestCase):
    def test_six_exact_qualified_names_project_to_existing_categories(self):
        for qualified, category in UNO_CLASSES:
            with self.subTest(category=category):
                actual = smoke.failure_summary(results(qualified))
                self.assertEqual(actual['cases'][0]['failure'],
                                 dict(stage='load-factory', category=category))

    def test_all_seventeen_bare_categories_keep_their_original_identity(self):
        self.assertEqual(smoke._ERROR_CATEGORIES, frozenset(BARE_CATEGORIES))
        for category in BARE_CATEGORIES:
            with self.subTest(category=category):
                actual = smoke.failure_summary(results(category))
                self.assertEqual(actual['cases'][0]['failure']['category'], category)
        self.assertEqual(publisher.CATEGORIES, frozenset((*BARE_CATEGORIES, 'unknown')))

    def test_other_namespace_prefix_suffix_and_runtime_exception_stay_unknown(self):
        rejected = ['com.sun.star.uno.RuntimeException', 'RuntimeException',
                    'com.sun.star.uno.DeploymentException']
        for qualified, bare in UNO_CLASSES:
            rejected.extend(('other.namespace.' + bare, 'private.' + qualified,
                             qualified + '.' + PRIVATE, qualified + ': ' + PRIVATE,
                             qualified + ' ' + PRIVATE, qualified + PRIVATE,
                             ' ' + qualified))
        for raw_type in rejected:
            with self.subTest(index=rejected.index(raw_type)):
                actual = smoke.failure_summary(results(raw_type, raw_type))
                self.assertEqual(actual['cases'][0]['failure']['category'], 'unknown')
                self.assertEqual(actual['cases'][0]['cleanup']['errors'][0]['category'], 'unknown')
                self.assertNotIn(PRIVATE, json.dumps(actual))

    def test_qualified_alias_rejects_non_string_equality_spoof(self):
        spoof = EqualitySpoof('com.sun.star.lang.DisposedException')
        actual = smoke.failure_summary(results(spoof))
        self.assertEqual(actual['cases'][0]['failure']['category'], 'unknown')

    def test_qualified_alias_rejects_string_subclass(self):
        value = StringProbe('com.sun.star.lang.DisposedException')
        actual = smoke.failure_summary(results(value))
        self.assertEqual(actual['cases'][0]['failure']['category'], 'unknown')

    def test_alias_lookup_adds_no_hash_or_equality_calls_to_non_builtin_strings(self):
        values = (EqualitySpoof('com.sun.star.lang.DisposedException'),
                  EqualitySpoof('SYNTHETIC-UNLISTED-CATEGORY'),
                  StringProbe('com.sun.star.lang.DisposedException'),
                  StringProbe('RuntimeError'))
        for index, value in enumerate(values):
            with self.subTest(index=index):
                baseline = value if value in smoke._ERROR_CATEGORIES else 'unknown'
                baseline_calls = list(value.calls)
                value.calls.clear()
                actual = smoke.failure_summary(results(value))['cases'][0]['failure']['category']
                if baseline is value:
                    self.assertIs(actual, value)
                else:
                    self.assertEqual(actual, baseline)
                self.assertEqual(value.calls, baseline_calls)

    def test_primary_and_cleanup_classes_remain_separate(self):
        rows = results('com.sun.star.lang.DisposedException', 'com.sun.star.io.IOException')
        case = smoke.failure_summary(rows)['cases'][0]
        self.assertEqual(case['failure'], dict(stage='load-factory', category='DisposedException'))
        self.assertEqual(case['cleanup']['errors'],
                         [dict(stage='desktop termination', category='IOException')])
        self.assertEqual(case['cleanupErrorCount'], 1)

    def test_projection_never_mutates_raw_type_status_or_cleanup(self):
        rows = results('com.sun.star.lang.DisposedException', 'com.sun.star.io.IOException')
        original = copy.deepcopy(rows)
        actual = smoke.failure_summary(rows)
        self.assertEqual(rows, original)
        self.assertEqual([case['status'] for case in actual['cases']], [row['status'] for row in rows])
        self.assertFalse(actual['passed'])
        self.assertIs(actual['acceptanceEligible'], False)
        self.assertIs(actual['cases'][0]['cleanup']['gracefulQualified'], False)

    def test_finalization_uses_same_exact_mapping_and_existing_two_row_cap(self):
        for qualified, category in UNO_CLASSES:
            with self.subTest(category=category):
                rows = results('RuntimeError')
                rows[0]['finalizationFailures'] = [dict(stage='final-document-close', type=qualified,
                                                       message=PRIVATE)] * 3
                projected = smoke.failure_summary(rows)
                self.assertEqual(projected['cases'][0]['finalizationFailures'],
                                 [dict(stage='final-document-close', category=category)] * 2)

    def test_existing_publisher_schema_and_cleanup_limits_accept_projection(self):
        rows = results('com.sun.star.lang.DisposedException')
        rows[0]['engineCleanup']['errors'] = [dict(stage='desktop termination', type=qualified,
                                                  message=PRIVATE) for qualified, _ in UNO_CLASSES] * 4
        actual = smoke.failure_summary(rows)
        encoded = json.dumps(actual, allow_nan=False).encode()
        self.assertLessEqual(len(encoded), publisher.MAX_BYTES)
        self.assertNotIn(PRIVATE.encode(), encoded)
        self.assertEqual(publisher.validate_bytes(encoded), actual)
        self.assertEqual(len(actual['cases'][0]['cleanup']['errors']), 16)
        self.assertIs(actual['cases'][0]['cleanup']['errorsTruncated'], True)
        self.assertEqual([error['category'] for error in actual['cases'][0]['cleanup']['errors'][:6]],
                         [category for _, category in UNO_CLASSES])


if __name__ == '__main__':
    unittest.main()
