from dataclasses import dataclass
from threading import Lock


@dataclass(frozen=True)
class ImprintRequest:
    paper_id: str
    operation_id: str
    sequence: int
    plate_id: str

    def __post_init__(self):
        for name, value in (('原纸号', self.paper_id), ('操作号', self.operation_id),
                            ('色版号', self.plate_id)):
            if not isinstance(value, str) or not value.strip() or value in ('.', '..'):
                raise ValueError(f'{name}无效')
        if type(self.sequence) is not int or self.sequence not in (1, 2):
            raise ValueError('实压序次须为整数一或二')


def same_request(first: ImprintRequest, second: ImprintRequest) -> bool:
    return first == second


class InFlightOperations:
    def __init__(self):
        self._lock = Lock()
        self._active: dict[str, ImprintRequest] = {}

    def begin(self, request: ImprintRequest) -> bool:
        with self._lock:
            existing = self._active.get(request.operation_id)
            if existing is None:
                self._active[request.operation_id] = request
                return True
            if not same_request(existing, request):
                raise ValueError('同一操作号的办理参数不一致')
            return False

    def get(self, operation_id: str) -> ImprintRequest | None:
        with self._lock:
            return self._active.get(operation_id)

    def finish(self, request: ImprintRequest):
        with self._lock:
            if self._active.get(request.operation_id) is request:
                del self._active[request.operation_id]
