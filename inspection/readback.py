from sqlite3 import Connection

from inspection.seal import Acceptance


def read_acceptance(db: Connection, acceptance_id: str) -> Acceptance:
    row = db.execute('SELECT snapshot FROM acceptances WHERE acceptance_id = ?', (acceptance_id,)).fetchone()
    if row is None:
        raise KeyError(f'未知验收号：{acceptance_id}')
    return Acceptance.from_snapshot(row['snapshot'])
