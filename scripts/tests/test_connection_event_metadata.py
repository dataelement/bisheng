"""Pure local metadata contract tests; no browser or network."""
import importlib.util
from pathlib import Path
import unittest


class MetadataContract(unittest.TestCase):
    def test_review_gap_policies_exercise_distinct_collector_failures_and_repeat_click(self):
        m = self.load()
        self.assertTrue(hasattr(m, 'review_gap_policy'), 'missing review gap fixture controls')
        for scenario, status, clicks in [('manual-repeat', 204, 2), ('collector-404', 404, 1),
                                         ('collector-429', 429, 1), ('collector-disconnect', 0, 1)]:
            with self.subTest(scenario=scenario):
                self.assertEqual(m.review_gap_policy(scenario), {'collector_status': status, 'manual_clicks': clicks})
        with self.assertRaises(ValueError):
            m.review_gap_policy('unknown')

    def test_webkit_cookie_difference_never_exempts_origin_or_other_checks(self):
        m = self.load()
        self.assertTrue(hasattr(m, 'required_failures'), 'missing explicit browser policy')
        checks = {'cookie_absent': False, 'origin_exact': True, 'referrer_absent': True}
        self.assertEqual(m.required_failures(checks, 'chrome'), ['cookie_absent'])
        self.assertEqual(m.required_failures(checks, 'webkit'), [])
        checks['origin_exact'] = False
        self.assertEqual(m.required_failures(checks, 'webkit'), ['origin_exact'])
        checks['referrer_absent'] = False
        self.assertEqual(m.required_failures(checks, 'webkit'), ['origin_exact', 'referrer_absent'])

    def test_request_payload_extra_field_is_not_accepted_as_diagnostic_data(self):
        m = self.load()
        row = dict(data=dict(attempt_id='a' * 32, source='static_page', event='page_ready', token='synthetic-only'),
                   cookie_present=False, referrer_present=False, origin='https://localhost:12345', content_type='text/plain')
        checks = m.metadata_checks([row], 'https://localhost:12345', 'a' * 32, 'static_page')
        self.assertIn('payload_keys_exact', checks)
        self.assertFalse(checks['payload_keys_exact'])

    def load(self):
        path = Path(__file__).with_name('connection_event_metadata.py')
        self.assertTrue(path.is_file(), 'missing shared metadata validator')
        spec = importlib.util.spec_from_file_location('event_metadata', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_plain_text_utf8_equivalence_rejects_other_or_ambiguous_types(self):
        m = self.load()
        for value in ('text/plain', 'text/plain;charset=UTF-8', 'text/plain; charset=utf-8', 'text/plain; charset="UTF-8"'):
            with self.subTest(value=value):
                self.assertTrue(m.content_type_allowed(value))
        for value in (None, '', 'application/json', 'text/plain; charset=GBK', 'text/plain; charset=utf-8; charset=GBK', 'text/plain, application/json'):
            with self.subTest(value=value):
                self.assertFalse(m.content_type_allowed(value))

    def test_metadata_identifies_cookie_failure_independently(self):
        m = self.load()
        row = dict(data=dict(attempt_id='a' * 32, source='static_page', event='page_ready'), cookie_present=True,
                   referrer_present=False, origin='https://localhost:12345', content_type='text/plain; charset=UTF-8')
        checks = m.metadata_checks([row], 'https://localhost:12345', 'a' * 32, 'static_page')
        self.assertEqual([name for name, passed in checks.items() if not passed], ['cookie_absent'])
        row['cookie_present'] = False
        row['origin'] = 'null'
        checks = m.metadata_checks([row], 'https://localhost:12345', 'a' * 32, 'static_page')
        self.assertEqual([name for name, passed in checks.items() if not passed], ['origin_exact'])


if __name__ == '__main__':
    unittest.main()
