from dataclasses import dataclass

from press.imprint import PressReceipt


@dataclass(frozen=True)
class PlateLineage:
    sequence: int
    plate_id: str
    operation_id: str
    receipt_id: str


def build_lineage(imprints: tuple[PressReceipt, ...]) -> tuple[PlateLineage, ...]:
    return tuple(
        PlateLineage(item.request.sequence, item.request.plate_id, item.request.operation_id,
                     item.receipt_id)
        for item in sorted(imprints, key=lambda item: item.request.sequence)
    )
