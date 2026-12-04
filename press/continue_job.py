from sqlite3 import Connection

from jobs.plans import JobPlan
from jobs.substitute import list_substitutes
from press.imprint import PressReceipt
from proof.catalog import Plate
from proof.geometry import match_basis
from proof.retirement import require_available_plate


def check_second_imprint(db: Connection, job: JobPlan, plate_id: str,
                         imprints: tuple[PressReceipt, ...]) -> Plate:
    if not imprints or imprints[0].request.sequence != 1:
        raise ValueError('缺少同纸首笔实压')
    if len(imprints) != 1:
        raise ValueError('该纸第二笔已经实压')
    if imprints[0].request.paper_id != job.paper_id:
        raise ValueError('首笔实压属于另一张原纸')
    group_row = db.execute(
        'SELECT group_id FROM reprint_papers WHERE paper_id = ?', (job.paper_id,)).fetchone()
    if group_row is not None:
        raise ValueError('该纸已入补印组，旧入口不再新办普通二压')
    if plate_id != job.plate_for(2):
        candidates = list_substitutes(db, job.paper_id)
        if all(candidate.plate_id != plate_id for candidate in candidates):
            raise ValueError('所选第二版未登记在该印单下')
    plate = require_available_plate(db, plate_id)
    if not match_basis(imprints[0].imprint.basis, plate.basis):
        raise ValueError(f'所选版与实际首压套准不相容：{plate_id}')
    return plate
