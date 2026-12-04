import json
from dataclasses import asdict, dataclass
from sqlite3 import Connection

from press.operations import ImprintRequest
from proof.geometry import RegistrationBasis


@dataclass(frozen=True)
class Imprint:
    request: ImprintRequest
    basis: RegistrationBasis


@dataclass(frozen=True)
class PressReceipt:
    imprint: Imprint
    receipt_id: str
    screen_id: str | None = None

    @property
    def request(self):
        return self.imprint.request

    def as_dict(self):
        payload = {**asdict(self.request), 'receipt_id': self.receipt_id,
                   'basis': self.imprint.basis.as_dict()}
        if self.screen_id is not None:
            payload['screen_id'] = self.screen_id
        return payload


_RECEIPTS = '''SELECT i.paper_id, i.sequence, i.operation_id, i.plate_id, i.basis,
                      i.screen_id, r.receipt_number
               FROM imprints AS i JOIN receipts AS r USING (operation_id)'''


def _from_row(row) -> PressReceipt:
    request = ImprintRequest(row['paper_id'], row['operation_id'], row['sequence'], row['plate_id'])
    imprint = Imprint(request, RegistrationBasis.from_dict(json.loads(row['basis'])))
    keys = row.keys()
    screen_id = row['screen_id'] if 'screen_id' in keys else None
    return PressReceipt(imprint, f"R-{row['receipt_number']}", screen_id)


def store_imprint(db: Connection, request: ImprintRequest, basis: RegistrationBasis,
                  screen_id: str | None = None) -> PressReceipt:
    db.execute(
        '''INSERT INTO imprints (paper_id, sequence, operation_id, plate_id, basis, screen_id)
           VALUES (?, ?, ?, ?, ?, ?)''',
        (request.paper_id, request.sequence, request.operation_id, request.plate_id,
         json.dumps(basis.as_dict()), screen_id),
    )
    row = db.execute('INSERT INTO receipts (operation_id) VALUES (?)', (request.operation_id,))
    return PressReceipt(Imprint(request, basis), f'R-{row.lastrowid}', screen_id)


def read_imprints(db: Connection, paper_id: str) -> tuple[PressReceipt, ...]:
    rows = db.execute(_RECEIPTS + ' WHERE i.paper_id = ? ORDER BY i.sequence', (paper_id,))
    return tuple(_from_row(row) for row in rows)


def find_receipt(db: Connection, operation_id: str) -> PressReceipt | None:
    row = db.execute(_RECEIPTS + ' WHERE i.operation_id = ?', (operation_id,)).fetchone()
    return None if row is None else _from_row(row)
