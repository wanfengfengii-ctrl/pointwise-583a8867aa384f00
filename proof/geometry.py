from dataclasses import dataclass

from proof.marks import GridPoint, MarkSet


@dataclass(frozen=True)
class RegistrationBasis:
    points: tuple[tuple[str, GridPoint], ...]

    def as_dict(self):
        return {name: point.as_pair() for name, point in self.points}

    @classmethod
    def from_dict(cls, value):
        marks = ((name, GridPoint.from_pair(point)) for name, point in value.items())
        return cls(tuple(sorted(marks)))


def project_marks(origin: GridPoint, marks: MarkSet) -> RegistrationBasis:
    points = (
        (name, GridPoint(origin.x + point.x, origin.y + point.y))
        for name, point in marks.points
    )
    return RegistrationBasis(tuple(sorted(points)))


def match_basis(first: RegistrationBasis, second: RegistrationBasis) -> bool:
    return first.points == second.points
