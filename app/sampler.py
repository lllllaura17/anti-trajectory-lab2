class Sampler:
    """Блок дискретизации / синхронизации выборки по заданной частоте (Гц)."""

    def __init__(self, source_frequency_hz: float = 100.0, target_frequency_hz: float = 50.0):
        if source_frequency_hz <= 0 or target_frequency_hz <= 0:
            raise ValueError("Частоты должны быть положительными")
        self.source_fs = source_frequency_hz
        self.target_fs = target_frequency_hz
        self.step = max(1, int(round(self.source_fs / self.target_fs)))
        self._counter = 0

    def accept(self, value: float):
        self._counter += 1
        if self._counter % self.step == 0:
            return value
        return None

    @property
    def actual_frequency_hz(self) -> float:
        return self.source_fs / self.step