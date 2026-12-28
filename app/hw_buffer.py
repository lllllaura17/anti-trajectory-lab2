from collections import deque
import threading


class DMARingBuffer:
    """
    Кольцевой буфер DMA для блока отсчётов АЦП.
    Потокобезопасен, фиксирует переполнение (overrun) и потерю отсчётов.
    """

    def __init__(self, maxlen=64):
        self.maxlen = maxlen
        self._buf = deque()
        self._lock = threading.Lock()
        self.overruns = 0
        self.lost_samples = 0
        self.total_pushed = 0
        self.max_occupancy = 0

    def push_block(self, block):
        """Добавить блок отсчётов; при переполнении вытеснить самые старые."""
        block = list(block)
        with self._lock:
            self.total_pushed += len(block)
            overflow = len(self._buf) + len(block) - self.maxlen
            if overflow > 0:
                self.overruns += 1
                self.lost_samples += overflow
                for _ in range(overflow):
                    if self._buf:
                        self._buf.popleft()
            for v in block:
                self._buf.append(v)
            occ = len(self._buf)
            if occ > self.max_occupancy:
                self.max_occupancy = occ
            return occ, max(0, overflow)

    def pop_block(self, size=10):
        with self._lock:
            out = []
            for _ in range(min(size, len(self._buf))):
                out.append(self._buf.popleft())
            return out

    def occupancy(self):
        with self._lock:
            return len(self._buf)

    def stats(self):
        with self._lock:
            return {
                "maxlen": self.maxlen,
                "total_pushed": self.total_pushed,
                "max_occupancy": self.max_occupancy,
                "overruns": self.overruns,
                "lost_samples": self.lost_samples,
                "loss_percent": 100.0 * self.lost_samples / max(1, self.total_pushed),
            }