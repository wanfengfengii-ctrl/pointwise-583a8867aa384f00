from dataclasses import dataclass
from sqlite3 import Connection

from desk.action_form import ActionForm
from press.imprint import PressReceipt
from press.operations import InFlightOperations
from press.receipts import lookup_receipt


@dataclass(frozen=True)
class ResumeStatus:
    status: str
    form: ActionForm
    receipt: PressReceipt | None


def resume_old_operation(db: Connection, active: InFlightOperations,
                         form: ActionForm) -> ResumeStatus:
    if form.action != 'lookup':
        raise ValueError('原操作查回须使用查回动作')
    request = form.request
    result = lookup_receipt(db, active, request.paper_id, request.operation_id)
    return ResumeStatus(result.status, form, result.receipt)
