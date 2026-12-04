from dataclasses import dataclass

from press.imprint import PressReceipt


@dataclass(frozen=True)
class PlateLineage:
    sequence: int
    plate_id: str
    operation_id: str
    receipt_id: str
    screen_id: str | None = None

    def as_dict(self):
        payload = {
            'sequence': self.sequence, 'plate_id': self.plate_id,
            'operation_id': self.operation_id, 'receipt_id': self.receipt_id,
        }
        if self.screen_id is not None:
            payload['screen_id'] = self.screen_id
        return payload


def build_lineage(imprints: tuple[PressReceipt, ...]) -> tuple[PlateLineage, ...]:
    return tuple(
        PlateLineage(item.request.sequence, item.request.plate_id, item.request.operation_id,
                     item.receipt_id, item.screen_id)
        for item in sorted(imprints, key=lambda item: item.request.sequence)
    )
