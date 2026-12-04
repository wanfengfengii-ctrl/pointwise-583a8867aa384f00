import json

from tests.http_fixture import WorkbenchCase, plate_input


class ProofFlowTests(WorkbenchCase):
    def setUp(self):
        super().setUp()
        self.plate_p = plate_input('P', '芦苇轮廓')
        self.plate_s = plate_input('S', '水面蓝', (8, 20), ((3, 2), (6, 2)))
        self.plate_q = plate_input('Q', '芦苇轮廓', (10, 20), ((2, 2), (5, 2)))
        self.plate_u = plate_input('U', '水面灰', (12, 18), ((0, 4), (3, 4)))

    def register(self, source):
        code, body = self.request('/api/plates', source)
        self.assertEqual(code, 201, body)
        return body

    def test_issue_aligned_pair(self):
        first = self.register(self.plate_p)
        second = self.register(self.plate_s)
        expected = {'u': [11, 22], 'v': [14, 22]}
        self.assertEqual(first['basis'], expected)
        self.assertEqual(second['basis'], expected)
        self.assertEqual(first['origin'], [10, 20])
        self.assertEqual(second['marks'], self.plate_s['marks'])
        job = self.issue('sheet-17', 'P', 'S')
        status, queue = self.request('/')
        self.assertEqual(status, 200)
        in_queue = 'href="/papers/sheet-17"' in queue
        self.assertTrue(in_queue, queue)
        self.assertEqual([job['first_plate'], job['second_plate']], ['P', 'S'])
        self.open_form('sheet-17', 1, 'P')
        print('POINTWISE_SCENARIO ' + json.dumps({
            'case_id': 'V1.paper_grid', 'input': [self.plate_p, self.plate_s],
            'expected': [expected, expected], 'actual': [first['basis'], second['basis']],
            'downstream_expected': {'paper_id': 'sheet-17', 'queued': True, 'plan': ['P', 'S']},
            'downstream_actual': {'paper_id': job['paper_id'], 'queued': in_queue,
                                  'plan': [job['first_plate'], job['second_plate']]},
            'code_paths': ['proof/geometry.py', 'proof/pairing.py', 'jobs/issue.py', 'desk/queue.py'],
            'oracle': '手算 P 的 (10,20)+(1,2) 与 S 的 (8,20)+(3,2) 均为 (11,22)，v 点同理。',
        }, ensure_ascii=False))

    def test_reject_misalignment(self):
        first = self.register(self.plate_p)
        same_art = self.register(self.plate_q)
        self.assertEqual(first['pattern'], same_art['pattern'])
        self.assertEqual(same_art['basis'], {'u': [12, 22], 'v': [15, 22]})
        self.assertNotEqual(first['basis'], same_art['basis'])
        status, body = self.request('/api/pairs', {'first_plate': 'P', 'second_plate': 'Q'})
        self.assertEqual(status, 409, body)
        self.assertIn('套', body['error'] if '套' in body['error'] else '套' if '纸面基准不相容' in body['error'] else '')
        status, _ = self.request('/api/jobs', {'paper_id': 'bad-pair', 'approval_id': 1,
                                               'first_plate': 'P', 'second_plate': 'Q'})
        self.assertEqual(status, 404)
        self.assertNotIn('bad-pair', self.request('/')[1])
        self.assertEqual(self.request('/papers/bad-pair')[0], 404)
        different_names = plate_input('N')
        different_names['marks'][1]['name'] = 'w'
        self.register(different_names)
        self.assertEqual(self.request('/api/pairs', {'first_plate': 'P', 'second_plate': 'N'})[0], 409)

    def test_invalid_marks(self):
        invalid = [
            {'origin': None}, {'origin': [10]}, {'origin': [True, 20]}, {'origin': [10.5, 20]},
            {'marks': []}, {'marks': [{'name': 'u', 'x': 1}]},
            {'marks': [{'name': 'u', 'x': 1, 'y': '2'}]},
            {'marks': [{'name': ' ', 'x': 1, 'y': 2}]},
            {'marks': [{'name': 'u', 'x': 1, 'y': 2}, {'name': 'u', 'x': 4, 'y': 2}]},
        ]
        for patch in invalid:
            with self.subTest(patch=patch):
                status, body = self.request('/api/plates', {**self.plate_p, **patch})
                self.assertEqual(status, 409, body)
                self.assertEqual(self.request('/api/plates/P')[0], 404)
        self.assertEqual(self.request('/api/pairs', {'first_plate': 'P', 'second_plate': 'S'})[0], 404)

    def test_ordered_approval(self):
        self.register(self.plate_p)
        self.register(self.plate_s)
        approval = self.approval('P', 'S')
        data = {'paper_id': 'C-01', 'approval_id': approval['approval_id'],
                'first_plate': 'S', 'second_plate': 'P'}
        self.assertEqual(self.request('/api/jobs', data)[0], 409)
        self.assertNotIn('C-01', self.request('/')[1])
        self.assertEqual(self.request('/papers/C-01')[0], 404)
        self.restart()
        data.update(first_plate='P', second_plate='S')
        self.assertEqual(self.request('/api/jobs', data)[0], 201)
        self.open_form('C-01', 1, 'P')
        self.retire('S')
        data['paper_id'] = 'C-02'
        self.assertEqual(self.request('/api/jobs', data)[0], 409)
        self.assertEqual(self.request('/papers/C-02')[0], 404)

    def test_duplicate_paper(self):
        for plate in (self.plate_p, self.plate_s, self.plate_q, self.plate_u):
            self.register(plate)
        original = self.issue('C-01', 'P', 'S')
        alternate = self.approval('Q', 'U')
        result = self.request('/api/jobs', {'paper_id': 'C-01', 'approval_id': alternate['approval_id'],
                                            'first_plate': 'Q', 'second_plate': 'U'})
        self.assertEqual(result[0], 409)
        queue = self.request('/')[1]
        self.assertEqual(queue.count('href="/papers/C-01"'), 1)
        self.assertIn('P → S', queue)
        self.assertNotIn('Q → U', queue)
        self.open_form('C-01', 1, 'P')
        self.substitute('C-01', 'U')
        status, candidate = self.request('/api/papers/C-01/substitutes', {'plate_id': 'U'})
        self.assertEqual(status, 201)
        self.assertEqual(candidate['job_id'], original['job_id'])

    def test_seed_restart(self):
        self.assertTrue(self.seed())
        form, receipt = self.press('A-01', 1, 'P')
        self.retire('S')
        self.assertFalse(self.seed())
        self.restart()
        self.assertFalse(self.seed())
        self.assertFalse(self.request('/api/plates/S')[1]['available'])
        self.assertEqual(self.lookup('A-01', form.fields['operation_id'])[1]['receipt'], receipt)
        self.assertEqual(self.imprints('A-01'), [receipt])
        self.assertIn('href="/papers/A-01"', self.request('/')[1])

    def test_seed_conflict_rolls_back_entire_import(self):
        self.register(self.plate_q)
        with self.assertRaisesRegex(ValueError, '已登记'):
            self.seed()
        self.assertEqual(self.request('/api/plates/P')[0], 404)
        self.assertEqual(self.request('/api/plates/S')[0], 404)
        self.assertEqual(self.request('/api/plates/T')[0], 404)
        self.assertEqual(self.request('/api/plates/Q')[0], 200)
        self.assertNotIn('href="/papers/', self.request('/')[1])
        with self.assertRaisesRegex(ValueError, '已登记'):
            self.seed()
