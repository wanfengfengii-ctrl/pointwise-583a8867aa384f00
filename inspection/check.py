from dataclasses import dataclass
from sqlite3 import Connection

from press.imprint import PressReceipt, read_imprints
from proof.geometry import match_basis
from reprint.groups import get_paper_group_id, group_ready_for_inspection


@dataclass(frozen=True)
class InspectionCheck:
    imprints: tuple[PressReceipt, ...]
    reason: str | None

    @property
    def acceptable(self) -> bool:
        return self.reason is None


def check_paper(db: Connection, paper_id: str) -> InspectionCheck:
    facts = read_imprints(db, paper_id)
    if len(facts) < 2:
        return InspectionCheck(facts, '欠印：双版尚未齐套')
    first, second = facts
    if (first.request.sequence, second.request.sequence) != (1, 2):
        return InspectionCheck(facts, '实压次序不符')
    if not match_basis(first.imprint.basis, second.imprint.basis):
        return InspectionCheck(facts, '实压套准不符')
    group_id = get_paper_group_id(db, paper_id)
    if group_id is not None:
        ready, reason = group_ready_for_inspection(db, group_id)
        if not ready:
            return InspectionCheck(facts, reason)
    return InspectionCheck(facts, None)
