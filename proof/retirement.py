from sqlite3 import Connection

from proof.catalog import Plate, get_plate


def retire_plate(db: Connection, plate_id: str) -> Plate:
    updated = db.execute('UPDATE plates SET available = 0 WHERE plate_id = ?', (plate_id,))
    if updated.rowcount == 0:
        raise KeyError(f'未知色版：{plate_id}')
    return get_plate(db, plate_id)


def require_available_plate(db: Connection, plate_id: str) -> Plate:
    plate = get_plate(db, plate_id)
    if not plate.available:
        raise ValueError(f'色版已停用：{plate_id}')
    return plate
