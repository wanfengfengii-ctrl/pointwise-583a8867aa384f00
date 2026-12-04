"""内台补印组的开组、实压、外桌原执核回、余版点收与查回。"""
import json
from sqlite3 import Connection

from press.imprint import read_imprints, store_imprint
from press.operations import ImprintRequest
from proof.geometry import RegistrationBasis, match_basis
from reprint.allocation import can_complete
from reprint.state import ReprintInFlight, ReprintOperation
from reprint.validation import ReprintInputError

RULE = ('每件一次性小网版仅耗用一次；外桌领件内任一获准实物可落印一次；'
        '内台实压须在实物回库、本纸获准且外桌每种尚可能结果下仍能齐套时方可办理。')


class GroupMissing(KeyError):
    pass


def _load_json(value):
    return json.loads(value)


def _read_group(db: Connection, group_id: str) -> dict:
    row = db.execute('SELECT * FROM reprint_groups WHERE group_id = ?', (group_id,)).fetchone()
    if row is None:
        raise GroupMissing(f'未知补印组：{group_id}')
    group = dict(row)
    papers = [dict(item) for item in db.execute(
        'SELECT * FROM reprint_papers WHERE group_id = ? ORDER BY position', (group_id,))]
    for paper in papers:
        paper['eligible_plates'] = _load_json(paper['eligible_plates'])
        paper['eligible_screens'] = _load_json(paper['eligible_screens'])
        paper['first_basis_obj'] = _load_json(paper['first_basis'])
    screens = [dict(item) for item in db.execute(
        'SELECT * FROM reprint_screens WHERE group_id = ? ORDER BY screen_id', (group_id,))]
    group['papers'] = papers
    group['screens'] = screens
    return group


def get_paper_group_id(db: Connection, paper_id: str) -> str | None:
    row = db.execute('SELECT group_id FROM reprint_papers WHERE paper_id = ?', (paper_id,)).fetchone()
    return None if row is None else row['group_id']


def _find_paper(group: dict, paper_id: str) -> dict:
    for paper in group['papers']:
        if paper['paper_id'] == paper_id:
            return paper
    raise ValueError(f'原纸不在补印组内：{paper_id}')


def _find_screen(group: dict, screen_id: str) -> dict:
    for screen in group['screens']:
        if screen['screen_id'] == screen_id:
            return screen
    raise ValueError(f'实物不在补印组内：{screen_id}')


def _record_operation(db: Connection, group: dict, desk: str, operation: ReprintOperation,
                      response: dict, status_code: int):
    db.execute(
        '''INSERT INTO reprint_operations
           (group_id, desk, operation_id, kind, request_snapshot, response_snapshot, status_code)
           VALUES (?, ?, ?, ?, ?, ?, ?)''',
        (group['group_id'], desk, operation.operation_id, operation.kind,
         json.dumps(operation.request, ensure_ascii=False),
         json.dumps(response, ensure_ascii=False), status_code),
    )


def _replay(db: Connection, group_id: str, desk: str, operation_id: str,
            expected_request: dict | None = None) -> tuple[dict, int] | None:
    row = db.execute(
        '''SELECT request_snapshot, response_snapshot, status_code FROM reprint_operations
           WHERE group_id = ? AND desk = ? AND operation_id = ?''',
        (group_id, desk, operation_id),
    ).fetchone()
    if row is None:
        return None
    request = _load_json(row['request_snapshot'])
    if expected_request is not None and request != expected_request:
        raise ValueError('同一操作号的办理参数不一致')
    return _load_json(row['response_snapshot']), row['status_code']


def _eligible_plates_for(db: Connection, paper_id: str, first_basis) -> list[str]:
    """发单时冻结：该纸已登记、仍在用且与实际首压套准的替代色版。"""
    job = db.execute('SELECT * FROM jobs WHERE paper_id = ?', (paper_id,)).fetchone()
    if job is None:
        raise KeyError(f'原纸尚未签发印单：{paper_id}')
    rows = db.execute(
        '''SELECT p.plate_id, p.available, p.basis FROM substitutes AS s
           JOIN plates AS p USING (plate_id) WHERE s.job_id = ? ORDER BY p.plate_id''',
        (job['job_id'],))
    plates = []
    for row in rows:
        if not row['available']:
            continue
        if match_basis(first_basis, RegistrationBasis.from_dict(_load_json(row['basis']))):
            plates.append(row['plate_id'])
    return plates


def open_group(db: Connection, active: ReprintInFlight, operation_id: str, paper_ids: list[str],
               outside_paper_id: str, screens: list[dict]) -> tuple[dict, int]:
    operation = ReprintOperation('*', 'inside', operation_id, 'open',
                                 {'operation_id': operation_id, 'paper_ids': paper_ids,
                                  'outside_paper_id': outside_paper_id, 'screens': screens})
    # 操作号在所有内台补印组内唯一，同号同参复领返回首次结果。
    prior = db.execute(
        'SELECT group_id FROM reprint_operations WHERE desk = ? AND operation_id = ?',
        ('inside', operation_id)).fetchone()
    if prior is not None:
        replay = _replay(db, prior['group_id'], 'inside', operation_id, operation.request)
        if replay is None:
            raise ValueError('同一操作号的办理参数不一致')
        return replay
    if db.execute('SELECT 1 FROM imprints WHERE operation_id = ?', (operation_id,)).fetchone():
        raise ValueError('同一操作号的办理参数不一致')

    # 先做实体存在与格式关系校验（404 / 400），再做业务冲突校验（409）。
    if outside_paper_id not in paper_ids:
        raise ReprintInputError('outside_paper_id 须为三张原纸之一')
    for paper_id in paper_ids:
        job = db.execute('SELECT paper_id FROM jobs WHERE paper_id = ?', (paper_id,)).fetchone()
        if job is None:
            raise KeyError(f'原纸尚未签发印单：{paper_id}')

    facts_by_paper = {}
    for paper_id in paper_ids:
        if get_paper_group_id(db, paper_id) is not None:
            raise ValueError(f'原纸已属补印组，不能重复开组：{paper_id}')
        facts = read_imprints(db, paper_id)
        if len(facts) != 1 or facts[0].request.sequence != 1:
            raise ValueError(f'补印组仅受理仅有首压的原纸：{paper_id}')
        facts_by_paper[paper_id] = facts[0]
    if db.execute('SELECT 1 FROM acceptances WHERE paper_id IN (?, ?, ?)', paper_ids).fetchone():
        raise ValueError('已签验收的原纸不能再开补印组')

    screen_index = {}
    for screen in screens:
        plate = db.execute('SELECT basis FROM plates WHERE plate_id = ?',
                           (screen['plate_id'],)).fetchone()
        if plate is None:
            raise ValueError(f"未知色版：{screen['plate_id']}")
        screen_index[screen['screen_id']] = screen

    eligible_plates = {}
    eligible_screens = {}
    for paper_id in paper_ids:
        first = facts_by_paper[paper_id]
        plates = _eligible_plates_for(db, paper_id, first.imprint.basis)
        eligible_plates[paper_id] = plates
        eligible_screens[paper_id] = sorted(
            screen['screen_id'] for screen in screens
            if screen['plate_id'] in plates
        )

    grant_screens = [screen for screen in screens
                     if screen['screen_id'] in eligible_screens[outside_paper_id]]
    if not grant_screens:
        raise ValueError('开组无解：交外桌原纸没有可兑现的获准实物，三张原纸仍照普通流程')
    all_eligible = {paper: frozenset(ids) for paper, ids in eligible_screens.items()}
    if not can_complete(paper_ids, all_eligible, frozenset(screen_index.keys())):
        raise ValueError('开组无解：三张原纸无法各分一件获准实物，三张原纸仍照普通流程')
    # 受理标记在写事务之前登记，锁等待期间也能查到 pending。
    if active.begin(operation) is not None:
        raise ValueError('同一操作号的办理参数不一致')
    try:
        with db:
            db.execute('BEGIN IMMEDIATE')
            prior = db.execute(
                'SELECT group_id FROM reprint_operations WHERE desk = ? AND operation_id = ?',
                ('inside', operation_id)).fetchone()
            if prior is not None:
                replay = _replay(db, prior['group_id'], 'inside', operation_id, operation.request)
                if replay is None:
                    raise ValueError('同一操作号的办理参数不一致')
                return replay
            next_id = (db.execute('SELECT coalesce(max(rowid), 0) + 1 AS n FROM reprint_groups')
                       .fetchone()['n'])
            group_id = f'G-{next_id:03d}'
            operation = ReprintOperation(group_id, 'inside', operation_id, 'open', operation.request)

            grant = {'group_id': group_id, 'paper_id': outside_paper_id,
                     'screens': [dict(screen) for screen in grant_screens]}
            opening = {
                'operation_id': operation_id, 'paper_ids': list(paper_ids),
                'outside_paper_id': outside_paper_id,
                'screens': [dict(screen) for screen in screens],
            }
            db.execute(
                '''INSERT INTO reprint_groups
                   (group_id, operation_id, rule, grant_snapshot, opening_snapshot, response_snapshot)
                   VALUES (?, ?, ?, ?, ?, ?)''',
                (group_id, operation_id, RULE, json.dumps(grant, ensure_ascii=False),
                 json.dumps(opening, ensure_ascii=False), '{}'),
            )
            for position, paper_id in enumerate(paper_ids, start=1):
                first = facts_by_paper[paper_id]
                desk = 'outside' if paper_id == outside_paper_id else 'inside'
                db.execute(
                    '''INSERT INTO reprint_papers
                       (group_id, position, paper_id, desk, first_operation_id, first_receipt_id,
                        first_basis, eligible_plates, eligible_screens)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                    (group_id, position, paper_id, desk, first.request.operation_id,
                     first.receipt_id, json.dumps(first.imprint.basis.as_dict()),
                     json.dumps(eligible_plates[paper_id]),
                     json.dumps(eligible_screens[paper_id])),
                )
            grant_ids = {screen['screen_id'] for screen in grant_screens}
            for screen in screens:
                db.execute(
                    '''INSERT INTO reprint_screens (group_id, screen_id, plate_id, location)
                       VALUES (?, ?, ?, ?)''',
                    (group_id, screen['screen_id'], screen['plate_id'],
                     'outside' if screen['screen_id'] in grant_ids else 'inside'),
                )
            response = _status(db, group_id, grant)
            db.execute('UPDATE reprint_groups SET response_snapshot = ? WHERE group_id = ?',
                       (json.dumps(response, ensure_ascii=False), group_id))
            _record_operation(db, {'group_id': group_id}, 'inside', operation, response, 201)
            return response, 201
    finally:
        active.finish(operation)


def _inside_available(group: dict) -> list[str]:
    return sorted(screen['screen_id'] for screen in group['screens']
                  if screen['location'] == 'inside' and not screen['consumed'])


def _inside_pending(group: dict) -> list[dict]:
    return [paper for paper in group['papers']
            if paper['desk'] == 'inside' and paper['screen_id'] is None]


def _possible_outside_screens(group: dict) -> list[list[str]]:
    """外桌原执未核回时，外桌每种尚可能落印结果。"""
    outside = next(paper for paper in group['papers'] if paper['desk'] == 'outside')
    if outside['outside_receipt_snapshot'] is not None:
        receipt = _load_json(outside['outside_receipt_snapshot'])
        return [[receipt['screen_id']]]
    granted = [screen['screen_id'] for screen in group['screens']
               if screen['location'] == 'outside' and not screen['consumed']]
    # 可能未实压（余版全部点收回库），或落印任一获准实物。
    return [[]] + [[screen_id] for screen_id in granted]


def _safe_after_tentative(group: dict, tentative_screen: str,
                          pressed_paper: str | None = None) -> bool:
    pending = [paper['paper_id'] for paper in _inside_pending(group)
               if paper['paper_id'] != pressed_paper]
    eligible = {paper['paper_id']: frozenset(paper['eligible_screens'])
                for paper in group['papers']}
    for outside_used in _possible_outside_screens(group):
        available = set(_inside_available(group))
        available.discard(tentative_screen)
        # 外桌未用的余版点收后可供将来齐套；已用实物不再回来。
        for screen in group['screens']:
            if screen['location'] == 'outside' and screen['screen_id'] not in outside_used:
                available.add(screen['screen_id'])
        if not can_complete(pending, eligible, frozenset(available)):
            return False
    return True


def _status(db: Connection, group_id: str, grant: dict | None = None) -> dict:
    group = _read_group(db, group_id)
    if grant is None:
        grant = _load_json(group['grant_snapshot'])
    papers = []
    outside = next(paper for paper in group['papers'] if paper['desk'] == 'outside')
    outside_receipt = (_load_json(outside['outside_receipt_snapshot'])
                       if outside['outside_receipt_snapshot'] else None)
    if outside_receipt is None:
        unreturned = []
    else:
        used = {outside_receipt['screen_id']}
        unreturned = sorted(screen['screen_id'] for screen in group['screens']
                            if screen['location'] == 'outside' and screen['screen_id'] not in used)
    inside_available = _inside_available(group)
    for paper in group['papers']:
        if paper['desk'] == 'outside':
            reason = '外桌原执已核回' if outside_receipt is not None else '外桌办理中'
            available = []
        elif paper['screen_id'] is not None:
            reason = '本纸补印已齐套'
            available = []
        else:
            options = [screen for screen in inside_available
                       if screen in paper['eligible_screens']]
            safe_options = [screen for screen in options
                            if _safe_after_tentative(group, screen, paper['paper_id'])]
            blocked = [screen for screen in paper['eligible_screens']
                       if _find_screen(group, screen)['location'] == 'outside']
            if safe_options:
                reason = None
            elif blocked and not options:
                reason = '获准实物仍在外桌，须等原执核回并点收余版'
            elif options:
                reason = ('本笔实压后无法保住外桌每种尚可能结果下的齐套资格，'
                          '须等待外桌原执核回')
            elif blocked:
                reason = '获准实物仍在外桌，须等原执核回并点收余版'
            else:
                reason = '本纸当前没有可用的获准实物'
            available = safe_options if reason is None else []
        papers.append({
            'paper_id': paper['paper_id'],
            'available_screen_ids': available,
            'reason': reason,
        })
    return {
        'group_id': group_id,
        'rule': group['rule'],
        'grant': grant,
        'papers': papers,
        'outside_receipt': outside_receipt,
        'unreturned_screen_ids': unreturned,
    }


def get_group_status(db: Connection, group_id: str) -> dict:
    return _status(db, group_id)


def inside_press(db: Connection, active: ReprintInFlight, group_id: str,
                 operation_id: str, paper_id: str, screen_id: str) -> tuple[dict, int]:
    request = {'operation_id': operation_id, 'paper_id': paper_id, 'screen_id': screen_id}
    replay = _replay(db, group_id, 'inside', operation_id)
    if replay is not None:
        if replay[0].get('operation_id') != operation_id or replay[0].get('paper_id') != paper_id \
                or replay[0].get('screen_id') != screen_id:
            raise ValueError('同一操作号的办理参数不一致')
        return replay
    group = _read_group(db, group_id)
    paper = _find_paper(group, paper_id)
    if paper['desk'] != 'inside':
        raise ValueError('外桌原纸须在外桌办理实压')
    if paper['screen_id'] is not None:
        raise ValueError(f'本纸补印已齐套：{paper_id}')
    screen = _find_screen(group, screen_id)
    if screen_id not in paper['eligible_screens']:
        raise ValueError('该实物未获准用于此纸')
    if screen['location'] != 'inside' or screen['consumed']:
        raise ValueError('实物不在内台可用库中，不能重复消耗同一实物号')
    if db.execute('SELECT 1 FROM imprints WHERE operation_id = ?', (operation_id,)).fetchone():
        raise ValueError('同一操作号的办理参数不一致')

    operation = ReprintOperation(group_id, 'inside', operation_id, 'press', request)
    if active.begin(operation) is not None:
        raise ValueError('同一操作号的办理参数不一致')
    try:
        with db:
            db.execute('BEGIN IMMEDIATE')
            replay = _replay(db, group_id, 'inside', operation_id)
            if replay is not None:
                if replay[0].get('paper_id') != paper_id or replay[0].get('screen_id') != screen_id:
                    raise ValueError('同一操作号的办理参数不一致')
                return replay
            # 重取最新事实并在写事务内再做安全判定。
            group = _read_group(db, group_id)
            paper = _find_paper(group, paper_id)
            screen = _find_screen(group, screen_id)
            if paper['screen_id'] is not None:
                raise ValueError(f'本纸补印已齐套：{paper_id}')
            if screen['location'] != 'inside' or screen['consumed']:
                raise ValueError('实物不在内台可用库中，不能重复消耗同一实物号')
            if not _safe_after_tentative(group, screen_id, paper_id):
                raise ValueError('本笔实压会使欠印纸在外桌某种可能结果下无法齐套，暂予挡办')

            imprint_request = ImprintRequest(paper_id, operation_id, 2, screen['plate_id'])
            plate_basis = RegistrationBasis.from_dict(_load_json(db.execute(
                'SELECT basis FROM plates WHERE plate_id = ?', (screen['plate_id'],)).fetchone()['basis']))
            receipt = store_imprint(db, imprint_request, plate_basis)
            db.execute(
                'UPDATE imprints SET screen_id = ? WHERE paper_id = ? AND sequence = 2',
                (screen_id, paper_id),
            )
            db.execute('UPDATE reprint_screens SET consumed = 1 WHERE group_id = ? AND screen_id = ?',
                       (group_id, screen_id))
            db.execute(
                '''UPDATE reprint_papers SET screen_id = ?, operation_id2 = ?, receipt_id2 = ?
                   WHERE group_id = ? AND paper_id = ?''',
                (screen_id, operation_id, receipt.receipt_id, group_id, paper_id),
            )
            response = {
                'group_id': group_id, 'paper_id': paper_id, 'screen_id': screen_id,
                'plate_id': screen['plate_id'], 'operation_id': operation_id,
                'receipt_id': receipt.receipt_id,
            }
            _record_operation(db, group, 'inside', operation, response, 200)
            return response, 200
    finally:
        active.finish(operation)


def receive_outside_receipt(db: Connection, active: ReprintInFlight, group_id: str,
                            operation_id: str, receipt: dict) -> tuple[dict, int]:
    request = {'operation_id': operation_id, 'receipt': receipt}
    replay = _replay(db, group_id, 'inside', operation_id)
    if replay is not None:
        if replay[0].get('operation_id') != receipt.get('operation_id') \
                or replay[0].get('screen_id') != receipt.get('screen_id') \
                or replay[0].get('group_id') != receipt.get('group_id') \
                or replay[0].get('paper_id') != receipt.get('paper_id') \
                or replay[0].get('plate_id') != receipt.get('plate_id'):
            raise ValueError('同一操作号的办理参数不一致')
        return replay
    group = _read_group(db, group_id)
    outside = next(paper for paper in group['papers'] if paper['desk'] == 'outside')
    required = {'group_id', 'paper_id', 'screen_id', 'plate_id', 'operation_id', 'receipt_id'}
    if not isinstance(receipt, dict) or set(receipt) != required:
        raise ReprintInputError('外桌回件须为含完整原执字段的 receipt 对象')
    if receipt['group_id'] != group_id:
        raise ValueError('原执所属补印组不符')
    if receipt['paper_id'] != outside['paper_id']:
        raise ValueError('原执所属原纸与外桌纸不符')
    if receipt['screen_id'] not in outside['eligible_screens']:
        raise ValueError('原执实物未获准用于外桌原纸')
    screen = _find_screen(group, receipt['screen_id'])
    if screen['plate_id'] != receipt['plate_id']:
        raise ValueError('原执色版与实物登记不符')
    if outside['outside_receipt_snapshot'] is not None:
        raise ValueError('外桌原执已核回')

    operation = ReprintOperation(group_id, 'inside', operation_id, 'receive', request)
    if active.begin(operation) is not None:
        raise ValueError('同一操作号的办理参数不一致')
    try:
        with db:
            db.execute('BEGIN IMMEDIATE')
            replay = _replay(db, group_id, 'inside', operation_id)
            if replay is not None:
                if replay[0].get('operation_id') != receipt.get('operation_id') \
                        or replay[0].get('screen_id') != receipt.get('screen_id'):
                    raise ValueError('同一操作号的办理参数不一致')
                return replay
            group = _read_group(db, group_id)
            outside = next(paper for paper in group['papers'] if paper['desk'] == 'outside')
            if outside['outside_receipt_snapshot'] is not None:
                raise ValueError('外桌原执已核回')
            imprint_request = ImprintRequest(outside['paper_id'], receipt['operation_id'], 2,
                                             receipt['plate_id'])
            plate_basis = RegistrationBasis.from_dict(_load_json(db.execute(
                'SELECT basis FROM plates WHERE plate_id = ?',
                (receipt['plate_id'],)).fetchone()['basis']))
            stored = store_imprint(db, imprint_request, plate_basis, receipt['screen_id'])
            db.execute(
                '''UPDATE reprint_papers
                   SET screen_id = ?, operation_id2 = ?, receipt_id2 = ?,
                       outside_receipt_snapshot = ?
                   WHERE group_id = ? AND paper_id = ?''',
                (receipt['screen_id'], receipt['operation_id'], stored.receipt_id,
                 json.dumps({**receipt, 'receipt_id': stored.receipt_id}, ensure_ascii=False),
                 group_id, outside['paper_id']),
            )
            db.execute('UPDATE reprint_screens SET consumed = 1 WHERE group_id = ? AND screen_id = ?',
                       (group_id, receipt['screen_id']))
            confirmed = {**receipt, 'receipt_id': stored.receipt_id}
            _record_operation(db, group, 'inside', operation, confirmed, 200)
            return confirmed, 200
    finally:
        active.finish(operation)


def return_screens(db: Connection, active: ReprintInFlight, group_id: str,
                   operation_id: str, screen_ids: list[str]) -> tuple[dict, int]:
    request = {'operation_id': operation_id, 'screen_ids': screen_ids}
    replay = _replay(db, group_id, 'inside', operation_id)
    if replay is not None:
        if replay[0].get('screen_ids') != screen_ids:
            raise ValueError('同一操作号的办理参数不一致')
        return replay
    group = _read_group(db, group_id)
    outside = next(paper for paper in group['papers'] if paper['desk'] == 'outside')
    if outside['outside_receipt_snapshot'] is None:
        raise ValueError('外桌原执尚未核回，不能点收余版')
    used = {outside['screen_id']}
    outstanding = sorted(screen['screen_id'] for screen in group['screens']
                         if screen['location'] == 'outside' and screen['screen_id'] not in used
                         and not screen['returned'])
    if not outstanding:
        raise ValueError('已无待点收余版')
    if set(screen_ids) != set(outstanding):
        raise ValueError('余版须齐件点收，串用、漏报或将已用版报成余版均退回')

    operation = ReprintOperation(group_id, 'inside', operation_id, 'return', request)
    if active.begin(operation) is not None:
        raise ValueError('同一操作号的办理参数不一致')
    try:
        with db:
            db.execute('BEGIN IMMEDIATE')
            replay = _replay(db, group_id, 'inside', operation_id)
            if replay is not None:
                if replay[0].get('screen_ids') != screen_ids:
                    raise ValueError('同一操作号的办理参数不一致')
                return replay
            group = _read_group(db, group_id)
            outside = next(paper for paper in group['papers'] if paper['desk'] == 'outside')
            if outside['outside_receipt_snapshot'] is None:
                raise ValueError('外桌原执尚未核回，不能点收余版')
            used = {outside['screen_id']}
            outstanding = sorted(screen['screen_id'] for screen in group['screens']
                                 if screen['location'] == 'outside' and screen['screen_id'] not in used
                                 and not screen['returned'])
            if not outstanding:
                raise ValueError('已无待点收余版')
            if set(screen_ids) != set(outstanding):
                raise ValueError('余版须齐件点收，串用、漏报或将已用版报成余版均退回')
            for screen_id in screen_ids:
                db.execute(
                    '''UPDATE reprint_screens SET returned = 1, location = 'inside'
                       WHERE group_id = ? AND screen_id = ?''',
                    (group_id, screen_id),
                )
            response = {'group_id': group_id, 'returned_screen_ids': screen_ids}
            _record_operation(db, group, 'inside', operation, response, 200)
            return response, 200
    finally:
        active.finish(operation)


def lookup_operation(db: Connection, active: ReprintInFlight, group_id: str,
                     operation_id: str) -> tuple[dict, int]:
    _read_group(db, group_id)
    replay = _replay(db, group_id, 'inside', operation_id)
    if replay is not None:
        response, status_code = replay
        return 200, {'status': 'committed', 'operation_id': operation_id,
                     'status_code': status_code, 'response': response}
    if active.has(group_id, 'inside', operation_id):
        return 202, {'status': 'pending', 'operation_id': operation_id, 'receipt': None}
    return 200, {'status': 'not_committed', 'operation_id': operation_id, 'receipt': None}


def group_ready_for_inspection(db: Connection, group_id: str) -> tuple[bool, str | None]:
    group = _read_group(db, group_id)
    outside = next(paper for paper in group['papers'] if paper['desk'] == 'outside')
    for paper in group['papers']:
        if paper['screen_id'] is None:
            return False, '组内二压仍欠，无法新签验收'
    if outside['outside_receipt_snapshot'] is None:
        return False, '外纸原执仍待核，无法新签验收'
    return True, None
