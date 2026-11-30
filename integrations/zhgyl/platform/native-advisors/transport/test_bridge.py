"""Synthetic-only HTTP and scope regressions; never loads D or private runtime data."""
from copy import deepcopy
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import bridge


def fixture():
    c = bridge.contract
    data = {'schemaVersion': c.SCHEMA, 'source': {'file': 'SYNTHETIC transport bridge regression',
            'sha256': '0' * 64, 'dataset_kind': 'synthetic_integration_fixture', 'revision': 4,
            'sheets': {'details': '货物汇总', 'bills': '运费账单'}}, 'details': [], 'bills': []}
    row = {key: 'SYNTHETIC' for key in c.DETAIL_FIELDS}
    row.update(sequence=1, pieces='1', net_weight_kg=20, origin='JFK', destination='TFU',
               goods_currency='USD', goods_foreign=1000, goods_cny=7000, currency='USD',
               fee_foreign=0, fee_cny=700, fee_ratio=0.1, mode='空运', material_type='普通',
               dangerous_goods='非危化品', length_cm=100, width_cm=80, height_cm=60,
               package_count=1, carrier='SYNTHETIC CARRIER', etd='2024-06-15T00:00:00',
               eta='2024-06-18T00:00:00', month='2024-06')
    for bill_no, master, amount, houses in [('BILL-A', 'MASTER-1', 123.45, ['HOUSE-1', 'HOUSE-2']),
                                         ('BILL-B', 'MASTER-1', 678.9, ['HOUSE-3', '']),
                                         ('BILL-C', 'MASTER-2', 910.11, ['HOUSE-1']),
                                         ('BILL-D', 'MASTER-3', 111.55, [''])]:
        data['bills'].append({'bill_no': bill_no, 'master_no': master, 'foreign_total': amount,
                             'invoice_date': '2024-06-20T00:00:00', 'currency': 'USD', 'cny_total': 700,
                             'carrier': row['carrier'], 'quote_time': None,
                             'house_numbers': ';'.join(h for h in houses if h), 'contracts': row['contract_no'],
                             'detail_count': len(houses), 'source_row': len(data['bills']) + 2})
        for house in houses:
            source_row = len(data['details']) + 2
            data['details'].append({**row, 'id': 'cargo:' + str(source_row), 'source_row': source_row,
                                    'bill_no': bill_no, 'master_no': master, 'house_no': house,
                                    'fee_foreign': amount})
    c.validate_source(data['source'])
    c.validate_entities(data['details'], data['bills'])
    return data


class BridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='synthetic-transport-bridge-')
        root = Path(cls.tmp.name)
        cls.snapshot = root / 'snapshot.json'
        cls.original = bridge.contract.encode(fixture())
        cls.snapshot.write_bytes(cls.original)
        cls.token_file = root / 'test-token.txt'
        cls.token = 'synthetic-outer-token-not-a-real-secret'
        cls.token_file.write_text(cls.token)
        cls.token_file.chmod(0o600)
        cls.app = bridge.Application(cls.snapshot, root / 'state', cls.token_file)
        cls.http = ThreadingHTTPServer(('127.0.0.1', 0), bridge.Handler)
        cls.http.daemon_threads = True
        cls.http.app = cls.app
        cls.thread = threading.Thread(target=cls.http.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = 'http://127.0.0.1:' + str(cls.http.server_port)

    @classmethod
    def tearDownClass(cls):
        assert cls.snapshot.read_bytes() == cls.original
        cls.http.shutdown()
        cls.http.server_close()
        cls.thread.join(3)
        cls.app.close()
        cls.tmp.cleanup()

    def http_call(self, request, context='', token=None, path='/transport/execute'):
        body = bridge.contract.encode({'request_json': request, 'context_id': context})
        req = Request(self.base + path, data=body, headers={'Content-Type': 'application/json',
                      'Authorization': 'Bearer ' + (self.token if token is None else token)})
        with urlopen(req, timeout=15) as response:
            return response.status, json.load(response)

    def call(self, request, context='', string=False):
        return self.http_call(json.dumps(request) if string else request, context)[1]

    def candidates(self, master='MASTER-1'):
        return self.call({'action': 'history', 'query': {'master_numbers': [master]}})

    def assert_no_fees(self, value):
        allowed = {'protocol', 'status', 'outcome', 'terminal', 'next_action', 'answer', 'context_id',
                   'snapshot_id', 'association', 'master_numbers', 'candidate_house_numbers', 'unidentified_house_records'}
        self.assertFalse(set(value) - allowed)
        for text in ('123.45', '678.90', '910.11', '111.55', 'USD', 'BILL-A', 'BILL-B', 'BILL-C', 'F01'):
            self.assertNotIn(text, value['answer'])
        self.assertNotIn('bills', value)
        self.assertNotIn('recommendation', value)
        self.assertTrue(value['terminal'])
        self.assertEqual(value['next_action'], 'none')

    def test_master_candidates_are_deduplicated_and_have_no_fee_payload(self):
        with patch.object(self.app, 'worker', wraps=self.app.worker) as worker:
            result = self.candidates()
            self.assertEqual(result['candidate_house_numbers'], ['HOUSE-1', 'HOUSE-2', 'HOUSE-3'])
            self.assertEqual(result['unidentified_house_records'], 1)
            self.assert_no_fees(result)
            worker.assert_not_called()

    def test_pending_context_cannot_leak_via_continuations_or_bill_only_query(self):
        context = self.candidates()['context_id']
        for request in ({'action': 'detail', 'reference': 'F01'}, {'action': 'show'}, {'action': 'reset'},
                        {'action': 'filter', 'set': {'house_numbers': ['HOUSE-1']}},
                        {'action': 'filter', 'unset': ['master_numbers']},
                        {'action': 'history', 'query': {'bill_numbers': ['BILL-A']}},
                        {'action': 'history', 'query': {'house_numbers': ['HOUSE-1']}},
                        {'action': 'history', 'query': {'master_numbers': ['MASTER-1'], 'house_numbers': ['HOUSE-1']}},
                        {'action': 'inquiry', 'target': self.target()}):
            with self.subTest(request=request):
                result = self.call(request, context)
                self.assert_no_fees(result)
                self.assertEqual(result['outcome'], 'needs_pair_confirmation')

    def test_confirm_needs_real_context_and_never_becomes_direct_house_query(self):
        result = self.call({'action': 'confirm', 'query': {'house_numbers': ['HOUSE-1']}})
        self.assertEqual(result['outcome'], 'needs_master_query')
        self.assert_no_fees(result)
        result = self.call({'action': 'confirm', 'query': {'house_numbers': ['HOUSE-1']}}, 'f' * 48)
        self.assertEqual(result['outcome'], 'expired_context')
        self.assert_no_fees(result)

    def test_confirmation_verifies_same_record_then_shared_fee_and_F01_work(self):
        context = self.candidates()['context_id']
        result = self.call({'action': 'confirm', 'query': {'house_numbers': ['HOUSE-1']}}, context, string=True)
        self.assertEqual(result['association']['status'], 'pair_matched')
        self.assertEqual([b['reference'] for b in result['bills']], ['F01'])
        self.assertNotIn('BILL-A', str(result))
        self.assertEqual(result['counts']['unique_bills'], 1)
        self.assertEqual(result['bills'][0]['coverage_count'], 2)
        self.assertEqual(result['bills'][0]['matched_count'], 1)
        self.assertIn('USD 123.45', result['answer'])
        self.assertIn('HOUSE-2', result['answer'])
        self.assertNotIn('910.11', result['answer'])
        self.assertIn('不自动分摊', result['answer'])
        detail = self.call({'action': 'detail', 'reference': 'F01'}, context)
        self.assertEqual([bill['bill_no'] for bill in detail['bills']], ['BILL-A'])
        self.assertIn('BILL-A', detail['answer'])
        self.assertIn('MASTER-1', detail['answer'])

    def test_first_explicit_pair_history_still_returns_verified_fees(self):
        result = self.call({'action': 'history', 'query': {'master_numbers': ['MASTER-1'], 'house_numbers': ['HOUSE-1']}})
        self.assertEqual(result['association']['status'], 'pair_matched')
        self.assertEqual([b['reference'] for b in result['bills']], ['F01'])
        self.assertNotIn('BILL-A', str(result))
        self.assertIn('USD 123.45', result['answer'])

    def test_pending_can_change_master_but_cannot_confirm_by_history(self):
        old = self.candidates()
        changed = self.call({'action': 'history', 'query': {'master_numbers': ['MASTER-2']}}, old['context_id'])
        self.assertEqual(changed['master_numbers'], ['MASTER-2'])
        self.assert_no_fees(changed)
        refused = self.call({'action': 'history', 'query': {'house_numbers': ['HOUSE-1']}}, old['context_id'])
        self.assertEqual(refused['outcome'], 'needs_pair_confirmation')
        self.assert_no_fees(refused)
        confirmed = self.call({'action': 'confirm', 'query': {'house_numbers': ['HOUSE-1']}}, old['context_id'])
        self.assertEqual([b['reference'] for b in confirmed['bills']], ['F01'])
        self.assertNotIn('BILL-C', str(confirmed))

    def test_wrong_or_partially_wrong_pair_never_falls_back(self):
        for master, houses in [('MASTER-2', ['HOUSE-3']), ('MASTER-1', ['HOUSE-1', 'WRONG'])]:
            result = self.call({'action': 'history', 'query': {'master_numbers': [master], 'house_numbers': houses}})
            self.assertEqual(result['outcome'], 'pair_not_confirmed')
            self.assert_no_fees(result)
            self.assert_no_fees(self.call({'action': 'detail', 'reference': 'F01'}, result['context_id']))

    def test_failed_new_pair_revokes_previous_fee_scope(self):
        first = self.call({'action': 'history', 'query': {'master_numbers': ['MASTER-1'], 'house_numbers': ['HOUSE-1']}})
        failed = self.call({'action': 'history', 'query': {'master_numbers': ['MASTER-2'], 'house_numbers': ['HOUSE-3']}}, first['context_id'])
        self.assert_no_fees(failed)
        self.assert_no_fees(self.call({'action': 'show'}, first['context_id']))

    def test_unknown_and_missing_house_are_not_transport_errors_or_confirmed(self):
        missing = self.candidates('MASTER-NOT-EXISTS')
        self.assertEqual(missing['outcome'], 'master_not_found')
        self.assertEqual(missing['candidate_house_numbers'], [])
        self.assert_no_fees(missing)
        blank = self.candidates('MASTER-3')
        self.assertEqual(blank['outcome'], 'master_candidates')
        self.assertEqual(blank['unidentified_house_records'], 1)
        self.assert_no_fees(blank)

    def test_direct_house_legacy_history_is_preserved(self):
        result = self.call({'action': 'history', 'query': {'house_numbers': ['HOUSE-3']}}, string=True)
        self.assertEqual(result['outcome'], 'ok')
        self.assertEqual([b['reference'] for b in result['bills']], ['F01'])
        self.assertNotIn('BILL-B', str(result))
        self.assertIn('USD 678.90', result['answer'])

    def test_root_and_context_isolation(self):
        first = self.candidates()
        with tempfile.TemporaryDirectory() as tmp:
            other = bridge.Application(self.snapshot, Path(tmp) / 'state', self.token_file)
            try:
                result = other.execute({'request_json': {'action': 'show'}, 'context_id': first['context_id']})
                self.assertEqual(result['outcome'], 'expired_context')
            finally:
                other.close()
        traversal = self.call({'action': 'show'}, '../outside')
        self.assertEqual(traversal['outcome'], 'invalid_context')
        root = self.app.root / ('e' * 48)
        with tempfile.TemporaryDirectory() as outside:
            root.symlink_to(outside, target_is_directory=True)
            try:
                self.assertEqual(self.call({'action': 'show'}, 'e' * 48)['outcome'], 'expired_context')
            finally:
                root.unlink()

    @staticmethod
    def target():
        return {'origin': 'JFK', 'destination': 'TFU', 'model': 'SYNTHETIC', 'gross_weight_kg': 20,
                'length_cm': 100, 'width_cm': 80, 'height_cm': 60, 'dangerous_goods': '非危化品'}

    def test_explicit_recommendation_and_missing_gross_do_not_use_net_as_gross(self):
        result = self.call({'action': 'inquiry', 'target': self.target()})
        self.assertTrue(result.get('recommendation'))
        self.assertNotEqual(result['match']['match_type'], 'full')
        self.assertIn('毛重', result['answer'])
        target = self.target(); target['net_weight_kg'] = target.pop('gross_weight_kg')
        missing = self.call({'action': 'inquiry', 'target': target})
        self.assertEqual(missing['outcome'], 'needs_clarification')

    def test_native_model_nested_inquiry_uses_the_same_recommendation_path(self):
        request = {'action': 'inquiry', 'query': {'origin': 'JFK', 'destination': 'TFU', 'mode': 'air',
            'cargo': {'model': 'SYNTHETIC', 'gross_weight_kg': 20,
                      'package_dimensions_cm': {'length': 100, 'width': 80, 'height': 60}},
            'special': ['dangerous_goods']}}
        target = bridge.normalize_inquiry(request)['target']
        self.assertEqual(target, {**self.target(), 'mode': 'air', 'dangerous_goods': '危化品'})
        self.assertEqual(self.call(request)['outcome'], self.call({'action': 'inquiry', 'target': target})['outcome'])
        request['query']['special'] = []
        self.assertEqual(self.call(request)['outcome'], 'needs_clarification')
        request['query']['special'] = ['unrecognized']
        self.assertEqual(self.call(request)['outcome'], 'invalid_request')
        request['query']['special'] = ['dangerous_goods']
        request['query']['gross_weight_kg'] = 30
        self.assertEqual(self.call(request)['outcome'], 'invalid_request')

    def test_native_model_unit_fields_are_converted_by_the_existing_engine(self):
        request = {'action': 'inquiry', 'query': {'origin': 'JFK', 'destination': 'TFU', 'model': 'SYNTHETIC',
            'gross_weight': 20, 'weight_unit': 'KG', 'dimensions': {'length': 100, 'width': 80, 'height': 60, 'unit': 'CM'},
            'cargo_type': 'non_dangerous_goods', 'transport_mode': 'air'}}
        result = self.call(request)
        self.assertIn(result['outcome'], ('ok', 'recommended'))
        self.assertTrue(result['recommendation'])
        request['query']['special'] = []
        self.assertEqual(self.call(request)['outcome'], 'invalid_request')

    def test_failed_new_history_cannot_replay_old_fee_reference(self):
        previous = self.call({'action': 'history', 'query': {'house_numbers': ['HOUSE-3']}})
        failed = bridge.ended('api_error', 'synthetic unavailable')
        with patch.object(self.app, 'worker', return_value=failed):
            result = self.call({'action': 'history', 'query': {'house_numbers': ['HOUSE-1']}}, previous['context_id'])
            self.assertEqual(result['outcome'], 'api_error')
        self.assertEqual(self.call({'action': 'detail', 'reference': 'F01'}, previous['context_id'])['outcome'], 'needs_query')

    def test_authentication_and_readonly_paths(self):
        for headers in ({}, {'Authorization': 'Bearer wrong'}):
            req = Request(self.base + '/transport/execute', data=b'{}', headers={'Content-Type': 'application/json', **headers})
            with self.assertRaises(HTTPError) as error:
                urlopen(req, timeout=5)
            self.assertEqual(error.exception.code, 401)
        for path in ('/config', '/snapshot.json', '/../../etc/passwd'):
            with self.assertRaises(HTTPError) as error:
                urlopen(self.base + path, timeout=5)
            self.assertEqual(error.exception.code, 404)
        for method in ('PUT', 'PATCH', 'DELETE'):
            with self.assertRaises(HTTPError) as error:
                urlopen(Request(self.base + '/transport/execute', data=b'{}', method=method), timeout=5)
            self.assertEqual(error.exception.code, 405)

    def test_outer_token_never_enters_worker_environment_or_command(self):
        response = {'terminal': True, 'next_action': 'none', 'answer': 'synthetic', 'outcome': 'ok'}
        with patch.object(bridge.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, bridge.contract.encode(response), b'')) as run:
            self.call({'action': 'history', 'query': {'house_numbers': ['HOUSE-3']}})
            args, kwargs = run.call_args
            self.assertNotIn(self.token, json.dumps(args))
            self.assertNotIn(self.token, list(kwargs['env'].values()))
            self.assertEqual(kwargs['env']['TRANSPORT_MOCK_TOKEN'], self.app.internal_token)

    def test_strict_envelope_and_duplicate_key_rejection(self):
        self.assertEqual(self.app.execute({'request_json': {}, 'url': 'http://bad'})['outcome'], 'invalid_request')
        for inner in ('{"action":"history","action":"show"}', '[]', 'null'):
            self.assertEqual(self.app.execute({'request_json': inner})['outcome'], 'invalid_request')
        req = Request(self.base + '/transport/execute', data=b'{"request_json":{},"request_json":{}}',
                      headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + self.token})
        with self.assertRaises(HTTPError) as error:
            urlopen(req, timeout=5)
        self.assertEqual(error.exception.code, 400)

    def test_invalid_token_permissions_and_root_symlink_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'token'; path.write_text('synthetic-token-which-is-not-a-secret'); path.chmod(0o644)
            with self.assertRaises(ValueError):
                bridge.Application(self.snapshot, Path(tmp) / 'state', path)
            path.chmod(0o600)
            link = Path(tmp) / 'state-link'; link.symlink_to(self.app.root, target_is_directory=True)
            with self.assertRaises(ValueError):
                bridge.Application(self.snapshot, link, path)


if __name__ == '__main__':
    unittest.main(verbosity=2)
