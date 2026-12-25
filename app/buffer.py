from collections import deque


class RingBuffer:
    """Кольцевой буфер для хранения последних N отсчётов сигнала."""

    def __init__(self, maxlen: int = 16):
        self._buf = deque(maxlen=maxlen)

    def push(self, value: float) -> None:
        self._buf.append(value)

    def history(self):
        return list(self._buf)

    def __len__(self):
        return len(self._buf)