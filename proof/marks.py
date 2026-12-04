from dataclasses import dataclass


@dataclass(frozen=True)
class GridPoint:
    x: int
    y: int

    def __post_init__(self):
        if type(self.x) is not int or type(self.y) is not int:
            raise ValueError('坐标两轴均须为整数')

    @classmethod
    def from_pair(cls, value):
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            raise ValueError('原点须包含两个坐标')
        return cls(*value)

    def as_pair(self):
        return [self.x, self.y]


@dataclass(frozen=True)
class MarkSet:
    points: tuple[tuple[str, GridPoint], ...]

    def as_list(self):
        return [{'name': name, 'x': point.x, 'y': point.y} for name, point in self.points]


def parse_marks(value) -> MarkSet:
    if not isinstance(value, list) or not value:
        raise ValueError('须提供至少一个有名标点')
    points = {}
    for mark in value:
        if not isinstance(mark, dict) or set(mark) != {'name', 'x', 'y'}:
            raise ValueError('每个标点须包含名称及 x、y 两轴')
        name = mark['name']
        if not isinstance(name, str) or not name.strip():
            raise ValueError('标点名称不能为空')
        if name in points:
            raise ValueError(f'标点重名：{name}')
        points[name] = GridPoint(mark['x'], mark['y'])
    return MarkSet(tuple(sorted(points.items())))
