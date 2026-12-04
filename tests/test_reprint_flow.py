import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic
from urllib.parse import quote

from reprint_fixture import Desk, prepare
from tests.http_fixture import WorkMarkup


class ReprintFlowCase:
    """双工作台用例基类：在临时目录内启动内外两个独立库。"""

    def build(self, case='contested'):
        from tempfile import TemporaryDirectory
        from pathlib import Path

        self.directory = self.enterContext(TemporaryDirectory(prefix='reprint-test-'))
        root = Path(self.directory)
        self.inside = self.enterContext(Desk(root / 'inside.sqlite3'))
        self.outside = self.enterContext(Desk(root / 'outside.sqlite3'))
        self.opening = prepare(self.inside, case)

    def open_group(self, payload=None):
        return self.inside.request('/api/reprints', payload or self.opening)

    def grant_of(self, opened):
        return opened['grant']

    def group_path(self, group, *parts):
        path = '/api/reprints/' + quote(group, safe='')
        if parts:
            path += '/' + '/'.join(quote(part, safe='') for part in parts)
        return path


import unittest


class ReprintFlowTests(unittest.TestCase, ReprintFlowCase):
    def setUp(self):
        self.build('contested')

    def test_open_group_freezes_grant_and_rules(self):
        code, opened = self.open_group()
        self.assertEqual(code, 201, opened)
        self.assertIn('rule', opened)
        grant = opened['grant']
        self.assertEqual(grant['paper_id'], 'A-01')
        self.assertEqual(grant['group_id'], opened['group_id'])
        self.assertEqual(sorted(s['screen_id'] for s in grant['screens']), ['t-1', 'v-1'])
        papers = {item['paper_id']: item for item in opened['papers']}
        self.assertEqual(set(papers), {'A-01', 'A-02', 'A-03'})
        # 发单冻结：外桌未核回时内台没有可办实压
        self.assertEqual(papers['A-02']['available_screen_ids'], [])
        self.assertEqual(papers['A-03']['available_screen_ids'], [])
        self.assertIsNotNone(papers['A-02']['reason'])
        self.assertIsNone(opened['outside_receipt'])
        self.assertEqual(opened['unreturned_screen_ids'], [])

    def test_open_replay_same_params(self):
        _, first = self.open_group()
        code, second = self.open_group()
        self.assertEqual(code, 201)
        self.assertEqual(second, first)
        # 同号改报
        changed = dict(self.opening, outside_paper_id='A-02')
        code, err = self.open_group(changed)
        self.assertEqual(code, 409, err)
        self.assertIn('参数不一致', err['error'])

    def test_open_conflicts_and_validation(self):
        code, _ = self.open_group()
        self.assertEqual(code, 201)
        # 同纸不能重复开组
        again = dict(self.opening, operation_id='open-again')
        code, err = self.open_group(again)
        self.assertEqual(code, 409, err)
        self.assertIn('已属补印组', err['error'])
        # 格式错误均为 400
        for index, patch in enumerate((
            {'paper_ids': ['A-01', 'A-02']},
            {'paper_ids': ['A-01', 'A-02', 'A-02']},
            {'screens': []},
            {'screens': [{'screen_id': 's'}]},
            {'operation_id': '   '},
            {'outside_paper_id': 'NOPE'},
        )):
            bad = dict(self.opening, **patch)
            if index != 4:
                bad['operation_id'] = f'bad-{index}'
            code, err = self.open_group(bad)
            self.assertEqual(code, 400, (patch, err))
        # 未知原纸 404
        bad = dict(self.opening, paper_ids=['A-01', 'A-02', 'NOPE'], operation_id='o-404')
        self.assertEqual(self.open_group(bad)[0], 404)
        # 未知色版 409
        bad = dict(self.opening,
                   screens=[{'screen_id': 'x-1', 'plate_id': 'NOPE'}], operation_id='o-plate')
        self.assertEqual(self.open_group(bad)[0], 409)

    def test_old_entry_blocks_ordinary_second_press(self):
        _, opened = self.open_group()
        for paper in ('A-01', 'A-02', 'A-03'):
            code, body = self.inside.request(
                '/api/imprints', {'paper_id': paper, 'operation_id': 'ord-' + paper,
                                  'sequence': 2, 'plate_id': 'W'})
            self.assertEqual(code, 409, body)
            page = self.inside.request('/papers/' + quote(paper, safe=''))[1]
            self.assertIn('补印交接', page)
            self.assertEqual(WorkMarkup(page).choices, {})
        # 组外普通纸照常（独立样例纸不在本组）
        self.build_independent_paper()

    def build_independent_paper(self):
        payload = {
            'plate_id': 'Z', 'pattern': '独立图', 'origin': [10, 20],
            'marks': [{'name': 'u', 'x': 1, 'y': 2}, {'name': 'v', 'x': 4, 'y': 2}],
        }
        self.assertEqual(self.inside.request('/api/plates', payload)[0], 201)
        approval = self.inside.request('/api/pairs',
                                       {'first_plate': 'P', 'second_plate': 'Z'})[1]
        job = {'paper_id': 'C-09', 'approval_id': approval['approval_id'],
               'first_plate': 'P', 'second_plate': 'Z'}
        self.assertEqual(self.inside.request('/api/jobs', job)[0], 201)
        self.inside.request('/api/imprints',
                            {'paper_id': 'C-09', 'operation_id': 'c09-first',
                             'sequence': 1, 'plate_id': 'P'})
        code, second = self.inside.request(
            '/api/imprints', {'paper_id': 'C-09', 'operation_id': 'c09-second',
                              'sequence': 2, 'plate_id': 'Z'})
        self.assertEqual(code, 200, second)

    def test_full_contested_handover(self):
        _, opened = self.open_group()
        group = opened['group_id']
        grant = opened['grant']
        # 外桌装单
        code, loaded = self.outside.request('/api/reprints/load',
                                            {'operation_id': 'load-1', 'grant': grant})
        self.assertEqual(code, 201, loaded)
        self.assertEqual(sorted(loaded['available_screen_ids']), ['t-1', 'v-1'])
        # 外桌不掌握内台实体
        self.assertEqual(self.outside.request('/api/plates/P')[0], 404)
        # 外桌任一获准实物可实压一次
        code, receipt = self.outside.request(
            self.group_path(group, 'press'),
            {'operation_id': 'op-t', 'paper_id': 'A-01', 'screen_id': 't-1'})
        self.assertEqual(code, 200, receipt)
        self.assertEqual(receipt['plate_id'], 'T')
        self.assertTrue(receipt['receipt_id'].startswith('OR-'))
        # 不能重复实压
        code, err = self.outside.request(
            self.group_path(group, 'press'),
            {'operation_id': 'op-v', 'paper_id': 'A-01', 'screen_id': 'v-1'})
        self.assertEqual(code, 409, err)
        # 同号同参复领返回首次结果，改报 409
        code, replay = self.outside.request(
            self.group_path(group, 'press'),
            {'operation_id': 'op-t', 'paper_id': 'A-01', 'screen_id': 't-1'})
        self.assertEqual(code, 200)
        self.assertEqual(replay, receipt)
        code, err = self.outside.request(
            self.group_path(group, 'press'),
            {'operation_id': 'op-t', 'paper_id': 'A-01', 'screen_id': 'v-1'})
        self.assertEqual(code, 409)
        # 内台在外桌核回前，乙、丙均须等待（领了 T、V 两张）
        status = self.inside.request(self.group_path(group))[1]
        by_paper = {p['paper_id']: p for p in status['papers']}
        self.assertEqual(by_paper['A-02']['available_screen_ids'], [])
        self.assertEqual(by_paper['A-03']['available_screen_ids'], [])
        # 核回不符 409
        bad = dict(receipt, screen_id='v-1')
        self.assertEqual(self.inside.request(
            self.group_path(group, 'receive'),
            {'operation_id': 'rcv-bad', 'receipt': bad})[0], 409)
        # 正确核回
        code, confirmed = self.inside.request(
            self.group_path(group, 'receive'),
            {'operation_id': 'rcv-1', 'receipt': receipt})
        self.assertEqual(code, 200, confirmed)
        self.assertEqual(confirmed['operation_id'], 'op-t')
        self.assertEqual(confirmed['screen_id'], 't-1')
        status = self.inside.request(self.group_path(group))[1]
        self.assertEqual(status['unreturned_screen_ids'], ['v-1'])
        by_paper = {p['paper_id']: p for p in status['papers']}
        # 核回实用 T 后乙可用 W；丙的 V 仍须先点收
        self.assertEqual(by_paper['A-02']['available_screen_ids'], ['w-1'])
        self.assertEqual(by_paper['A-03']['available_screen_ids'], [])
        self.assertEqual(self.inside.request(
            self.group_path(group, 'press'),
            {'operation_id': 'early-v', 'paper_id': 'A-03', 'screen_id': 'v-1'})[0], 409)
        # 余版点收：串用、漏报均 409
        self.assertEqual(self.inside.request(
            self.group_path(group, 'return'),
            {'operation_id': 'ret-bad', 'screen_ids': ['t-1']})[0], 409)
        self.assertEqual(self.inside.request(
            self.group_path(group, 'return'),
            {'operation_id': 'ret-empty', 'screen_ids': []})[0], 409)
        code, returned = self.inside.request(
            self.group_path(group, 'return'),
            {'operation_id': 'ret-1', 'screen_ids': ['v-1']})
        self.assertEqual(code, 200, returned)
        # 内台两笔实压
        code, r2 = self.inside.request(
            self.group_path(group, 'press'),
            {'operation_id': 'p-w', 'paper_id': 'A-02', 'screen_id': 'w-1'})
        self.assertEqual(code, 200, r2)
        self.assertEqual(r2['plate_id'], 'W')
        # w-1 已耗用，丙只能用点收回库的 v-1
        code, r3 = self.inside.request(
            self.group_path(group, 'press'),
            {'operation_id': 'p-v', 'paper_id': 'A-03', 'screen_id': 'v-1'})
        self.assertEqual(code, 200, r3)
        self.assertEqual(r3['plate_id'], 'V')
        # 两桌不得重复消耗同一实物号
        code, err = self.inside.request(
            self.group_path(group, 'press'),
            {'operation_id': 'p-w-again', 'paper_id': 'A-02', 'screen_id': 'w-1'})
        self.assertEqual(code, 409, err)
        # 实压事实与验收 lineage
        facts = self.inside.request('/api/papers/A-03/imprints')[1]['imprints']
        self.assertEqual([(f['sequence'], f['plate_id'], f.get('screen_id')) for f in facts],
                         [(1, 'P', None), (2, 'V', 'v-1')])
        for paper, screen, plate, operation in (
                ('A-02', 'w-1', 'W', 'p-w'), ('A-03', 'v-1', 'V', 'p-v')):
            code, acceptance = self.inside.request(
                f'/api/papers/{quote(paper, safe="")}/inspect', {})
            self.assertEqual(code, 201, acceptance)
            second = acceptance['lineage'][1]
            self.assertEqual((second['screen_id'], second['plate_id'], second['operation_id']),
                             (screen, plate, operation))
            self.assertNotIn('screen_id', acceptance['lineage'][0])
        # 外桌纸验收保留外桌操作号
        code, acceptance = self.inside.request('/api/papers/A-01/inspect', {})
        self.assertEqual(code, 201)
        second = acceptance['lineage'][1]
        self.assertEqual((second['screen_id'], second['operation_id']), ('t-1', 'op-t'))
        self.assertEqual(second['receipt_id'], confirmed['receipt_id'])
        # 固定件从原地址领取
        number = acceptance['acceptance_id']
        self.assertEqual(self.inside.request('/api/acceptances/' + number)[1], acceptance)

    def test_safety_waits_when_outcome_unknown(self):
        _, opened = self.open_group()
        group = opened['group_id']
        grant = opened['grant']
        self.outside.request('/api/reprints/load', {'operation_id': 'load', 'grant': grant})
        # 仅 w-1 在内台；外桌结果未知时乙先取 w-1 会使丙在某结果下无版可用
        code, err = self.inside.request(
            self.group_path(group, 'press'),
            {'operation_id': 'unsafe-w', 'paper_id': 'A-02', 'screen_id': 'w-1'})
        self.assertEqual(code, 409, err)
        self.assertIn('齐套', err['error'])
        # 未添实压
        self.assertEqual(len(self.inside.request('/api/papers/A-02/imprints')[1]['imprints']), 1)

    def test_outside_works_disconnected_and_lookup_after_restart(self):
        _, opened = self.open_group()
        group = opened['group_id']
        grant = opened['grant']
        self.outside.request('/api/reprints/load', {'operation_id': 'load-1', 'grant': grant})
        # 发出实压但丢弃响应
        self.outside.request(
            self.group_path(group, 'press'),
            {'operation_id': 'lost-op', 'paper_id': 'A-01', 'screen_id': 'v-1'}, discard=True)
        self.outside.restart()
        # 断联重开后按原号取回
        code, lookup = self.outside.request(
            self.group_path(group, 'operations', 'lost-op'))
        self.assertEqual(code, 200, lookup)
        self.assertEqual(lookup['status'], 'committed')
        self.assertEqual(lookup['response']['screen_id'], 'v-1')
        receipt = lookup['response']
        # 内台核回后全流程仍可完成
        self.inside.request(self.group_path(group, 'receive'),
                            {'operation_id': 'rcv', 'receipt': receipt})
        self.inside.request(self.group_path(group, 'return'),
                            {'operation_id': 'ret', 'screen_ids': ['t-1']})
        self.inside.request(self.group_path(group, 'press'),
                            {'operation_id': 'p-t', 'paper_id': 'A-02', 'screen_id': 't-1'})
        self.inside.request(self.group_path(group, 'press'),
                            {'operation_id': 'p-w', 'paper_id': 'A-03', 'screen_id': 'w-1'})
        for paper in ('A-01', 'A-02', 'A-03'):
            self.assertEqual(
                self.inside.request(f'/api/papers/{quote(paper, safe="")}/inspect', {})[0], 201)

    def test_restart_readback_both_desks(self):
        _, opened = self.open_group()
        group = opened['group_id']
        grant = opened['grant']
        self.outside.request('/api/reprints/load', {'operation_id': 'load', 'grant': grant})
        receipt = self.outside.request(
            self.group_path(group, 'press'),
            {'operation_id': 'op', 'paper_id': 'A-01', 'screen_id': 't-1'})[1]
        self.inside.request(self.group_path(group, 'receive'),
                            {'operation_id': 'rcv', 'receipt': receipt})
        self.inside.restart()
        self.outside.restart()
        inside_status = self.inside.request(self.group_path(group))[1]
        self.assertEqual(inside_status['outside_receipt']['operation_id'], 'op')
        outside_status = self.outside.request(self.group_path(group))[1]
        self.assertEqual(outside_status['receipt']['operation_id'], 'op')
        # 操作号两桌分别认
        self.assertEqual(self.inside.request(
            self.group_path(group, 'operations', 'op'))[1]['status'], 'not_committed')
        self.assertEqual(self.outside.request(
            self.group_path(group, 'operations', 'op'))[1]['status'], 'committed')

    def test_eligibility_frozen_at_open(self):
        _, opened = self.open_group()
        group = opened['group_id']
        # 开组后名录变动不改变组内资格
        self.inside.request('/api/papers/A-02/substitutes', {'plate_id': 'V'})
        self.inside.request('/api/plates/T/retire', {})
        status = self.inside.request(self.group_path(group))[1]
        self.assertIn('t-1', [s['screen_id'] for s in status['grant']['screens']])
        # 普通印单资格规则不变
        page = self.inside.request('/papers/A-02')[1]
        self.assertIn('data-reprint-group', page)

    def test_unknown_group_and_operation_404(self):
        self.assertEqual(self.inside.request('/api/reprints/G-999')[0], 404)
        self.assertEqual(self.outside.request('/api/reprints/G-999')[0], 404)
        _, opened = self.open_group()
        group = opened['group_id']
        code, body = self.inside.request(self.group_path(group, 'operations', 'missing'))
        self.assertEqual(code, 200)
        self.assertEqual(body['status'], 'not_committed')

    def test_press_validation_400_and_409(self):
        _, opened = self.open_group()
        group = opened['group_id']
        # 格式错误 400，不添实压
        code, err = self.inside.request(
            self.group_path(group, 'press'),
            {'operation_id': '', 'paper_id': 'A-02', 'screen_id': 'w-1'})
        self.assertEqual(code, 400, err)
        # 外桌纸不能在内台压
        code, err = self.inside.request(
            self.group_path(group, 'press'),
            {'operation_id': 'x1', 'paper_id': 'A-01', 'screen_id': 't-1'})
        self.assertEqual(code, 409, err)
        # 未获准实物
        code, err = self.inside.request(
            self.group_path(group, 'press'),
            {'operation_id': 'x2', 'paper_id': 'A-02', 'screen_id': 'v-1'})
        self.assertEqual(code, 409, err)
        # 外桌装单格式错误
        code, err = self.outside.request('/api/reprints/load', {'operation_id': 'load'})
        self.assertEqual(code, 400, err)


class PendingReprintTests(unittest.TestCase, ReprintFlowCase):
    def setUp(self):
        self.build('independent')

    def test_pending_lookup_while_write_blocked(self):
        _, opened = self.open_group()
        group = opened['group_id']
        blocker = sqlite3.connect(self.inside.database, timeout=10)
        blocker.execute('BEGIN IMMEDIATE')
        pool = ThreadPoolExecutor(max_workers=1)
        future = pool.submit(
            self.inside.request, f'/api/reprints/{group}/press',
            {'operation_id': 'pend-1', 'paper_id': 'A-02', 'screen_id': 'w-1'})
        try:
            deadline = monotonic() + 3
            while not self.inside.server.reprint_in_flight.has(group, 'inside', 'pend-1') \
                    and monotonic() < deadline:
                Event().wait(0.005)
            self.assertTrue(self.inside.server.reprint_in_flight.has(group, 'inside', 'pend-1'))
            code, look = self.inside.request(
                f'/api/reprints/{group}/operations/pend-1')
            self.assertEqual((code, look['status']), (202, 'pending'))
            code, _err = self.inside.request(
                f'/api/reprints/{group}/press',
                {'operation_id': 'pend-1', 'paper_id': 'A-02', 'screen_id': 'x'})
            self.assertEqual(code, 409)
        finally:
            blocker.rollback()
        self.assertEqual(future.result()[0], 200)
        code, look = self.inside.request(
            f'/api/reprints/{group}/operations/pend-1')
        self.assertEqual((code, look['status']), (200, 'committed'))


class IndependentScenarioTests(unittest.TestCase, ReprintFlowCase):
    def setUp(self):
        self.build('independent')

    def test_inside_press_before_outside_receipt(self):
        _, opened = self.open_group()
        group = opened['group_id']
        # 乙只用 W，w-1 留在内台，外桌任何结果下都安全
        status = self.inside.request(self.group_path(group))[1]
        by_paper = {p['paper_id']: p for p in status['papers']}
        self.assertEqual(by_paper['A-02']['available_screen_ids'], ['w-1'])
        code, receipt = self.inside.request(
            self.group_path(group, 'press'),
            {'operation_id': 'w-now', 'paper_id': 'A-02', 'screen_id': 'w-1'})
        self.assertEqual(code, 200, receipt)
        grant = opened['grant']
        self.outside.request('/api/reprints/load', {'operation_id': 'load', 'grant': grant})
        outside_receipt = self.outside.request(
            self.group_path(group, 'press'),
            {'operation_id': 'ot', 'paper_id': 'A-01', 'screen_id': 't-1'})[1]
        self.inside.request(self.group_path(group, 'receive'),
                            {'operation_id': 'rcv', 'receipt': outside_receipt})
        self.inside.request(self.group_path(group, 'return'),
                            {'operation_id': 'ret', 'screen_ids': ['v-1']})
        self.assertEqual(self.inside.request(
            self.group_path(group, 'press'),
            {'operation_id': 'pv', 'paper_id': 'A-03', 'screen_id': 'v-1'})[0], 200)
        for paper in ('A-01', 'A-02', 'A-03'):
            self.assertEqual(
                self.inside.request(f'/api/papers/{quote(paper, safe="")}/inspect', {})[0], 201)


class ImpossibleScenarioTests(unittest.TestCase, ReprintFlowCase):
    def setUp(self):
        self.build('impossible')

    def test_open_fails_ordinary_flow_continues(self):
        code, err = self.inside.request('/api/reprints', self.opening)
        self.assertEqual(code, 409, err)
        self.assertIn('开组无解', err['error'])
        # 三张原纸仍属普通流程
        code, _ = self.inside.request(
            '/api/imprints', {'paper_id': 'A-02', 'operation_id': 'ord-w',
                              'sequence': 2, 'plate_id': 'W'})
        self.assertEqual(code, 200)
        self.assertEqual(self.inside.request('/api/papers/A-02/inspect', {})[0], 201)
        page = self.inside.request('/papers/A-02')[1]
        self.assertNotIn('data-reprint-group', page)


class ReprintWebPageTests(unittest.TestCase, ReprintFlowCase):
    def setUp(self):
        self.build('contested')

    def test_web_pages_and_forms(self):
        # 首页含开组入口与装单入口
        home = self.inside.request('/reprints')[1]
        self.assertIn('新开补印组', home)
        self.assertIn('外桌装单', home)
        # 原纸工作页显示补印入口
        page = self.inside.request('/papers/A-02')[1]
        self.assertIn('data-reprint-entry', page)
        # 表单开组
        form = {
            'operation_id': self.opening['operation_id'],
            'paper_ids': ','.join(self.opening['paper_ids']),
            'outside_paper_id': self.opening['outside_paper_id'],
            'screens': ','.join(f"{s['screen_id']}:{s['plate_id']}"
                                for s in self.opening['screens']),
        }
        code, page = self.inside.request('/reprints', form, form=True)
        self.assertEqual(code, 200, page)
        self.assertIn('data-rule', page)
        self.assertIn('t-1', page)
        self.assertIn('领件规则与获准网版', page)
        # 外桌表单装单
        group = 'G-001'
        grant = self.inside.request('/api/reprints/G-001')[1]['grant']
        code, page = self.outside.request(
            '/reprints/load',
            {'operation_id': 'web-load', 'grant': json.dumps(grant, ensure_ascii=False)},
            form=True)
        self.assertEqual(code, 200, page)
        self.assertIn('t-1', page)
        # 外桌网页实压表单
        code, page = self.outside.request(
            f'/reprints/{group}/press',
            {'operation_id': 'web-press', 'paper_id': 'A-01', 'screen_id': 't-1'}, form=True)
        self.assertEqual(code, 200, page)
        self.assertIn('data-outside-receipt', page)
        # 内台组页显示待核
        page = self.inside.request(f'/reprints/{group}')[1]
        self.assertIn('外桌原执尚未核回', page)
        # 查回 GET（网页动作返回 JSON）
        receipt = self.outside.request('/api/reprints/G-001')[1]['receipt']
        self.inside.request(f'/api/reprints/{group}/receive',
                            {'operation_id': 'web-rcv', 'receipt': receipt})
        code, body = self.inside.request(
            f'/reprints/{group}/operations?operation_id=web-rcv')
        self.assertEqual(code, 200, body)
        self.assertEqual(body['status'], 'committed')
        # 组页已显示核回原执
        page = self.inside.request(f'/reprints/{group}')[1]
        self.assertIn('data-outside-receipt', page)
        self.assertIn('v-1', page)


if __name__ == '__main__':
    unittest.main()
