from dataclasses import dataclass
from sqlite3 import Connection

from press.imprint import PressReceipt, find_receipt
from press.operations import ImprintRequest, InFlightOperations, same_request


@dataclass(frozen=True)
class ReceiptLookup:
    paper_id: str
    operation_id: str
    status: str
    receipt: PressReceipt | None = None

    def as_dict(self):
        return {
            'paper_id': self.paper_id, 'operation_id': self.operation_id, 'status': self.status,
            'receipt': self.receipt.as_dict() if self.receipt else None,
        }


def lookup_receipt(db: Connection, active: InFlightOperations, paper_id: str,
                   operation_id: str) -> ReceiptLookup:
    # Read the active marker first so clearing it cannot conceal a newly committed receipt.
    in_progress = active.get(operation_id)
    receipt = find_receipt(db, operation_id)
    if receipt is not None:
        if receipt.request.paper_id != paper_id:
            raise ValueError('原操作号属于另一张原纸')
        return ReceiptLookup(paper_id, operation_id, 'committed', receipt)
    if in_progress is not None:
        if in_progress.paper_id != paper_id:
            raise ValueError('原操作号属于另一张原纸')
        return ReceiptLookup(paper_id, operation_id, 'pending')
    return ReceiptLookup(paper_id, operation_id, 'not_committed')


def match_committed_request(db: Connection, request: ImprintRequest) -> PressReceipt | None:
    receipt = find_receipt(db, request.operation_id)
    if receipt is not None and not same_request(receipt.request, request):
        raise ValueError('同一操作号的办理参数不一致')
    return receipt
