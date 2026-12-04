import json
from dataclasses import dataclass
from sqlite3 import Connection

from proof.geometry import RegistrationBasis, match_basis
from proof.retirement import require_available_plate


@dataclass(frozen=True)
class ApprovedPair:
    approval_id: int
    first_plate: str
    second_plate: str
    basis: RegistrationBasis

    def as_dict(self):
        return {
            'approval_id': self.approval_id, 'first_plate': self.first_plate,
            'second_plate': self.second_plate, 'basis': self.basis.as_dict(),
        }


def approve_pair(db: Connection, first_plate: str, second_plate: str) -> ApprovedPair:
    if first_plate == second_plate:
        raise ValueError('校样须安排两张不同色版')
    first = require_available_plate(db, first_plate)
    second = require_available_plate(db, second_plate)
    if not match_basis(first.basis, second.basis):
        raise ValueError('两版纸面基准不相容')
    db.execute(
        '''INSERT INTO approvals (first_plate, second_plate, basis) VALUES (?, ?, ?)
           ON CONFLICT(first_plate, second_plate) DO NOTHING''',
        (first_plate, second_plate, json.dumps(first.basis.as_dict())),
    )
    row = db.execute(
        'SELECT approval_id FROM approvals WHERE first_plate = ? AND second_plate = ?',
        (first_plate, second_plate),
    ).fetchone()
    return ApprovedPair(row['approval_id'], first_plate, second_plate, first.basis)


def get_approved_pair(db: Connection, approval_id: int) -> ApprovedPair:
    row = db.execute('SELECT * FROM approvals WHERE approval_id = ?', (approval_id,)).fetchone()
    if row is None:
        raise KeyError(f'未知校样核定号：{approval_id}')
    return ApprovedPair(
        row['approval_id'], row['first_plate'], row['second_plate'],
        RegistrationBasis.from_dict(json.loads(row['basis'])),
    )


def require_approved_order(db: Connection, approval: ApprovedPair, first: str, second: str):
    if (first, second) != (approval.first_plate, approval.second_plate):
        raise ValueError('请求次序与核定校样不一致')
    require_available_plate(db, first)
    require_available_plate(db, second)
