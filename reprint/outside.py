"""外桌独立库：装单、断联实压与查回。

外桌不掌握内台的版、原纸或印单，仅凭人工交递的领件对象办理；
每件获准实物至多实压一次，全组仅一张外桌纸。
"""
import json
from sqlite3 import Connection

from reprint.state import ReprintInFlight, ReprintOperation


class OutsideGroupMissing(KeyError):
    pass


def _load_group(db: Connection, group_id: str) -> dict:
    row = db.execute('SELECT * FROM outside_groups WHERE group_id = ?', (group_id,)).fetchone()
    if row is None:
        raise OutsideGroupMissing(f'外桌未装入补印组：{group_id}')
    group = dict(row)
    group['grant'] = json.loads(row['grant_snapshot'])
    group['screens'] = [dict(item) for item in db.execute(
        'SELECT * FROM outside_screens WHERE group_id = ? ORDER BY screen_id', (group_id,))]
    return group


def _replay(db: Connection, group_id: str, operation_id: str) -> tuple[dict, int] | None:
    row = db.execute(
        '''SELECT request_snapshot, response_snapshot, status_code FROM outside_operations
           WHERE group_id = ? AND operation_id = ?''',
        (group_id, operation_id),
    ).fetchone()
    if row is None:
        return None
    return json.loads(row['response_snapshot']), row['status_code']


def _record(db: Connection, group_id: str, operation_id: str, kind: str,
            request: dict, response: dict, status_code: int):
    db.execute(
        '''INSERT INTO outside_operations
           (group_id, operation_id, kind, request_snapshot, response_snapshot, status_code)
           VALUES (?, ?, ?, ?, ?, ?)''',
        (group_id, operation_id, kind, json.dumps(request, ensure_ascii=False),
         json.dumps(response, ensure_ascii=False), status_code),
    )


def load_grant(db: Connection, active: ReprintInFlight, operation_id: str,
               grant: dict) -> tuple[dict, int]:
    request = {'operation_id': operation_id, 'grant': grant}
    prior = db.execute(
        'SELECT group_id FROM outside_operations WHERE operation_id = ?', (operation_id,)).fetchone()
    if prior is not None:
        replay = _replay(db, prior['group_id'], operation_id)
        stored = db.execute(
            'SELECT grant_snapshot FROM outside_groups WHERE group_id = ?',
            (prior['group_id'],)).fetchone()
        if replay is None or json.loads(stored['grant_snapshot']) != grant:
            raise ValueError('同一操作号的办理参数不一致')
        return replay
    row = db.execute('SELECT group_id FROM outside_groups WHERE group_id = ?',
                     (grant['group_id'],)).fetchone()
    if row is not None:
        raise ValueError(f'领件已装入外桌库：{grant["group_id"]}')

    operation = ReprintOperation(grant['group_id'], 'outside', operation_id, 'load', request)
    if active.begin(operation) is not None:
        raise ValueError('同一操作号的办理参数不一致')
    try:
        with db:
            db.execute('BEGIN IMMEDIATE')
            prior = db.execute(
                'SELECT group_id FROM outside_operations WHERE operation_id = ?',
                (operation_id,)).fetchone()
            if prior is not None:
                replay = _replay(db, prior['group_id'], operation_id)
                stored = db.execute(
                    'SELECT grant_snapshot FROM outside_groups WHERE group_id = ?',
                    (prior['group_id'],)).fetchone()
                if replay is None or json.loads(stored['grant_snapshot']) != grant:
                    raise ValueError('同一操作号的办理参数不一致')
                return replay
            row = db.execute('SELECT group_id FROM outside_groups WHERE group_id = ?',
                             (grant['group_id'],)).fetchone()
            if row is not None:
                raise ValueError(f'领件已装入外桌库：{grant["group_id"]}')
            db.execute(
                '''INSERT INTO outside_groups (group_id, paper_id, rule, grant_snapshot, load_snapshot)
                   VALUES (?, ?, ?, ?, ?)''',
                (grant['group_id'], grant['paper_id'],
                 '外桌仅凭领件办理：任一获准实物可对领件原纸实压一次，余版随原执点交回内台。',
                 json.dumps(grant, ensure_ascii=False),
                 json.dumps(request, ensure_ascii=False)),
            )
            for screen in grant['screens']:
                db.execute(
                    'INSERT INTO outside_screens (group_id, screen_id, plate_id) VALUES (?, ?, ?)',
                    (grant['group_id'], screen['screen_id'], screen['plate_id']),
                )
            response = get_status(db, grant['group_id'])
            _record(db, grant['group_id'], operation_id, 'load', request, response, 201)
            return response, 201
    finally:
        active.finish(operation)


def press(db: Connection, active: ReprintInFlight, group_id: str, operation_id: str,
          paper_id: str, screen_id: str) -> tuple[dict, int]:
    request = {'operation_id': operation_id, 'paper_id': paper_id, 'screen_id': screen_id}
    replay = _replay(db, group_id, operation_id)
    if replay is not None:
        response = replay[0]
        if (response['paper_id'], response['screen_id']) != (paper_id, screen_id):
            raise ValueError('同一操作号的办理参数不一致')
        return replay
    group = _load_group(db, group_id)
    if paper_id != group['paper_id']:
        raise ValueError('领件仅对应一张外桌原纸')
    screen = next((item for item in group['screens'] if item['screen_id'] == screen_id), None)
    if screen is None:
        raise ValueError('该实物不在本桌领件内')
    if screen['consumed']:
        raise ValueError('该实物已耗用，不能重复消耗同一实物号')
    existing = db.execute(
        'SELECT 1 FROM outside_receipts WHERE group_id = ?', (group_id,)).fetchone()
    if existing is not None:
        raise ValueError('外桌补印已实压，全组仅一张外桌纸')

    operation = ReprintOperation(group_id, 'outside', operation_id, 'press', request)
    if active.begin(operation) is not None:
        raise ValueError('同一操作号的办理参数不一致')
    try:
        with db:
            db.execute('BEGIN IMMEDIATE')
            replay = _replay(db, group_id, operation_id)
            if replay is not None:
                response = replay[0]
                if (response['paper_id'], response['screen_id']) != (paper_id, screen_id):
                    raise ValueError('同一操作号的办理参数不一致')
                return replay
            group = _load_group(db, group_id)
            if paper_id != group['paper_id']:
                raise ValueError('领件仅对应一张外桌原纸')
            screen = next((item for item in group['screens'] if item['screen_id'] == screen_id), None)
            if screen is None:
                raise ValueError('该实物不在本桌领件内')
            if screen['consumed']:
                raise ValueError('该实物已耗用，不能重复消耗同一实物号')
            existing = db.execute(
                'SELECT 1 FROM outside_receipts WHERE group_id = ?', (group_id,)).fetchone()
            if existing is not None:
                raise ValueError('外桌补印已实压，全组仅一张外桌纸')
            number = db.execute(
                'SELECT coalesce(max(receipt_number), 0) + 1 AS n FROM outside_receipts').fetchone()['n']
            db.execute(
                '''INSERT INTO outside_receipts
                   (group_id, operation_id, paper_id, screen_id, plate_id, receipt_id)
                   VALUES (?, ?, ?, ?, ?, ?)''',
                (group_id, operation_id, paper_id, screen_id, screen['plate_id'], f'OR-{number}'),
            )
            receipt_id = f'OR-{number}'
            db.execute('UPDATE outside_screens SET consumed = 1 WHERE group_id = ? AND screen_id = ?',
                       (group_id, screen_id))
            response = {
                'group_id': group_id, 'paper_id': paper_id, 'screen_id': screen_id,
                'plate_id': screen['plate_id'], 'operation_id': operation_id,
                'receipt_id': receipt_id,
            }
            _record(db, group_id, operation_id, 'press', request, response, 200)
            return response, 200
    finally:
        active.finish(operation)


def get_status(db: Connection, group_id: str) -> dict:
    group = _load_group(db, group_id)
    receipt_row = db.execute(
        'SELECT * FROM outside_receipts WHERE group_id = ?', (group_id,)).fetchone()
    receipt = None
    if receipt_row is not None:
        receipt = {
            'group_id': group_id, 'paper_id': receipt_row['paper_id'],
            'screen_id': receipt_row['screen_id'], 'plate_id': receipt_row['plate_id'],
            'operation_id': receipt_row['operation_id'], 'receipt_id': receipt_row['receipt_id'],
        }
    return {
        'group_id': group_id,
        'rule': group['rule'],
        'grant': group['grant'],
        'paper_id': group['paper_id'],
        'available_screen_ids': sorted(
            item['screen_id'] for item in group['screens'] if not item['consumed']),
        'receipt': receipt,
    }


def lookup_operation(db: Connection, active: ReprintInFlight, group_id: str,
                     operation_id: str) -> tuple[dict, int]:
    _load_group(db, group_id)
    replay = _replay(db, group_id, operation_id)
    if replay is not None:
        response, status_code = replay
        return 200, {'status': 'committed', 'operation_id': operation_id,
                     'status_code': status_code, 'response': response}
    if active.has(group_id, 'outside', operation_id):
        return 202, {'status': 'pending', 'operation_id': operation_id, 'receipt': None}
    return 200, {'status': 'not_committed', 'operation_id': operation_id, 'receipt': None}
