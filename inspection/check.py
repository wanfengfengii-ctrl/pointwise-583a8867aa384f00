from dataclasses import dataclass
from sqlite3 import Connection

from press.imprint import PressReceipt, read_imprints
from proof.geometry import match_basis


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
    return InspectionCheck(facts, None)
