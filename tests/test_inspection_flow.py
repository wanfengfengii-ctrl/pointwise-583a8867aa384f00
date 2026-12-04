from tests.http_fixture import WorkbenchCase, plate_input


class InspectionFlowTests(WorkbenchCase):
    def test_incomplete_paper(self):
        self.seed()
        _, first = self.press('A-01', 1, 'P')
        status, result = self.request('/api/papers/A-01/inspect', {})
        self.assertEqual(status, 409)
        self.assertIn('欠印', result['error'])
        self.assertNotIn('acceptance_id', result)
        status, page = self.request('/papers/A-01/inspect', {})
        self.assertEqual(status, 409)
        self.assertIn('欠印', page)
        self.assertEqual(self.request('/api/acceptances/A-1')[0], 404)
        _, second = self.press('A-01', 2, 'S')
        status, page = self.request('/papers/A-01/inspect', {})
        self.assertEqual(status, 201)
        status, report = self.request('/api/papers/A-01/inspect', {})
        self.assertEqual(status, 201)
        self.assertIn('/acceptances/' + report['acceptance_id'], page)
        self.assertEqual([item['receipt_id'] for item in report['lineage']],
                         [first['receipt_id'], second['receipt_id']])
        self.assertEqual(self.request('/api/acceptances/' + report['acceptance_id']), (200, report))

    def test_historical_second_plate(self):
        first_plate = plate_input('Z1')
        second_plate = plate_input('A2', '水面蓝', (8, 20), ((3, 2), (6, 2)))
        for plate in (first_plate, second_plate):
            self.assertEqual(self.request('/api/plates', plate)[0], 201)
        self.issue('archive-paper', 'Z1', 'A2')
        first_form, first = self.press('archive-paper', 1, 'Z1')
        second_form, second = self.press('archive-paper', 2, 'A2')
        self.retire('A2')
        self.restart()
        self.assertEqual(self.lookup('archive-paper', second_form.fields['operation_id'])[1]['receipt'], second)
        self.assertEqual(self.post_form(second_form)[0], 200)
        status, sealed = self.request('/api/papers/archive-paper/inspect', {})
        self.assertEqual(status, 201)
        expected = [
            {'sequence': 1, 'plate_id': 'Z1', 'operation_id': first_form.fields['operation_id'],
             'receipt_id': first['receipt_id']},
            {'sequence': 2, 'plate_id': 'A2', 'operation_id': second_form.fields['operation_id'],
             'receipt_id': second['receipt_id']},
        ]
        self.assertEqual(sealed['paper_id'], 'archive-paper')
        self.assertEqual(sealed['lineage'], expected)
        self.retire('Z1')
        self.restart()
        number = sealed['acceptance_id']
        self.assertEqual(self.request('/api/acceptances/' + number), (200, sealed))
        self.assertEqual(self.request('/api/papers/archive-paper/inspect', {}), (201, sealed))
        status, page = self.request('/acceptances/' + number)
        self.assertEqual(status, 200)
        first_label = '第 1 笔 Z1 · 原执 ' + first['receipt_id']
        second_label = '第 2 笔 A2 · 原执 ' + second['receipt_id']
        self.assertIn(first_label, page)
        self.assertIn(second_label, page)
        self.assertLess(page.index(first_label), page.index(second_label))
        self.assertEqual(self.imprints('archive-paper'), [first, second])

    def test_unknown_number(self):
        self.assertEqual(self.request('/api/acceptances/missing'), (404, {'error': '未知验收号：missing'}))
        status, text = self.request('/acceptances/missing')
        self.assertEqual(status, 404)
        self.assertIn('未知验收号', text)
