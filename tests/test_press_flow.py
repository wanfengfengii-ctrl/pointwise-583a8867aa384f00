from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event
from time import monotonic

from desk.server import connect_store
from tests.http_fixture import WorkbenchCase, WorkMarkup


class PressFlowTests(WorkbenchCase):
    def setUp(self):
        super().setUp()
        self.assertTrue(self.seed())

    def test_run_normal_pair(self):
        self.assertEqual(self.imprints('A-01'), [])
        _, first = self.press('A-01', 1, 'P')
        _, second = self.press('A-01', 2, 'S')
        self.assertEqual(self.imprints('A-01'), [first, second])
        self.assertEqual([(r['sequence'], r['plate_id']) for r in (first, second)], [(1, 'P'), (2, 'S')])
        self.assertEqual(second['basis'], {'u': [11, 22], 'v': [14, 22]})
        self.assertIn('data-state="complete"', self.request('/papers/A-01')[1])

    def test_same_paper_order(self):
        _, first = self.press('A-01', 1, 'P')
        status, error = self.submit_intent('B-01', 'other-second', 2, 'U')
        self.assertEqual(status, 409)
        self.assertIn('缺少同纸首笔', error['error'])
        self.assertEqual(self.imprints('B-01'), [])
        self.assertEqual(self.submit_intent('B-01', 'wrong-first', 1, 'P')[0], 409)
        self.assertEqual(self.submit_intent('A-01', 'extra-first', 1, 'P')[0], 409)
        self.assertEqual(self.imprints('A-01'), [first])

    def test_atomic_receipt(self):
        first = self.open_form('A-01', 1, 'P')
        with closing(connect_store(self.database)) as db:
            db.execute('''CREATE TRIGGER reject_receipt BEFORE INSERT ON receipts
                          BEGIN SELECT RAISE(ABORT, 'receipt storage interrupted'); END''')
            status, page = self.post_form(first)
            self.assertEqual(status, 500, page)
            self.assertEqual(self.lookup('A-01', first.fields['operation_id'])[1]['status'], 'not_committed')
            self.assertEqual(db.execute('SELECT count(*) FROM imprints').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM receipts').fetchone()[0], 0)
            db.execute('DROP TRIGGER reject_receipt')
        self.assertEqual(self.post_form(first)[0], 200)
        self.assertEqual(len(self.imprints('A-01')), 1)

    def test_resume_after_lost_response(self):
        first = self.open_form('A-01', 1, 'P')
        self.discard_post_response(first)
        self.restart()
        status, restored = self.request(first.target)
        operation = first.fields['operation_id']
        self.assertEqual(status, 200, restored)
        code, result = self.lookup('A-01', operation)
        self.assertEqual((code, result['status']), (200, 'committed'))
        receipt = result['receipt']
        self.assertIn(f'data-original-receipt="{receipt["receipt_id"]}"', restored)
        self.assertIn((2, 'S'), WorkMarkup(restored).choices)
        self.assertNotIn((1, 'P'), WorkMarkup(restored).choices)
        self.assertEqual(self.imprints('A-01'), [receipt])

    def test_pending_query(self):
        first = self.open_form('A-01', 1, 'P')
        op_id = first.fields['operation_id']
        with ThreadPoolExecutor(max_workers=1) as pool, closing(connect_store(self.database)) as blocker:
            blocker.execute('BEGIN IMMEDIATE')
            submitted = pool.submit(self.post_form, first)
            try:
                deadline = monotonic() + 3
                pause = Event()
                while self.server.in_flight.get(op_id) is None and monotonic() < deadline:
                    pause.wait(0.005)
                self.assertIsNotNone(self.server.in_flight.get(op_id))
                status, lookup = self.lookup('A-01', op_id)
                self.assertEqual((status, lookup['status'], lookup['receipt']), (202, 'pending', None))
                status, reopened = self.request(first.target)
                self.assertEqual(status, 202, reopened)
                self.assertIn(f'data-pending-operation="{op_id}"', reopened)
                markup = WorkMarkup(reopened)
                self.assertEqual(markup.choices, {})
                self.assertEqual([form.fields['action'] for form in markup.forms], ['lookup'])
                self.assertEqual(markup.forms[0].fields['operation_id'], op_id)
                self.assertEqual(self.post_form(markup.forms[0])[0], 202)
                self.assertEqual(self.submit_intent('A-01', op_id, 1, 'P')[0], 202)
                self.assertEqual(self.submit_intent('A-01', op_id, 1, 'Q')[0], 409)
                self.assertEqual(self.lookup('B-01', op_id)[0], 409)
                self.assertEqual(self.imprints('A-01'), [])
            finally:
                blocker.rollback()
            self.assertEqual(submitted.result(timeout=12)[0], 200)
        self.assertEqual(self.lookup('A-01', op_id)[1]['status'], 'committed')
        self.assertEqual(len(self.imprints('A-01')), 1)

    def test_no_commit(self):
        first = self.open_form('A-01', 1, 'P')
        self.discard_post_response(first, truncate=True)
        self.restart()
        operation = first.fields['operation_id']
        self.assertEqual(self.lookup('A-01', operation)[1]['status'], 'not_committed')
        status, view = self.request(first.target)
        self.assertEqual(status, 200, view)
        page = WorkMarkup(view)
        self.assertEqual(page.choices, {})
        self.assertEqual(page.forms, [first])
        self.assertEqual(self.imprints('A-01'), [])
        self.assertEqual(self.post_form(first)[0], 200)
        self.assertEqual(len(self.imprints('A-01')), 1)

    def test_resume_after_retirement(self):
        first = self.open_form('A-01', 1, 'P')
        self.discard_post_response(first)
        self.retire('S')
        self.substitute('A-01', 'T')
        self.restart()
        status, view = self.request(first.target)
        self.assertEqual(status, 200, view)
        actual_first = self.lookup('A-01', first.fields['operation_id'])[1]['receipt']
        self.assertIn(f'data-original-receipt="{actual_first["receipt_id"]}"', view)
        self.assertEqual(self.imprints('A-01'), [actual_first])
        self.assertEqual(set(WorkMarkup(view).choices), {(2, 'T')})
        new_url = WorkMarkup(view).choices[(2, 'T')]
        status, next_page = self.request(new_url)
        self.assertEqual(status, 200)
        forms = WorkMarkup(next_page).forms
        self.assertEqual(len(forms), 1)
        self.assertNotEqual(forms[0].fields['operation_id'], first.fields['operation_id'])
        self.assertEqual(self.post_form(forms[0])[0], 200)
        status, report = self.request('/api/papers/A-01/inspect', {})
        self.assertEqual(status, 201, report)
        self.assertEqual([entry['plate_id'] for entry in report['lineage']], ['P', 'T'])
        self.assertEqual(report['lineage'][0]['receipt_id'], actual_first['receipt_id'])
        self.assertEqual(len(self.imprints('A-01')), 2)

    def test_retire_before_second_imprint(self):
        _, first = self.press('A-01', 1, 'P')
        old = self.open_form('A-01', 2, 'S')
        self.retire('S')
        self.substitute('A-01', 'T')
        status, rejected = self.post_form(old)
        self.assertEqual(status, 409, rejected)
        self.assertIn('色版已停用：S', rejected)
        self.assertEqual(self.imprints('A-01'), [first])
        self.assertEqual(self.lookup('A-01', old.fields['operation_id'])[1]['status'], 'not_committed')
        self.assertEqual(set(WorkMarkup(rejected).choices), {(2, 'T')})
        _, second = self.press('A-01', 2, 'T')
        self.assertEqual([first, second], self.imprints('A-01'))
        self.assertEqual(second['plate_id'], 'T')

    def test_substitute_actual_basis(self):
        self.assertEqual(self.request('/api/plates/P')[1]['pattern'], self.request('/api/plates/Q')[1]['pattern'])
        _, first_a = self.press('A-01', 1, 'P')
        _, first_b = self.press('B-01', 1, 'Q')
        self.assertEqual(first_a['basis'], {'u': [11, 22], 'v': [14, 22]})
        self.assertEqual(first_b['basis'], {'u': [12, 22], 'v': [15, 22]})
        self.retire('S')
        self.retire('U')
        self.substitute('A-01', 'T')
        self.assertEqual(self.submit_intent('B-01', 'unlisted-T', 2, 'T')[0], 409)
        self.substitute('B-01', 'T')
        status, error = self.submit_intent('B-01', 'try-T-on-Q', 2, 'T')
        self.assertEqual(status, 409)
        self.assertIn('实际首压套准不相容', error['error'])
        self.assertEqual(WorkMarkup(self.request('/papers/B-01')[1]).choices, {})
        self.assertEqual(self.imprints('B-01'), [first_b])
        self.press('A-01', 2, 'T')
        self.assertEqual([item['plate_id'] for item in self.imprints('A-01')], ['P', 'T'])
        self.assertEqual(self.request('/api/papers/A-01/inspect', {})[0], 201)
        self.assertEqual(self.request('/api/papers/B-01/inspect', {})[0], 409)

    def test_substitute_requires_actual_first(self):
        first = self.open_form('A-01', 1, 'P')
        self.discard_post_response(first, truncate=True)
        self.retire('S')
        self.substitute('A-01', 'T')
        status, rejected = self.submit_intent('A-01', 'out-of-order-T', 2, 'T')
        self.assertEqual(status, 409, rejected)
        self.assertIn('缺少同纸首笔', rejected['error'])
        self.assertEqual(self.lookup('A-01', 'out-of-order-T')[1]['status'], 'not_committed')
        self.assertEqual(self.imprints('A-01'), [])
        status, page = self.request(first.target)
        self.assertEqual(status, 200)
        self.assertEqual(WorkMarkup(page).forms, [first])
        self.assertEqual(self.post_form(first)[0], 200)
        self.press('A-01', 2, 'T')
        self.assertEqual([item['plate_id'] for item in self.imprints('A-01')], ['P', 'T'])

    def test_retired_replay(self):
        _, first = self.press('A-01', 1, 'P')
        old, second = self.press('A-01', 2, 'S')
        self.retire('S')
        self.substitute('A-01', 'T')
        op_id = old.fields['operation_id']
        status, received = self.submit_intent('A-01', op_id, 2, 'S')
        self.assertEqual((status, received), (200, second))
        self.assertEqual(self.lookup('A-01', op_id)[1]['receipt'], second)
        status, page = self.post_form(old)
        self.assertEqual(status, 200, page)
        self.assertIn(f'data-original-receipt="{second["receipt_id"]}"', page)
        self.assertEqual(self.imprints('A-01'), [first, second])

    def test_retry_different_plate(self):
        form, receipt = self.press('A-01', 1, 'P')
        op_id = form.fields['operation_id']
        status, result = self.submit_intent('A-01', op_id, 1, 'Q')
        self.assertEqual(status, 409)
        self.assertIn('参数不一致', result['error'])
        status, page = self.request('/papers/A-01', {**form.fields, 'plate_id': 'Q'}, form=True)
        self.assertEqual(status, 409, page)
        self.assertEqual(self.lookup('A-01', op_id)[1]['receipt'], receipt)
        self.assertEqual(self.imprints('A-01'), [receipt])

    def test_foreign_paper_lookup(self):
        form, receipt = self.press('A-01', 1, 'P')
        op_id = form.fields['operation_id']
        status, result = self.lookup('B-01', op_id)
        self.assertEqual(status, 409)
        self.assertNotIn('receipt', result)
        status, page = self.request(form.target.replace('/papers/A-01', '/papers/B-01', 1))
        self.assertEqual(status, 409)
        self.assertNotIn(receipt['receipt_id'], page)
        self.assertEqual(WorkMarkup(page).choices, {})
        self.assertEqual(self.imprints('B-01'), [])
