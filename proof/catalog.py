import json
from dataclasses import dataclass
from sqlite3 import Connection

from proof.geometry import RegistrationBasis, project_marks
from proof.marks import GridPoint, MarkSet, parse_marks


@dataclass(frozen=True)
class Plate:
    plate_id: str
    pattern: str
    origin: GridPoint
    marks: MarkSet
    basis: RegistrationBasis
    available: bool

    def as_dict(self):
        return {
            'plate_id': self.plate_id, 'pattern': self.pattern,
            'origin': self.origin.as_pair(), 'marks': self.marks.as_list(),
            'basis': self.basis.as_dict(), 'available': self.available,
        }


def register_plate(db: Connection, plate_id: str, pattern: str, origin, marks) -> Plate:
    if not isinstance(plate_id, str) or not plate_id.strip() or plate_id in ('.', '..'):
        raise ValueError('色版号无效')
    if not isinstance(pattern, str) or not pattern.strip():
        raise ValueError('图案不能为空')
    origin = GridPoint.from_pair(origin)
    marks = parse_marks(marks)
    basis = project_marks(origin, marks)
    result = db.execute(
        '''INSERT INTO plates (plate_id, pattern, origin, marks, basis)
           VALUES (?, ?, ?, ?, ?) ON CONFLICT(plate_id) DO NOTHING''',
        (plate_id, pattern, json.dumps(origin.as_pair()), json.dumps(marks.as_list()),
         json.dumps(basis.as_dict())),
    )
    if result.rowcount == 0:
        raise ValueError(f'色版号已登记：{plate_id}')
    return Plate(plate_id, pattern, origin, marks, basis, True)


def get_plate(db: Connection, plate_id: str) -> Plate:
    row = db.execute('SELECT * FROM plates WHERE plate_id = ?', (plate_id,)).fetchone()
    if row is None:
        raise KeyError(f'未知色版：{plate_id}')
    return Plate(
        row['plate_id'], row['pattern'], GridPoint.from_pair(json.loads(row['origin'])),
        parse_marks(json.loads(row['marks'])),
        RegistrationBasis.from_dict(json.loads(row['basis'])), bool(row['available']),
    )
