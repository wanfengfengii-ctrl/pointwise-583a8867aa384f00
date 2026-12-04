from sqlite3 import Connection

from jobs.lookup import get_job_for_paper
from press.continue_job import check_second_imprint
from press.imprint import PressReceipt, read_imprints, store_imprint
from press.operations import ImprintRequest, InFlightOperations
from press.receipts import match_committed_request
from proof.retirement import require_available_plate


class OperationPending(RuntimeError):
    pass


def accept_imprint(db: Connection, active: InFlightOperations,
                   request: ImprintRequest) -> PressReceipt:
    # Historical replay can complete even while another write holds the press.
    prior = match_committed_request(db, request)
    if prior is not None:
        return prior
    if not active.begin(request):
        prior = match_committed_request(db, request)
        if prior is not None:
            return prior
        raise OperationPending(request.operation_id)

    try:
        with db:
            db.execute('BEGIN IMMEDIATE')
            prior = match_committed_request(db, request)
            if prior is not None:
                return prior
            job = get_job_for_paper(db, request.paper_id)
            imprints = read_imprints(db, request.paper_id)
            if request.sequence == 1:
                if imprints:
                    raise ValueError('该纸首笔已经实压')
                if request.plate_id != job.plate_for(1):
                    raise ValueError('首笔须使用印单指定首版')
                plate = require_available_plate(db, request.plate_id)
            else:
                plate = check_second_imprint(db, job, request.plate_id, imprints)
            return store_imprint(db, request, plate.basis)
    finally:
        active.finish(request)
