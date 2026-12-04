"""补印办理的内存受理标记与共享数据结构。"""
from dataclasses import dataclass
from threading import Lock


@dataclass(frozen=True)
class ReprintOperation:
    group_id: str
    desk: str
    operation_id: str
    kind: str
    request: dict

    def signature(self) -> tuple:
        return (self.group_id, self.desk, self.kind, self.operation_id)


class ReprintInFlight:
    """实例记录尚在受理中的补印操作，已落盘事实供重开查回。"""

    def __init__(self):
        self._lock = Lock()
        self._active: dict[tuple, ReprintOperation] = {}

    def begin(self, operation: ReprintOperation) -> ReprintOperation | None:
        with self._lock:
            existing = self._active.get(operation.signature())
            if existing is None:
                self._active[operation.signature()] = operation
                return None
            if existing.request != operation.request:
                raise ValueError('同一操作号的办理参数不一致')
            return existing

    def finish(self, operation: ReprintOperation):
        with self._lock:
            if self._active.get(operation.signature()) is operation:
                del self._active[operation.signature()]

    def has(self, group_id: str, desk: str, operation_id: str) -> bool:
        with self._lock:
            return any(operation.group_id == group_id and operation.desk == desk
                       and operation.operation_id == operation_id
                       for operation in self._active.values())
