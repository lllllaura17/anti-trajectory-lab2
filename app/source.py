import math


class TelemetrySource:
    """Математическая модель датчика с генератором цифрового сигнала (вариант 1)."""

    def __init__(self, amplitudes=(1.0, 0.5, 0.25), frequencies=(0.1, 0.1, 0.4)):
        self.amplitudes = amplitudes
        self.frequencies = frequencies

    def generate(self, i: int) -> float:
        return sum(
            a * math.sin(2 * math.pi * f * i)
            for a, f in zip(self.amplitudes, self.frequencies)
        )